"""Service-free: the DSQL layer turns the Supabase client's requests into the right SQL and replies like PostgREST.

A fake database records each statement and answers with canned rows, so these tests pin the SQL, the bound
values, the refusals and the error codes. `asyncpg` never opens a connection here.
"""

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import asyncpg
import httpx
import pytest
from postgrest._sync.client import SyncPostgrestClient
from postgrest.exceptions import APIError

from api import dsql
from api.services import corpus, tenant
from api.supabase_http import is_range_past_end

T = {
    "briefs": dsql.Table({"brief_id": "uuid", "asset_id": "text", "payload": "jsonb", "created_at": "timestamp with time zone"}, ["brief_id"]),
    "documents": dsql.Table({"document_id": "text", "access_tags": "jsonb", "authority_level": "integer"}, ["document_id"]),
}


class FakeDatabase:
    def __init__(self) -> None:
        self.calls: list[tuple[str, list]] = []
        self.rows: list[dict] = [{"body": "[]", "n": 0, "total": 0}]
        self.error: Exception | None = None

    def table(self, name):
        if name not in T:
            raise dsql.RequestError(404, "PGRST205", f"Could not find the table 'public.{name}' in the schema cache")
        return T[name]

    def run(self, sql, args):
        self.calls.append((sql, args))
        if self.error:
            raise self.error
        return self.rows


@pytest.fixture
def db(monkeypatch):
    fake = FakeDatabase()
    monkeypatch.setattr(dsql, "_database", fake)
    return fake


@pytest.fixture
def table(db):
    client = SyncPostgrestClient("https://x.supabase.co/rest/v1", http_client=httpx.Client(
        base_url="https://x.supabase.co/rest/v1", transport=dsql.DsqlTransport()))
    return client.from_


def _where(db) -> str:
    return db.calls[-1][0].split(" WHERE ", 1)[1].split(" ORDER BY ")[0].split(" LIMIT ")[0]


# --- reads ---------------------------------------------------------------------------------


def test_a_read_binds_every_value_and_caps_the_page(table, db):
    table("briefs").select("brief_id, asset_id").eq("asset_id", "x'; DROP TABLE briefs; --").order("created_at", desc=True).execute()
    sql, args = db.calls[-1]
    assert 'SELECT t."brief_id" AS "brief_id", t."asset_id" AS "asset_id" FROM "briefs" t WHERE t."asset_id" = $1::text' in sql
    assert 'ORDER BY t."created_at" DESC LIMIT 1000 OFFSET 0' in sql
    assert args == ["x'; DROP TABLE briefs; --"]


@pytest.mark.parametrize(("asked", "got"), [(5, 5), (5000, 1000)])
def test_a_page_is_never_longer_than_supabase_allows(table, db, asked, got):
    table("briefs").select("*").limit(asked).execute()
    assert f"LIMIT {got} OFFSET 0" in db.calls[-1][0]


@pytest.mark.parametrize(("build", "sql", "args"), [
    (lambda q: q.eq("brief_id", "b"), 't."brief_id" = $1::text::uuid', ["b"]),
    (lambda q: q.gte("created_at", "2026-01-01T00:00:00+00:00"), 't."created_at" >= $1::text::timestamp with time zone', ["2026-01-01T00:00:00+00:00"]),
    (lambda q: q.in_("asset_id", ["A,1", 'q"t', "B"]), 't."asset_id" = ANY($1::text[])', [["A,1", 'q"t', "B"]]),
    (lambda q: q.in_("brief_id", []), 't."brief_id" = ANY($1::text[]::uuid[])', [[]]),
    (lambda q: q.not_.in_("asset_id", ["A"]), 'NOT (t."asset_id" = ANY($1::text[]))', [["A"]]),
    (lambda q: q.is_("asset_id", "null"), 't."asset_id" IS NULL', []),
    (lambda q: q.not_.is_("asset_id", None), 'NOT (t."asset_id" IS NULL)', []),
    (lambda q: q.not_.like("asset_id", "DEMO-*"), 'NOT (t."asset_id" LIKE $1::text)', ["DEMO-%"]),
    (lambda q: q.filter("payload->>work_order_id", "eq", "WO,1"), '(t."payload" ->> $1::text) = $2::text', ["work_order_id", "WO,1"]),
    (lambda q: q.contains("payload", {"asset_ids": ["P-1"]}), 't."payload" @> $1::text::jsonb', ['{"asset_ids": ["P-1"]}']),
    (lambda q: q.eq("asset_id", "A").neq("asset_id", "B"), 't."asset_id" = $1::text AND t."asset_id" <> $2::text', ["A", "B"]),
])
def test_filters(table, db, build, sql, args):
    build(table("briefs").select("*")).execute()
    assert (_where(db), db.calls[-1][1]) == (sql, args)


def test_the_showcase_filters_keep_rows_that_have_no_asset(table, db, monkeypatch):
    """The plant partition is built from these filters: one read wrongly would show the wrong plant's rows."""
    monkeypatch.setattr(tenant, "VISIBLE_TO_ALL", False)
    user = {"role": "engineer"}
    tenant.scope(table("briefs").select("*"), user, "asset_id", nullable=True).execute()
    assert _where(db) == '(t."asset_id" IS NULL OR NOT (t."asset_id" LIKE $1::text))'
    assert db.calls[-1][1] == ["DEMO-%"]
    tenant.scope_document_site(table("documents").select("*"), user).execute()
    assert _where(db) == '((t."access_tags" ->> $1::text) IS NULL OR NOT ((t."access_tags" ->> $2::text) = ANY($3::text[])))'
    assert db.calls[-1][1] == ["site_id", "site_id", list(tenant.DEMO_SITES)]
    corpus.real_assets(table("briefs").select("*"), "asset_id").execute()
    assert _where(db).startswith('(t."asset_id" IS NULL OR (NOT (t."asset_id" LIKE $1::text) AND NOT')


def test_a_count_comes_from_the_same_filters(table, db):
    db.rows = [{"body": '[{"brief_id":"1"}]', "n": 1, "total": 42}]
    res = table("briefs").select("*", count="exact").eq("asset_id", "A").range(0, 0).execute()
    assert (res.data, res.count) == ([{"brief_id": "1"}], 42)
    assert '(SELECT count(*) FROM "briefs" t WHERE t."asset_id" = $1::text) AS total' in db.calls[-1][0]


def test_a_page_past_the_end_is_the_error_paged_lists_expect(table, db):
    db.rows = [{"body": "[]", "n": 0, "total": 5}]
    with pytest.raises(APIError) as exc:
        table("briefs").select("*", count="exact").range(6, 9).execute()
    assert is_range_past_end(exc.value)
    assert table("briefs").select("*", count="exact").range(5, 9).execute().count == 5


def test_a_query_paged_again_goes_by_the_last_page(table, db):
    """What a list does for its total when the page asked for is past the end."""
    db.rows = [{"body": '[{"brief_id":"1"}]', "n": 1, "total": 5}]
    query = table("briefs").select("*", count="exact").range(100, 149)
    assert query.range(0, 0).execute().count == 5
    assert "LIMIT 1 OFFSET 0" in db.calls[-1][0]


def test_single_needs_exactly_one_row(table, db):
    with pytest.raises(APIError) as exc:
        table("briefs").select("*").eq("brief_id", "b").single().execute()
    assert exc.value.code == "PGRST116"
    db.rows = [{"body": '[{"brief_id":"1"}]', "n": 1, "total": None}]
    assert table("briefs").select("*").eq("brief_id", "b").single().execute().data == {"brief_id": "1"}


# --- writes --------------------------------------------------------------------------------


def test_an_insert_names_its_columns_and_returns_the_rows(table, db):
    db.rows = [{"body": '{"brief_id":"1"}'}, {"body": '{"brief_id":"2"}'}]
    res = table("briefs").insert([{"asset_id": "A"}, {"asset_id": "B"}]).execute()
    sql, args = db.calls[-1]
    assert sql == ('INSERT INTO "briefs" AS t ("asset_id") SELECT "asset_id" FROM json_to_recordset($1::text::json) '
                   'AS r("asset_id" text) RETURNING row_to_json(t.*)::text AS body')
    assert json.loads(args[0]) == [{"asset_id": "A"}, {"asset_id": "B"}]
    assert res.data == [{"brief_id": "1"}, {"brief_id": "2"}]


def test_an_update_changes_only_the_rows_it_names(table, db):
    db.rows = []
    table("briefs").update({"asset_id": None}).eq("brief_id", "b").execute()
    sql, args = db.calls[-1]
    assert sql.startswith('UPDATE "briefs" t SET "asset_id" = r."asset_id" FROM json_to_recordset($1::text::json) AS r("asset_id" text) WHERE t."brief_id" = $2::text::uuid')
    assert args == ['[{"asset_id": null}]', "b"]


@pytest.mark.parametrize(("kwargs", "ending"), [
    ({}, 'ON CONFLICT ("brief_id") DO UPDATE SET "asset_id" = excluded."asset_id"'),
    ({"on_conflict": "asset_id", "ignore_duplicates": True}, 'ON CONFLICT ("asset_id") DO NOTHING'),
])
def test_an_upsert_uses_the_primary_key_unless_told(table, db, kwargs, ending):
    db.rows = []
    table("briefs").upsert({"asset_id": "A"}, **kwargs).execute()
    assert ending in db.calls[-1][0]


@pytest.mark.parametrize("build", [lambda q: q.update({"asset_id": "A"}), lambda q: q.delete()])
def test_a_write_without_a_filter_is_refused(table, db, build):
    with pytest.raises(APIError) as exc:
        build(table("briefs")).execute()
    assert exc.value.code == "21000"
    assert db.calls == []


# --- refusals and errors -------------------------------------------------------------------


@pytest.mark.parametrize("build", [
    lambda t: t("briefs").select("*, assets(name)"),
    lambda t: t("briefs").select("created_at::date"),
    lambda t: t("briefs").select("*").filter("asset_id", "fts", "x"),
    lambda t: t("briefs").select("*").filter("payload->0", "eq", "x"),
    lambda t: t("briefs").select("*", head=True),
])
def test_what_the_layer_does_not_know_is_an_error_not_a_guess(table, db, build):
    with pytest.raises(APIError) as exc:
        build(table).execute()
    assert exc.value.code in ("KAIROS_UNSUPPORTED", "501")  # a HEAD reply has no body to carry the code
    assert db.calls == []


@pytest.mark.parametrize(("build", "code"), [
    (lambda t: t("nope").select("*"), "PGRST205"),
    (lambda t: t("briefs").select('asset_id FROM users'), "42703"),
    (lambda t: t("briefs").select("*").eq("nope", 1), "42703"),
    (lambda t: t("briefs").select("*").order("nope"), "42703"),
    (lambda t: t("briefs").insert({"nope": 1}), "42703"),
    (lambda t: t("briefs").select("*").or_("asset_id.eq.(a"), "PGRST100"),
])
def test_an_unknown_name_never_reaches_the_database(table, db, build, code):
    with pytest.raises(APIError) as exc:
        build(table).execute()
    assert exc.value.code == code
    assert db.calls == []


@pytest.mark.parametrize("code", ["23505", "23503", "22P02"])
def test_the_databases_own_error_code_reaches_the_caller(table, db, code):
    db.error = asyncpg.PostgresError.new({"C": code, "M": "refused"})
    with pytest.raises(APIError) as exc:
        table("briefs").insert({"asset_id": "A"}).execute()
    assert exc.value.code == code


# --- connections ---------------------------------------------------------------------------


class FakeConnection:
    def __init__(self, *outcomes) -> None:
        self.outcomes, self.sent, self.closed, self.pings = list(outcomes), [], False, 0

    async def fetch(self, sql, *args, timeout):
        self.sent.append(sql)
        outcome = self.outcomes.pop(0) if self.outcomes else []
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def fetchval(self, sql, timeout):
        self.pings += 1
        if self.closed:
            raise OSError("gone")

    def is_closed(self):
        return self.closed

    def terminate(self):
        self.closed = True


@pytest.fixture
def pool(monkeypatch):
    """A real `Database` whose new connections come from `pool.next`, with no waiting between attempts."""
    database, queue = dsql.Database(), []

    async def connect():
        return queue.pop(0)

    async def no_wait(_s):
        return None

    monkeypatch.setattr(database, "_connect", connect)
    monkeypatch.setattr(dsql.asyncio, "sleep", no_wait)
    yield SimpleNamespace(run=lambda: database.run("UPDATE", []), next=queue, database=database)
    if loop := database._loop:
        loop.call_soon_threadsafe(loop.stop)
        while loop.is_running():
            time.sleep(0.001)
        loop.close()


def _conflict():
    return asyncpg.PostgresError.new({"C": "40001", "M": "change conflicts with another transaction"})


def test_a_write_that_lost_a_race_runs_again(pool):
    conn = FakeConnection(_conflict(), _conflict(), ["saved"])
    pool.next.append(conn)
    assert pool.run() == ["saved"]
    assert len(conn.sent) == 3


def test_a_race_lost_every_time_is_reported(pool):
    pool.next.append(FakeConnection(*[_conflict() for _ in range(dsql.CONFLICT_ATTEMPTS)]))
    with pytest.raises(asyncpg.PostgresError):
        pool.run()


@pytest.mark.parametrize(("failure", "raised"), [
    (ConnectionResetError("reset"), httpx.RemoteProtocolError),
    (asyncpg.InterfaceError("connection is closed"), httpx.RemoteProtocolError),
    (TimeoutError(), httpx.ReadTimeout),
])
def test_a_write_cut_off_midway_is_never_sent_twice(pool, failure, raised):
    """It may have been saved, so repeating it could save it twice."""
    conn = FakeConnection(failure)
    pool.next.append(conn)
    with pytest.raises(raised):
        pool.run()
    assert len(conn.sent) == 1
    assert conn.closed


def test_a_connection_is_reused_then_checked_then_replaced(pool, monkeypatch):
    first, second = FakeConnection(), FakeConnection()
    pool.next.extend([first, second])
    clock = [1000.0]
    monkeypatch.setattr(dsql.time, "time", lambda: clock[0])
    pool.run()
    pool.run()
    assert (len(first.sent), first.pings) == (2, 0)
    clock[0] += dsql.IDLE_CHECK_S + 1
    pool.run()
    assert (len(first.sent), first.pings) == (3, 1)
    clock[0] += dsql.MAX_CONNECTION_AGE_S
    pool.run()
    assert first.closed
    assert len(second.sent) == 1


def test_a_connection_that_died_while_idle_costs_nothing(pool, monkeypatch):
    first, second = FakeConnection(), FakeConnection()
    pool.next.extend([first, second])
    pool.run()
    first.closed = True
    pool.run()
    assert len(second.sent) == 1


# --- the switch, and the tables ------------------------------------------------------------


@pytest.mark.parametrize("endpoint", ["", "abc.dsql.ap-south-1.on.aws"])
def test_one_setting_picks_the_database(monkeypatch, endpoint):
    from api import config

    monkeypatch.setattr(config, "get_settings", lambda: SimpleNamespace(DSQL_ENDPOINT=endpoint))
    session = SyncPostgrestClient("https://x.supabase.co/rest/v1", headers={"apikey": "k"}).session
    assert isinstance(session._transport, dsql.DsqlTransport) is bool(endpoint)


@pytest.mark.parametrize("module", [
    *(f"workers.{m}" for m in ("attribution", "brief_assembly", "extraction", "model_validation", "offboarding",
                               "sla_escalation", "voice_transcription")),
    "workflows.document_pipeline", "workflows.elicitation_workflow",
])
def test_every_worker_goes_through_the_switch(module):
    """In a process of its own: a worker whose client missed the switch would write to the old database."""
    check = f"import {module}; from postgrest._sync.client import SyncPostgrestClient as C; assert C.__init__._http1"
    done = subprocess.run([sys.executable, "-c", check], capture_output=True, text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr[-500:]


@pytest.mark.parametrize(("user", "action"), [("", "DbConnect"), ("admin", "DbConnectAdmin")])
def test_the_app_signs_in_as_the_limited_login_unless_told(monkeypatch, user, action):
    """AWS refuses a `DbConnect` pass for `admin` and the other way round, so the two must match."""
    seen = {}

    async def connect(**kwargs):
        seen.update(kwargs)

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.setattr(dsql, "get_settings", lambda: SimpleNamespace(DSQL_ENDPOINT="abc.dsql.ap-south-1.on.aws", DSQL_USER="kairos"))
    monkeypatch.setattr(dsql.asyncpg, "connect", connect)
    asyncio.run(dsql.Database(user)._connect())
    assert seen["user"] == (user or "kairos")
    assert f"Action={action}&" in seen["password"]


def test_the_limited_login_cannot_change_the_audit_log():
    from scripts.init_dsql import access_statements

    statements = access_statements("123456789012")
    assert statements.index("REVOKE UPDATE ON audit_log FROM kairos") > statements.index("GRANT SELECT, INSERT, UPDATE ON ALL TABLES IN SCHEMA public TO kairos")
    assert [s for s in statements if "DELETE" in s] == ["GRANT DELETE ON asset_alias_map TO kairos"]


SCHEMA = Path(__file__).parent.parent / "db" / "schema.sql"


@pytest.mark.skipif(not SCHEMA.exists(), reason="db/ is not mounted")
def test_the_schema_file_is_turned_into_what_dsql_accepts():
    from scripts.init_dsql import dsql_statements

    statements = dsql_statements(SCHEMA.read_text())
    assert sum(s.startswith("CREATE TABLE") for s in statements) == 19
    assert sum(s.startswith("CREATE INDEX ASYNC") for s in statements) == 30
    for word in ("uuid_generate_v4", "TEXT[]", "BIGSERIAL", " DESC", "EXTENSION", "ROW LEVEL"):
        assert not any(word in s for s in statements), word


def test_the_layer_never_waits_on_the_callers_event_loop(pool):
    """Handlers call it from `asyncio.to_thread`; the connections live on a loop of their own."""
    pool.next.append(FakeConnection(["ok"]))

    async def handler():
        return await asyncio.to_thread(pool.run)

    assert asyncio.run(handler()) == ["ok"]
