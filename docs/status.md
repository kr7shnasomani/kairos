# Project status

What is open, what is decided, what is accepted, and what will bite you. Nothing else: finished work lives in git, figures in
[`benchmark/RESULTS.md`](../benchmark/RESULTS.md), tests in [`TESTS.md`](./TESTS.md), hosting, costs and limits in [`DEPLOY.md`](./DEPLOY.md).
**Delete a row when it is done.** Link to a section here, never to a row.

**Today:** every layer is built and live at [kairos.deterium.xyz](https://kairos.deterium.xyz), all on AWS: the website on Amplify, the API and the connector on
Lambda, search and the background workers on one EC2 server.

- [Open work](#open-work)
- [Settled decisions](#settled-decisions)
- [Design against code](#design-against-code)
- [Accepted risks](#accepted-risks)
- [Known limits](#known-limits)
- [Known pitfalls](#known-pitfalls)

---

## Open work

**Needs the owner.** These are specified and cheap. Ask; do not just do them.

| What | Why it waits |
|---|---|
| Find the money for the server | Redis Cloud, Elasticsearch, Celery and Temporal stay where they are (owner's decisions), so the server stays too. [When the credit ends and what it costs then](./DEPLOY.md#what-ends-and-when) |
| Lock the [files on S3](./DATABASE.md#files-on-s3) so nobody can delete one, not even the account's owner | It can never be undone. Lock each vault file as it is stored, not the whole bucket: the holding folder has to empty itself |
| Decide the landing page's "OISD-117" wording | The clauses in the app were corrected on 26 December 2026 and now name the Indian refinery safety regulations of 2023 ([Real data](./real-data.md#the-compliance-clauses-were-wrong)). The landing page still says OISD-117, and that wording is the owner's |
| Apply `db/migrations/020_document_hash_per_plant.sql` | Schema change on the live tables, to adapt for DSQL first. Until then, a file a demo visitor uploads first cannot be uploaded to the real plant (409) |
| Rotate the Qdrant key | Owner does it later |
| Run the model check once and keep its result (`make model-gate`), then set `MODEL_GATE_ENFORCE=true` | Writes one row to the live audit log. With no run on record, turning it on holds every new document that names a known asset |
| Move the demo dates before a presentation: `make redate-demo`, then with `APPLY=1` | Writes to the cloud stores |
| Rewrite stored briefs that still have old body text | Writes to the cloud stores |
| Delete the empty `kairos_knowledge` collection (Qdrant) and `kairos_events` index (Elasticsearch) | Nothing creates, writes or reads them any more. Harmless if left |
| One short security pass on the Lambda changes only | Owner's call |
| Decide which job interval stays when two documents of the same level disagree | Today the older one stays, as the page says. The newer one may be what a plant expects (`services/old_values.py` `sides`, `columns.tsx` `winningSide`) |

**Engineering, when there is time.**

| What | Detail |
|---|---|
| Raise Pillow when a version fixes CVE-2026-137940, and drop the `--ignore-vuln` in `deps-audit.yml` | None did on 22 December 2026. The fault is in `ImageMath`, which nothing here calls |
| Move from the synthetic dataset to real data | Owner's call, 25 December 2026: do it soon, synthetic data will not win some competitions. The plan is in [Real data](./real-data.md) (five real sites and one set of manuals, only sources where a credit is enough), approved 26 December. Stage 1, the code fixes, is done, tested, reviewed and pushed on 26 December. Next is stage 2, the downloads. Every download and every load is asked for separately |
| Store the limits documents set, and raise a conflict when two differ | Stages 1 to 4 of [Facts and conflicts](./facts-plan.md) are built, attacked on a throwaway copy with real databases ([what that found](./facts-plan.md#what-parts-1-to-5-found)), met their [targets](./facts-plan.md#how-we-will-know-it-works) and went live on 2 January 2027. Documents already stored have not been read: that is stage 5, a write to the live stores with its own yes. Next is that stage, before any real plant file is loaded |
| Re-run the benchmark before quoting it | The figures come from Nemotron 3 Super; a fallback answer now comes from Nemotron 3 Ultra, search now counts a long document once, and the model is now told each source's date and status. It spends model credits |
| Drop the old web-address form from `vault_storage_path` (`routers/documents.py`) and its four tests | Every row in `documents` now holds an `s3://` address |
| Leave showcase off-boarding sessions out of `generate_due_questions` (`backend/workers/offboarding.py`) | They spend model calls on demo people |
| Precompute busy assets in Redis (`ARCHITECTURE.md` §7) | Only when a `PROFILE` on real data shows the need |
| Send server logs to Grafana | Traces and metrics go there; logs stay on the server |
| Replace the phone-size use-case screenshots | Too small to read. Parked by the owner |
| Give each page one name in the sidebar, its heading and the browser tab | Owner wants them uniform; the names are not chosen yet. Sidebar and heading differ on seven pages: Overview / Plant Overview, Events / Operational Events, Voice / Voice Note, Deviation / Deviation Flag, RCA / RCA Workspace, Graph / Temporal Asset Graph, Coverage / Knowledge Coverage. Tab and heading differ on these and on five sub pages: Cross-Site Patterns, Plant State, Identity Confirmation, Document Ingest, Document Compare. The tab names are in `ROUTE_LABELS` (`app/(app)/layout.tsx`) |

**It costs money while it runs.** With `NEBIUS_TOKEN_FACTORY_API_KEY` set, every answer, RCA run and change draft bills Nebius ([prices](./DEPLOY.md#models)).

---

## Settled decisions

Do not reopen these without new facts.

| Decision | Reason |
|---|---|
| A scan is held for review when any span is under 0.7 or the mean is under 0.5 (`services/ocr.ocr_review_reason`) | One misread value is the danger, and a mean hides it |
| The showcase plant shares the real stores, kept apart by markers (`services/tenant.py`) | No second deployment to pay for or keep in step |
| No integration tests in CI | They write to real stores. The unit tests are the gate |
| A failed embedding degrades search quietly to exact and graph matches | An answer from two sources beats an error |
| Files named `e2e_*` or `kairos_*` are hidden as test files (`services/corpus.py`) | The test suites make them |
| The browser gets no AWS rights, and only Cognito's ID token | Anything more would go round the API's roles and caps |
| 12 `COMPONENT` labels in the validation set are not scored | The extractor is never asked for that type |
| No composite graph index on asset and dates | `asset_id` is on nodes and the dates are on edges, so Neo4j cannot index them together |
| No supervised ML, and time-to-answer stays a modelled figure | Not enough labelled data, and no timed users |
| Form fields are extracted only on request | A model call per document is not worth it |
| The connector has no `/ot/coverage`, and the graph has no nodes for blast-radius results | Both showed invented data |
| Token Factory serves Nemotron 3 Super, NVIDIA NIM serves Ultra for free | Super answers 404 on this NVIDIA key |
| No paid backup of the tables (Aurora DSQL point-in-time recovery stays off) | Nothing is paid for while a free way exists. A bad write cannot be undone, except from a copy saved by hand |

---

## Design against code

Where the build still differs from [`ARCHITECTURE.md`](./ARCHITECTURE.md). A layer not listed has no known gap.

| Layer | Gap |
|---|---|
| 0 Model safety | The model gate can block (`MODEL_GATE_ENFORCE`), but is off until a run is on record. It is run by hand (`make model-gate`) |
| 1 Identity | The plant asset sync reads a sample file; the bulk import is real |
| 2 Vault | Access tags come from Kairos's own roles, because there is no plant identity system to read |
| 3 Perception | The custom drawing parser (Path A) is not trained; the vision model (Path B) is used. No layout model. People and companies are read from the first 2,000 characters only (owner's decision). Corrections to what was read have an API and no screen |
| 4 Graph | Timestamp drift is detected and flagged, never corrected, because there is no live historian. `CAUSED_BY` edges are not written. Limits are the only values stored as facts, and only for documents read since 2 January 2027 ([plan](./facts-plan.md)) |
| 5 Plant data | The historian is simulated unless `PI_WEBAPI_BASE_URL` is set, so failure analysis shows its readings as simulated and does not use them. OPC-UA, Honeywell and GraphQL are not written |
| 6 Quarantine | Items have no assigned owner |
| 7 Governance | Two documents that disagree on a limit raise a conflict when they are read. The value conflicts from before 2 January 2027 were loaded by the setup scripts. Instructions in words are not compared. The documents that still use a replaced value are listed on the conflict. A Copilot answer that quotes one of them warns about it; a failure analysis (RCA) and plain search results do not. The circuit breaker does not consider how mature a deployment is |
| 8 Events | The 30-day alert-volume gate reports and never blocks. Alerts reach a browser that switched them on; an iPhone only when Kairos is on its home screen. No email or text. The full briefs (history, isolation points, past permits, similar failures, alarms) are built. Still missing from them: what the manufacturer changed since the last repair, compliance items with their audit date, live sensor readings, near misses in the same work area, and when an isolation device is next due for inspection. A failure pattern shared between plants shows on a page and alerts nobody |
| 10 Attribution | A Copilot answer rated "Incorrect" is stored and nothing acts on it. A confirmed failure is recorded but lowers no document's authority |
| 12 Deployment | Moving between phases is a setting (`KAIROS_PHASE`), not automatic |

What is simulated by design, and how to connect the real system: [`FIXTURES.md`](./FIXTURES.md).

---

## Accepted risks

Reviewed and accepted for a demo of about five users. Look again before a real customer.

**Access**
- Tokens live in the browser's `localStorage`, and the page policy allows inline scripts (Next.js needs them), so a script injection could read one.
- A signed-out token works for up to 60 seconds more (`AUTH_CACHE_TTL_SECONDS`). It works until it expires, an hour at most, while Redis is down or when the person signed out offline.
- Sign-in has no second step (MFA is off in `tools/user_pool.sh`). Only an administrator can add an account.
- Someone who knows a person's email can keep that person from signing in, for up to 15 minutes at a time, with wrong passwords from several addresses (Cognito's own lock). The demo login is protected.
- The connector and the workers share one admin identity (`INTERNAL_API_KEY`).
- The connector has a public address, because the API and the server both call it. Its only lock is `CONNECTOR_SHARED_SECRET`.
- `/docs` and `/openapi.json` are public. `/health/detailed` and `/health/connectors` are open to every signed-in role.
- `/annotations` is open to every role. The audit log has no site column, so it is not limited to a site.
- The demo login reads everything an admin reads, on both plants: the original files, the audit log, off-boarding e-mails and permits. Judges look at Kairos through it (owner's decision), and both plants are made up. Put no real plant's *private* data here while it is open. Records a real plant's regulator or owner has published are allowed (owner's decision, 26 December 2026, [Real data](./real-data.md)).

**Model calls and personal data**
- Injected text in a document is fenced off in prompts, which lowers the risk and does not remove it.
- Document text goes to the model providers unmasked; masking happens at export. It misses names without a title or label, and phone numbers split as `9876 543 210`.

**Races**
- Two people acknowledging one brief at the same moment can both succeed (it needs a unique index).
- The same event arriving twice at the same moment can be stored twice.

**Demo login**
- A script that keeps signing in can hold all 30 API copies with long AI requests for about 7 minutes an hour, until the shared 120 actions run out. A tighter limit would also stop a room of judges.
- Except for AI actions and uploads, its caps have no overall limit. A request that fails validation still counts against them, and a file over 4 MB counts twice.

**Interface**
- Work queued offline stays on the device after a session expires, until the same user signs in or signs out.
- A missing record opened by link shows the "not found" page with status 200.

The codes in the `tests/test_sec_*.py` headers (H1, M4, L9 and so on) come from a security review. Each test states the rule it protects.

---

## Known limits

- 476 old `ingest_lag_recorded` audit rows belong to the showcase and would show in real reads if `SHOWCASE_VISIBLE_TO_ALL` were turned off.
- The showcase's Elasticsearch indices live on each machine. After reloading the showcase, copy the two `_demo` indices to the other one.
- The graph has `Person` and `Organisation` nodes only for documents with text in Elasticsearch. `scripts/backfill_graph_nodes.py` fills gaps after a bulk import.
- The model extractor can name an asset the page does not mention (`EQ-101`, its own example). A showcase document cannot link to a real asset (`tenant.link_allowed`); a real one still can.
- Attachments are not scanned for viruses. They are stored, read as text and never run, and a type Kairos cannot read is only named.
- Replacing an e-mail does not replace its attachments. Each is a document of its own.
- The transcript written on the device works only in browsers on a computer. No phone browser offers it yet.
- A connector answer holds at most 50 readings, so a long window is not complete: PI gives the latest 50. The PI client follows AVEVA's reference and has not been tried on a real PI server.
- A fact marked as disputed, in a recheck or by closing a rejected change, cannot be put back from the website. The audit log keeps the status it had.
- Two plants that use the same work order number share one open interview: the second job is not asked about while the first is open.
- A document links only to assets it can resolve on the day it is processed, and nothing relinks it later. Load the asset aliases first.
- One document replaced by two others at the same moment: both requests succeed. Its limits are closed once, but two documents name it as the one they replace.
- After "both stand" is chosen for a conflict, another document that repeats one of the values opens a new one.
- A limit whose number shares its unit with another ("150/-29 °C") or has an unknown unit is not read. The document then says that some limits may be missing.
- A table with its unit in the heading, or in a cell of its own, is not read. The document says that some limits may be missing.
- A permit brief shows what was known when it was written. If a part of its drawing is rejected afterwards, that brief can still be signed.
- A permit's "this may be P-101, please check" is asked again on the next permit: the answer is not stored.
- A tag that two machines share, or that nobody knows, waits in the review queue, but nobody can say there which machine is meant: promoting it is refused, and the same file cannot be uploaded again. No machine gets its limits until a changed document is filed for one.
- When the Copilot refuses a safety question, a document about another machine can stand above the right one, because sources are sorted by authority level first.
- A permit sent again with the same event number after its drawing was replaced gets its old brief back, which cannot be signed. Send it with a new event number.
- While the service that reads scans is down, scans can hold all four document workers, and other uploads wait.
- A tag that both showcase sites use cannot be flagged by the tag, only by the id.
- Two machines can be registered as each other's parent.
- The newest permit goes by our clock. A late copy of an older version becomes the current one.
- One engineer alone can reject a part of a drawing that another engineer confirmed.
- "PTW 1234" and "PTW-1234" are two permits. Capitals and the kind of dash make no difference, a space or a slash does.
- If replacing a document stops after its limits are closed, another document can take its place without a new approval. The approval covered closing those limits.
- Two people who press "read the form" at the same moment get every field twice in the review queue.
- When the embedding service limits or does not answer us, a failure analysis (RCA) stops with "try again", and a search uses the words and the graph only.

---

## Known pitfalls

A row earns its place only if it can still happen. Find the symptom, read the fix.

### Data and tests

| Symptom or trap | What to know |
|---|---|
| Anything that writes | There is no local copy of the tables, so every write reaches the shared cloud data. `make nuke` clears only local volumes |
| A change made on the local stack shows on the live site | They use the same tables, files and people |
| The purge script | `purge_test_data.py` runs at the end of every test session unless `KAIROS_SKIP_TEST_CLEANUP=1`, which the local API container sets. It matches by **prefix**, so every prefix must end in `-`: a bare `DOC-X` once matched real documents. `tests/test_purge_safety.py` guards this |
| A new fixture that creates records | Add its prefix to `purge_test_data.py` and to `TEST_ASSET_PREFIXES` in `services/corpus.py` in the same change |
| A test passes alone and fails in a full run | Event deduplication: the same asset within 10 minutes. Use the `fresh_asset_id` fixture |
| A bug no unit test caught | Usually a query: the fakes ignore filters. Check it against a real store or in the browser |
| Benchmark times jump mid-run | Saving a file under `backend/` or `tests/` restarts the local API. Do not edit them during a run, and keep checkpoints in `/app/.benchmark_runs/`, not `/tmp` |
| A model-gate score looks fine but the model never ran | Read `validity` and `fallback_extractions` with the score |
| The model gate records nothing | It was stopped by its 31-minute limit (`workers/model_validation.py`). Raise it as the corpus grows |

### API and stores

| Symptom or trap | What to know |
|---|---|
| A bad id gives 500, not 404 | Postgres rejects an id that is not a UUID. Validate it first (`valid_*` in `dependencies.py`), and read with `.maybe_single()`, because `.single()` raises on no rows |
| A filter drops every row | `.neq()` on a missing JSON key never matches. Filter in Python when the key may be absent |
| Semantic search returns nothing, with no error | Qdrant Cloud refuses a filter on a field without an index. Add it to `PAYLOAD_INDEXES` in `scripts/init_qdrant.py` |
| A search-store call works everywhere but the live site (403) | Lambda reaches Elasticsearch through a lock that passes only a few calls and index names ([`stores.caddy`](../infra/caddy/stores/stores.caddy)). Use `search`, `index`, `update` or `info`, or extend the lock |
| Random 500s from Neo4j | Aura closes idle connections. Keep `liveness_check_timeout` and `max_connection_lifetime` in `dependencies.py` |
| Neo4j says the database does not exist | Aura names it after the instance. Open sessions with `settings.NEO4J_DATABASE` |
| `audit_log` will not sort | The column is `timestamp`, not `created_at` |
| A quarantine insert fails on its foreign key | Use `asset_id = None`, never `""` |
| The Temporal logger crashes | `workflow.logger` takes a plain string, no keyword arguments |
| A safety answer flashes on screen, then is refused | The gate decides after the text. The six safety categories must stream status only |
| A streamed reply leaks internal fields | `StreamingResponse` has no response model. List the fields to send, as the `done` message in `routers/search.py` does |
| A scan gives no text | `ocr.no_detections` in the log means the model ran and saw nothing. Anything else is a fault in the call |
| A new process sends no metrics | It must call `setup_telemetry()` itself; metrics are silent otherwise |

### Access

| Symptom or trap | What to know |
|---|---|
| A 403 that should happen does not | Nothing errors when access is too open. After changing `kairos.rego`, `middleware/opa.py` or `OPA_URL`, run `tools/verify_authz_policy.sh`, then call the running API as `field_worker` and expect a 403 on `/audit-log/` |
| OPA is never reached | Inside a container use `http://kairos-opa:8181`, never `localhost` |
| A policy change has no effect | OPA reads it at start: `docker restart kairos-opa` |

### Frontend

| Symptom or trap | What to know |
|---|---|
| "Failed to fetch" on one call | A collection route without its trailing slash is redirected. Call `/search/`, not `/search` |
| "Signal timed out" just after `make dev` | Everything is still starting. Wait a minute |
| Every page 404s, or old styles stay | `docker restart kairos-frontend`. If that fails, `docker exec kairos-frontend rm -rf /app/.next`, then restart |
| `next build` fails on `useContext` of null | The dev container sets development mode. Use `docker compose run --rm --no-deps -e NODE_ENV=production kairos-frontend npx next build` |
| `next build` exits 137 | The dev container has 2 GB of memory. Build the image instead |
| `global-error.tsx` and `not-found.tsx` | They render without the app's providers: plain `<img>`, inline styles, no app components |
| A lint error about time or state | No `Date.now()` while rendering (use `lib/utils.ts`), and fetch inside a function in an effect |
| "Server Unavailable" right after sign-in, while the API's log shows no `/auth/me` | The browser's old service worker was installed under headers that name an earlier API address, and blocks the call. It is registered per address now (`app-shell.tsx`), so it replaces itself. To test by hand: a visit must work in a browser that was there before the move |
| A refresh loop from the service worker | It runs only in production. Raise `SHELL` in `public/sw.js` after changing it |
| The build cannot load fonts | It downloads them from Google. Retry |

### Server and CI

| Symptom or trap | What to know |
|---|---|
| A change to `.env` has no effect | It is read when the container is created: `--force-recreate`, not `restart` |
| A new Caddyfile has no effect | `docker restart kairos-caddy`. A reload keeps the old copy |
| The live site runs older code than GitHub | Open the last run of the Deploy workflow on GitHub: a failed check stops the deploy. `make sync-check` shows what differs |
| `make deploy-frontend` ends in "upload did not complete" | The AWS CLI gives up after about 14 seconds. Keep the package small (the `amplify` stage in `frontend/Dockerfile`), or run it again on a faster line |
| Search stays empty after a first start | The API makes the Elasticsearch indices at start, and only logs an error when Elasticsearch is not ready. `docker restart kairos-backend-api` |
| Grafana warns about its free limit | It counts points as well as series, and the local stack reports to the same account. Keep the 60-second export; blank `OTEL_EXPORTER_OTLP_HEADERS` locally |
| Ruff finds hundreds of new errors | Its version is pinned in `lint.yml` and the Makefile. Change both together |
| A lint job skips silently on a pull request | `lint.yml` needs `pull-requests: read` |
