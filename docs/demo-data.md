# The showcase plant

The "Explore the live demo" button signs a visitor in to a made-up plant, where every action works. This page says how that is kept safe. What the data is made of, and how to load
it, is in [`DATASET.md`](./DATASET.md#the-showcase-plant-the-demo-logins-data).

## The rules

1. **One set of stores.** The showcase lives in the same Supabase, Neo4j, Qdrant and Elasticsearch as the real data. There is no second deployment.
2. **Every showcase row carries a marker.** Nothing else tells the two apart. The code is in `backend/api/services/tenant.py`.
3. **The demo login changes showcase rows only.** The API refuses anything else, whatever the website or the policy says.
4. **Everyone reads it, by one switch.** `SHOWCASE_VISIBLE_TO_ALL=true` (the default) shows the showcase to every login. Set it to `false` and real accounts see real data alone,
   with no data change.
5. **Safety works the same.** Sources, quarantine and refusals behave as they do for a real account.

## Markers

| Store | Marker |
|---|---|
| Assets, aliases, briefs, conflicts, quarantine items, changes, interviews | The asset id starts with `DEMO-`. Every showcase row has one (`DEMO-GENERAL` when no asset fits), because a row without an asset counts as real |
| Events, plant states | Site `SITE_DEMO` or `SITE_DEMO_B` |
| Documents | The site in `access_tags` |
| Off-boarding | The person's id starts with `DEMO-` |
| Audit log | A demo account did it, the record's id starts with `DEMO-`, or `details.tenant` is `demo` |
| Neo4j | The asset id starts with `DEMO-` |
| Qdrant, Elasticsearch | Separate collections and indices ending in `_demo` |

Filters run inside the query, never in Python, so totals and page numbers stay right. Write wildcards as `*`: this Supabase project answers 500 to `%`.

## What stops a demo write

A write passes these in order:

1. **The policy** (`infra/policies/kairos.rego`) gives the `demo` role its actions.
2. **The fence** (`demo_write_fence` in `dependencies.py`) refuses any route that is not in `tenant.DEMO_WRITE_ALLOWED`.
3. **The route's own guard** (`tenant.guard_*`) refuses a target that is not a showcase row.

The model gate and the model probes stay closed to it, because they spend quota and write statistics.

Adding a write route? It is closed to the demo until you list it, and a test fails if a listed route has no guard (`tests/test_tenant_isolation.py`).

**Limits, per address:** 10 uploads an hour (and 100 a day for everyone together), 30 quarantine approvals an hour and 30 interview answers an hour. Actions that call a
model share one hourly limit for all visitors, `DEMO_LLM_ACTIONS_PER_HOUR` (120).

**Statistics:** a demo action never feeds the circuit breaker or the model check (`tenant.feeds_statistics`).

## Keeping it tidy

| Command | What it does |
|---|---|
| `make load-showcase` | Creates the plant. Runs the documents through the real pipeline, and fails if any real count moved |
| `make redate-showcase` | Moves the loader's own rows forward, so the newest event is yesterday. `SHOWCASE_AUTO_REDATE=true` does it every six hours |
| `make reset-showcase` | Undoes what visitors changed |
| `make generate-showcase` | Rewrites the data files. Touches no store |

The first three only print what they would do until you add `APPLY=1`. Loading and resetting also need `SHOWCASE_CONFIRM` (see [`DATASET.md`](./DATASET.md)). They write to the
live stores, so ask the owner first.

## Known limits

- **A reset does not undo everything.** Facts a visitor approved stay in the graph, and files stay in the vault: both are permanent by design.
- **The nine live events are not re-dated.** Their ids are random, so they cannot be told from a visitor's.
- **Everyone shares one demo account.** The two-signature rule needs two people, so one permit is loaded with its first signature already given.
- **Measure the benchmark with the switch off.** With it on, search looks through both plants.
