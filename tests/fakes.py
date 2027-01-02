"""Stand-ins that more than one test file uses.

Service-free: fakes only. No stack, no secrets, no network.
"""

import copy
from types import SimpleNamespace


class Table:
    def __init__(self, data):
        self._data = data

    def __getattr__(self, _name):
        return lambda *a, **k: self

    def execute(self):
        return SimpleNamespace(data=self._data)


class OneRow:
    """DSQL stand-in whose every select returns one quarantine row, and which records writes."""

    def __init__(self, row):
        self.row, self.writes = row, []

    def table(self, _name):
        return self

    def select(self, *_a, **_k):
        return self

    def eq(self, *_a):
        return self

    def limit(self, *_a):
        return self

    def update(self, values):
        self.writes.append(values)
        return self

    def insert(self, values):
        self.writes.append(values)
        return self

    def execute(self):
        return SimpleNamespace(data=[self.row])


RAISED = {"item_id": "i-1", "review_status": "pending", "input_type": "deviation_flag",
          "submitted_by": "3f2504e0-4f89-11d3-9a0c-0305e82c3301", "asset_id": "P-1", "session_context": {}}
ADMIN = {"user_id": "u-adm", "role": "admin"}


class Scripted:
    """DSQL stand-in: selects return `rows[table]`; an update filtered on a status that no longer
    holds (`claim_lost`) returns no rows, as PostgREST does when the conditional update matches nothing."""

    def __init__(self, rows, claim_lost=False):
        self.rows, self.claim_lost, self.writes, self.filters = rows, claim_lost, [], []
        self._table, self._op, self._payload, self._eqs = None, None, None, []

    def table(self, name):
        self._table, self._op, self._payload, self._eqs = name, "select", None, []
        return self

    def select(self, *_a, **_k):
        return self

    def eq(self, column, value):
        self._eqs.append((column, value))
        return self

    def neq(self, column, value):
        self._eqs.append((column, value))
        return self

    def is_(self, column, value):
        self._eqs.append((column, value))
        return self

    def in_(self, column, values):
        self._eqs.append((column, tuple(values)))
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, *_a):
        return self

    def update(self, values):
        self._op, self._payload = "update", values
        return self

    def insert(self, values):
        self._op, self._payload = "insert", values
        return self

    def delete(self):
        self._op, self._payload = "delete", {}
        return self

    def execute(self):
        if self._op == "select":
            rows = self.rows.get(self._table, [])
            return SimpleNamespace(data=rows, count=len(rows))
        conditional = any(c in ("review_status", "status", "review_pending", "confirmed") for c, _ in self._eqs)
        if self._op in ("update", "delete") and conditional and self.claim_lost:
            return SimpleNamespace(data=[])
        self.writes.append((self._table, self._op, self._payload))
        self.filters.append(self._eqs)  # one per write, in step with `writes`
        return SimpleNamespace(data=[dict(self._payload)])


class Tables:
    """A small table store that honours eq (also on `session_context->>key`), like and in_."""

    def __init__(self, **tables):
        self.tables = {name: copy.deepcopy(rows) for name, rows in tables.items()}
        self.auth = SimpleNamespace()

    def table(self, name):
        return TableQuery(self.tables.setdefault(name, []))


class TableQuery:
    def __init__(self, rows):
        self.rows, self.tests, self.op, self.values, self.columns, self.one = rows, [], "select", None, ["*"], False

    @staticmethod
    def _read(row, column):
        if "->" not in column:
            return row.get(column)
        value = row
        for key in column.replace("->>", "->").split("->"):
            value = (value or {}).get(key)
        return value if value is None or isinstance(value, str) or "->>" not in column else str(value).lower()

    def eq(self, column, value):
        self.tests.append(lambda r: self._read(r, column) == value)
        return self

    def neq(self, column, value):
        self.tests.append(lambda r: self._read(r, column) != value)
        return self

    def is_(self, column, _null):
        return self.eq(column, None)

    def in_(self, column, values):
        self.tests.append(lambda r: self._read(r, column) in values)
        return self

    def like(self, column, pattern):
        self.tests.append(lambda r: (r.get(column) or "").startswith(pattern.rstrip("*")))
        return self

    def gte(self, column, value):
        self.tests.append(lambda r: r[column] >= value)
        return self

    def lte(self, column, value):
        self.tests.append(lambda r: r[column] <= value)
        return self

    def contains(self, column, part):
        self.tests.append(lambda r: all(set(v) <= set((r.get(column) or {}).get(k) or []) for k, v in part.items()))
        return self

    @property
    def not_(self):
        def turned(method):
            def call(*args):
                getattr(self, method)(*args)
                matches = self.tests.pop()
                self.tests.append(lambda r: not matches(r))
                return self
            return call
        # Another plant's rows are a question for the real tables (`asset_elsewhere`).
        return SimpleNamespace(like=turned("like"), in_=turned("in_"), filter=lambda *_a: self)

    def or_(self, _filter):
        return self

    def select(self, columns="*", **_k):
        self.columns = [c.strip() for c in columns.split(",")]
        return self

    def order(self, *_a, **_k):
        return self

    limit = range = order

    def maybe_single(self):
        self.one = True
        return self

    def _chosen(self, row):
        """Only the columns that were asked for, as the real tables answer: a forgotten one once let a check pass."""
        if self.op != "select" or "*" in self.columns:
            return row
        return {c.partition(":")[0] if ":" in c else c.split(">")[-1]: self._read(row, c.partition(":")[2] or c) for c in self.columns}

    def insert(self, row):
        self.op, self.values = "insert", {"review_status": "pending", **row}
        return self

    def update(self, values):
        self.op, self.values = "update", values
        return self

    def execute(self):
        if self.op == "insert":
            self.rows.append(self.values)
            return SimpleNamespace(data=[self.values])
        hits = [r for r in self.rows if all(t(r) for t in self.tests)]
        for row in hits if self.op == "update" else ():
            row.update(self.values)
        data = copy.deepcopy([self._chosen(r) for r in hits])
        return SimpleNamespace(data=(data or [None])[0] if self.one else data, count=len(data))
