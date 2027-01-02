# API reference

Every endpoint: what it does, who may call it, what it takes and what it returns. The list at the end is written from the code by `make api-docs`, and a test fails when the two differ.
To try a route or see the exact types, open `/docs` on a running API (`http://localhost:8000/docs`).

## Sign in

```bash
TOKEN=$(curl -s http://localhost:8000/auth/login -H 'Content-Type: application/json' \
  -d '{"email": "<account>", "password": "<password>"}' | jq -r .access_token)

curl -H "Authorization: Bearer $TOKEN" http://localhost:8000/assets/
```

A token lasts one hour. `POST /auth/refresh` with the `refresh_token` gives a new one. Five wrong passwords for one account, or twenty in all, block that address for 15 minutes (`429`).

Other services send `INTERNAL_API_KEY` as the token and act as an admin.

In development only (`APP_ENV=development` and `APP_DEBUG=true`), a request with no token acts as an engineer on `SITE_001`.

## Who may do what

| Role | In short |
|---|---|
| `field_worker` | Search, the Copilot, briefs, deviation flags |
| `engineer` | Also documents, events, governance, compliance, the audit log and asset changes |
| `reliability` | Like an engineer, without asset changes. Also approves quarantine items and signs permits as the second person |
| `compliance` | Reads compliance, conflicts, documents, events and the audit log. Changes nothing |
| `demo` | Reads what an admin reads. Changes showcase records only |
| `admin` | Everything |

- **Site.** `admin` and `demo` see every site. Any other account sees its own, and the showcase sites when `SHOWCASE_VISIBLE_TO_ALL` is on. The site comes from the token. Asking for another one is a `403`, and a
  single record on another site is a `404`.
- **Demo limits.** The public demo has hourly limits on AI actions, searches, uploads, imports, masked exports, promotions and interview answers (`429`). The numbers are in [demo-data.md](./demo-data.md#what-stops-a-demo-write).

The list at the end shows the role rules. A few routes also check the person, for example that a brief is addressed to you.

## Rules for every route

- **Lists** take `limit` and, where it makes sense, `offset`. An `offset` past the end gives an empty list with the true `total`.
- **Past dates.** Search, the Copilot and an asset's facts take `as_of` and answer with what was known on that date.
- **Files** may be up to 25 MB (`MAX_UPLOAD_MB`). The same file is stored once: a repeat returns the first one.
- **Large files.** AWS Lambda takes about 4.5 MB in one request. For more, ask `POST /documents/upload-link` (or `POST /elicitation/upload-link`) for a link, sending the file's `size`, then `PUT` the bytes to `url` with the `headers` it returns and no token,
  then call the normal upload route with `upload_id`, `file_name` and `content_type` in place of `file`. The link works once, for two hours.

### Errors

The body is `{"detail": "..."}`. It never contains text from a store or a model provider; that goes to the server log.

| Status | Means |
|---|---|
| `400` | The request makes no sense, for example a document that replaces itself |
| `401` | No token, or a token that is not valid |
| `403` | Your role or site does not allow it |
| `404` | Not there, or not yours to see |
| `409` | It clashes with what is stored: already signed, already registered, an event id used for something else |
| `413` | The file is too big |
| `422` | A field is missing, wrong or too long. `detail` is then a list that names the field |
| `429` | Too many requests, see above. All routes together: 600 a minute per address (`RATE_LIMIT_PER_MINUTE`, off in development) |
| `502`, `503` | A store, file storage or a model cannot be reached. Also `GET /health/detailed` when a check fails, with the normal body |

## Answers from the Copilot

`POST /search/synthesize` takes a `query` and an optional `asset_id`. The server finds its own evidence. `context` and `query_category` in the request are ignored, so a caller cannot talk
the safety check into an answer.

A reply has either an `answer` with its `sources`, or `refused: true` with a reason. A refusal is a normal `200`: show it as a refusal, never as an error. When no model could be reached, `answer` is empty and `refused` is false.

`POST /search/synthesize/stream` gives the same reply as server-sent events:

| Event | Meaning |
|---|---|
| `status` | Which step is running |
| `delta` | A piece of text. Not final. Never sent for a safety question |
| `restart` | Another model took over. Throw away the text so far |
| `done` | The reply, with the same fields as above. Only this one counts |
| `error` | It failed. Nothing follows |

## Replies that mean "not yet"

- **Replacing an important document.** `POST /documents/{document_id}/supersede` on a regulation, engineering document or maker's manual (authority 1 to 3) answers `202` with
  `status: "pending_moc_approval"` and changes nothing. Approve the change with `POST /governance/moc/{moc_id}/approve`, then send the same request again. Check `status`; a 2xx alone does not mean done.
  If `index_errors` is not empty, a search index still holds the old version: repeat the request.
- **Uploading a document** answers at once and works in the background. Follow it with `GET /documents/{document_id}/status`. `review_required` means a person must look at the scan.
- **A permit brief** is complete after two people sign: `/ack`, then `/countersign`.

## How each area behaves

### Assets

- **Aliases.** `/assets/{asset_id}`, `/knowledge` and `/graph` also accept a confirmed alias (`P-101` for `EQ-101`). The reply says which asset it became. An unconfirmed alias does nothing.
- **Registering is create-only.** An id that exists is a `409`. The person recorded as confirming the asset is always the caller; `confirmed_by_user_id` is required but not trusted.
- **Bulk import** takes 1 to 5,000 rows and never overwrites an asset.
- **`0` is none, `null` is unknown.** The counts of open work orders and compliance gaps are `null` when the lookup failed. Show a dash, not a zero.
- **The graph route is capped**: 12 documents, 8 related assets, the 8 people and organisations mentioned most, 6 events.
- **`ot-coverage`** uses only drawings an engineer verified. `coverage_type: "none"` means no verified drawing shows a sensor, not that there is none.
- **Cross-site patterns** look back 180 days, and need two work orders with one kind of failure at one site and the same equipment at another. They contain counts and codes, never names.

### Documents

- **Types:** `oem_manual`, `procedure`, `inspection_report`, `ptw`, `shift_log`, `regulation`, `pid_drawing`, `incident_report`.
- **Authority** goes from 1 (regulation) to 5 (field note). Only `reliability` and `admin` may claim 1 to 3. For anyone else it is lowered to 4 and `authority_capped` is true.
- **`occurred_at`** is the document's own date. More than a day ahead or 30 years back is a `422`.
- **A repeat upload** answers `duplicate` with the first document's id. If that document's processing failed, the same upload runs it again.
- **A drawing** in PDF or TIFF must have one page. Upload each sheet as its own file.
- **Processing stages:** `queued`, `ocr_running`, `ner_running`, `graph_linking`, `indexing`, `complete`. A drawing has `pid_topology_queued`. It can also end at `review_required`, `rejected` or `failed`, with the reason in `error`.
- **`review_required`** means the scan read badly: below 0.5 overall, one passage below 0.7, or a page that could not be read. Releasing it runs the document again, and does not mark what it says as verified.
- **Drawing topology** exists only for `pid_drawing`; other types are a `404`. `topology_source` is `demo_fixture` when the model could not read the drawing and sample data is shown instead.
  `canonical_ready` turns true when every isolation boundary and instrument loop is confirmed and nothing is disputed.
- **`artifact-url`** links last one hour.
- **The redacted text** uses one stand-in per person through the whole document (`[PERSON_1]`), so it still reads correctly.

### Search and root cause

- **`as_of`** leaves out documents dated later and brings back ones that were replaced only after that date. A date without a time means the end of that day, in UTC.
- **Order.** Results are sorted by authority first, then by how well they match. `retrieval_method` is `exact`, `semantic` or `graph`.
- **`pending_moc`** lists open disagreements about the assets in the answer. Show it above the answer, because the value may be about to change.
- **`rate_limited: true`** means every model provider refused for quota. It says nothing about the question.
- **A safety question** is refused unless a relevant source about the same asset has confidence 0.7 or more, or authority 3 or better. It is checked again on the model's own answer. Each asset the question names must be covered.
- **An RCA** for a safety failure code is refused unless confidence is 0.7 or more and one cause cites a verified source of authority 1 to 3. The timeline and documents are still returned.
  Causes without support in their sources are moved to `dropped_hypotheses` with the reason. An unknown asset is a `404` before any model is called.

### Events

- **Sending again is safe.** The same event with the same `event_id` counts as a retry. The same id with other content is a `409`. `occurred_at` may be at most one day ahead.
- **Work orders.** The brief is written after `LATE_ARRIVAL_WINDOW_MINUTES` (5), so that related events can arrive. A second failure of the same kind within 90 days also gets a high priority brief at once.
- **Inspections.** `document_id` must be an `inspection_report` in the vault. Confidence below 0.7 goes to review. The stored link never goes above 0.85 until a person verifies it.
- **Deviation flags.** An engineer may dismiss one. Confirming it needs `reliability` or `admin`. The asset's briefs stay frozen while another flag on it is open.
- **Plant state.** In `turnaround`, `shutdown` and `emergency` only critical and permit briefs are delivered. After `expires_at` the site is `normal` again.
- **`priority`** on an event is worked out: the work order's own, `critical` for a permit, the alarm's severity, `high` for a failed inspection, else `normal`.
- **Who did it** always comes from the token. `performed_by`, `user_id` and similar fields are only notes from the sending system, or ignored.

### Briefs

- You see briefs addressed to you or to your site. This is the same for an admin. A permit brief can also be opened by any engineer, reliability engineer or admin.
- The same person gets no second brief about the same asset and kind of event within four hours. Permits are the exception.
- Signing is final: a second `/ack` is a `409`. The second signature must come from another person, with the role `reliability` or `admin`. Each signature is stored in the audit log with an HMAC.
- A frozen brief is returned with `frozen: true` and `freeze_reason`.

### Governance

- **Conflicts** take the `engineering` track when the new document has authority 1 to 3 and the fact is about pressure, temperature, inspection, isolation or material. Everything else is `administrative`.
- **Review items** are due in 5 days, deviation flags in 24 hours. A check every 15 minutes marks what is late.
- **Only `pending` items** can be promoted or disputed (`409` otherwise). A deviation flag that a person raised is decided on its own route.
- **A halted asset class** (`circuit-breaker`) had far more corrections this week than in the three before. Its new documents are stored but stay out of the graph. It ends by itself.
- **Model gate.** Only a run with `validity: "VALID"` is a measurement. `SUSPECT` means the fallback answered for the model. `f1` covers `scored_labels`, not the whole set.
- **Blast radius.** In each pair, `source` is the thing affected.

### Compliance

- `gap` means no document of the type the clause asks for is linked to the asset. `unverified_evidence` means there is one, and nobody has verified it. Clauses that are covered are not listed.
- Severity comes from the clause: authority 1 is `critical`, 2 is `major`, the rest `minor`. In the dashboard, `total_gaps` is an object with those three, not a number.
- An audit pack never clears a clause. A person signs it off.

### Interviews and voice notes

- `questions` is a list of texts. Answer with `question` (the text) or `question_index`.
- An interview is answered once. After that it is a `409`, unless the same `submission_id` is sent again.
- Voice notes may be WAV, MP3, M4A, AAC, OGG or WEBM (`415` otherwise). One that cannot be turned into text is still sent to review, with the reason. `recorded_at` says when it was recorded, by the phone's clock, for a note that waited on it. The same recording for the same tag is filed once.
- `retirement_date` must be in the future. The sessions are spread to fit before it.

### Corrections and the audit log

- One person may send 60 corrections an hour. A correction marked wrong lowers the confidence of the matching review item by 0.1.
- The audit log has no site, so everyone who may read it sees every entry. An export holds at most 5,000.

## Change approvals from the plant's own system

`POST /governance/moc/webhook` has no token. The sender signs the request instead:

| Header | Value |
|---|---|
| `X-Webhook-Timestamp` | Unix time in seconds, at most 5 minutes from the server's clock |
| `X-Webhook-Signature` | HMAC SHA-256 in hex, with `MOC_WEBHOOK_SECRET`, over the timestamp, a full stop and the exact request body |

Without that setting the route answers `503` outside development. A change that is already decided is a `409`.

## Endpoints

`Who` leaves out `admin`, who may call everything.

<!-- endpoints: written by `make api-docs` -->

### Health

#### `GET /health/`

Returns 200 if the API process is alive.

- **Who:** Open
- **Returns:** `status`, `version`, `service`

#### `POST /health/warm`

Keeps a Lambda copy, its Neo4j and DSQL connections and Cognito's keys ready (docs/DEPLOY.md § AWS Lambda).

- **Who:** Open
- **Returns:** `neo4j`, and `dsql` when it is in use

#### `GET /health/detailed`

Checks Neo4j, Qdrant, Elasticsearch, Redis, Temporal, the database and OPA. Answers 503 with the same body when one of them fails.

- **Who:** Anyone signed in
- **Returns:** `status`, `checks`, `phase`, `phase_enforced`

#### `GET /health/model`

Checks one AI provider with the smallest possible request. Each call spends that provider's quota, so nothing calls this on a timer.

- **Who:** Admin only
- **Takes:** `provider` (required)
- **Returns:** `provider`, `ok`, `status`, `model`, `served_model`, `model_mismatch`, `latency_ms`, `detail`

#### `GET /health/connectors`

Which plant data systems Kairos can read here, and which are set up. One that is not set up says so; it never makes up a reading.

- **Who:** Anyone signed in
- **Returns:** `connectors`, `active_count`, `serving_historian`

### Auth

#### `POST /auth/login`

Exchange credentials for JWT.

- **Who:** Open
- **Takes:** `email` (required), `password` (required)
- **Returns:** `access_token`, `refresh_token`, `token_type`, `user_id`

#### `POST /auth/refresh`

Refresh an expired JWT.

- **Who:** Open
- **Takes:** `refresh_token` (required)
- **Returns:** `access_token`, `refresh_token`, `token_type`, `user_id`

#### `POST /auth/logout`

Ends the session behind this token and its refresh token. `ok` also means there was nothing left to end. A 503 means the sign-out could not be saved, so the token may work until it expires: call again.

- **Who:** Open
- **Takes:** `refresh_token`
- **Returns:** `status`

#### `GET /auth/me`

Get current user profile from JWT claims.

- **Who:** Anyone signed in
- **Returns:** `user_id`, `email`, `role`, `site_id`

### Assets

#### `POST /assets/bulk`

Registers many assets at once from the plant's equipment list. A bad row never stops the others: the reply says which rows were not stored and why, and the same file can be sent again. The demo login may send 50 rows at a time.

- **Who:** Engineer, demo
- **Takes:** `assets` (required; a list, each with `asset_id` (Canonical ID from EAM, auto-generated if absent), `tag_number` (required), `name` (required), `equipment_class` (required), `criticality` (required), `site_id` (required), `facility_id` (required), `parent_asset_id`, `eam_source` (SAP_PM, Maximo, Infor_EAM, manual; default manual))
- **Returns:** `submitted`, `created`, `created_asset_ids`, `already_present`, `duplicate_in_payload`, `site_forbidden`, `failed`, `parents_missing`, `tag_taken`, `looks_like`, `columns_not_used`

#### `POST /assets/`

Creates a deterministic asset node in the MDM backbone (Neo4j + DSQL). AI-inferred identities are never accepted, confirmed_by_user_id is mandatory. Uses MERGE in Neo4j so duplicate registrations are idempotent.

- **Who:** Engineer, demo
- **Takes:** `asset_id` (Canonical ID from EAM. Made from the tag when it is not given), `tag_number` (required), `name` (required), `equipment_class` (required), `criticality` (required), `site_id` (required), `facility_id` (required), `parent_asset_id`, `eam_source` (default manual), `confirmed_by_user_id` (required; Human authority confirming this identity, required, no AI-inferred identities)
- **Returns (201):** `asset_id`, `tag_number`, `status`, `tag_taken`, `looks_like`

#### `GET /assets/`

Paginated list of canonical asset nodes from the MDM backbone (Neo4j).

- **Who:** Anyone signed in
- **Takes:** `site_id`, `equipment_class`, `limit` (default 50; at most 500), `offset` (default 0; at most 1e+07)
- **Returns:** `items`, `total`, `limit`, `offset`, `excluded_test_assets`

#### `GET /assets/coverage`

Per-asset knowledge coverage: facts held, how many are authoritative, how many are human-verified, linked documents, and pending quarantine.

- **Who:** Anyone signed in
- **Returns:** `items`, `total`, `excluded_test_assets`

#### `GET /assets/cross-site-patterns`

The same failure family on the same equipment class at more than one site, or recurring at one site while a sister site runs the same class. Counts and codes only, so nothing personal crosses a site boundary. Read-only and model-free.

- **Who:** Engineer, reliability, demo
- **Returns:** `patterns`, `total`, `sites`, `site_names`, `window_days`, `min_events`, `work_orders_considered`, `truncated`

#### `GET /assets/provisional`

Registered records whose identity no qualified user has confirmed yet.

- **Who:** Anyone signed in
- **Returns:** `items`, `total`

#### `GET /assets/aliases/pending`

Alias candidates the NER pipeline proposed and no human has confirmed or rejected.

- **Who:** Anyone signed in
- **Returns:** `items`, `total`

#### `POST /assets/{asset_id}/aliases/{alias:path}/reject`

Human authority rejects an alias candidate.

- **Who:** Engineer, demo
- **Returns:** `status`, `alias`, `canonical_asset_id`

#### `GET /assets/{asset_id}`

Returns the canonical asset node with live operational enrichment. A confirmed alias (P-101 for EQ-101) resolves to its canonical asset; the response's asset_id says which.

- **Who:** Anyone signed in
- **Returns:** every field of the asset, `open_work_orders_count`, `compliance_gap_count`, `last_inspection_date`, `identity_confirmed`, `identity_confirmed_by`, `identity_confirmed_at`

#### `GET /assets/{asset_id}/aliases`

The confirmed naming variants for a canonical asset ID, for the asset detail page. Unconfirmed candidates are in GET /assets/aliases/pending.

- **Who:** Anyone signed in
- **Returns:** A list of rows from `asset_alias_map`

#### `POST /assets/{asset_id}/aliases/{alias:path}/confirm`

Human authority confirms an alias candidate the extraction pipeline proposed.

- **Who:** Engineer, demo
- **Returns:** `status`, `alias`, `canonical_asset_id`, `confirmed_by`

#### `GET /assets/{asset_id}/hierarchy`

Returns the asset's position in the facility hierarchy by traversing PARENT_OF relationships in Neo4j (up to 10 levels).

- **Who:** Anyone signed in
- **Returns:** `asset`, `ancestors`, `children`

#### `GET /assets/{asset_id}/ot-coverage`

Which components on this asset are actually monitored by historian tags (Layer 5).

- **Who:** Anyone signed in
- **Returns:** `asset_id`, `coverage_type`, `has_direct_sensors`, `sensor_tags`, `verified_loops`, `total_loops`, `derived_from`, `source_documents`, `sensor_documents`, `unverified_topology_present`

#### `GET /assets/{asset_id}/graph`

Nodes and edges around an asset: its place in the hierarchy, the documents about it, the people and organisations those documents mention, the other assets they cover, and its latest events. Capped per kind (see `GraphService.get_asset_neighbourhood`). Accepts a tag alias like `/knowledge` does; documents that are test artifacts are left out and counted.

- **Who:** Anyone signed in
- **Takes:** `as_of` (ISO8601 timestamp: the documents valid at that moment)
- **Returns:** `asset_id`, `requested_id`, `resolved_from_alias`, `as_of`, `nodes`, `edges`, `excluded_test_documents`

#### `GET /assets/{asset_id}/knowledge`

Returns all temporal graph edges (facts) for this asset. Accepts a canonical id or a confirmed tag alias (e.g. P-101 → EQ-101). Pass as_of for time-travel queries, returns state of knowledge at that moment.

- **Who:** Anyone signed in
- **Takes:** `as_of` (ISO8601 timestamp for time-travel query), `include_test_data` (Include facts that come from files left by tests; default False)
- **Returns:** `asset_id`, `requested_id`, `resolved_from_alias`, `as_of`, `fact_count`, `excluded_test_documents`, `facts`

### Documents

#### `POST /documents/upload-link`

PUT the file to `url` with `headers`, then call `/documents/ingest` with `upload_id` in place of `file`.

- **Who:** Engineer, reliability, demo
- **Takes:** `size` (required; The file's size in bytes. The link takes a file of this size and no other)
- **Returns:** `upload_id`, `url`, `headers`

#### `POST /documents/ingest`

Ingests a document into the immutable vault (private file storage).

- **Who:** Engineer, reliability, demo
- **Takes:** `asset_id` (Canonical asset ID to link this document to), `document_type` (required; oem_manual, procedure, inspection_report, ptw, shift_log, regulation, pid_drawing, incident_report), `source_system` (default manual_upload), `authority_level` (1=Regulatory 2=Engineering 3=OEM 4=Procedure 5=Field; default 4; at most 5), `occurred_at` (Source document timestamp ISO8601 (e.g. 2024-01-15T08:30:00Z)), `file`, `upload_id` (From the upload-link route, in place of `file`), `file_name` (With `upload_id`: the file's name), `content_type` (With `upload_id`: the file's type)
- **Returns (202):** `status`, `document_id`, `job_id`, `sha256`, `vault_path`, `authority_level`, `authority_requested`, `authority_capped`, `workflow`, `message`

#### `GET /documents/`

Documents in the vault, filtered by asset, type or status. Files left by tests are hidden and counted in `excluded_test_documents`.

- **Who:** Engineer, reliability, compliance, demo
- **Takes:** `asset_id`, `document_type`, `doc_status`, `limit` (default 50; at most 200), `offset` (default 0; at most 1e+07)
- **Returns:** `items`, `total`, `limit`, `offset`, `excluded_test_documents`

#### `GET /documents/{document_id}/status`

Returns the current status of the OCR → NER → graph extraction pipeline for a document.

- **Who:** Engineer, reliability, compliance, demo
- **Returns:** `document_id`, `pipeline_stage`, `progress_percent`, `ocr_confidence`, `ner_entity_count`, `graph_edges_created`, `review_items_pending`, `error`, `updated_at`

#### `GET /documents/{document_id}/old-values`

Values this document still gives that a later source replaces, each with the conflict it belongs to. Such a document needs review until a new version supersedes it. Empty for a document that is already superseded, and null when the search index holds no text of it to check.

- **Who:** Engineer, reliability, compliance, demo
- **Returns:** `items`

#### `GET /documents/{document_id}/extraction`

Returns structured extraction results: extracted entities, confidence scores, graph edges created, and items routed to human review.

- **Who:** Engineer, reliability, compliance, demo
- **Returns:** `document_id`, `extraction_model`, `entities`, `graph_edges_created`, `vector_chunks_indexed`, `review_items`, `extracted_at`, `extraction_path`, `handwriting_suspect`, `characters_read`, `characters_total`, `limits_unread`, `not_read`

#### `POST /documents/{document_id}/extract-form`

Read a form or checklist's fields (table cells and `label: value` lines) into quarantine items.

- **Who:** Engineer, reliability, demo
- **Returns:** `document_id`, `fields`, `status`

#### `POST /documents/{document_id}/ocr-review/release`

A reviewer has looked at the original scan and judged it legible: re-run extraction past the gate.

- **Who:** Reliability, demo
- **Takes:** `note` (Why the reviewer released or rejected the scan)
- **Returns:** `status`, `document_id`, `job_id`

#### `POST /documents/{document_id}/ocr-review/reject`

A reviewer judged the scan unreadable: nothing is extracted from it, ever, from this job.

- **Who:** Reliability, demo
- **Takes:** `note` (Why the reviewer released or rejected the scan)
- **Returns:** `status`, `document_id`

#### `GET /documents/{document_id}/artifact-url`

A link that opens the original file in a browser, for a short time.

- **Who:** Engineer, reliability, compliance, demo
- **Takes:** `inline` (Open in the browser when the type is safe to render; default False)
- **Returns:** `signed_url`, `expires_in`, `file_name`, `shown_as`

#### `GET /documents/{document_id}/topology`

Returns the topology JSON extracted from a pid_drawing document. All elements are unverified, engineer must confirm element-by-element before canonical promotion.

- **Who:** Engineer, reliability, compliance, demo
- **Returns:** `document_id`, `manifest_item_id`, `verification_status`, `elements_total`, `elements_verified`, `elements_disputed`, `safety_critical_total`, `safety_critical_verified`, `canonical_ready`, `elements`, `topology`, `topology_source`, `extracted_at`

#### `POST /documents/{document_id}/topology/verify`

Records element-by-element engineer verification and promotes each confirmed element's existing graph edge from `unverified` to `verified`.

- **Who:** Engineer, reliability, demo
- **Takes:** `decisions` (required; a list, each with `element_id` (required), `decision` (required; one of confirmed, rejected), `note`)
- **Returns:** `verification_status`, `elements_total`, `elements_verified`, `elements_disputed`, `safety_critical_total`, `safety_critical_verified`, `canonical_ready`, `applied`, `unknown_elements`

#### `GET /documents/{document_id}`

Returns the vault metadata for a document including SHA-256 hash, version chain, and status.

- **Who:** Engineer, reliability, compliance, demo
- **Returns:** `document_id`, `sha256_hash`, `file_name`, `file_size_bytes`, `mime_type`, `document_type`, `authority_level`, `source_system`, `vault_url`, `ingested_at`, `ingested_by`, `ingested_by_name`, `status`, `version_chain`, `superseded_by`, `asset_links`, `attached_to`, `attachments`, `access_tags`, `showcase`, `field_note`

#### `POST /documents/{document_id}/redacted`

The document's text with names, emails, phone numbers and ID numbers masked, for sharing outside the plant (DPDP Act 2023). The stored copy is never changed.

- **Who:** Engineer, reliability, demo
- **Returns:** `document_id`, `document_type`, `redacted_text`, `pii_found`, `pii_counts`, `pii_span_count`, `note`

#### `POST /documents/{document_id}/supersede`

Closes the validity window on the old document and links it to the new version. The old artifact is NEVER deleted, immutability is non-negotiable.

- **Who:** Engineer, reliability, demo
- **Takes:** `new_document_id` (required; document_id of the replacement document)
- **Returns:** `status`, `old_document_id`, `new_document_id`, `edges_closed`, `blast_radius`, `moc_required`, `moc_id`, `index_errors`, `message`

### Search

#### `GET /search/`

Hybrid retrieval using three parallel methods: 1. Exact match (ES), tag numbers, part numbers, clause refs, document IDs 2. Semantic vector search (Qdrant), conceptual queries 3. Graph traversal (Neo4j), relationship and time-travel queries (requires asset_id).

- **Who:** Anyone signed in
- **Takes:** `q` (required; Natural language or structured query), `asset_id` (Scope search to a specific asset), `authority_min` (Minimum authority level to include (1=Regulatory only, 5=all); default 5; at most 5), `include_quarantine` (Include unverified quarantine layer items; default False), `as_of` (ISO8601 timestamp for time-travel search), `limit` (default 10; at most 50)
- **Returns:** `query`, `results`, `total`, `synthesis`, `retrieval_methods`, `pending_moc`

#### `GET /search/assets/{asset_id}`

Asset-scoped hybrid search: the main search with asset_id locked.

- **Who:** Anyone signed in
- **Takes:** `q` (required), `limit` (default 10; at most 50)
- **Returns:** `query`, `results`, `total`, `synthesis`, `retrieval_methods`, `pending_moc`

#### `POST /search/synthesize`

Answers a question from the plant's own documents, with sources. A safety question without strong enough evidence is refused.

- **Who:** Anyone signed in
- **Takes:** `query` (required), `context` (Ignored. Evidence is retrieved server-side.), `query_category` (Ignored. The category is derived server-side.), `as_of` (ISO8601 time-travel point for retrieval)
- **Returns:** `answer`, `sources`, `confidence`, `refused`, `refusal_reason`, `safety_critical`, `sources_used`, `uncertainty`, `model`, `message`, `rate_limited`, `pending_moc`, `old_values`

#### `POST /search/synthesize/stream`

The same answer as `POST /search/synthesize`, sent as it is written.

- **Who:** Anyone signed in
- **Takes:** `query` (required), `context` (Ignored. Evidence is retrieved server-side.), `query_category` (Ignored. The category is derived server-side.), `as_of` (ISO8601 time-travel point for retrieval)
- **Returns:** Server-sent events, see [Answers from the Copilot](#answers-from-the-copilot)

#### `POST /search/feedback`

Stores a person's rating of an answer.

- **Who:** Anyone signed in
- **Takes:** `query` (required), `rating` (required), `note`, `sources_used`, `model`
- **Returns:** `status`, `rating`

#### `POST /search/rca-pack`

Builds a failure analysis for one incident: a timeline of the 90 days before it, ranked causes with their evidence, and the documents used.

- **Who:** Engineer, reliability, demo
- **Takes:** `asset_id` (required), `incident_date` (required), `failure_code` (required), `include_quarantine` (default False)
- **Returns:** `asset_id`, `incident_date`, `failure_code`, `timeline`, `hypotheses`, `dropped_hypotheses`, `investigation`, `supporting_documents`, `operating_conditions`, `confidence`, `refused`, `synthesis_available`, `pending_moc`

### Events

#### `POST /events/work-order`

Stores a work order from the maintenance system and prepares a brief for its technician. The same work order sent again within 10 minutes answers `deduplicated`.

- **Who:** Engineer, reliability, demo
- **Takes:** `event_id`, `source_system` (required; SAP_PM, Maximo, DCS, PTW_system, manual), `site_id` (required), `occurred_at`, `received_at`, `extra` (What the source system sent that Kairos has no field for), `work_order_id` (required), `asset_id` (required), `failure_code`, `description` (required), `assigned_technician_id`, `priority` (critical, high, normal, low; default normal), `planned_start`, `close_notes`
- **Returns (202):** `status`, `event_id`, every field of the , `stream_entry_id`, `brief_task_id`, `brief_due_in_seconds`, `recurring_detected`, `recurring_brief_task_id`, `message`

#### `POST /events/ptw`

Stores a permit to work and writes its safety brief at once. The brief needs two signatures, and the hourly limit never holds it.

- **Who:** Engineer, reliability, demo
- **Takes:** `event_id`, `source_system` (required; SAP_PM, Maximo, DCS, PTW_system, manual), `site_id` (required), `occurred_at`, `received_at`, `extra` (What the source system sent that Kairos has no field for), `ptw_id` (required), `work_area` (required), `asset_ids` (required; All assets within the isolation boundary), `ptw_type` (required; isolation, hot_work, confined_space, high_pressure_line), `issuing_engineer_id` (required)
- **Returns (202):** `status`, `event_id`, every field of the , `priority`, `stream_entry_id`, `brief_id`, `ptw_id`

#### `POST /events/shift-handover`

Triggers a shift handover brief for the incoming crew.

- **Who:** Engineer, reliability, demo
- **Takes:** `event_id`, `source_system` (required; SAP_PM, Maximo, DCS, PTW_system, manual), `site_id` (required), `occurred_at`, `received_at`, `extra` (What the source system sent that Kairos has no field for), `outgoing_shift_lead_id` (required), `incoming_shift_lead_id` (required), `handover_time` (required)
- **Returns (202):** `status`, `event_id`, every field of the , `stream_entry_id`, `brief_task_id`, `brief_due_in_seconds`

#### `POST /events/alarm`

Stores that an operator acknowledged a process alarm, and prepares a brief for the site.

- **Who:** Engineer, reliability, demo
- **Takes:** `event_id`, `source_system` (required; SAP_PM, Maximo, DCS, PTW_system, manual), `site_id` (required), `occurred_at`, `received_at`, `extra` (What the source system sent that Kairos has no field for), `alarm_id` (required), `asset_id` (required), `alarm_tag` (required), `alarm_description` (required), `severity` (required; critical, high, medium, low), `acknowledged_by` (required)
- **Returns (202):** `status`, `event_id`, every field of the , `stream_entry_id`, `brief_task_id`, `brief_due_in_seconds`, `alarm_id`

#### `POST /events/deviation-flag`

Field technicians flag a physical state that does not match engineering drawings. Freezes the asset's unacknowledged briefs until the flag is resolved, which is due in 24 hours. With a `flag_id` it is safe to send again: the same flag on the same asset is filed once.

- **Who:** Field worker, engineer, reliability, demo
- **Takes:** `asset_id` (required), `description` (required), `affected_topology_path`, `flag_id` (Made by the sender. The same flag sent again is filed once), `flagged_at` (When it was made, if it waited on the phone (ISO 8601))
- **Returns (202):** `status`, `item_id`, `asset_id`, `briefs_frozen`, `stream_entry_id`

#### `POST /events/deviation-flag/{item_id}/photo`

One photo per flag, from the person who raised it. A JPEG, PNG or WebP picture, checked by its bytes and stored without its metadata, such as where it was taken. The same photo sent again is stored once.

- **Who:** Field worker, engineer, reliability, demo
- **Takes:** `file`, `upload_id` (From the upload-link route, in place of `file`), `file_name` (With `upload_id`: the file's name), `content_type` (With `upload_id`: the file's type)
- **Returns (202):** `status`, `item_id`

#### `POST /events/deviation-flag/{item_id}/resolve`

Resolve a deviation flag: confirm it (`promoted`) or dismiss it (`disputed`), unfreeze the asset's briefs, alert their readers' devices, and optionally draft a MoC when a topology change is confirmed.

- **Who:** Engineer, reliability, demo
- **Takes:** `resolution` (required; 'promoted' or 'disputed'), `moc_warranted` (ignored on a dismissal; default False), `notes`
- **Returns:** `status`, `item_id`, `resolution`, `briefs_unfrozen`, `moc_id`

#### `POST /events/plant-state`

Sets or updates the plant operating state for a site. turnaround/shutdown/emergency suppresses all non-critical briefs for that site.

- **Who:** Demo
- **Takes:** `site_id` (required), `state` (required; one of normal, turnaround, shutdown, emergency), `expires_at`
- **Returns (202):** `status`, `site_id`, `site_name`, `state`, `set_by`, `set_at`, `expires_at`

#### `POST /events/tag-out`

Stores that equipment was locked or tagged out, and prepares a brief.

- **Who:** Engineer, reliability, demo
- **Takes:** `event_id`, `source_system` (required; SAP_PM, Maximo, DCS, PTW_system, manual), `site_id` (required), `occurred_at`, `received_at`, `extra` (What the source system sent that Kairos has no field for), `asset_id` (required), `tag_out_reason` (required), `performed_by`, `expected_return_date`
- **Returns (202):** `status`, `event_id`, every field of the , `stream_entry_id`, `brief_task_id`, `brief_due_in_seconds`

#### `POST /events/inspection-complete`

Receives an inspection completion event. Creates a Neo4j knowledge edge if document_id provided, and that document must be an inspection report already in the vault: the edge is compliance evidence, so it cannot point at an id the caller made up. Triggers brief on failed result or non-empty findings. Correlates with other events for the same asset.

- **Who:** Engineer, reliability, demo
- **Takes:** `event_id`, `source_system` (required; SAP_PM, Maximo, DCS, PTW_system, manual), `site_id` (required), `occurred_at`, `received_at`, `extra` (What the source system sent that Kairos has no field for), `asset_id` (required), `inspection_type` (required), `result` (required; passed, failed, conditional), `performed_by`, `findings`, `document_id`, `confidence` (default 1.0; at most 1)
- **Returns (202):** `status`, `event_id`, every field of the , `stream_entry_id`, `edge_id`, `quarantine_item_id`, `brief_task_id`

#### `GET /events/plant-state/{site_id}`

Returns the active plant operating state for the operator dashboard banner.

- **Who:** Anyone signed in
- **Returns:** `site_id`, `site_name`, `state`, `set_by`, `set_at`, `expires_at`

#### `GET /events/`

Returns the paginated event feed used by the operational-events workspace.

- **Who:** Engineer, reliability, compliance, demo
- **Takes:** `event_type`, `priority`, `q` (Matches id, asset, type and the event's text), `occurred_after` (ISO 8601; only events at or after it), `limit` (default 50; at most 200), `offset` (default 0; at most 1e+07)
- **Returns:** `items`, `total`, `limit`, `offset`

#### `GET /events/summary`

Facet counts for the feed's filter tabs and its daily-volume chart, over every visible event.

- **Who:** Engineer, reliability, compliance, demo
- **Takes:** `event_type`, `priority`, `q`, `tz_offset` (The viewer's UTC offset in minutes east (IST is 330), so days are theirs; default 0; at most 840)
- **Returns:** `total`, `by_priority`, `by_type`, `daily`

#### `GET /events/{event_id}`

Returns an operational event with its correlated events, priority, the caller's acknowledgement, the brief it triggered (when the caller may open it) and the people its payload names.

- **Who:** Engineer, reliability, compliance, demo
- **Returns:** every field of the event, `priority`, `site_name`, `correlated_event_ids`, `correlated_events`, `brief_id`, `acknowledged`, `acknowledged_at`, `acknowledged_by`, `can_ack`, `people`

#### `POST /events/{event_id}/ack`

Records cryptographically signed acknowledgment of a proactive brief. Audit trail: what knowledge was available, when delivered, confirmed by whom.

- **Who:** Field worker, engineer, reliability, demo
- **Takes:** `user_id`, `role`, `acknowledged_at`, `signature`, `notes`
- **Returns:** `status`, `event_id`, `user_id`, `repeat`

### Alerts

#### `GET /alerts/key`

The key that ties a browser's subscription to this Kairos.

- **Who:** Anyone signed in
- **Returns:** `key`

#### `POST /alerts/device`

Saves the browser for the signed-in person and, the first time, sends it a notification to show that it works; a browser its push service does not accept is not kept (502). The website calls this on every visit too, so a browser nobody opens for 30 days is dropped. Turning alerts off happens in the browser: its push service then refuses the next one, and we forget it.

- **Who:** Field worker, engineer, reliability, demo
- **Takes:** `endpoint` (required), `p256dh` (required), `auth` (required)
- **Returns:** `new`

### Briefs

#### `GET /briefs/`

Your briefs, plus the ones for your whole site. At most six an hour are delivered to one person; the rest are listed in `suppressed_held`. Permit briefs always come through.

- **Who:** Anyone signed in
- **Takes:** `unacknowledged_only` (default True), `limit` (default 10; at most 50), `offline_copy` (Saved on the device to read without a signal: nobody has seen it, so nothing counts against the hour; default False)
- **Returns:** `briefs`, `total_pending`, `suppressed_count`, `suppressed_held`, `governor_state`, `next_delivery_allowed_at`

#### `GET /briefs/governor/status`

Returns the current EEMUA 191 push governor state for the authenticated user.

- **Who:** Anyone signed in
- **Returns:** `user_id`, `push_count_last_hour`, `ceiling`, `remaining_budget`, `state`

#### `GET /briefs/{brief_id}`

Returns a single brief with full evidence lineage. Enforces recipient ownership, the user's own briefs plus **site-wide** briefs addressed to their site (`site-{site_id}`), which would otherwise be unopenable by anyone.

- **Who:** Anyone signed in
- **Returns:** The brief: every column of `briefs`

#### `POST /briefs/{brief_id}/ack`

Cryptographically logs that the user acknowledged the brief content. For PTW briefs (requires_countersignature=True), `acknowledged_at` is deliberately NOT set here, it is set by POST /briefs/{id}/countersign once a second distinct authority signs, which is the dual sign-off the architecture requires for safety-critical briefs (Flow B).

- **Who:** Field worker, engineer, reliability, demo
- **Returns:** `status`, `brief_id`, `acknowledged_by`, `signature`

#### `POST /briefs/{brief_id}/countersign`

Completes the dual sign-off required for safety-critical (PTW) briefs, architecture Flow B: the issuing engineer acknowledges, a second authority countersigns, and only then is the brief logged as delivered-and-accepted.

- **Who:** Reliability, demo
- **Returns:** `status`, `brief_id`, `acknowledged_by`, `countersigned_by`, `countersigned_at`

#### `POST /briefs/{brief_id}/feedback`

Stores a person's rating of a brief. `incorrect` also puts the brief and the documents it cited in the review queue, one item per brief, for a reviewer to settle.

- **Who:** Field worker, engineer, reliability, demo
- **Takes:** `rating` (required; one of accurate, missing_context, incorrect), `notes`
- **Returns:** `status`, `brief_id`, `rating`, `recheck_item_id`

### Governance

#### `GET /governance/conflicts`

Documents that disagree. The `administrative` track is for small inconsistencies, due in 5 days; the `engineering` track needs a change approval, due in 24 hours on critical equipment.

- **Who:** Engineer, reliability, compliance, demo
- **Takes:** `track` ('administrative' or 'engineering'), `asset_id`, `status` (open, pending_moc, resolved), `include_non_asserting` (Include rows that only record which document mentions what (DOCUMENTED_BY and similar). They are not disagreements; default False), `overdue` (Only undecided conflicts past their SLA deadline; default False), `limit` (default 50; at most 200), `offset` (default 0; at most 1e+07)
- **Returns:** `items`, `total`, `limit`, `offset`

#### `GET /governance/conflicts/{conflict_id}`

Returns full conflict detail including both conflicting sources and blast-radius impact. `still_stated` lists the current documents that still give the value being replaced (`services/old_values.py`). `both_can_stand` says that the two sides name different limits, so a rejected change leaves both in force.

- **Who:** Engineer, reliability, compliance, demo
- **Returns:** `conflict`, `blast_radius`, `still_stated`, `both_can_stand`

#### `POST /governance/conflicts/{conflict_id}/resolve`

Closes a conflict on the administrative track. One on the engineering track is closed by approving its change (MoC), here or from the plant's own system, and can be closed here only once that change was rejected: the old value stands and there is no approval left to wait for. The facts the rejected source states about that parameter are then marked disputed, so they stop counting as verified, unless the two sides name different limits (`both_can_stand`): then neither is touched. Whoever brought in a document that sets the value that would stand cannot do it (403), except in the demo login.

- **Who:** Engineer, reliability, demo
- **Takes:** any JSON object up to 4,000 characters; it is kept in the audit log
- **Returns:** `status`, `conflict_id`

#### `GET /governance/quarantine`

Returns unverified field inputs awaiting review. All quarantine results are clearly labeled as non-canonical. Items with input_type='elicitation_response' include full session_context (questions + answers).

- **Who:** Engineer, reliability, compliance, demo
- **Takes:** `asset_id`, `reviewer_id`, `review_status` (pending, promoted, disputed, archived), `limit` (default 50; at most 200), `offset` (default 0; at most 1e+07)
- **Returns:** `items`, `total`, `limit`, `offset`, `note`, `excluded_test_items`

#### `GET /governance/quarantine/{item_id}/photo`

Open to whoever may read the review queue, like the item the photo belongs to.

- **Who:** Engineer, reliability, compliance, demo
- **Returns:** `signed_url`, `expires_in`

#### `POST /governance/quarantine/{item_id}/promote`

Human authority promotes an unverified field input to the canonical temporal graph. Requires reliability or admin role, matches OPA `promote_quarantine` and the frontend PROMOTE_ROLES. Engineers resolve conflicts/MoC but do not promote quarantine. Whoever uploaded the document of a limit to check cannot promote it (403). Nobody promotes what they sent, or what a document they uploaded says, at levels 1 to 3, nor what they sent as more than a field observation. The demo login is exempt.

- **Who:** Reliability, demo
- **Takes:** `authority_level` (required; 1=Regulatory 2=Engineering 3=OEM 4=Procedure 5=Field; at most 5), `relationship_type` (required; Neo4j relationship type for the promoted edge, e.g. DOCUMENTED_BY), `document_type` (Type of document for the promoted edge: field_observation, inspection_report, procedure, …; default field_observation), `notes`, `rev` (`session_context.rev` of the item as it was shown. A newer one is refused with 409.)
- **Returns:** `status`, `item_id`, `edge_id`, `authority_level`, `conflict_detected`, `conflict_id`, `searchable`

#### `POST /governance/quarantine/{item_id}/dispute`

Flags a quarantine item as disputed with a reason of at most 4,000 characters. Does not delete it.

- **Who:** Reliability, demo
- **Takes:** `reason`
- **Returns:** `status`, `item_id`, `reason`

#### `POST /governance/quarantine/{item_id}/settle-recheck`

The reviewer's answer. Naming a cited document as wrong marks the facts it states about the brief's assets as disputed, so they no longer count as verified; naming none records that the brief was right.

- **Who:** Reliability, demo
- **Takes:** `wrong_document_ids`, `note`, `rev` (`session_context.rev` of the item as it was shown. A newer one is refused with 409.)
- **Returns:** `status`, `item_id`, `facts_disputed`, `limits_kept`

#### `POST /governance/quarantine/{item_id}/request-info`

Asks the person who sent an item for more information. The item stays `pending`. The question waits on their Briefs page (`GET /elicitation/waiting`), and their answer comes back onto the item.

- **Who:** Reliability, demo
- **Takes:** `note` (required)
- **Returns:** `status`, `item_id`

#### `GET /governance/sla-report`

Counts overdue conflicts and quarantine items. A pure read: escalation itself runs on a 15-minute schedule (`workers.sla_escalation`), never on a GET.

- **Who:** Engineer, reliability, demo
- **Returns:** `checked_at`, `escalated`, `overdue_conflicts`, `overdue_conflicts_total`, `overdue_quarantine_items`, `overdue_quarantine_total`

#### `GET /governance/circuit-breaker`

Returns the current Z-score and halted status for every asset class with reviewer corrections in the last 28 days. A halted class keeps new documents out of the graph (they still enter the vault) until its correction rate falls back; the halt lifts on its own.

- **Who:** Engineer, reliability, demo
- **Returns:** `states`, `halted_count`

#### `GET /governance/moc`

Returns Management of Change items, optionally filtered by status.

- **Who:** Engineer, reliability, demo
- **Takes:** `status` (draft, pending_approval, approved, rejected)
- **Returns:** `items`, `total`

#### `POST /governance/moc/webhook`

Receives MoC resolution from the plant's EAM/SAP MoC system. On approval: closes old validity window, promotes new fact to canonical, clears conflict. On rejection: logs outcome and the optional `reason`, puts the conflict back to open.

- **Who:** Signed request
- **Takes:** `moc_id` (required), `status` (required; approved or rejected), `approved_by`, `reason`
- **Returns:** `status`, `moc_id`, `resolution`

#### `GET /governance/moc/{moc_id}`

Return one MoC item enriched with the conflicting sources + blast-radius count from its linked knowledge_conflicts row. The moc_items table stores only the linkage; the parameter/source_a/source_b live on the conflict, so the detail view joins them here.

- **Who:** Engineer, reliability, demo
- **Returns:** `moc_id`, `asset_id`, `conflict_id`, `kind`, `parameter`, `source_a`, `source_b`, `authority_a`, `authority_b`, `blast_document_id`, `blast_radius_count`, `still_stated`, `status`, `created_at`, `draft_content`, `draft`, `draft_generated_at`, `requested_by_me`, `decision`

#### `POST /governance/moc/{moc_id}/approve`

In-app MoC sign-off, engineer/admin authority. Marks the MoC approved, closes the superseded edge's validity window, and resolves the linked engineering-track conflict. Same effect as an approved MoC webhook, human-initiated. The person who asked for the change, or uploaded or promoted any document that sets its value, cannot approve it (403), except in the demo login.

- **Who:** Engineer, demo
- **Takes:** `note`
- **Returns:** `status`, `moc_id`

#### `POST /governance/moc/{moc_id}/reject`

Refuse a change, with a reason: the old value stands. Same effect as a rejection from the plant's MoC system: the MoC is final, and its conflict goes back to open so it can be closed.

- **Who:** Engineer, reliability, demo
- **Takes:** `reason` (required)
- **Returns:** `status`, `moc_id`

#### `POST /governance/moc/{moc_id}/draft`

Draft the cited redline an engineer reviews before approving: for each affected document, where it states the old value, the current and proposed wording, and the reason, citing the MoC's own sources (`services/moc_draft.py`). Stored on the MoC (`draft`), replaced by a later draft, never applied to a document. An approved or rejected MoC is closed, so it is not drafted.

- **Who:** Engineer, reliability, demo
- **Returns:** `moc_id`, `draft`, `draft_generated_at`

#### `GET /governance/blast-radius/{document_id}`

Traverses the graph to identify all downstream facts, procedures, and relationships that derive from the specified document. Used when a document is superseded or disputed.

- **Who:** Engineer, reliability, demo
- **Returns:** `document_id`, `affected_count`, `affected`

#### `GET /governance/validation-corpus/stats`

Return corpus size by entity type and date of last update.

- **Who:** Engineer, reliability, demo
- **Returns:** `total_corpus_size`, `by_entity_type`, `last_updated_at`

#### `POST /governance/model-gate/run`

Admin only. Runs NER accuracy evaluation against the validation corpus on the validation queue. Defaults to the configured NER model when model_name is omitted, so the UI can trigger a run without knowing the model name.

- **Who:** Admin only
- **Takes:** `model_name`
- **Returns:** `task_id`, `model_name`, `status`

#### `GET /governance/model-gate/history`

The last 20 model gate runs from audit_log, the count of every run, and whether a failed run is enforced.

- **Who:** Engineer, reliability, demo
- **Returns:** `items`, `total`, `enforced`

#### `GET /governance/push-volume-gate`

Has any person received more than six briefs in an hour lately? A report only: it never stops a brief.

- **Who:** Engineer, reliability, demo
- **Takes:** `days` (default 30; at most 90)
- **Returns:** `window_days`, `ceiling_per_operator_per_hour`, `peak_per_operator_per_hour`, `breach_count`, `breaches`, `operators`, `operator_count`, `briefs_delivered`, `exempt_briefs`, `within_eemua_norms`, `current_phase`, `enforcement`

#### `GET /governance/timestamp-drift`

Clock drift between source systems reporting the *same* correlated event.

- **Who:** Engineer, reliability, demo
- **Takes:** `limit` (default 50; at most 200)
- **Returns:** `compound_events_checked`, `drift_detected_count`, `tolerance_minutes`, `enforcement`, `items`

### Compliance

#### `GET /compliance/gaps`

Detects findings per (clause × applicable asset): `gap` when no document of the evidence type the clause requires is linked to the asset, `unverified_evidence` when one exists but no human has verified the edge.

- **Who:** Engineer, reliability, compliance, demo
- **Takes:** `framework` (Regulatory framework: PNGRB_2023, ISO_45001, etc.), `asset_id`, `site_id`, `severity` (one of critical, major, minor), `status` (one of gap, unverified_evidence), `limit` (default 100; at most 500), `offset` (default 0; at most 1e+07)
- **Returns:** `items`, `total`, `gap_total`, `unverified_total`, `limit`, `offset`, `framework`, `last_scan`, `excluded_test_assets`

#### `GET /compliance/dashboard`

Aggregated compliance gap counts by severity, framework, and equipment class. Designed for Quality Managers and Compliance Officers.

- **Who:** Engineer, reliability, compliance, demo
- **Takes:** `site_id`
- **Returns:** `site_id`, `total_gaps`, `total_unverified_evidence`, `by_framework`, `by_asset_class`, `last_updated`, `excluded_test_assets`

#### `GET /compliance/audit-pack`

Assembles evidence package per regulatory clause. A clause is ready for sign-off only when every applicable asset has verified evidence of the required type and not all of it is below confidence 0.7; anything else requires human review. Human sign-off is mandatory: this is audit-preparation acceleration, not automated compliance.

- **Who:** Engineer, reliability, compliance, demo
- **Takes:** `framework` (required; Target regulatory framework, e.g. PNGRB_2023), `clauses` (Specific clause IDs; omit for all clauses in framework)
- **Returns:** `framework`, `clauses`, `total_clauses`, `total_evidence_docs`, `human_review_required`, `note`, `status`, `excluded_test_assets`

#### `GET /compliance/frameworks`

Returns frameworks present in the Neo4j knowledge graph (i.e. already seeded).

- **Who:** Engineer, reliability, compliance, demo
- **Returns:** `configured_frameworks`, `available_frameworks`

### Elicitation

#### `POST /elicitation/trigger`

Starts a short interview about a finished job, if the job was unusual: a rare failure, a repair slower than nine in ten of its kind, or one the technician marked as new.

- **Who:** Engineer, reliability, demo
- **Takes:** `work_order_id` (required), `asset_id` (required), `failure_code` (required), `equipment_class` (required), `resolution_time_hours` (default 0.0; at most 100000), `novel_troubleshooting` (default False), `triggered_by`
- **Returns:** `triggered`, `workflow_id`, `reasons`, `message`

#### `GET /elicitation/waiting`

What the caller still has to answer: interviews about their own jobs (or their site's, when the job named no technician), and questions a reviewer asked about something they sent.

- **Who:** Anyone signed in
- **Returns:** `interviews`, `info_requests`

#### `POST /elicitation/info-requests/{item_id}/answer`

Only the person who sent the item may answer. The answer is kept on the item, which stays in review.

- **Who:** Field worker, engineer, reliability, demo
- **Takes:** `answer` (required)
- **Returns:** `status`, `item_id`

#### `GET /elicitation/{work_order_id}/questions`

The questions for a job. `status` is `pending` while they are still being written.

- **Who:** Anyone signed in
- **Returns:** `session_id`, `work_order_id`, `asset_id`, `status`, `questions`, `created_at`

#### `POST /elicitation/{work_order_id}/responses`

Sends the answers to review. `submission_id` makes a retry safe: the same one is stored once.

- **Who:** Field worker, engineer, reliability, demo
- **Takes:** `responses` (required; a list, each with `answer` (required), `question`, `question_index`), `submitted_by`, `submission_id`
- **Returns:** `status`, `item_id`

#### `GET /elicitation/{work_order_id}/voice`

The asset a voice note on `work_order_id` would be filed against, by the same resolution the upload uses, so the page can say a tag is unknown before anyone records.

- **Who:** Anyone signed in
- **Returns:** `work_order_id`, `asset_id`

#### `POST /elicitation/upload-link`

PUT the audio to `url` with `headers`, then call `/elicitation/{work_order_id}/voice` with `upload_id` in place of `file`.

- **Who:** Field worker, engineer, reliability, demo
- **Takes:** `size` (required; The file's size in bytes. The link takes a file of this size and no other)
- **Returns:** `upload_id`, `url`, `headers`

#### `POST /elicitation/{work_order_id}/voice`

Stores a voice note, turns it into text in the background and sends the text to review. The work order or tag must be one Kairos knows.

- **Who:** Field worker, engineer, reliability, demo
- **Takes:** `submitted_by`, `recorded_at` (When it was recorded, if it waited on the phone (ISO 8601)), `device_transcript` (A draft of the text the phone wrote itself. Used only if the transcription here fails for good), `file`, `upload_id` (From the upload-link route, in place of `file`), `file_name` (With `upload_id`: the file's name), `content_type` (With `upload_id`: the file's type)
- **Returns (202):** `status`, `work_order_id`, `task_id`, `storage_path`, `sha256`, `message`, `item_id`

#### `POST /elicitation/offboarding`

Plans a series of interviews for someone who is leaving, about the equipment they worked on most.

- **Who:** Engineer
- **Takes:** `personnel_id` (required), `personnel_email` (required), `retirement_date` (required), `session_interval_days` (default 12; at most 90)
- **Returns (201):** `session_id`, `personnel_id`, `total_sessions`, `items`

#### `GET /elicitation/offboarding`

Interview programmes. Staff see those of their own plant; anyone else sees only their own.

- **Who:** Anyone signed in
- **Returns:** `items`, `total`

#### `GET /elicitation/offboarding/{session_id}`

One programme and its sessions. Open to staff and to the person it is about.

- **Who:** Anyone signed in
- **Returns:** every field of the session, `session_items`

#### `GET /elicitation/offboarding/{session_id}/questions`

The questions of every session in a programme.

- **Who:** Anyone signed in
- **Returns:** `session_id`, `total_items`, `items_ready`, `items`

#### `POST /elicitation/offboarding/{session_id}/responses`

Sends the answers of one session to review. Open to staff and to the person the programme is about.

- **Who:** Field worker, engineer, reliability, demo
- **Takes:** `item_id` (required), `responses` (required; a list, each with `question_index` (required), `answer` (required)), `submitted_by`
- **Returns:** `quarantine_item_id`, `session_id`, `item_id`, `programme_completed`

### Annotations

#### `POST /annotations/`

Records an operator correction on a low-confidence NER extraction. If is_correct=False, locates the matching quarantine item and lowers its confidence by 0.1. Every correction feeds the facility-specific NER training corpus.

- **Who:** Field worker, engineer, reliability, demo
- **Takes:** `document_id` (required), `entity_text` (required), `entity_type` (required), `corrected_type`, `is_correct` (required), `span_start`, `span_end`
- **Returns (201):** `annotation_id`, `document_id`, `is_correct`, `quarantine_confidence_updated`

#### `GET /annotations/`

Returns all NER annotations for a document, ordered by creation time.

- **Who:** Anyone signed in
- **Takes:** `document_id` (required; Document ID to fetch annotations for), `limit` (default 100; at most 500), `offset` (default 0; at most 1e+07)
- **Returns:** `items`, `total`, `document_id`, `limit`, `offset`

#### `GET /annotations/stats`

Returns aggregate annotation counts for the model health dashboard. top_corrected_entity_types shows which entity types operators correct most often.

- **Who:** Anyone signed in
- **Returns:** `total`, `corrections_this_week`, `top_corrected_entity_types`

### Audit Log

#### `GET /audit-log/`

Returns immutable audit trail entries for the evidence lineage panel. Ordered chronologically descending (most recent first). `total` counts every matching entry, and an offset past the end is an empty page with that total, not an error.

- **Who:** Engineer, reliability, compliance, demo
- **Takes:** `entity_type` (asset, document, brief, conflict, quarantine_item, query), `entity_id` (ID of the specific entity), `action` (Filter by action type), `performed_by` (Filter by user ID), `limit` (default 50; at most 200), `offset` (default 0; at most 1e+07)
- **Returns:** `items`, `total`, `limit`, `offset`

#### `GET /audit-log/summary`

Counts per entity type over every visible entry (under the entity id filter, when given), so the page's type tabs count the whole log rather than the page it has loaded.

- **Who:** Engineer, reliability, compliance, demo
- **Takes:** `entity_id`
- **Returns:** `total`, `by_entity_type`

#### `POST /audit-log/export`

The audit log, newest first, with names and ID numbers masked the same way throughout the file. The person who acted stays as a user id.

- **Who:** Engineer, reliability, compliance, demo
- **Takes:** `entity_type`, `entity_id`
- **Returns:** `items`, `total`, `exported`, `truncated`, `pii_counts`, `note`

<!-- endpoints end -->

## Plant data connector (port 8090)

A separate Go service between Kairos and the plant's systems. It is not open to the internet. Every route but `/health` needs the header `X-Connector-Secret`.

| Route | Does |
|---|---|
| `GET /health` | Answers when the service is up |
| `GET /ot/query?tag=&from=&to=` | Sensor readings for a tag. Kairos does not store them. `mock: true` marks made-up readings, sent while no historian is set up |
| `GET /ot/connectors` | Which historians are supported and set up |
| `POST /eam/sync` | Registers the plant's asset list. Uses `fixtures/sample_assets.json` while `EAM_ODS_ENDPOINT` is blank |
| `POST /eam/work-order` | Passes a work order on to `POST /events/work-order` |
