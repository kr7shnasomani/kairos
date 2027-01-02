# Kairos — Agent Context

## YOU MUST DO THIS BEFORE EVERY TASK

**1. Run `/ponytail lite`** — mandatory scope gate. No exceptions.  
**2. Match your domain in the table below and invoke ALL listed skills before writing code.** Skills are orders, not suggestions.  
**3. Read every file you will touch. Trace the full call chain.**

> ## 🛑 NEVER WRITE TO A CLOUD STORE
>
> **Do not create, modify or delete data in Aurora DSQL, Amazon S3, Amazon Cognito, Neo4j Aura, Qdrant Cloud or Elasticsearch —
> ever — without the user explicitly asking for that specific write in that specific session.**
> These hold the **golden dataset**, every benchmark figure is measured against it, and there is no
> backup. "It's just a backfill / re-index / one-off script" is exactly the thing this forbids.
>
> This is **stricter** than the older "Vault: never delete" and "tests: local stores only" rules
> below, which cover narrower cases and have been mistaken for the whole rule.
>
> **Reads are fine.** So are: the service-free test tier, anything under
> `-e KAIROS_SKIP_TEST_CLEANUP=1`, and the read-only harnesses (`run_ocr_gate.py`,
> `run_kg_completeness.py`). `tests/conftest.py` runs `purge_test_data.py` as an **autouse session
> teardown** — always pass `KAIROS_SKIP_TEST_CLEANUP=1` unless you have decided otherwise on purpose.
>
> Consequence you must accept rather than fix: some numbers are pinned below their true value
> because closing the gap needs a write.

> **Picking up this project fresh? Start at [`status.md` § Open work](docs/status.md#open-work).**
> The items under "Needs the owner" are specified and cheap: ask about them, do not just implement them.
> What is already decided is under [Settled decisions](docs/status.md#settled-decisions).
>
> **Hit a bug, a build failure, or something that looks wrong?** Check
> [`docs/status.md` § Known Pitfalls](docs/status.md#known-pitfalls)
> **before debugging** — it is almost certainly already documented there. Read it when you need it, not every task.

---

## Skill Dispatch (MANDATORY — invoke every match before writing)

| Domain | Invoke these skills |
|---|---|
| React / Next.js / RSC / page / component / hook | `vercel-react-best-practices` · `vercel-composition-patterns` |
| Tailwind class / token / `@theme` / CSS variable | `tailwind-4-docs` · `tailwind-design-system` |
| UI primitive / polish / anything in `ui.tsx` | `emil-design-eng` · `baseline-ui` · `web-design-guidelines` |
| Animation / motion / keyframe / skeleton | `review-animations` · `fixing-motion-performance` · `animation-vocabulary` |
| Route / page / view transition | `vercel-react-view-transitions` |
| TypeScript type / interface / generic / review | `typescript-advanced-types` · `typescript-react-reviewer` |
| React Flow / graph canvas / node / edge | `react-flow-code-review` |
| a11y / ARIA / focus / contrast / keyboard / screen reader | `accessibility` · `fixing-accessibility` · `accessibility-compliance` |
| PWA / offline / service worker / IndexedDB | `pwa-development` |
| Performance / CWV / LCP / CLS / INP / bundle | `performance` · `core-web-vitals` |
| Neo4j Cypher / graph query | `neo4j-cypher-skill` |
| Neo4j Python driver / `execute_query` | `neo4j-driver-python-skill` |
| Neo4j Go driver | `neo4j-driver-go-skill` |
| Neo4j GraphRAG / retrieval / document import | `neo4j-graphrag-skill` · `neo4j-document-import-skill` |
| Neo4j CSV import / vector index / GenAI plugin | `neo4j-import-skill` · `neo4j-vector-index-skill` · `neo4j-genai-plugin-skill` |
| Neo4j graph modeling / RBAC / security | `neo4j-modeling-skill` · `neo4j-security-skill` |
| Qdrant client / search / quality | `qdrant-clients-sdk` · `qdrant-search-quality` |
| Qdrant performance / scaling / monitoring | `qdrant-performance-optimization` · `qdrant-scaling` · `qdrant-monitoring` |
| Qdrant model migration / version upgrade | `qdrant-model-migration` · `qdrant-version-upgrade` |
| Redis data model / connections | `redis-core` · `redis-connections` |
| Redis security / monitoring | `redis-security` · `redis-observability` |
| Elasticsearch / ES\|QL / authz | `elasticsearch-onboarding` · `elasticsearch-esql` · `elasticsearch-authz` |
| Grafana dashboard / panel | `grafana-oss` · `dashboarding` |
| Grafana alerting / IRM / SLO | `alerting-irm` |
| Prometheus / PromQL / Loki / Tempo | `prometheus` · `promql` · `loki` · `tempo` |
| OTEL / instrumentation / LLM observability | `opentelemetry` · `observability-edot-python-instrument` · `observability-llm-obs` · `observability-logs-search` |
| FastAPI / Pydantic / new project scaffold | `fastapi` · `fastapi-templates` |
| Python code / design patterns / perf / tests | `python-code-style` · `python-design-patterns` · `python-performance-optimization` · `python-testing-patterns` |
| Celery task / queue / worker | `celery-expert` |
| Go code / errors / performance / tests | `golang-code-style` · `golang-error-handling` · `golang-performance` · `golang-testing` |
| Docker / Compose / multi-stage Dockerfile | `docker-expert` · `multi-stage-dockerfile` |
| GitHub Actions / CI-CD | `github-actions-templates` |
| Temporal workflow / activity / worker | `temporal-developer` |
| Aurora DSQL / Postgres query / migration | `aws-database` |
| Cognito / S3 / Lambda / IAM / Amplify | `aws-auth` · `aws-storage` · `aws-serverless` · `aws-iam` · `aws-deployment` |
| AI model selection / HuggingFace | `huggingface-best` · `huggingface-local-models` |
| Complexity / YAGNI / over-engineering / debt | `ponytail` · `ponytail-review` · `ponytail-audit` · `ponytail-debt` |

Full manifest with descriptions: `.claude/SKILL_MANIFEST.md`

---

## Documentation

| Purpose | Path |
|---|---|
| **Open work, decisions, accepted risks, pitfalls** | **`docs/status.md`** |
| The design, layer by layer · diagrams | `docs/ARCHITECTURE.md` · `DIAGRAMS.md` |
| Every API endpoint (generated: `make api-docs`) · how the backend works | `docs/API.md` · `BACKEND.md` |
| Run it locally: containers, stores, commands | `docs/INFRA.md` |
| Every table and store · every page, design rules, offline | `docs/DATABASE.md` · `FRONTEND.md` |
| Tests · datasets · real data to move to · benchmark method (results → `benchmark/RESULTS.md`) | `docs/TESTS.md` · `DATASET.md` · `real-data.md` · `BENCHMARKS.md` |
| Stand-ins for plant systems · the showcase plant · checking pages by hand | `docs/FIXTURES.md` · `demo-data.md` · `e2e-sweep.md` |
| Hosting: Amplify, EC2, settings, releases, AWS Lambda (§18) · **every service's price, free limit, use and end date (§2)** | `docs/DEPLOY.md` |

**One fact, one place.** After a change, update the page that owns the fact and link to it from others. `docs/problem_statement/` is the owner's: never touch it.

---

## Stack

**Backend:** FastAPI (Python 3.12) · **Neo4j Aura (cloud)** · **Qdrant Cloud** · ES 8.13 · Redis 7.2 · Temporal · Celery · Go 1.26 (Gin) · OPA · **OTEL → Grafana Cloud** · **Aurora DSQL** (the tables, `api/dsql.py`, [`docs/DATABASE.md`](docs/DATABASE.md#aurora-dsql)) · **Amazon S3** (the files, `api/s3_storage.py`) · **Amazon Cognito** (sign-in, `api/cognito.py`), all three behind one client, `api/cloud.py`  
**Frontend:** Next.js 16 · React 19 · Tailwind CSS **v4** (not v3) · TypeScript strict · `node:24-alpine`  
**Models (cloud only):** LLM → Nemotron 3 Super 120B on Nebius Token Factory (`nvidia/nemotron-3-super-120b-a12b`, paid), then Nemotron 3 Ultra 550B on NIM (`nvidia/nemotron-3-ultra-550b-a55b`, free), thinking off | NER → NIM `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | P&ID → NIM `nvidia/nemotron-3.5-super-vl-120b-a12b` | OCR → NIM `nvidia/nemotron-ocr-v2` | Embed → Jina `jina-embeddings-v3` | STT → Groq `whisper-large-v3` — names in `.env`  
**Synthesis cascade:** Nebius Token Factory → NIM → OpenRouter → Gemini → Ollama, built by `services/model_providers.py` (`synthesis_cascade`). A tier with no API key is not in the list. **`NEBIUS_TOKEN_FACTORY_API_KEY` is set in the local `.env` and on the server, so every answer, RCA run and MoC draft spends credits;** comment the line out to use the free NIM model, with no code change. `tokenfactory` and `nim` both count as the pinned model; an OpenRouter or Gemini answer marks a benchmark run SUSPECT. `NVIDIA_NIM_TIMEOUT=60` **must stay under** the frontend's 90 s budget for `POST /search/synthesize`.  
**Cloud stores:** Neo4j (Aura), Qdrant, Grafana — creds in `.env` only; AWS with your own sign-in ([`docs/INFRA.md`](docs/INFRA.md#start)); local Neo4j/Qdrant are profile-gated (`--profile local-stores`). ES · Redis · Temporal · OPA · Go stay local. **Ports:** API `8000` · Frontend `3000` · ES `9200` · Redis `6379` · Temporal `7233/8088` · OPA `8181` · Go `8090`

---

## Dev Commands

Full list: `make help` and [`docs/INFRA.md`](docs/INFRA.md#commands). Gotcha rebuilds: `--no-deps --build kairos-frontend` (new npm deps) · `--force-recreate kairos-backend-api` (NIM env).

**Tests — Docker only, never the host.** Host package resolution differs from the pinned images and produces false results.
- **`make check`** before you call anything done: lint, unit tests, Go tests, frontend tests and build checks.
- Unit tests only (no stack, secrets or network): **`make test-unit`**. The files are listed once, in `tests/unit.txt`; add a new one there.
- One file: `docker compose run --rm --no-deps -e KAIROS_SKIP_TEST_CLEANUP=1 kairos-backend-api pytest -q tests/test_x.py`
- **Never run the full suite (`make test`, `pytest tests/`).** It writes to the tables, the files and sign-in on AWS, which have no backup. Run the integration files on the throwaway copy: **`make copy-up`**, then **`make test-copy`** ([`docs/TESTS.md`](docs/TESTS.md#the-throwaway-copy)).
- `make test-unit` fails on a skipped test and on any use of the network. Fix the cause (a missing mount, an unfaked client); do not switch the guard off.

---

## Non-Negotiable Rules

### Frontend
- **Tailwind v4 syntax only.** v4 ≠ v3 — invoke `tailwind-4-docs` first.
- Colors from `var(--token)` only. Never hardcode hex. One component, two themes (light, dark) plus a high-contrast switch on either. `StatusBadge` takes `dot` only for live state (service health, a breaker, an overdue item); a category label (criticality, priority, severity, verification) has no dot.
- No new npm deps unless the task names one. React Flow (the graph) and `marked` (the public `/docs` section) are the only pre-approved additions.
- **Supply chain (`frontend/.npmrc`, `deck/.npmrc`, `backend/requirements.in`):** install with `npm ci`; add or bump a package with `npm install <name>`, always inside a container (the frontend image or `node:24`), never on the host, which keeps no `node_modules` (npm 11 on Node 24, so the 7-day `min-release-age`, the script block and exact saves apply). Never pass `--ignore-scripts=false`, `--dangerously-allow-all-scripts` or `--min-release-age=0`, except `--min-release-age=0` for an advisory fix under README § Supply-Chain Security. Python: edit `backend/requirements.in`, then regenerate the hashed lock `backend/requirements.txt` with pip-compile (command in its header; never hand-edit it). Base images are pinned by digest and actions by SHA.
- SSR: `API_INTERNAL_URL` for server components; `NEXT_PUBLIC_API_URL` for browser. Never hardcode.
- **Live-only: there are no fixtures to fall back to.** `DataSource` is a single member (`"live"`), so a fallback cannot return without a type error. Fetchers **throw**; the app shows real data, a skeleton, or error+retry. Timeouts: reads and writes 8 s, `synthesize()` 90 s. Flatten backend shapes inside the `api.ts` fetcher (adapter layer).
- **A fetcher that does NOT return `Fetched<>` is outside `useFetch`'s guard — it must `throw`.** `synthesize()` / `getRcaPack()` return bare values. Never add a fixture fallback to one. `lib/rca.ts` `rcaFor` is **test-only** — importing it from `api.ts` reintroduces the bug.
- **Backend fixture fallbacks must be disclosed in the UI** (P&ID `topology_source: "demo_fixture"`). Never render one as extracted data.
- **Safety-critical = `RefusalCard` only.** Never a hedged answer.
- Every answer / brief / RCA hypothesis shows `sources[]` + `AuthorityBadge`. No claim without provenance.
- **No orange eyebrow chips on pages** (`PageHeader` has no `eyebrow`). A page heading is **Title Case** (`Voice Note`, `Audit Pack Assembly`), a short name rather than a sentence. What the page is for is two sentences in `PageHeader`'s `info`, shown by the "i" at the top right (`InfoButton`); `lede` is only for facts about the record on the page, and a disclosure (the P&ID stand-in warning) never goes behind the "i". The icon left of a title is its sidebar section's, set once by `pageIcon` in `app-shell.tsx`. **Sizes scale with the window through `--u`** (`.app-scale` in `globals.css`): use the type steps and spacing utilities (`w-27`), never a fixed `px` size, and hide table columns by the table's own width (`@2xl:table-cell`), not the window's. UI copy carries **no `·` separators** — use a comma, or drop the separator for label+value (`L3 Standard`).
- **Filled and secondary actions use `Button` / `ButtonLink`** (`components/ui.tsx`) — they carry the shared `.fill-hover` colour change (a plain fade: nothing in the workspace slides on hover). Never hand-roll a `bg-accent` button. Cancel and Close are `variant="cancel"` (grey).
- **Page changes dissolve, and nothing slides, rises or starts from empty** ([`docs/FRONTEND.md`](docs/FRONTEND.md#design)). Give a page's `useFetch` a name so a second visit is instant; every new way to write must call `forget()` (`lib/recall.ts`), as `fetchWithSession` and `postJson` do.
- `PageHeader`'s `compact` is for per-record views (`/assets/[id]`) only; a top-level page keeps the full title size.
- **End a session only through `clearSession()` (explicit sign-out: wipes caches, Copilot history and that user's offline writes) or `expireSession()` (forced 401: keeps the queue).** Never remove the tokens by hand, and change user only with a full page load (`leaveTo`), never `router.replace`: pages stay in memory. `supersedeDocument` can answer `pending_moc_approval` (HTTP 202): branch on `status`, never treat a 2xx as done.
- `next.config.ts` sets the CSP and security headers; `script-src` keeps `'unsafe-inline'` on purpose (Next 16 inline scripts), so do not add inline event handlers or `dangerouslySetInnerHTML`.
- No `console.log` in committed code.

### Backend
- **Neo4j edges — all 6 on every write:** `valid_from · valid_to · authority_level · document_id · confidence · verification_status`. `valid_to` uses sentinel `9999-12-31`, never NULL.
- Vault: permanent. Never delete. Supersede by closing `valid_to`. Stored files: immutable.
  **This is the narrow case — the broad rule is 🛑 NEVER WRITE TO A CLOUD STORE at the top of this file.**
- **Event ingest: `mark_seen` runs last** (a failed ingest must stay retryable), and `operational_events` rows go in through `_store_event` (insert, 409 on a conflicting `event_id`), never an upsert. The pending-brief slot is per work order. Document authority 1 to 3 may be asserted only by `reliability` or `admin` (others are capped to 4), and superseding a 1 to 3 document needs an approved MoC.
- Quarantine: one-way gate. `confidence < 0.7` → quarantine. Human-only promotion. No auto-promote.
- Assets: `MERGE (a:Asset {asset_id: $id})` with `ON CREATE SET` (`GraphService.create_asset_node`) — never CREATE. Knowledge edges likewise `MERGE` on their deterministic `edge_id`, so a retried write never duplicates an edge.
- Phase 2 synthesis **only** in `POST /search/synthesize`, never auto-triggered. The server retrieves its own evidence and always derives `query_category`; a client `context` or `query_category` is accepted and ignored, so the safety gate cannot be fed fake metadata. The gate clears on confidence ≥ 0.7 **or** authority ≤ 3, and runs **twice** — on the evidence, then on the result.
- **Only *relevant, same-asset* evidence may clear the safety gate** (`_authority_candidates`, `services/llm.py`). Rank by `relevance_score`, **never by position** — `SearchService` sorts by `(authority_level, -rrf)`, so a top-K-by-position filter is a no-op.
- **A conflict needs two different *values*.** Only limits carry one (`services/limits.py` reads them, `GraphService.record_limit` stores value, quote and `restated` beside the six properties), and only limits in force are compared (`GraphService.limits_in_force`, `services/conflicts.py` `raise_conflicts`, used by the pipeline and by promotion). A public record never raises a conflict. A limit edge points at a `LIMIT-<PARAMETER>` Concept, **never at the Document**, or it would count as one more linked document in compliance, interviews and the graph. A reader of an asset's facts leaves limits out unless it asks (`get_asset_knowledge_at(include_limits=True)`), so an unchecked number never reaches search or the safety gate. `NON_ASSERTING_RELATIONSHIPS` (`DOCUMENTED_BY`, `MENTIONS_PERSON`, `MENTIONS_ORGANISATION`, `CONTAINS_TOPOLOGY_ELEMENT`) is provenance, not a claim: `/governance/conflicts` still filters the old stored rows of those types **in the query** (filtering in Python breaks `count`/`range`). What still uses a replaced value is worked out when it is read (`services/old_values.py`), never stored, and a failed look-up is shown as one, never as an empty list. How it works: [`docs/BACKEND.md`](docs/BACKEND.md#limits-and-conflicts). **No single person takes a limit out of force:** replacing a document goes through `GraphService.replace_document` (checked and closed in one transaction) and an approved MoC when no other document gives the same number; a brief recheck leaves limits alone. **A figure is sure only when it is printed the plain way** (`limits._plain` lists what is plain; never add a list of odd prints). A change to permits, limits or decisions keeps every rule in `tests/test_safety_rules.py`; a new rule or a new way to print a figure goes there, not only as a single case.
- **Test artifacts are filtered on read, never deleted.** `services/corpus.py` is the one predicate (shared with `run_kg_completeness.py`); they were 87 of 108 active vault documents. An id with no `documents` row (`PROMOTED-<uuid>`) is **kept** — unclassifiable is not disposable — and every caller reports its excluded count. Test **assets** use the same module: `TEST_ASSET_PREFIXES` (`QA-TEST-` plus the integration suite's `ASSET-*` ids), applied **inside the Cypher** via `REAL_ASSET_CYPHER` (asset list, compliance, coverage) so `total` stays correct, and each of those responses reports `excluded_test_assets` (`excluded_test_asset_count`). Never import the purge script's prefix list: it deletes, this only hides.
- **Compliance findings are clause-scoped** — a gap means no document of that clause's `requires_document_type` is linked to the asset. Which assets a clause covers is one rule, `compliance.CLAUSE_APPLIES`: its class, and its `applies_to_sites`; a clause with no sites covers every plant except public records.
- **Equipment names have no fixed shape.** Read them only through `services/tags.py` and the register (`SearchService.confirmed_aliases`, the pipeline's `_register`), never with a new regex. Read the register with `dsql.every_row`: a plain read stops at 1,000 rows without saying so. A document links only to equipment of its own site and group (`may_link`). A tag on two machines of one plant means neither: refuse it, or ask; never take the first.
- **Public records of real plants are a third group** (`PUB-` ids, `tenant.PUBLIC_SITES`, `<base>_public` stores, [`docs/real-data.md`](docs/real-data.md)): read wherever the showcase is read, written only by `scripts/load_real_site.py`, refused by the API for every role (`tenant.guard_*`; only a held scan may be released). An answer uses public records or everything else, never both (`hybrid_search(one_group=True)`). Compare plants with `tenant.asset_group` / `document_group`, not `is_demo_id`, unless the rule is about the demo role.
- **PII redaction runs at export, never at ingestion** — redacting on ingest breaks retrieval.
- **Outbound model calls use `shared_client()`** (`services/http.py`) — pooled **per event loop**, never per-call and never global (Celery runs a fresh loop per task). Always pass an explicit `timeout=`.
- **PTW briefs need two distinct signatures.** `POST /briefs/{id}/countersign` (reliability/admin). **Never scope the countersign read by recipient** — the countersigner is by definition not the recipient.
- **P&ID topology is candidate, not canonical, until element-by-element engineer verification.**
- **Instrumentation coverage counts only *verified* topology.** `coverage_type: "none"` ≠ "no sensors". Never fabricate a sensor tag. Simulated readings (`mock: true`) are shown as simulated and never reach the model.
- **Report-only flags ship OFF:** `TIMESTAMP_DRIFT_ENFORCE=False`, `MODEL_GATE_ENFORCE=False`, `KAIROS_PHASE=3`.
- **Timestamp drift = same event, different source systems.** Never `occurred_at` vs `ingested_at`.
- EEMUA governor: applied at inbox read (`GET /briefs/`: `page_inbox` with the rolling-hour budget from `get_governor_state`). ≤6/operator/hour, a brief already pushed this hour stays delivered, PTW always exempt. A device alert (`services/push.py`) follows the same budget and names only the kind of brief and the asset, never typed text.
- Celery: lazy imports inside task body. 6 queues: `ingestion,extraction,attribution,transcription,elicitation,validation`.
- Secrets: never hardcode. Seeded user passwords live only in `.env` as `KAIROS_SEED_PASSWORD_*` (gitignored); the Go connector needs `CONNECTOR_SHARED_SECRET` and refuses to start without it. All via `api/config.py` Settings → env vars. **`.env` and `.env.example` stay in sync** — same variable names, same order and section headings. Adding a setting means adding it to both: `.env.example` carries the safe default, `.env` the real value. Drifted twice before (19 variables missing locally on 2026-09-23) and it hides nothing until something silently falls back to a code default.
- **Authz fails closed.** `_ask_opa` returns `self.debug` when OPA is unreachable — never bare `True`. Any `read_*` action added to `kairos.rego` must also go in `_sensitive_actions`, or the catch-all grants it to every role. The `compliance` auditor gets the catch-all minus the generic `write_api` (read-only; it keeps the Copilot); check policy changes with `tools/verify_authz_policy.sh`. The event ingest routes need the `ingest_event` action (engineer, reliability, admin, and the internal key, which resolves to admin). The `demo` role (public one-click demo) reads everything an admin reads and works the **showcase plant**: it holds the write actions in `kairos.rego`, but the API refuses a demo write unless the route is in `tenant.DEMO_WRITE_ALLOWED` (`dependencies.demo_write_fence`, an app-level dependency) and its handler guards the target to a showcase row (`tenant.guard_*`). It satisfies a role gate that names `engineer` or `reliability`, never one that names only `admin` (model gate, provider probes). A new write route is closed to it until someone lists it, and a test fails if a listed route has no guard. It is not in the catch-all. Never gate `OPTIONS` (a CORS preflight carries no token). Read grants mirror `frontend/src/components/use-role.ts` — a role that can open a page but not call its API is a broken page, not a closed boundary.
- **The showcase plant shares the real stores and is kept apart by markers, never by a second deployment** (`services/tenant.py`, `docs/demo-data.md`). Showcase rows carry a `DEMO-` asset or person id, a `SITE_DEMO`/`SITE_DEMO_B` site, or a showcase `access_tags.site_id`; its documents and assets index into `<base>_demo` Qdrant collections and Elasticsearch indices. **Who sees it is one switch, `SHOWCASE_VISIBLE_TO_ALL` (default true, applied at startup as `tenant.VISIBLE_TO_ALL`): on, every login reads the showcase plant as well as the real one (and a site-pinned role reads its own site plus the showcase sites, never another real site: `site_scope`, `tenant.on_visible_site`, `tenant.pin_site`, `tenant.SITE_PIN_CYPHER`; a write never widens); off, a real account never reads a showcase row.** The demo role's WRITES are fenced to showcase rows either way. The partition is kept so the switch can go back: every list, count, aggregate and search read goes through `tenant.scope*`, `$hide_demo` in Cypher (`DEMO_VISIBLE_CYPHER`, default hide) or the `include_demo` flag on the search services, and `tests/test_tenant_isolation.py` keeps a registry of those reads. With the switch off, a real account asking for a showcase record **by id** gets the 404 a missing record gets (`dependencies.showcase_read_fence`, an app-level dependency; a test fails if a by-id GET route names a path parameter it cannot recognise). **A NULL asset means real**, so every showcase quarantine item, MoC and brief carries a showcase asset (`DEMO-GENERAL` when it has none). A demo action never feeds real statistics (`tenant.feeds_statistics`). Its uploads, quarantine promotes, handover answers, searches, bulk imports, new assets, deviation flags and masked exports carry caps per sign-in and per address (never narrow enough to stop a room of judges; `dependencies.demo_upload_cap`, `demo_promote_cap`, `demo_answer_cap`, `demo_search_cap`, `demo_bulk_cap`, `demo_record_cap`, `demo_export_cap`); a test fails if one of those routes loses its cap. Wildcards in table filters are `*`, never `%`. Nothing creates the `_demo` Qdrant collection except `scripts/load_showcase.py` (never `ensure_collections`).
- **One token verifier: `dependencies.resolve_token`.** Role and `site_id` are read only from fields an administrator writes. Read the header only through `dependencies.bearer_token` (the scheme is case-insensitive; a hand-written `startswith("Bearer ")` let `bearer <token>` past every fence). They are `custom:role` and `custom:site_id`, read from the pool and not the token; the website only ever gets the ID token, never Cognito's access token, because with that a demo visitor could delete the demo account ([`docs/DATABASE.md`](docs/DATABASE.md#sign-in-on-cognito)). Never decode a token by hand: a hand-rolled decode once rejected every token and degraded authz to the dev bypass. Verify by probing the live API with a restricted persona and confirming a **403**; policy tests alone cannot tell you the layer is reached.
- **Site scope comes from the token, never the query string** — `dependencies.site_scope`. A blank `site_id` means *no* rows, not *all* rows. `site_fence` answers 404 for another plant's document, conflict, change or review item named in the path; an id in a body or a query needs `dependencies.same_plant`, and a list needs `tenant.pin_records`.

### Both
- **NEVER modify or delete data in a cloud store.** Aurora DSQL, Amazon S3, Amazon Cognito, Neo4j Aura and
  Qdrant Cloud hold the demo/golden data and have **no local equivalent** — `docker-compose.yml` has
  no local copy of the tables (its one postgres is Temporal's), so a bad delete is unrecoverable. Reads are
  fine. Standing user instruction, 2026-08-23. Two traps: (1) `backend/scripts/purge_test_data.py`
  runs as an **autouse session fixture** (`tests/conftest.py`), so merely adding a table to
  `TABLE_TARGETS` arms an irreversible cloud delete on the next suite run — no one has to invoke
  it; (2) the **full test suite writes heavily to the live tables**. Only the service-free tier is
  safe to run. Propose cleanup as a dry run and stop — the deletion is the user's call.
- Root-cause errors — one fix in the shared function beats guards at every caller.
- `structlog` only. Never `print()`, never stdlib `logging`.
- Routers thin: handler → service → result. No business logic in routers.
- Stay in scope. Note unrelated breakage — don't fix it mid-task.

---

## Where Things Live

| Concern | Path |
|---|---|
| FastAPI entrypoint / config / DI | `backend/api/main.py` · `config.py` · `dependencies.py` |
| Routers / Services / Models | `backend/api/routers\|services\|models/*.py` |
| Temporal workflow · Celery/Temporal workers | `backend/workflows/document_pipeline.py` · `backend/workers/` |
| Go OT connectors | `backend/connectors/` |
| Neo4j · table schema (source of truth) · unapplied SQL · seed scripts | `db/neo4j/init_schema.cypher` · `db/schema.sql` · `db/migrations/` · `backend/scripts/` |
| Golden dataset (mounted `/app/dataset`) | `dataset/` · canon: `dataset/00_Reference/00_KAIROS_CANON.md` |
| Frontend API client · types · primitives · shell | `frontend/src/lib/api.ts` · `types.ts` · `components/ui.tsx` · `app-shell.tsx` |
| Frontend design tokens · icon set | `frontend/src/app/globals.css` · `components/icon.tsx` (Phosphor; never hand-draw an `<svg>` icon) |

**Tooling** `gh` for PRs/CI, `aws` for AWS · **release** `git tag v{version} && git push origin v{version}`
