# Backend

How the Python and Go services are put together, where each job lives, and the rules that are easy to break. Every endpoint is in [API.md](./API.md), every table in
[DATABASE.md](./DATABASE.md), every setting with its meaning in [`.env.example`](../.env.example), and how to run it all in [INFRA.md](./INFRA.md).

## The parts

| Process | Code | Does |
|---|---|---|
| API | `backend/api` | FastAPI. Answers every request from the website |
| Ingestion worker | `backend/workers/temporal_worker.py` | Reads uploaded documents, step by step |
| Interview worker | `backend/workers/elicitation_worker.py` | Writes interview questions and files the answers |
| Background worker | `backend/workers/celery_app.py` | Briefs, voice notes, checks on past repairs, scheduled jobs |
| Plant connector | `backend/connectors` | Go. Reads sensor history and the asset list from the plant's systems |

The four Python processes run from one image.

## A request, from outside in

1. **CORS**, so that even an error reaches the browser.
2. **Errors** (`middleware/errors.py`): an unhandled error becomes a logged `500`.
3. **Rate limit** (`middleware/ratelimit.py`): per address. Lets requests through when Redis is down.
4. **Permission** (`middleware/opa.py`): asks OPA about every write and every sensitive read. Refuses when OPA is down.
5. **Two fences on every route** (`dependencies.py`): `demo_write_fence` and `showcase_read_fence` keep the public demo and the real plant apart.
6. **The route** in `routers/`: checks the role and site, calls a service, returns.

Code that checks a path reads `request.scope["path"]`, never `request.url.path`. The second is rebuilt from the `Host` header, so a caller can change it.

### Who is calling

`dependencies.resolve_token` is the only place a token is checked. It asks Cognito, remembers the answer for a minute, and takes the role and site from fields that users cannot edit ([DATABASE.md](./DATABASE.md#sign-in-on-cognito)).
Never decode a token by hand. Read the header with `bearer_token`.

Use these in a route:

| Helper | For |
|---|---|
| `CurrentUserDep` | Who is signed in |
| `Depends(require_role("engineer", "admin"))` | Limit a route to some roles |
| `site_scope(user, requested)` | Which site the caller may see |
| `tenant.scope(...)`, `tenant.guard_*(...)` | Keep showcase rows and public records out of a read, a demo write on showcase rows, and every write off a public record |
| `Neo4jDep`, `QdrantDep`, `ElasticsearchDep`, `RedisDep`, `DbDep`, `TemporalDep` | The shared store connections |

The database client sees every row. So a route that forgets `site_scope` or `tenant.scope` shows everything.

Three checks run before every route (`create_app`). `storable_text` refuses text or a number that no table can hold and a request nested more than 20 levels deep with a `422`, before anything is written. `demo_write_fence` keeps the demo login's writes on the showcase. `site_fence` answers `404` when the address names a document, conflict, change or review item of another plant, for a read and for a write. Those records have no site of their own: theirs is the site of their equipment, or else of their document. A route that takes such an id in its body or query calls `same_plant` itself. An interview programme belongs to the site of whoever started it, or else to where the person worked. A list of them goes through `tenant.pin_records`, which asks the same in the database.

`api/cloud.py` is the one client for AWS: `db.table(...)` asks Aurora DSQL, `db.vault` is the files on S3 and `db.auth` is Cognito ([DATABASE.md](./DATABASE.md#aurora-dsql)). A program outside a route gets one with `connect()`.

Workers and the connector call the API with `INTERNAL_API_KEY` as their token. It counts as an admin and is checked without asking anyone.

### What each role may do

The policy is [`infra/policies/kairos.rego`](../infra/policies/kairos.rego). An action not listed as sensitive is open to every role, except that compliance cannot write.

| Role | Sensitive actions it has |
|---|---|
| `field_worker` | Search, read and acknowledge briefs |
| `engineer` | The above, investigations, upload documents, send events, change assets, settle ordinary conflicts, read assets, documents, events, governance, compliance and the audit log |
| `reliability` | As an engineer, without changing assets. Also promotes from quarantine and countersigns permits |
| `compliance` | Reads only: search, documents, events, compliance, open conflicts and quarantine, the audit log |
| `demo` | Reads all an admin reads. Writes only on the routes in `tenant.DEMO_WRITE_ALLOWED`, and only on showcase rows |
| `admin` | Everything |

Engineers cannot promote or countersign on purpose: the second signature must come from someone else. A role that can open a page must be able to call its API, so keep the policy in step with `frontend/src/components/use-role.ts`.
`tools/verify_authz_policy.sh` checks the policy. To check that it is really asked, call the live API as a limited role and expect a `403`.

Three reads stay open to everyone: the state of the plant (a field worker must see a shutdown), sign-in, and health. The change-approval webhook skips the policy because it proves itself with its own signature.

## Services

All logic is in `backend/api/services`. Each file opens with what it is for; this is the index.

| Area | Files |
|---|---|
| Finding | `search_service` (joins the three searches), `search_engine` (Elasticsearch), `vector_store` (Qdrant), `graph` (Neo4j) |
| Answering | `llm` (answers and the safety check), `model_providers` (which models, in what order), `rca_agent`, `moc_draft` |
| Reading documents | `ocr`, `ocr_gate`, `ner` (the model looks for names and tags in the first 2,000 characters, and the document page says "read in part" when there is more; equipment on the register is looked for in the whole text, and search covers all of it), `tags` (what a tag looks like, for every reader), `pid` (drawings), `topology` (checked drawings), `limits` (the limits a document sets), `forms`, `whisper` (speech), `email_archive` (attachments), `uploads` |
| Events and briefs | `event_bus` (duplicates, hourly limit), `brief_engine`, `timeline`, `push` (alerts on a device), `interviews` (which finished jobs are worth asking about) |
| Review | `brief_recheck` (a brief reported as wrong), `info_requests` (questions to the person who sent something), `field_notes` (approved notes in search), `conflicts` (compares limits, files a conflict and opens its change), `review_items` (two people can write to one item at once) |
| Governance | `compliance`, `sla_service`, `circuit_breaker`, `supply_chain`, `timestamp_alignment` |
| Plant overview | `coverage`, `ot_coverage`, `ot_readings` (sensor readings around a failure), `cross_site` |
| Shared | `tenant` (showcase plant, public records of real plants), `corpus` (hides test data), `identity`, `pii`, `http`, `metrics`, `login_throttle`, `image_utils` |

### Search

With an asset, the graph is read first to find every linked document. Then Elasticsearch and Qdrant run together. Results are merged by rank (a document found twice moves up) and sorted by authority first: a
regulation stays above a shift note. Replaced documents are left out unless the caller gives a past date (`as_of`).

- **Merging by rank:** each document scores `1 / (60 + rank)` per search, once, at its best passage, and the scores add up. The raw scores of the two searches cannot be compared.
- **Same authority:** the asset's own documents come before ones only linked to it.
- **Same document found twice:** the more trusted record wins, but the longest text is kept, so the answer is not lost.
- **Links that state nothing** ("this document mentions that person") widen the search but never take a place in the results.
- **A past date:** three times as many results are fetched, then documents dated later are dropped. One with no date is kept and marked "date unknown". A replaced document comes back only if its replacement is dated after the chosen date (or was filed after it, when the replacement has no date).
- **Status and date** come from the `documents` table, not the search copies. The model gets both with each source, and must say when one is superseded.
- **If the graph fails,** the search covers only documents filed under the asset.
- **Approved field notes** are searched like documents. A voice note, interview answer or observation gets the id `PROMOTED-<item id>` when a person promotes it, with the authority level that person chose. It has no stored file: `/documents/PROMOTED-<id>` shows its words, who said it and who approved it. If the search stores were down at that moment, the item says so and has an "Add to search" button. A promotion that stopped before its last step has "Finish the promotion", which completes it as it was first approved, in the name of the person who approved it. If its source was replaced meanwhile, the item goes back to the queue instead. When a note turns out wrong, its approval is taken back: search, briefs, failure analysis and the Copilot all drop it.

### Answers and the safety check

The server fetches its own evidence and decides itself whether a question is about safety (`classify_query_category`). The categories are `max_allowable_pressure`, `isolation_interlock_sequence`, `torque_specification`, `electrical_rating`,
`pressure_relief_setting`, `safety_shutdown_setpoint` and `safety_parameter_unspecified`, the last for any question that reads like a limit. A wrong guess costs a refusal; a miss would cost an unchecked answer.

For a safety question the check runs twice:

- **Before the model:** the evidence about that same asset must have confidence of at least 0.7, or come from a regulation, engineering document or maker's manual (authority 1 to 3).
- **After the model:** the answer must state its confidence and cite only what it was given.

If either fails, the caller gets a refusal and the sources. `synthesize` and `synthesize_stream` share `evidence_gate` and `result_gate`; change them there, never in one caller.

- If a question names several assets, each needs its own evidence. A name counts when the register has it, whatever it looks like (`GTG4`, "Feed Pump A"), or when it has the shape of a tag.
- An answer uses public records of real plants or everything else, never both. The equipment named decides; when none is, the closest passage does.
- Document text is passed to the model as marked, escaped blocks, with the rules in the system message. The checks never trust what the model says about authority.
- A streamed safety question sends no answer text until the second check has passed. If a stream breaks, the next provider answers and the page is told to start over (`restart`).
- If the sources have a change waiting for approval, the answer says so (`disclosed_sources`). If a source still gives a value that an approved change replaced, the answer names the document, the old value and the new one (`old_values`), or says that this could not be checked.

### Investigations and change drafts

`rca_agent` starts from the last 90 days of events. The model then picks up to four more lookups within 40 seconds: older failures, sister equipment, graph facts, pending changes, a document search, and field notes when
unverified knowledge is allowed. No lookup accepts an asset, so text inside a document cannot point it at another one. Afterwards each cause is checked against the text it cites, and unsupported ones are dropped with the reason.

The pack also compares the asset's sensors in the days before the failure with a normal period (`ot_readings`). It uses only sensors on a drawing an engineer has confirmed, those with the asset's own number first, and leaves out readings the historian marks as doubtful. The model sees the numbers only when they come from a real historian; made-up ones are shown on the page as simulated and never reach the model.

`moc_draft` proposes new wording for each document a change affects. A proposal is kept only if it names an affected document and cites one of the change's own sources.

### Models

`services/model_providers.py` lists the answer models in order: Nebius Token Factory, NVIDIA NIM, OpenRouter, Gemini, Ollama. One without a key is skipped. To add a provider, add one entry there and its settings.

| Job | Model service |
|---|---|
| Answers, investigations, drafts | The list above |
| Names and tags in text, drawings, scanned pages | NVIDIA NIM |
| Turning text into vectors | Jina |
| Speech to text | Groq |

Call models with `shared_client()` from `services/http.py` and always give a `timeout`. The client belongs to one event loop, and each Celery task starts a new loop, so never keep one in a global.
All model calls for one answer must end within 90 seconds, the website's limit.

- `verify_served_model` compares the model that answered with the one asked for, since a provider can swap it silently.
- If every provider says "too many requests", the reply has `rate_limited: true` and names them.
- Query vectors are kept in memory (512 of them), because every search needs one.
- Nebius needs only `NEBIUS_TOKEN_FACTORY_API_KEY`. If it rejects `chat_template_kwargs`, set `NEBIUS_TOKEN_FACTORY_DISABLE_THINKING=false`.

After changing a model or its key, recreate the containers (`docker compose up -d --force-recreate ...`): a restart keeps the old values. Then test it on the System Health page, which makes one real, billed call.

## Reading a document

`POST /documents/ingest` stores the file and starts `DocumentIngestionWorkflow` (`workflows/document_pipeline.py`) in Temporal. If the worker stops, the work continues at the step it had reached.

1. `store_in_vault`: the stored file must match its fingerprint.
2. `run_ocr`: gets the text. Text files, spreadsheets, e-mails and digital PDFs are read directly; scans go to the model. If any part of a scan scores under 0.7, the document waits for a person. A drawing
   becomes a list of parts to check and stops here.
3. `run_ner`: finds asset tags, people and dates, and beside that the [limits](#limits-and-conflicts) the document sets.
4. `link_to_graph`: connects the document to its assets. Anything under 0.7, or a tag nobody knows, goes to quarantine and not into the graph. A limit that contradicts another document raises a conflict.
5. `index_vectors` and `index_text`, together.
6. `mark_complete`, or `mark_failed` with the reason.

A fact is valid from the document's own date (`occurred_at`, "Document date" on the upload form), not from the day it was uploaded. A document without one has only its upload day.

Each step is tried up to five times, except for a file that is wrong in itself (`BadFile`).

### Limits and conflicts

A limit is a maximum, a minimum, a set, design or rated figure, an alarm, a trip, or how often a job is done. A test reading is not one: storing readings would make every new test disagree with the last.

**Reading** (`services/limits.py`). Code finds every passage of the whole text with a number and a unit; a document with none needs no model call. The larger free model (`NVIDIA_NIM_MODEL`) then says of each printed value whether it is a limit, of which kind and of which equipment, and whether the document sets it or only quotes another one. The names model was tried first and stored readings and waiting times as limits ([results](../benchmark/RESULTS.md)). Code checks the reply: the value must be printed in the passage, in a unit that fits the limit, and the equipment must be on the plant's register ("HE-3xx" stands for every item of that series). What fails is dropped.

**Storing** (`GraphService.record_limit`). Each limit is an unverified fact with [its value and its sentence](./DATABASE.md#limits). These go to quarantine instead, as "Limit to check": both values when one document gives two for the same limit, and a limit whose equipment the model could not tell. Promoting one stores it with its value.

**Comparing** (`services/conflicts.py`). Only limits in force on the same equipment are compared, and only those from a manual, a procedure or a regulation. Any other type of document repeats limits and never raises a conflict. Units are converted first, with a little room for rounding. Gauge and absolute pressure, or a unit Kairos does not know, are never compared. A low alarm and a high one are two limits, and so are a design temperature and a minimum design temperature. Two jobs have two intervals: a pressure test every five years does not contradict a test every year. A figure is stored only when it is printed the plain way (`_plain`), which is a list of what is plain and not of what is odd. Table cells, CSV rows, web symbols and Markdown count as plain. Anything else beside it, such as "half of 18.5 bar" or "29 °C below zero", sends it to a person, and a piece of a figure ("16. 2 bar", "16.2 + 0.5 bar") is not read at all. A figure that has to be worked out goes to a person too ("reduced by 2 bar", "90 % of MAWP (18.5 bar)", "20 °C higher than the inlet"), as does one whose own words name another kind than the model did ("minimum flow" as a maximum) and a deadline or an age ("within 30 days", "a shelf life of 5 years") read as an interval. A footnote's number is never joined to the figure before it. A figure that reads two ways ("stage 2 150 °C", "1 620 kPa" with a plain space, "–48 barg", "10 bar a", "10.500 bar") goes to a person, and so does a sign that contradicts the kind of limit (a maximum of "> 2 bar"), a limit with an exception anywhere in the document ("except HE-303", "HE-303 is exempt"), values given "respectively", equipment that is only described ("the slop tank"), one item of a series that the paper names on its own, a comma that may be a decimal point ("16,200 bar") and a kind of limit the words never name. Equipment is matched however it is printed: "HE 401", "HE401" and "HE–401" are HE-401. A tolerance or a power ("16.2 ± 0.5 bar", "1.62 x 10³ kPa") is not read, and the document then says that some limits may be missing.

**Filing.** There is one conflict for each pair of values of one limit. Another document that repeats one side joins it, and its page names that document. A narrower limit ("thrust bearing temperature" beside "bearing temperature") gets a conflict of its own. The later-dated document is the change, whatever order they were uploaded in. When one of them has no date of its own, the one with the higher authority is the change, and between equals the later one, where a document without a date counts from the day it was uploaded. A limit goes on the engineering track with a draft change; an interval goes on the administrative track without one. A public record keeps its limits and files no conflict, because nobody can change it.

**Deciding.** Approving the change closes the old value in every document that sets it, and marks the new one as verified. A value that rounds to both sides (16.25 bar between 16.2 and 16.3) stays. After a rejection, resolving the conflict marks the refused value as disputed in every document that sets it, and leaves any other value of those documents alone. When the two sides name different limits, a rejection leaves both in force. Settling an interval closes the side with the lower authority, unless the other one was withdrawn since. Nobody decides for their own value: whoever uploaded or promoted any document that sets it gets a `403` for approving the change (its side) or rejecting it (the older side), and for resolving the conflict in its favour. The demo login is exempt. This is worked out when somebody decides, from every document that ever set the value, so uploading another copy later opens no way round it. Only whoever brought in the document the change names may withdraw it without the engineer or admin role. A new value counts as in force when any current document sets it, so a bulletin that was issued again can still be approved. If none does, approval is refused with a `409`.

**Confirming a limit that waits for its check** takes someone other than the person who uploaded its document (`403`), except in the demo login. In the same way nobody confirms anything from a document they uploaded at levels 1 to 3, nor what they sent themselves at those levels or as more than a field observation: one person could report an inspection, confirm it and so close a compliance gap.

**Replacing a document that sets a limit** needs an approved change at any authority level, when no other document in force gives the same number (`conflicts.replacing`). So does replacing one with a limit that still waits for its check, or a drawing an engineer has confirmed (`GraphService.isolates`), because permits read their isolation points from it. A part that was confirmed and later rejected still counts, or one person could reject them all first. An engineer cannot replace any document that is also about equipment at another plant, or that gives a limit still waiting for its check there (`403`). The room for rounding does not count here: 18.5 bar could be moved a little with every version. Otherwise uploading a paper would take a limit out of force without anybody deciding. The check and the closing are one transaction that holds the equipment (`GraphService.replace_document`, and `settle_limits` for every decision about a limit). So of two documents replaced at the same moment one is refused with a `409`, and so is an approval whose new value was replaced a moment before. An approval is spent once the limits it was given for, a conflict about them or the confirmed parts of the drawing have changed, and asking again opens a new change. A value a person confirmed stays confirmed when the new document repeats it. Whoever asked for it or uploaded the new paper cannot approve it. Both documents must have been read first; until then the answer is a `409`, and the website waits.

**What still uses the old value** (`services/old_values.py`). The conflict and its change list every current document that still gives the value being replaced, with the words that say it. Each of those documents says on its own page that it needs review. Nothing is stored: the list is worked out when the page is opened, so a document leaves it once a new version replaces it, and approving the change does not empty it.

Code reads the full text of every document linked to the equipment, from the search index, and looks for the value beside the name of its limit. It does not go by stored limits, because a test procedure that only calculates with the old pressure sets no limit. The list ends when the change is rejected, or when a later change brings the old value back. A limit that a reviewer marked as wrong is named there too, and above an answer that quotes the document, with the value that applies if there is one. If the search index is down, the page says that it could not check. The drafted change covers the first 20 of these documents.

**When the model does not answer**, or passes over a value, it is asked once more. A failed call is tried again; a "too many requests" waits 20 and then 40 seconds. If a question got no answer, the whole step runs again, up to three times. If it still fails, the document finishes, and its extraction says that some limits may be missing (`limits_unread`). It says so too when two figures share one unit ("150/-29 °C", "lowered to 16.2 from 18.5 bar"), which is not read, when a figure is in pieces, when a unit is unknown ("150 C", "2 atm"), and when the unit of a table stands in its heading or in a cell of its own, which is the usual datasheet. Such a table is not read yet. In general: when a line names a limit and a figure stands behind it that gives no value, or a word makes a figure a limit in a unit Kairos does not read, such as "must not exceed 33 A", "below 0.5 vol%" or "downrated to 25 t" (`limits._not_understood`). A log or a report that sets no limit raises no such notice. Check those by hand, or upload the same file again to retry.

### What can be read

A file is what its bytes say (`utils/files.real_type`), not what the browser or its name says. One that cannot be read is refused at upload with a sentence that says what to do instead (`why_not_read`): an old `.xls`, a Word or RTF file, a saved web page, an archive, a file with a password or a macro, an iPhone photo in HEIC. Nothing is stored then.

| File | How |
|---|---|
| Text, Markdown, CSV, and any other file that is plain text | As it is. A text file that is not Unicode is read as Windows (Western) text. If its letters then look like another alphabet, it is held and the page asks for UTF-8 |
| Spreadsheets (`.xlsx`, `.ods`) | Every sheet as rows, with its name, each number as the sheet shows it ("85 %", "16.2 bar", "P-007"), the comments and the text boxes. Up to 50,000 rows and 256 columns. A raised figure stays raised ("16¹ bar" is a footnote, not 161 bar), and crossed-out words are marked, here and in PDF and HTML |
| E-mails and mailboxes | Headers and text. Each attachment is filed as a document of its own and read like any other: up to 20 per e-mail (10 on the showcase), and up to three e-mails deep. It keeps the e-mail's authority level, asset and site. The e-mail's page lists every attachment, and why one was not read. A picture inside the message is read when it is over 100 KB; smaller ones are logos. An attachment whose reading never started can be uploaded by itself to start it |
| PDF | Its own text, the notes somebody added and the filled-in fields. Pages that are pictures go to the model. Up to 100 pages |
| Pictures | The model. One over 16 million pixels is made smaller first; one that would need more than 50 million to open is refused (a JPEG never is) |

**What was seen and not read is named** on the document's page (`not_read` in `GET /documents/{id}/extraction`): pictures beside the text of a PDF, files attached inside it or pinned on a page, text and cells that are crossed out, Adobe XFA forms, charts in a workbook, and formulas saved without their result. An e-mail's formatted copy is read where it says more than the plain one.

A file over a limit goes to a person; it is never cut short without saying so. Text over about 1.9 million characters is refused with "split it", because Temporal cannot carry more between steps.

For a scan, the confidence is the model's own, per piece of text. A page that cannot be read after three tries holds the whole document. A picture sent to NVIDIA must be under 180,000 characters once encoded, so `image_utils` shrinks it first.
The reading model uses NVIDIA's `/v1/cv/` address, not the chat one. If NVIDIA changes its reply, the log says `ocr.detections_unparsed`.

When the names model gives no usable confidence, the name gets 0.5, which sends it to a person. If the model is down, a simple pattern finds asset tags.

A tag links the document to equipment of its own site only: two plants can both have a P-101. The site is that of the equipment the document was filed for, or else the uploader's. When either side has no site, the link is made.

When two machines of one plant carry the same tag, it means the one the document was filed for. Filed for neither, nothing is linked and no limit is stored: the tag waits for a person, and the document's page says which tag it was (`limits_shared`). The review queue cannot take the answer yet ([known limit](./status.md#known-limits)). A question in search or the Copilot with such a tag means neither machine too; its id, or its page, does.

### Drawings

`pid` asks a vision model for the equipment, valves, instruments and isolation points on a drawing. If the model fails three tries, a stored example is used and marked `topology_source: "demo_fixture"`; the website must show that. The example then stays with that drawing.

Nothing on a drawing counts until an engineer has confirmed it, part by part (`topology`). A drawing is ready when every isolation point and instrument loop is confirmed and none is disputed. Permits, tag-out briefs and the Copilot read drawings
only through `trusted_topology`, which leaves out examples, replaced drawings and drawings of another site.

`ot_coverage` lists sensors from confirmed drawings only. `coverage_type: "none"` means no confirmed drawing shows a sensor, not that there is none.

### Large files

AWS Lambda accepts requests up to about 4.5 MB of file, so the browser can send a file straight to storage with a one-time link (`uploads`). The API then reads it from `uploads/<user>/`, removes it there and stores the checked copy. This is on when the
website is built with `NEXT_PUBLIC_STORAGE_URL`, as the live one is. The file preview needs that address too: the page's security header allows only that storage to be shown inside the page.

## Interviews

`POST /elicitation/trigger` starts `MicroInterviewWorkflow`, which writes three to seven questions around the documents already on file for the asset, verified or not. If no model answers, it uses four fixed ones. Answers go to quarantine through
`StoreElicitationResponseWorkflow`, with the site in `session_context.site_id`, so only that plant's reviewers see them.

It also starts by itself. When a work order is reported as finished, `interviews.interview_finished_job` applies the same three tests (`services/interviews.py`): a kind of failure seen fewer than three times, a repair slower than nine in ten of its kind, or closing notes that say the usual way did not work. The questions are for the technician the work order names, or for everyone at the site when it names nobody. They wait under "Waiting for You" on the Briefs page (`GET /elicitation/waiting`).

A retiring expert's questions (`offboarding`) come from the documents on file for a kind of equipment, in the expert's own plant only: the real one or the showcase. A programme belongs to the site of whoever started it, or else to the sites of the expert's jobs from before it was made, so naming the person on a later job opens nothing. One that names no site is shown to all staff.

## Background jobs

Celery, with one queue per kind of work: `ingestion`, `extraction`, `attribution`, `transcription`, `elicitation`, `validation`.

| Job | Runs when |
|---|---|
| `brief_assembly.assemble_brief` | An event arrives. It waits `LATE_ARRIVAL_WINDOW_MINUTES` (5) so late events join the same brief. Failed inspections and repeated failures do not wait. Permit briefs are made at once, in the API |
| `attribution.evaluate_outcome` | An asset has a second work order within 30 days. Checks if the earlier advice failed, and only flags it for review |
| `voice_transcription.transcribe_voice_note` | A voice note is uploaded. Four more tries over about an hour. If the database then refuses the review item, only that is tried again, every 45 minutes for three days. If the queue cannot take the next try, or the worker is killed, the note stays in the queue |
| `extraction.run_form_extraction` | Someone sends a form's fields for review |
| `model_validation.run_model_gate` | An admin starts a model check. About 12 minutes |
| `offboarding.generate_due_questions` | Every 15 minutes |
| `interviews.interview_finished_job` | A work order is reported as finished |
| `release_held.release_held_documents` | Every 15 minutes. Reads again up to 20 documents that the circuit breaker held, once their kind of equipment is clear |
| `sla_escalation.escalate_overdue` | Every 15 minutes. Also alerts the people who review |
| `showcase_redate.shift_dates` | Every 6 hours, only with `SHOWCASE_AUTO_REDATE=true` |

- Import services inside the task, not at the top of the file.
- The schedule runs inside the one worker (`-B`). A second worker must not have `-B`, or every job runs twice.

## Briefs

`brief_engine` writes a brief from stored records, with no model. `GET /briefs/` gives a person at most six new ones an hour (`MAX_PUSH_PER_USER_PER_HOUR`). Permits always pass.

An event is marked as seen only after everything else worked (`mark_seen` comes last). Marked earlier, a failed event could never be sent again.

**What a brief holds.** Every kind carries the equipment's failure history, its open conflicts and the field notes nobody has reviewed. `brief_engine` looks things up and `brief_facts` puts them in words. If a look-up fails, the brief still goes out and says what was not checked; it never says "none".

| Started by | Adds |
|---|---|
| Work order | Earlier failures of the same kind, the same failure on similar equipment, changes not approved yet, procedures |
| Permit | Isolation points from the drawing, the last inspection and repairs of each device, earlier permits like it and what was repaired in the 14 days after, rules |
| Alarm | How often the same alarm came in 90 days, work orders without closing notes, changes, procedures |
| Tag-out | The same isolation points as a permit, a warning for each that has an open deviation flag, the permits of the last 24 hours, changes not approved yet |
| Inspection, repeated failure | Changes not approved yet, and the last inspection before this one, or the failures of the same kind in 90 days. A job counts once, however often it was reported |
| Shift handover | The whole site, not one asset: plant state, equipment tagged out in the last 7 days, inspections of the last day that need a look |

- **Isolation points** are read only from elements an engineer has verified (`trusted_topology`). If the name or description of a verified boundary names the equipment, its points are listed under that boundary's own words, and one that the permit leaves out is a warning. If none does, the verified valves of the drawing are listed as just that. With no verified drawing the brief says so. The list never looks complete when it is not: every permit asks for a check against the drawing, equipment that no boundary names stays a job to do by hand, what else is verified on the same drawings is listed below it, and each drawing with parts that are not verified or with nothing read from it, a boundary whose points could not be read, and a valve drawn in two positions is a warning. A point that is not plainly a tag ("XV-203 to XV-206", "XV-203 (and XV-204)") is shown word for word and flagged. Nothing a drawing says is left out because a word list does not know it, whatever key or shape the reader gave it. What can close a line is a warning, in the drawing's own words: a valve filed as equipment, a bleed, a blind, a second isolation, a note such as "slip plate at the suction flange", on any part of the drawing, whatever kind of part the reader put it on (`brief_facts.other_parts`, `extras`): one pass goes over the vessel, the loops, the spare valves, the points and the drawing's own notes, and tells what nothing else in the brief printed. All the rest is listed below the points, without a warning: control valves, other equipment with what it is there for, the size or the last inspection of a valve. A figure on a drawing that nobody confirmed, such as a design pressure, is left out. The brief writes the file name of a drawing, and its id only when two drawings share a name. A drawing is found by any label that names the equipment, so "P-9A/B" is found for P-9B and "P-101/102" for P-102 (`tags.named_on`), and by the words of its boundaries. Where a label only may mean it ("20-P-101" for P-101, or one inside "P-100 to P-105"), no isolation point is taken from that drawing: the brief names it for a person to check. The rule never says a plain no when the letters and the number of a tag both stand on a label ("XV/ZS-202" for XV-202), and never a plain yes when a unit or a train stands beside it ("U20 P-101").
- **A deviation flag** holds every brief about that equipment: also a permit that names it second, or any valve of a drawing that shows its equipment, because the brief asks to check those too (`brief_facts.briefs_about`). The valve is found however the drawing prints it ("XV 203", "XV-203A/B", "XV-201 to 205", `tags.prints`, the same rule) and under its confirmed aliases, and only at the permit's own plant. A held brief cannot be signed (`409`), also when the flag and the signature arrive at the same moment: the signature is written only on a row that is not held, and the open flags are looked up again before it. It is released once no flag on any of its equipment is open.
- **Who a brief is for:** an event can name only a person of its own site, or the address everyone of that site reads (`site-<site>`). A showcase address does not count, because every plant reads it. A permit cannot name showcase equipment together with a plant's own (`422`). An administrator and the plant connector can name anyone.
- **Similar failures** are of the same family, on the same kind of equipment, in the last three years. Those on the same site are listed. Those at other sites are only counted.
- **An alarm brief** is never critical, whatever the alarm: a critical brief skips the hourly limit, and a chattering instrument is what that limit is for.

- **Duplicates:** the key is the event's own number plus the site, and for work orders and alarms the equipment. An event is a repeat only when it says the same: the same number with other words is news, and so is the same alarm at another time.
- **What a source system sends and Kairos has no field for** is kept under `extra`, shown in the brief as "Also sent, not checked by Kairos", and named in the reply (`stored_not_used`). A word nobody knows is never taken as good or ordinary: an inspection result other than a known good one gets a look, and an unknown priority counts as high. Empty fields, SAP's dates (`20261231`, zeros for none, `99991231` for an open end) and a list where Kairos has one text are accepted; a text over 4,000 letters is cut and says so.
- **Two plants both have a P-101.** A name in the register means one asset, so the plant that came second would lose its own. A plant's own `tag_number` therefore goes first wherever the plant is known: in events, on asset pages, in permits and flags, when a document is linked and its limits are read, and in search and the Copilot. An event whose equipment is registered at another plant than the one it names is refused (`404`), and the message never shows the other plant's id. A tag that one plant has on two machines means neither: an event that names it is refused (`409`), and the message lists the ids to choose from. An accepted event is filed under the site its equipment is registered at; the sender's own word for the site ("Plant 1") is kept in `extra`.
- **A permit number** is stored in capitals, without invisible characters and with one kind of dash, so "ptw-12" and "PTW–12" are both PTW-12. Keyed on the asset alone, two permits on one asset would become one and the second technician would get no brief. The same permit sent again unchanged makes no second brief, unless a drawing it was read from was replaced since. Such a brief can no longer be signed (`409`), and sending the permit again makes one from the new drawing. A changed one makes a new brief: the old one leaves the inbox, can no longer be signed (`409`) and links to the new one (`replaced_by`). Which is newer goes by our clock (`received_at`), not the sender's.
- **The same event number with other content** is a `409`, and the stored one stays.
- **Cool-down:** one person gets one brief per asset and event type in four hours. A more urgent one still goes out, and so does a different urgent alarm on the same asset. An alarm's own severity is part of its key, so one that turns critical is a new event. A severity word Kairos does not know counts as urgent.
- **Related events** on one asset within ten minutes share a `compound_event_id`, and the brief mentions them.
- **Plant state:** during a turnaround, shutdown or emergency, normal briefs are held back.
- **A repeated failure** is the same family of failure (`utils/failure_families.py`) twice in the 90 days up to the failure's own date.
- **Shift handover:** lists the open work orders, the active alarms and the permits of the last 24 hours. A work order is open until a report of it carries closing notes. An alarm is active when it was acknowledged in the last seven days and no work order on that equipment has been closed since.
- **A brief reported as incorrect** goes to the quarantine as one "Brief Recheck", however many people report it. A reviewer either says the brief was right, or ticks the documents that are wrong about that asset: the facts they gave are then marked as disputed. The documents stay in the vault. An approved field note named as wrong stops being approved. A disputed fact causes no new conflict, is no evidence for a clause and does not date the last inspection.

### Alerts

A person can switch alerts on for a device, on the Settings page. A new brief, and reviews that have passed their deadline, then show as a notification even when Kairos is closed. This is standard Web Push (`services/push.py`), with no provider account and no cost.

- The text names the kind of brief and the asset, never what somebody typed, because it shows on a locked screen.
- It is encrypted for that one browser. The signing key is made from `APP_SECRET_KEY`: change that, and each device subscribes again at its next visit.
- An alert follows the inbox's rules: a normal brief counts towards the hourly limit and is held back during a turnaround. A permit or a critical brief never is. A brief written while a deviation flag was open sends its alert when the flag is resolved; the older ones it held do not ring again.
- An alert that cannot be sent never stops the brief, and waits at most three seconds.
- One person can have 20 devices, the demo account 300. The oldest makes room for a new one. The demo account gets at most 60 brief alerts an hour, permits included, and at most ten of them caused by one demo sign-in. After that its briefs still arrive, without an alert.
- Before an alert goes out, the person's account is checked (at most every ten minutes, and for one second at most): a disabled one loses its devices, and a new role or site counts from then on. If the sign-in store does not answer, the alert goes out as saved.
- On an iPhone or iPad, the browser allows this only for a site added to the home screen.

## Governance

- **Circuit breaker:** stops the graph taking new facts about a kind of equipment when people correct far more than usual: this week's corrections are over two standard deviations above the weeks before. The deviation counts as at least one, so a quiet kind of equipment does not stop on two corrections.
- **Model check** (`run_model_gate`): scores the names model on confirmed examples and fails it if any type got worse than the last valid run. A run where the model did not answer is marked as not valid. It only reports, unless `MODEL_GATE_ENFORCE` is on. When it is on, the circuit breaker holds the kinds of equipment that got worse, or all of them if the last valid run failed as a whole or no valid run is on record. Run `make model-gate` once before you turn it on. Held documents are linked by themselves when a later run passes.
- **Changes** (MoC): an engineer can approve one or reject it with a reason. A conflict on the engineering track opens its change by itself, as a draft. After a rejection the conflict is open again, and answers on that equipment go on saying that the sources disagree. Closing it then lets the old value stand: what the rejected document says about it is marked as disputed, and a rejected field note stops being approved. The person who asked for a change, or uploaded or promoted the source behind it, can withdraw it but not approve it. An approval that has begun cannot be rejected, only finished. A change is refused approval when a reviewer has marked its new fact as wrong since.
- **A brief reported as wrong** (`brief_recheck`): a reviewer names the cited documents that are wrong, and what they state about the equipment is marked as disputed. The only person who reported it cannot settle it, except in the demo login. A limit stays in force and is counted in the answer (`limits_kept`): it changes by replacing the document.
- **Ask for more:** a reviewer can send a question to the person who submitted an item. It waits under "Waiting for You" on that person's Briefs page, and the answer is kept on the item. Promoting an item or settling a recheck sends the version the reviewer saw (`rev`), and is refused with a 409 if an answer or a report arrived since.
- **Failed advice** (`attribution`): flags a repair for review only when three things hold: the sensors did not recover (or, with no sensors, the closing note says it ran normally and it still failed again), the failure is of the same family, and the closing notes show the work was done. The repair it judges is the asset's previous work order, not the new one. A work order reported again when it closes is not a new failure, so it starts no check. "Recovered" means the readings between the repair and the new failure match those from 15 to 30 days before the repaired work order was opened. With no closing notes it says `not_enough_evidence`.
- **Clocks** (`timestamp_alignment`): compares the same event as reported by two systems. It never compares an event's date with its upload date, which would flag every old document. Clocks more than `TIMESTAMP_DRIFT_TOLERANCE_MINUTES` (2) apart are listed; keep that below the 5 and 10 minute windows that pair events. It only reports, unless `TIMESTAMP_DRIFT_ENFORCE` is on.
- **Patterns between sites** (`cross_site`): the same family of failure on the same kind of equipment over 180 days. It returns counts only, no text and no names.

## Test data and personal data

Test files in the vault are hidden when read, never deleted. `corpus.py` is the only place that decides, by file name (`test_`, `tmp`, `probe`, `e2e_`, `kairos_` and a few more) or asset number (`QA-TEST-`, `ASSET-TEST-` and others). Each list says how many it hid.
An unknown document is kept. Never reuse this list in the script that deletes test data.

`pii.py` masks e-mails, phone numbers, PAN, Aadhaar, employee and shift numbers, and names. A value gets the same label everywhere (`[PERSON_1]`), so the text still makes sense. Equipment tags are never masked.

## Plant connector

| Route | Does |
|---|---|
| `GET /health` | Says it is running. The only open route |
| `GET /ot/query` | Sensor history for a tag |
| `GET /ot/connectors` | The plant systems it can talk to, and which are set up |
| `POST /eam/sync` | Copies the asset list into Kairos |
| `POST /eam/work-order` | Passes a work order to `POST /events/work-order` |

Every other route needs the header `X-Connector-Secret`. Requests are limited to 1 MiB.

Without `PI_WEBAPI_BASE_URL` it returns made-up sensor readings marked `mock: true`, and without `EAM_ODS_ENDPOINT` it uses five sample assets. See [FIXTURES.md](./FIXTURES.md). It will not start without
`CONNECTOR_SHARED_SECRET`.

## Logs and metrics

Traces and metrics go to Grafana Cloud; see [INFRA.md](./INFRA.md). Each process must call `setup_telemetry()`, or its numbers are lost without an error.

| Metric | Counts |
|---|---|
| `kairos.briefs.delivered` | Briefs, by priority and event type |
| `kairos.governor.suppressed` | Briefs held back, by reason (hourly limit or plant state) |
| `kairos.ingestion.duration` | Seconds from upload to the start of processing |
| `kairos.conflicts.open` | Open conflicts, by track |

Log names are `area.what_happened`, for example `brief_engine.delivered`, `synthesis.provider_failed`, `attribution.complete`, `circuit_breaker.halted`.

## Scripts

`backend/scripts` holds the one-off and maintenance commands. Each file says at the top what it does and how to run it, and the common ones have a `make` command (`make help`).

Most write to the stores named in `.env`, which are the live ones. The scripts that change existing data only show what they would do until you add `--apply`. `wipe_local_stores.py` and `verify_compliance_cypher.py` empty the
store they connect to, so they refuse a hosted one. These only read:

| Script | Checks |
|---|---|
| `verify_ingest.py <document id>` | One document reached every store |
| `verify_graph_perf.py` | The main graph query still uses its index (`make graph-perf`) |
| `audit_submission_patterns.py` | One account uploading far more than others |

## Rules

1. **Every `KNOWLEDGE_EDGE` has all six fields:** `valid_from`, `valid_to`, `authority_level`, `document_id`, `confidence`, `verification_status`. Write it with `create_knowledge_edge`. A fact still
   true has `valid_to` in the year 9999, never empty: Neo4j drops empty fields.
2. **Nothing in the vault is deleted or overwritten.** A new version closes the old one.
3. **Only a person moves something out of quarantine.**
4. **Use `MERGE` for graph nodes and edges**, so a repeat never makes a copy.
5. **Two provenance links never disagree.** `GraphService.NON_ASSERTING_RELATIONSHIPS` ("this document mentions that person") are not claims, so they cannot conflict. Only [limits](#limits-and-conflicts) carry a value, so only they are compared.
6. **Personal data is masked when it leaves Kairos, not when it comes in.** Search needs the names.
7. **Sensor readings are used and thrown away**, never stored.
8. **Log with `structlog`.** Inside a Temporal workflow use `workflow.logger`.

## How to add

**A route.** Put it in the right file in `routers/` and its logic in a service. Give it a `summary`. A sensitive read also needs an entry in `middleware/opa.py` and in `infra/policies/kairos.rego` (the role and
`_sensitive_actions`), or every role can call it. Then run `make api-docs`.

**A setting.** Add it to `api/config.py`, `.env.example` and `.env`, in the same place in both.

**A test.** Add the file to `tests/unit.txt` if it needs no running stack. See [TESTS.md](./TESTS.md).
