# Databases

What each store holds, and the rules for writing to it. Types and defaults are in [`db/schema.sql`](../db/schema.sql), and the graph's constraints and indexes in [`db/neo4j/init_schema.cypher`](../db/neo4j/init_schema.cypher).

| Store | Holds | Where it runs |
|---|---|---|
| Neo4j | The knowledge graph: equipment, documents, people, events and the facts that link them | Neo4j Aura |
| Aurora DSQL | The tables | AWS, Mumbai. See [Aurora DSQL](#aurora-dsql) |
| Amazon S3 | The original files | AWS, Mumbai. See [Files on S3](#files-on-s3) |
| Amazon Cognito | The people who can sign in | AWS, Mumbai. See [Sign-in on Cognito](#sign-in-on-cognito) |
| Qdrant | Document text as vectors, to search by meaning | Qdrant Cloud |
| Elasticsearch | Document text, to search by exact words | A container |
| Redis | Queues, counters and short locks | A container in development, Redis Cloud live |

**The cloud stores hold the real data and have no backup.** Never write to them by hand or from a test. Connection settings are in `.env.example`, and [INFRA.md](./INFRA.md) says how to run local copies.

## Neo4j

| Node | Key | What it is | Other properties |
|---|---|---|---|
| `Asset` | `asset_id` | A piece of equipment | `tag_number`, `name`, `equipment_class`, `criticality`, `site_id`, `facility_id`, `eam_source`, `status` |
| `Document` | `document_id` | A stored document | `document_type`, `authority_level` |
| `Event` | `event_id` | A work order, alarm, permit or similar | `event_type`, `occurred_at`, `asset_id` |
| `Person` | `person_id` | A named person | `name` |
| `Organisation` | `org_id` | A company or body | `name` |
| `Concept` | `concept_id` | A finding, a drawing element (`<document>:<element>`), a limit (`LIMIT-MAX_OPERATING_PRESSURE`, `type: 'Limit'`), or a regulation clause (`type: 'Regulation'`) | For a clause, see below |

There are three kinds of link:

- `PARENT_OF` joins equipment to its parts.
- `OCCURRED_ON` joins equipment to an event.
- `KNOWLEDGE_EDGE` is a fact. What kind of fact is in its `relationship_type`, for example `DOCUMENTED_BY` or `INSPECTION_RECORD`.

### Every fact carries six properties

| Property | Meaning |
|---|---|
| `valid_from` | When it became true |
| `valid_to` | When it stopped. A fact that still holds has the far date `9999-12-31`, never null |
| `authority_level` | 1 (law) to 5 (field note). Lower wins |
| `document_id` | The document that says so |
| `confidence` | 0 to 1. Below 0.7 a fact goes to review, not into the graph |
| `verification_status` | `unverified`, `verified`, `disputed`, or `superseded` once closed |

Neo4j drops a property that is null without saying so, and the fact then disappears from dated queries. So:

- Write through `GraphService` (`backend/api/services/graph.py`), which sets all six. No Cypher in a router.
- Use `MERGE` on the id, so a retry never makes a second copy.
- Never delete a fact. Close it with `close_validity_window`, which sets `valid_to`.
- A query about the present keeps facts whose `valid_to` is in the future. One about a past date also needs `valid_from` on or before it. Filter on `authority_level` before walking further.
- A fact that puts a part on a drawing (`CONTAINS_TOPOLOGY_ELEMENT`) keeps `was_verified` once an engineer has confirmed it, also when it is rejected later.

### Limits

A limit is a `KNOWLEDGE_EDGE` from the equipment to the `Concept` of that limit, and its `relationship_type` is the limit (`MAX_OPERATING_PRESSURE`, `STROKE_TEST_INTERVAL`). It never points at the document, or it would count as one more document linked to the equipment. `document_id` still says who gives it. [How limits are read and compared](./BACKEND.md#limits-and-conflicts).

| Property, beside the six | Meaning |
|---|---|
| `value` | As printed, for example `16.2 bar`. Only limits have one |
| `quote` | The sentence it came from |
| `restated` | True when the document repeats a limit and does not set it, such as an inspection report |

### Regulation clauses

`scripts/seed_regulations.py` loads twelve: eight from the Indian refinery safety regulations of 2023 (PNGRB) and four from ISO 45001. Read the clause in its source before adding one, and name the page in `source`.

| Property | Meaning |
|---|---|
| `framework` | With underscores, for example `PNGRB_2023` |
| `clause_id`, `requirement_text` | The number and the text of the clause |
| `applies_to_equipment_class` | Which equipment it is for. Part of a name is enough: `pump` covers `rotating_centrifugal_pump`. Null means all |
| `requires_document_type` | The documents that satisfy it. Null means any |
| `applies_to_sites`, `source` | The plants it covers (null: all but public records), and where its text was read |
| `authority_level` | Sets how serious a gap is: 1 is critical, 2 major, the rest minor |

`requires_document_type` lists the documents that satisfy it; a gap means the equipment has none of them. The values must match the `document_type` given at upload, or the gap can never close.

### Aura

The database is named after the instance, not `neo4j`. Always open a session with `database=settings.NEO4J_DATABASE`.

## The tables

- **Only the API and the workers reach them.** A person's login opens nothing but the API.
- **Documents are never changed or deleted.** A new version is a new row, linked by `version_chain`, and the old one is marked `superseded`. The files are in a private bucket, opened through short-lived links.
- **Unknown equipment is `NULL`**, never an empty string.
- **The audit log's time column is `timestamp`**, not `created_at`.
- **An event's priority is in its `payload`**, not a column, and can be missing. The API then says `normal`.
- **A new kind of review item** needs the `input_type` check in the schema changed first.
- The client blocks, so call it inside `asyncio.to_thread`.

### Every table

**`assets`**: The equipment register. `identity_confirmed` turns true when a person confirms it.
`asset_id` (key), `tag_number`, `name`, `equipment_class`, `criticality` (safety_critical, critical, non_critical), `site_id`, `facility_id`, `parent_asset_id`, `eam_source`, `identity_confirmed`, `identity_confirmed_by`, `identity_confirmed_at`, `status` (active, decommissioned, under_review), `created_at`, `updated_at`

**`asset_alias_map`**: Other names for a tag. Only a `confirmed` one is used to look up equipment. Registering equipment files the plant's own spelling here, confirmed by whoever registered it, when its signs cannot be in an id: "P-101 A/B" gets the id `P-101_A_B` and is still found as "P-101 A/B" (`services/asset_register.py`). A name can mean one asset only, so a second plant's same tag is stored and the reply says that the name was taken. At that plant its own `tag_number` is used instead ([rule](./BACKEND.md#briefs)).
`id` (key), `canonical_asset_id`, `alias`, `alias_source`, `confidence`, `confirmed`, `confirmed_by`, `created_at`

**`documents`**: One row per stored file. `sha256_hash` stops a second copy, `version_chain` points at the document that replaced this one, `occurred_at` is the document's own date, and `access_tags` holds its site: that of the equipment it was filed for, else the uploader's. When it has none, the site of its linked equipment counts, if that is one site.
`document_id` (key), `sha256_hash`, `file_name`, `file_size_bytes`, `mime_type`, `document_type`, `authority_level`, `source_system`, `vault_url`, `status` (active, superseded, archived, disputed), `version_chain`, `occurred_at`, `ingested_at`, `ingested_by`, `access_tags`

**`document_asset_links`**: Which documents are about which equipment.
`id` (key), `document_id`, `asset_id`, `linked_at`

**`extraction_jobs`**: How far processing got. One row per run; a run again makes a new row.
`job_id` (key), `document_id`, `pipeline_stage`, `progress_pct`, `ocr_confidence`, `entity_count`, `graph_edges`, `review_pending`, `error`, `timestamp_drift_detected`, `started_at`, `completed_at`, `created_at`

**`operational_events`**: Work orders, permits, alarms and other events. `compound_event_id` joins events about one asset at nearly the same time, and `event_subtype` is `recurring` for a repeated failure.
`event_id` (key), `event_type`, `source_system`, `site_id`, `asset_id`, `payload`, `occurred_at`, `received_at`, `redis_stream_id`, `compound_event_id`, `event_subtype`

**`briefs`**: The briefs people receive. `recipient_user_id` is a person, or `site-<site>` for everyone there. `delivery_frozen` is set by a deviation flag.
`brief_id` (key), `trigger_event_id`, `trigger_event_type`, `asset_id`, `recipient_user_id`, `priority`, `headline`, `body`, `action_items`, `warnings`, `quarantine_flags`, `sources`, `confidence`, `work_order_id`, `ptw_id`, `delivery_frozen`, `requires_countersignature`, `delivered_at`, `acknowledged_at`, `acknowledged_by`, `countersigned_by`, `countersigned_at`, `created_at`

**`brief_feedback`**: What people said about a brief.
`id` (key), `brief_id`, `rating` (accurate, missing_context, incorrect), `notes`, `submitted_by`, `submitted_at`

**`knowledge_conflicts`**: Two documents that disagree. `source_a` holds the value in force and `source_b` the change: each with its fact (`edge_id`), document, value and sentence. The `conflict_id` is made from both facts, so filing it again finds the first.
`conflict_id` (key), `track` (administrative, engineering), `asset_id`, `parameter`, `source_a`, `source_b`, `authority_a`, `authority_b`, `severity`, `status` (open, pending_moc, resolved), `sla_deadline`, `escalated_at`, `escalated_to`, `resolved_by`, `resolved_at`, `created_at`

**`quarantine_items`**: Everything waiting for a person. `asset_id` is null when the equipment is unknown. Due in 5 days unless `sla_due_at` says otherwise. An item without equipment keeps its site in `session_context.site_id`.
`item_id` (key), `asset_id`, `content`, `input_type` (field_observation, voice_note, elicitation_response, deviation_flag, offboarding_response), `submitted_by`, `submitted_at`, `reviewer_id`, `review_status` (pending, promoted, disputed, archived), `reviewed_at`, `work_order_id`, `session_context`, `sla_due_at`, `escalated_at`

**`moc_items`**: Changes waiting for approval. `draft` is the proposed wording. For a document to be replaced, `conflicting_sources` also holds a mark of the limits and conflicts it was asked for (`limits`): once they change, the approval is spent.
`moc_id` (key), `conflict_id`, `asset_id`, `description`, `conflicting_sources`, `blast_radius`, `status` (draft, pending_approval, approved, rejected), `approved_by`, `approved_at`, `webhook_received_at`, `created_at`, `draft`, `draft_generated_at`, `draft_generated_by`

**`audit_log`**: Who did what. Rows are only ever added.
`id` (key), `action`, `entity_type`, `entity_id`, `performed_by`, `details`, `timestamp`

**`elicitation_sessions`**: Interviews after a job.
`session_id` (key), `work_order_id`, `asset_id`, `questions`, `status` (pending, questions_ready, completed), `triggered_by`, `created_at`, `updated_at`

**`ner_annotations`**: Corrections to what the AI found in a document.
`id` (key), `document_id`, `entity_text`, `entity_type`, `corrected_type`, `is_correct`, `span_start`, `span_end`, `annotated_by`, `created_at`

**`extraction_overrides`**: A count of corrections by kind of equipment, for the circuit breaker.
`id` (key), `asset_class`, `document_id`, `override_type` (manual_correction, quarantine_rejection, annotation_correction), `created_at`

**`plant_operating_states`**: The state of each site. The newest row counts, until `expires_at`.
`id` (key), `site_id`, `state` (normal, turnaround, shutdown, emergency), `set_by`, `set_at`, `expires_at`

**`validation_corpus`**: Confirmed examples that the model check is scored against.
`id` (key), `document_id`, `entity_text`, `entity_type`, `span_start`, `span_end`, `authority` (human_promotion, annotation_correction), `promoted_by`, `created_at`

**`offboarding_sessions`**: Interview programmes for people who are leaving.
`id` (key), `personnel_id`, `personnel_email`, `retirement_date`, `total_sessions`, `session_interval_days`, `status` (scheduled, in_progress, completed, cancelled), `created_by`, `created_at`

**`offboarding_session_items`**: The sessions in a programme.
`id` (key), `session_id`, `session_number`, `equipment_family`, `focus_failure_modes`, `status` (pending, questions_ready, completed), `questions`, `scheduled_for`, `completed_at`

### Changing the schema

1. Write the change in `db/migrations/`, safe to run twice.
2. Get the owner's yes, then apply it to the live project.
3. Fold it into `db/schema.sql`, and run `make init-dsql` for a new table. DSQL takes one schema change at a time.

`020` in `db/migrations/` has not been applied ([status.md](./status.md#open-work)).

### Files on S3

The original files are on S3. [`tools/vault_bucket.sh`](../tools/vault_bucket.sh) makes the bucket and the access to it.

- **`S3_VAULT_HOST`** is the bucket's address. `db.vault` in the code is that bucket (`api/s3_storage.py`).
- **A file is written once.** Kairos sends every file with `If-None-Match: *`, so S3 refuses a second write to the same path. The bucket itself has no such rule: another program with the same access could write over a file. The bucket also keeps old versions, so a deleted file can be brought back, and the API and the workers are not allowed to erase a version.
- **Private.** Public access is blocked and plain HTTP is refused. No key is stored: Lambda and the server sign in with their AWS role. A browser gets a link that lasts an hour to read a file, or two hours to send one, good for a single file of the size it was asked for.
- **`uploads/`** holds big files on their way in. What is left there goes after a day.
- **`vault_url`** says where a file is, as `s3://` and its path in the bucket.
- **Not locked.** S3 can also make files impossible to delete, even by the account's owner. That cannot be undone, so it waits for the owner ([status.md](./status.md#open-work)).
- **Keep the switched-off CloudFront distribution and its empty firewall list.** They serve nothing, but the free plan that pays for this storage hangs on them ([DEPLOY.md](./DEPLOY.md#aws)).

### Aurora DSQL

- **`DSQL_ENDPOINT`** is the cluster's address. A development machine uses the same tables as the live site, as `DSQL_USER=admin` with your own AWS sign-in ([INFRA.md](./INFRA.md#start)).
- **How.** The code asks with PostgREST's query builder (`db.table(...)`). `api/dsql.py` runs each question as one SQL statement, with PostgREST's answers and error codes and a limit of 1,000 rows a page.
- **A call it does not know is refused** with `KAIROS_UNSUPPORTED`, never guessed. If you use a new client feature (a join inside `select`, text search, `head=True`), add it there and to `tests/test_dsql.py`. Two filters are ours, `asset_elsewhere` and `document_elsewhere`: the equipment or document a column names belongs to another plant.
- **Two people changing one row** at the same moment: DSQL refuses the second, and the layer runs it again, up to 6 times. A save that was cut off midway is not repeated, because it may have gone through.
- **No stored password.** Lambda and the server sign in with their AWS role (`dsql:DbConnect`), as the database login `kairos`. It can read and add rows anywhere, change anything but the audit log, and delete only a rejected equipment alias. Your own AWS sign-in connects as `admin` (`DSQL_USER=admin`), which the scripts that load, reset or purge data need.
- **The tables and the `kairos` login** come from `make init-dsql`. It reads `db/schema.sql` and rewrites what DSQL does not have: lists become JSON, and indexes are built in the background. A program started before a new column was added has to be restarted to see it.

### Sign-in on Cognito

[`tools/user_pool.sh`](../tools/user_pool.sh) makes the user pool and the access to it.

- **`COGNITO_USER_POOL_ID` and `COGNITO_CLIENT_ID`** name the pool and the API's client in it. `db.auth` in the code is `api/cognito.py`.
- **A person's name in the pool is their Kairos id,** the one that briefs and the audit log store. They sign in with their email.
- **Role and site** are the fields `custom:role` and `custom:site_id`. The API reads them from the pool, not from the token, so a change counts within a minute. Nobody can change their own.
- **The website never gets Cognito's access token.** With it, a visitor could change the public demo account's password or delete the account. It gets the ID token, which is good for an hour and only for this API, and a refresh token that only the API can use, because it needs the client's secret. The API reads that secret from Cognito; it is stored nowhere else.
- **Wrong passwords.** Cognito locks an account for everyone after about five, for up to 15 minutes, wherever they came from, and this cannot be switched off. The
  demo password is public, so the API compares it itself (`NEXT_PUBLIC_DEMO_PASSWORD`) and never passes a wrong one on. For everyone else see [Accepted risks](./status.md#accepted-risks).
- **Signing out** ends that sign-in and no other. The API remembers it in Redis until the token would have expired. It tries three times, and answers 503 when it cannot save it. While Redis does not answer, a signed-out token works until it expires, an hour at most.
- **A sign-in lasts 30 days** at most, then the person signs in again.
- **Nobody can sign up or ask for a reset by email.** An administrator adds a person or sets a password. `NEW_UUID` is any new one, in small letters:

```bash
aws cognito-idp admin-create-user --user-pool-id POOL --username NEW_UUID --message-action SUPPRESS --user-attributes \
  Name=email,Value=EMAIL Name=email_verified,Value=true Name=name,Value="NAME" Name=custom:role,Value=engineer Name=custom:site_id,Value=SITE_001
aws cognito-idp admin-set-user-password --user-pool-id POOL --username NEW_UUID --permanent --password PASSWORD
```

## Search stores

| Store | Name | Holds |
|---|---|---|
| Qdrant | `kairos_documents` | Pieces of about 400 words, each with a 1,024-number vector from Jina |
| Elasticsearch | `kairos_documents` | The full text of each document |
| Elasticsearch | `kairos_assets` | Tag, name and class of each piece of equipment |

- Each piece in Qdrant carries `document_id`, `asset_id`, `chunk_index`, `authority_level`, `is_quarantine`, `status` and `text`. Vectors are compared by cosine.
- Each document in Elasticsearch carries `document_id`, `asset_id`, `title`, `content`, `document_type`, `authority_level`, `status` and `ingested_at`.
- The showcase plant has its own copies, named with `_demo` at the end. Only `scripts/load_showcase.py` creates the Qdrant one. Public records of real plants have theirs, ending in `_public`, created by `scripts/load_real_site.py`.
- Both stores keep each document's `status`, so search can leave out replaced ones without asking the tables.
- Qdrant Cloud refuses a filter on a field with no index. Add new ones to `backend/scripts/init_qdrant.py`.

How the results are combined is in [BACKEND.md](./BACKEND.md#search).

## Redis

| Key | What it does | Lasts |
|---|---|---|
| `kairos:governor:{user}:pushes` | Counts briefs sent to a person, at most 6 an hour | 1 hour |
| `kairos:dedup:{event type}:{id}` | Drops a repeated event | 10 minutes |
| `kairos:brief_pending:…` | Remembers the brief waiting for late data, so a new report replaces it | The wait, plus a minute |
| `kairos:login_fail:…` | Counts failed logins | 15 minutes |
| `kairos:push:devices` | The browsers that switched alerts on, and whose they are | 30 days without a visit, or until it refuses an alert |
| `kairos:push:sent:{brief}` | One alert per brief | A day |
| `kairos:push:demo_hour:{hour}` | The demo account's brief alerts this hour | An hour |
| `kairos:demo_cap:…`, `kairos:demo_budget:…` | Limits what demo visitors can do | An hour or a day |
| `kairos:events:…` | A short trace of events. Nothing reads it | The last 1,000 |

The traces are `work_orders`, `ptw`, `shift_handover`, `alarms`, `briefs`, `tag_out` and `inspections`. An event's `redis_stream_id` is its place in one.

The dedup key is set only after an event is stored, so one that failed can be sent again.

Background jobs wait in database 1 locally; Redis Cloud's free plan has a single database, so live everything shares it. The queues and what runs in them are in [BACKEND.md](./BACKEND.md).

## What an upload writes, in order

1. The file, then its row in `documents`. The same file twice gives the first one back, matched by its SHA-256.
2. A row in `extraction_jobs`, which tracks the rest.
3. The document's node and its facts in Neo4j. Uncertain ones go to `quarantine_items`.
4. Vectors in Qdrant, text in Elasticsearch.
5. The job is marked `complete`.
