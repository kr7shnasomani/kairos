# Tests

Everything runs in Docker. Do not run tests on the host: its package versions differ, and the results are not reliable.

```bash
make check           # everything below, with lint and type checks. Run it before a push
make test-unit       # backend
make test-connectors # Go connector
make test-frontend   # frontend
```

None of these needs a running stack or a secret, and none writes to a store. `make test-unit` makes sure of it: a test that is skipped or tries to use the network fails
(`tests/conftest.py`). Docker Compose does need an `.env` file: `cp .env.example .env` is enough.

| Suite | Size | Runs in CI |
|---|---|---|
| Backend unit | The files in `tests/unit.txt` | Yes |
| Frontend | Every `*.test.ts` and `*.test.tsx` | Yes |
| Go connector | `backend/connectors` | Yes |
| Backend integration | 15 files, and `tests/copy/test_proof.py` | No: they write, so they run on the [throwaway copy](#the-throwaway-copy) |

## The integration tests write to your stores

🛑 `make test` and `make test-api` create and delete rows in the AWS, Neo4j and Qdrant stores named in `.env`. That is the real data, and it has no backup.
Run them on the throwaway copy instead.

They need the stack running, and the test accounts from `make seed` (passwords: `KAIROS_SEED_PASSWORD_*` in `.env`). When a session ends, `tests/conftest.py` deletes what the
tests created, with `scripts/purge_test_data.py`. `KAIROS_SKIP_TEST_CLEANUP=1` turns that off. The local API container and the unit tests set it, so after `make test-api` the records stay until `make purge-test-data`.

### The throwaway copy

```bash
make copy-up     # about 5 GB of memory; stop the normal stack first
make test-copy   # the integration files, then tests/copy/test_proof.py
make copy-down   # deletes the copy and its data
```

`tests/copy/compose.yml` starts a second Kairos from the same code, with its own Neo4j, Qdrant, Elasticsearch, Redis and Temporal. The website is on port 3100 and the API on 8100. Sign in as `engineer@kairos.local`, or another test account, with the passwords in `tests/copy/.keys` (made by `make copy-up`, not in git).

- **It cannot reach live data.** Every Python process in it refuses all internet addresses but the free NVIDIA and Jina services, and it has no AWS sign-in and no paid AI key.
- **Stand-ins:** Postgres for Aurora DSQL, a folder for S3 and made-up people for Cognito (`tests/copy/sitecustomize.py`).
- `test_proof.py` checks the whole way of a limit: two real uploads that disagree, the conflict, two people deciding at once, permits, and what each role may do. It uses the free AI service, so it can fail when that service is down.

**An outage, by hand.** Upload a document, then `docker compose -f tests/copy/compose.yml stop graph` (or `words`) and `start` it again. For the AI, create the file `/copy/ai-is-down` in the `api` container, and rename it to end the outage. The document must finish, or say what is missing.

## Run one backend file

```bash
docker compose run --rm --no-deps -e KAIROS_SKIP_TEST_CLEANUP=1 kairos-backend-api pytest -q tests/test_pii.py
```

The first line of each test file says what it covers. Where to look first:

| You changed | Run |
|---|---|
| Sign-in, roles, permissions | `test_sec_auth`, `test_sec_authz`, `test_authz_boundary`, `test_auth_cache`, `test_cognito` |
| Who sees the showcase plant | `test_tenant_isolation`, `test_showcase_dataset` |
| Real plants, equipment names, the real-site loader | `test_real_sites`, `test_asset_tag_filter` |
| Upload, OCR, extraction | `test_ingestion_formats`, `test_extraction_path`, `test_ocr_review_release`, `test_ner_parse`, `test_sec_documents` |
| Limits in documents, conflicts between them, and what still uses a replaced value | `test_limits`, `test_old_values` |
| The rules that permits, limits and decisions keep in every situation, tried on hundreds of random ones | `test_safety_rules`. A new way to print a figure goes in its `PRINTED` list |
| P&ID drawings | `test_pid`, `test_topology_verify`, `test_ot_coverage` |
| Search | `test_search_fusion`, `test_alias_expansion`, `test_linked_document_scope`, `test_superseded_filter` |
| Answers and the safety gate | `test_query_category`, `test_synthesis_stream`, `test_sec_llm`, `test_nim_retry` |
| Briefs and alerts | `test_brief_content` (a test for each promise on the landing page), `test_brief_paging`, `test_brief_signing`, `test_briefs_countersign`, `test_brief_lookups`, `test_shift_handover`, `test_push_alerts` |
| Review: rechecks, questions, rejected changes, approved notes | `test_brief_recheck`, `test_review_decisions`, `test_moc_reject`, `test_field_notes` |
| Interviews | `test_interviews`, `test_closeout_interviews` |
| E-mail attachments, sensor readings, flags and photos | `test_email_attachments`, `test_ot_readings`, `test_offline_flags` |
| Graph queries | `test_graph_query_policy`, then `make graph-perf` |
| Workflows, Docker, Caddy, Lambda | `test_sec_infra` |

## Add a test

**Backend.** Put the file in `tests/` and its path in [`tests/unit.txt`](../tests/unit.txt), the only list of unit tests. Name it after what it checks. A stand-in that two files need goes in `tests/fakes.py`. A test that needs the stack goes in the short list in
`tests/test_sec_infra.py` instead. A file in neither fails the build.

- Say what it covers in the first line.
- Async tests need no marker. A test stops after 120 seconds.
- An integration test names what it creates with a prefix from `scripts/purge_test_data.py`, plus `uid()`. Otherwise the clean-up leaves it behind.

**Frontend.** Put `name.test.tsx` beside the code. Vitest finds it.

## Integration fixtures

`tests/conftest.py` provides them.

| Fixture | Gives |
|---|---|
| `admin_client` | A client with the internal service key |
| `engineer_client`, `field_client`, `reliability_client`, `compliance_client`, `demo_client` | A client signed in with that role |
| `anon_client` | A client that is not signed in |
| `shared_asset_id` | One asset for the whole run |
| `fresh_asset_id` | A new asset for this test |
| `other_site_asset_id` | An asset on another site |

## In CI

`tests.yml` runs `make test-unit`, `tools/verify_authz_policy.sh` (asks OPA what each role may do) and the benchmark grader's self-check. `lint.yml` runs the Python and Go linters and the Go tests. `frontend.yml` runs the frontend's
linter, type check, tests and build. `deps-audit.yml` checks packages for known faults, when they change and every Monday. All are in `.github/workflows/`.
The first three run on a pull request, and on a push to `main` as the first part of `deploy.yml`, which deploys only when they pass ([`DEPLOY.md`](DEPLOY.md#16-deploy-on-push)).
