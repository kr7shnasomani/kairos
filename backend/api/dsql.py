"""
The tables, on Aurora DSQL.

The query builder (postgrest-py, see api/cloud.py) turns `db.table("briefs").select("*").eq(...)` into an HTTP
request in PostgREST's language. `DsqlTransport` takes that request before it reaches the network, runs the same
question as one SQL statement on DSQL, and replies the way PostgREST does (rows, counts, error codes, the
1,000-row page cap).

Only the PostgREST features Kairos uses are here. Anything else is refused with an error, never guessed.
Values always travel as bound parameters; a table or column name is used only if the database has it.
"""

import asyncio
import json
import os
import random
import re
import ssl
import threading
import time
from dataclasses import dataclass

import asyncpg
import botocore.session
import httpx
import structlog
from botocore.exceptions import BotoCoreError
from opentelemetry import trace

from api.config import get_settings

log = structlog.get_logger(__name__)
tracer = trace.get_tracer(__name__)

MAX_ROWS = 1000  # callers page past it
STATEMENT_TIMEOUT_S = 8
CONNECT_TIMEOUT_S = 10
MAX_CONNECTIONS = 10
IDLE_CHECK_S = 30  # an idle connection may have died while a Lambda copy was frozen
MAX_CONNECTION_AGE_S = 50 * 60  # DSQL closes a connection at 60 minutes
CONFLICT_ATTEMPTS = 6

_COMPARE = {"eq": "=", "neq": "<>", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}
_IS = {"null": "NULL", "true": "TRUE", "false": "FALSE", "unknown": "UNKNOWN"}
_ORDER = {"asc": "ASC", "desc": "DESC", "nullsfirst": "NULLS FIRST", "nullslast": "NULLS LAST"}
_JSON_OBJECT = "application/vnd.pgrst.object+json"


def every_row(query) -> list[dict]:
    """Every row of a read, past `MAX_ROWS`. The read must be ordered by a unique column, or a page could
    repeat one row and miss another."""
    rows: list[dict] = []
    while True:
        page = query.range(len(rows), len(rows) + MAX_ROWS - 1).execute().data or []
        rows += page
        if len(page) < MAX_ROWS:
            return rows


class RequestError(Exception):
    """A request answered with an error, in PostgREST's shape."""

    def __init__(self, status: int, code: str, message: str, details: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.body = {"code": code, "message": message, "details": details, "hint": None}


def _unsupported(what: str) -> RequestError:
    return RequestError(501, "KAIROS_UNSUPPORTED", f"The DSQL layer does not support {what}")


# --- Request to SQL ---------------------------------------------------------------------------


@dataclass
class Table:
    columns: dict[str, str]  # name -> SQL type
    key: list[str]  # primary key


def _last(params: httpx.QueryParams, name: str, default: int) -> int:
    """A query paged a second time carries both pages, and PostgREST goes by the last one."""
    # A number past what the database can count to is past every row.
    return min(int((params.get_list(name) or [default])[-1]), 2**63 - 1)


def _split(text: str) -> list[str]:
    """Split on commas that are outside quotes and parentheses."""
    parts, depth, quoted, start, i = [], 0, False, 0, 0
    while i < len(text):
        char = text[i]
        if quoted and char == "\\":
            i += 1
        elif char == '"':
            quoted = not quoted
        elif not quoted and char in "()":
            depth += 1 if char == "(" else -1
        elif not quoted and depth == 0 and char == ",":
            parts.append(text[start:i])
            start = i + 1
        i += 1
    if quoted or depth:
        raise RequestError(400, "PGRST100", f"Unbalanced filter: {text}")
    return [*parts, text[start:]]


def _unquote(text: str) -> str:
    if len(text) < 2 or text[0] != '"' or text[-1] != '"':
        return text
    out, chars = [], iter(text[1:-1])
    for char in chars:
        out.append(next(chars, "") if char == "\\" else char)
    return "".join(out)


def _inside(text: str) -> str:
    if not (text.startswith("(") and text.endswith(")")):
        raise RequestError(400, "PGRST100", f"Expected a list in parentheses: {text}")
    return text[1:-1]


# Ours, PostgREST has no such filter: the equipment or the document this column names belongs to none of these sites.
# In the database because a list of ids grows with the plants until no request can carry it. No site on it is not elsewhere.
_ELSEWHERE = {
    "asset_elsewhere": 'EXISTS (SELECT 1 FROM "assets" o WHERE o."asset_id" = {} AND o."site_id" <> ALL({}))',
    "document_elsewhere": """EXISTS (SELECT 1 FROM "documents" o WHERE o."document_id" = {} AND o."access_tags" ->> 'site_id' <> ALL({}))""",
}


class Builder:
    """Builds the statement for one request on one table. The table is always aliased `t`."""

    def __init__(self, name: str, table: Table) -> None:
        self.name, self.table, self.args = name, table, []

    def bind(self, value, sql_type: str = "text") -> str:
        # Sent as text and cast by the database, so a bad uuid or date gets the database's own error code.
        self.args.append(value)
        return f"${len(self.args)}::text" if sql_type == "text" else f"${len(self.args)}::text::{sql_type}"

    def known(self, column: str) -> str:
        if column not in self.table.columns:
            raise RequestError(400, "42703", f"column {self.name}.{column} does not exist")
        return column

    def column(self, ref: str) -> tuple[str, str]:
        """`payload->>site_id` -> (SQL expression, SQL type)."""
        name, *path = re.split(r"(->>|->)", ref)
        name = self.known(_unquote(name))
        expr, sql_type = f't."{name}"', self.table.columns[name]
        for arrow, step in zip(path[::2], path[1::2], strict=True):
            if not step or ":" in step:
                raise _unsupported(f"the JSON path {ref!r}")
            expr, sql_type = f"({expr} {arrow} {self.bind(step, 'integer' if step.isdecimal() else 'text')})", "text" if arrow == "->>" else "jsonb"
        return expr, sql_type

    def condition(self, ref: str, test: str) -> str:
        negate = test.startswith("not.")
        operator, dot, value = test.removeprefix("not.").partition(".")
        if not dot:
            raise RequestError(400, "PGRST100", f"Cannot read the filter {ref}={test}")
        expr, sql_type = self.column(ref)
        if operator in _COMPARE:
            sql = f"{expr} {_COMPARE[operator]} {self.bind(value, sql_type)}"
        elif operator in ("like", "ilike"):
            sql = f"{expr} {operator.upper()} {self.bind(value.replace('*', '%'))}"
        elif operator == "is" and value in _IS:
            sql = f"{expr} IS {_IS[value]}"
        elif operator == "in":
            listed = _inside(value)
            self.args.append([_unquote(v) for v in _split(listed)] if listed else [])
            sql = f"{expr} = ANY(${len(self.args)}::text[]{'' if sql_type == 'text' else f'::{sql_type}[]'})"
        elif operator in _ELSEWHERE:
            self.args.append([_unquote(v) for v in _split(_inside(value))])
            sql = _ELSEWHERE[operator].format(expr, f"${len(self.args)}::text[]")
        elif operator == "cs" and sql_type == "jsonb":
            sql = f"{expr} @> {self.bind(value, 'jsonb')}"
        else:
            raise _unsupported(f"the filter {operator}.{value[:40]} on {ref}")
        return f"NOT ({sql})" if negate else sql

    def logic(self, joiner: str, text: str) -> str:
        """The inside of `or=(a.is.null,and(b.eq.1,c.not.like.X*))`."""
        parts = []
        for part in _split(_inside(text)):
            negate = part.startswith("not.")
            word = part.removeprefix("not.")
            if word.startswith(("and(", "or(")):
                name, paren, rest = word.partition("(")
                sql = self.logic(name.upper(), paren + rest)
                parts.append(f"NOT {sql}" if negate else sql)
                continue
            ref, _, test = part.partition(".")
            operator, _, value = test.removeprefix("not.").partition(".")
            if operator != "in":  # a list's items are unquoted one by one
                test = f"{test[: len(test) - len(value)]}{_unquote(value)}"
            parts.append(self.condition(ref, test))
        return f"({f' {joiner} '.join(parts)})"

    def where(self, params: httpx.QueryParams) -> str:
        parts = []
        for key, value in params.multi_items():
            if key in ("select", "order", "limit", "offset", "columns", "on_conflict"):
                continue
            joiner = key.removeprefix("not.")
            if joiner in ("and", "or"):
                sql = self.logic(joiner.upper(), value)
                parts.append(f"NOT {sql}" if key != joiner else sql)
            else:
                parts.append(self.condition(key, value))
        return f" WHERE {' AND '.join(parts)}" if parts else ""

    def selected(self, text: str) -> str:
        out = []
        for item in _split(text):
            if item == "*":
                out.append("t.*")
                continue
            alias, colon, ref = item.partition(":")
            if "(" in item or "::" in item:
                raise _unsupported(f"selecting {item!r}")
            ref = ref if colon else item
            expr, _ = self.column(ref)
            label = alias if colon else re.split(r"->>|->", ref)[-1]
            out.append(f'{expr} AS "{_unquote(label).replace(chr(34), chr(34) * 2)}"')
        return ", ".join(out)

    def order(self, text: str) -> str:
        out = []
        for item in _split(text):
            ref, *words = item.split(".")
            if any(word not in _ORDER for word in words):
                raise _unsupported(f"ordering by {item!r}")
            out.append(" ".join([self.column(ref)[0], *(_ORDER[word] for word in words)]))
        return f" ORDER BY {', '.join(out)}"

    def read(self, params: httpx.QueryParams, count: bool) -> tuple[str, list]:
        """One row: the page as JSON text, its length, and the total when asked."""
        columns, where = self.selected(params.get("select") or "*"), self.where(params)
        order = self.order(params["order"]) if params.get("order") else ""
        limit, offset = min(_last(params, "limit", MAX_ROWS), MAX_ROWS), _last(params, "offset", 0)
        source = f'FROM "{self.name}" t{where}'
        total = f"(SELECT count(*) {source})" if count else "NULL::bigint"
        page = f"SELECT {columns} {source}{order} LIMIT {limit} OFFSET {offset}"
        return f"SELECT coalesce(json_agg(r), '[]')::text AS body, count(*) AS n, {total} AS total FROM ({page}) r", self.args

    def write(self, method: str, params: httpx.QueryParams, body: bytes, prefer: str) -> tuple[str, list]:
        """One row per row written, each as JSON text."""
        if params.get("select"):
            raise _unsupported("choosing the columns a write returns")
        returning = "RETURNING row_to_json(t.*)::text AS body"
        if method == "DELETE":
            return f'DELETE FROM "{self.name}" t{self._must_filter(method, params)} {returning}', self.args

        rows = json.loads(body)
        names = [_unquote(c) for c in _split(params["columns"])] if params.get("columns") else list((rows if isinstance(rows, dict) else rows[0]).keys())
        names = [self.known(n) for n in names]
        listed = ", ".join(f'"{n}"' for n in names)
        typed = ", ".join(f'"{n}" {self.table.columns[n]}' for n in names)
        self.args.append(json.dumps([rows] if isinstance(rows, dict) else rows))
        given = f"json_to_recordset(${len(self.args)}::text::json) AS r({typed})"
        if method == "PATCH":
            sets = ", ".join(f'"{n}" = r."{n}"' for n in names)
            return f'UPDATE "{self.name}" t SET {sets} FROM {given}{self._must_filter(method, params)} {returning}', self.args

        conflict = ""
        if "resolution=" in prefer:
            target = [self.known(_unquote(c)) for c in _split(params["on_conflict"])] if params.get("on_conflict") else self.table.key
            action = "DO NOTHING" if "resolution=ignore-duplicates" in prefer else "DO UPDATE SET " + ", ".join(f'"{n}" = excluded."{n}"' for n in names)
            conflict = " ON CONFLICT ({}) {}".format(", ".join(f'"{c}"' for c in target), action)
        return f'INSERT INTO "{self.name}" AS t ({listed}) SELECT {listed} FROM {given}{conflict} {returning}', self.args

    def _must_filter(self, method: str, params: httpx.QueryParams) -> str:
        where = self.where(params)
        if not where:  # it would touch every row in the table
            raise RequestError(400, "21000", f"{method} requires a WHERE clause")
        return where


# --- Connections ------------------------------------------------------------------------------


class Database:
    """DSQL connections for one process. The query builder is synchronous and called from many threads, so the
    connections live on one background event loop that every thread hands its statement to."""

    _TABLES_SQL = """
        SELECT c.relname AS name,
               json_object_agg(a.attname, format_type(a.atttypid, a.atttypmod))::text AS columns,
               (SELECT json_agg(k.attname) FROM pg_constraint p JOIN pg_attribute k ON k.attrelid = c.oid AND k.attnum = ANY(p.conkey)
                 WHERE p.conrelid = c.oid AND p.contype = 'p')::text AS key
          FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
         WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r'
         GROUP BY c.oid, c.relname"""

    def __init__(self, user: str = "") -> None:
        self._user = user
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._idle: list = []  # (connection, opened at, last used at), newest last
        self._tables: dict[str, Table] = {}
        self._signer = None

    def run(self, sql: str, args: list) -> list:
        with self._lock:
            if self._loop is None:
                self._loop = asyncio.new_event_loop()
                self._slots = asyncio.Semaphore(MAX_CONNECTIONS)
                threading.Thread(target=self._loop.run_forever, name="dsql", daemon=True).start()
        future = asyncio.run_coroutine_threadsafe(self._run(sql, args), self._loop)
        try:
            return future.result(timeout=60)  # a last resort; each step inside has its own limit
        except TimeoutError as exc:
            future.cancel()
            raise httpx.ReadTimeout("DSQL did not answer in time") from exc

    def table(self, name: str) -> Table:
        if name not in self._tables:
            rows = self.run(self._TABLES_SQL, [])
            self._tables = {r["name"]: Table(json.loads(r["columns"]), json.loads(r["key"] or "[]")) for r in rows}
        if name not in self._tables:
            raise RequestError(404, "PGRST205", f"Could not find the table 'public.{name}' in the schema cache")
        return self._tables[name]

    async def _run(self, sql: str, args: list) -> list:
        async with self._slots:
            for attempt in range(1, CONFLICT_ATTEMPTS + 1):
                connection, opened = await self._take()
                try:
                    rows = await connection.fetch(sql, *args, timeout=STATEMENT_TIMEOUT_S)
                except asyncpg.PostgresError as exc:
                    if connection.is_closed():  # the server ended the connection, so nothing is known about the statement
                        raise httpx.RemoteProtocolError(f"DSQL connection lost: {exc}") from exc
                    self._give_back(connection, opened)
                    # Two writers met on one row and this one was rolled back whole. It runs
                    # again on the first one's result.
                    if exc.sqlstate != "40001" or attempt == CONFLICT_ATTEMPTS:
                        raise
                    await asyncio.sleep(random.uniform(0.005, 0.02) * 2**attempt)  # noqa: S311
                except TimeoutError as exc:
                    connection.terminate()
                    raise httpx.ReadTimeout("DSQL did not answer in time") from exc
                except (asyncpg.InterfaceError, OSError) as exc:
                    # Never repeated here: a write may have been saved. The query builder repeats reads itself.
                    connection.terminate()
                    raise httpx.RemoteProtocolError(f"DSQL connection lost: {exc}") from exc
                except BaseException:
                    connection.terminate()
                    raise
                else:
                    self._give_back(connection, opened)
                    return rows

    def _give_back(self, connection, opened: float) -> None:
        self._idle.append((connection, opened, time.time()))

    async def _take(self):
        """An open connection that works. Wall-clock ages: a frozen Lambda copy's own clock stands still."""
        while self._idle:
            connection, opened, used = self._idle.pop()
            now = time.time()
            if not connection.is_closed() and now - opened < MAX_CONNECTION_AGE_S:
                if now - used < IDLE_CHECK_S:
                    return connection, opened
                try:
                    await connection.fetchval("SELECT 1", timeout=2)
                    return connection, opened
                except Exception as exc:  # noqa: BLE001  it died while idle, so open another
                    log.info("dsql.idle_connection_dropped", error=type(exc).__name__)
            connection.terminate()
        return await self._connect(), time.time()

    async def _connect(self):
        host, user = get_settings().DSQL_ENDPOINT, self._user or get_settings().DSQL_USER
        try:
            return await asyncpg.connect(
                host=host, user=user, database="postgres", password=await asyncio.to_thread(self._token, host, user),
                ssl=ssl.create_default_context(), timeout=CONNECT_TIMEOUT_S, server_settings={"application_name": "kairos"},
            )
        except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError, BotoCoreError) as exc:
            log.warning("dsql.connect_failed", error=str(exc) or type(exc).__name__)
            raise httpx.ConnectError(f"Cannot connect to DSQL: {exc}") from exc

    def _token(self, host: str, user: str) -> str:
        """A short-lived password signed with this machine's AWS identity; DSQL has no stored one."""
        if self._signer is None:
            self._signer = botocore.session.get_session().create_client("dsql", region_name=host.split(".")[2])
        return (self._signer.generate_db_connect_admin_auth_token if user == "admin" else self._signer.generate_db_connect_auth_token)(host)


_database = Database()


def warm() -> None:
    """Open a connection and read the table list before a visitor needs them: about a second, the first time."""
    _database.table("documents")
    _database.run("SELECT 1", [])


def _fresh_database() -> None:
    global _database
    _database = Database()


# A forked Celery child has no copy of the parent's thread, and must not share its sockets.
os.register_at_fork(after_in_child=_fresh_database)


# --- The transport ----------------------------------------------------------------------------


class TableClient(httpx.Client):
    def request(self, method, url, *, params=None, **kwargs):
        """The filters travel beside the address: httpx refuses an address over 64 kB, and a list of 2,000 ids is one."""
        return super().request(method, url, extensions={"filters": httpx.QueryParams(params)}, **kwargs)


class DsqlTransport(httpx.BaseTransport):
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        name = request.url.path.rsplit("/", 1)[-1]
        with tracer.start_as_current_span(
            f"dsql {request.method} {name}", kind=trace.SpanKind.CLIENT,
            attributes={"db.system.name": "postgresql", "db.collection.name": name, "db.operation.name": request.method},
        ):
            try:
                return self._answer(request, name)
            except RequestError as exc:
                return httpx.Response(exc.status, json=exc.body, request=request)

    def _answer(self, request: httpx.Request, name: str) -> httpx.Response:
        params, prefer = request.extensions["filters"], request.headers.get("prefer", "")
        try:
            builder = Builder(name, _database.table(name))
            if request.method == "GET":
                row = _database.run(*builder.read(params, "count=exact" in prefer))[0]
                body, n, total, status = row["body"], row["n"], row["total"], 200
                offset = _last(params, "offset", 0)
                if total is not None and offset > total:
                    raise RequestError(416, "PGRST103", "Requested range not satisfiable",
                                       f"An offset of {offset} was requested, but there are only {total} rows.")
            elif request.method in ("POST", "PATCH", "DELETE"):
                content, total, status = request.read(), None, 201 if request.method == "POST" else 200
                rows = [] if content == b"[]" else _database.run(*builder.write(request.method, params, content, prefer))
                body, n = f"[{','.join(r['body'] for r in rows)}]", len(rows)
            else:
                raise _unsupported(f"{request.method} requests")
        except asyncpg.PostgresError as exc:
            raise RequestError(409 if exc.sqlstate in ("23503", "23505") else 400, exc.sqlstate, exc.message, exc.detail) from exc
        except ValueError as exc:  # a limit that is not a number, or a body that is not JSON
            raise RequestError(400, "PGRST100", str(exc)) from exc

        if request.headers.get("accept") == _JSON_OBJECT:
            if n != 1:
                raise RequestError(406, "PGRST116", "Cannot coerce the result to a single JSON object", f"The result contains {n} rows")
            body = body[1:-1]
        headers = {"content-type": "application/json", "content-range": f"*/{'*' if total is None else total}"}
        return httpx.Response(status, content=body.encode(), headers=headers, request=request)
