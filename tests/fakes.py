"""Stand-ins that more than one test file uses.

Service-free: fakes only. No stack, no secrets, no network.
"""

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
