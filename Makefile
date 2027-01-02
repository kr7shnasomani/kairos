# Kairos — Developer Makefile (100% Dockerized)
# Usage: make <target>

# Every target here is a command, not a file. `benchmark` in particular MUST stay
# listed: the repo has a `benchmark/` directory, so without this Make considers the
# target satisfied by the directory and prints "'benchmark' is up to date" while
# silently running nothing — exit 0, no benchmark, a green CI step that did no work.
.PHONY: help dev prod prod-api prod-api-stop stop nuke logs ps sync-check deploy-backend deploy-frontend local-refresh \
        init-neo4j init-qdrant init-dsql init-all \
        seed load-dataset redate-demo generate-showcase load-showcase redate-showcase reset-showcase load-real-site \
        purge-test-data restore-superseded wipe-local reset-local \
        copy-up copy-down test-copy test test-unit test-api test-connectors test-frontend \
        verify benchmark model-gate \
        lint format check build-images api-docs

# Default target
help:
	@echo ""
	@echo "  Kairos — Industrial Operational Intelligence Platform"
	@echo "  ======================================================="
	@echo ""
	@echo "  Infrastructure & Apps"
	@echo "    make dev          Start ALL services (Databases + API + Workers + Connectors)"
	@echo "    make stop         Stop all Docker services"
	@echo "    make nuke         Stop and delete all volumes (DESTROYS DATA)"
	@echo "    make logs         Tail logs for all services"
	@echo "    make ps           Show running service status"
	@echo ""
	@echo "  Initialisation"
	@echo "    make init-neo4j   Apply Neo4j schema (Cypher)"
	@echo "    make init-qdrant  Create Qdrant collections"
	@echo "    make init-dsql    Create the tables on Aurora DSQL"
	@echo "    make init-all     Run the Neo4j and Qdrant init scripts"
	@echo ""
	@echo "  Quality (Runs inside containers)"
	@echo "    make check        Lint and every test that needs no stack: run before a push"
	@echo "    make test-unit    Backend tests that need no stack"
	@echo "    make copy-up      Start a throwaway copy of Kairos; make test-copy runs the tests that write on it"
	@echo "    make test         Full suite. WRITES to the stores in .env: never run it on cloud stores"
	@echo "    make lint         ruff, golangci-lint, tsc, eslint"
	@echo "    make format       Apply ruff fixes and gofmt"
	@echo "    make api-docs     Rewrite the endpoint list in docs/API.md after a route changes"
	@echo ""

# =============================================================================
# Infrastructure & Application
# =============================================================================

dev:
	docker compose up -d --build
	@echo ""
	@echo "  Services:"
	@echo "    Website:         http://localhost:3000"
	@echo "    API (FastAPI):   http://localhost:8000/docs"
	@echo "    Temporal UI:     http://localhost:8088"
	@echo ""

# Production / AWS server: base file only (no override) plus the `prod` profile, which adds
# kairos-caddy (HTTPS for the API on 80/443). Backend services only — the frontend is on Amplify,
# and a bare `up` would also try to build it. Run ON THE SERVER. Full procedure: docs/DEPLOY.md.
PROD_SERVICES = kairos-elasticsearch kairos-temporal-postgres kairos-temporal kairos-celery-worker \
	kairos-temporal-activity-worker kairos-elicitation-worker kairos-caddy
# kairos-opa, kairos-backend-api and kairos-backend-go run on AWS Lambda instead (docs/DEPLOY.md § 18). To go back
# to the server, name them here.
PROD_API =
PROD_COMPOSE = docker compose -f docker-compose.yml --profile prod

# The API and the workers share one image, so building a worker builds it for all of them.
prod:
	$(PROD_COMPOSE) build kairos-celery-worker $(filter kairos-backend-go,$(PROD_API))
	$(PROD_COMPOSE) up -d $(PROD_SERVICES) $(PROD_API)
	@echo ""
	@echo "  Kairos backend (production) — reachable only through Caddy on 80/443. See docs/DEPLOY.md."
	@echo ""

# The API lives on Lambda: start it on the server for a while (the dataset loaders call it over the
# server's own network, with no upload limit), then remove it again. Run ON THE SERVER.
prod-api:
	$(PROD_COMPOSE) up -d kairos-opa kairos-backend-api

prod-api-stop:
	$(PROD_COMPOSE) rm -sf kairos-opa kairos-backend-api kairos-backend-go

# Keep local, GitHub, the EC2 backend and the live website identical. See docs/DEPLOY.md "Staying in sync".
sync-check:
	@./tools/sync_check.sh

deploy-backend:
	@./tools/deploy_backend.sh

deploy-frontend:
	@./tools/deploy_frontend.sh

# Rebuild the local images from the working tree and recreate the containers that use them.
local-refresh:
	docker compose build kairos-backend-api kairos-backend-go kairos-frontend
	docker compose up -d --no-deps kairos-backend-api kairos-celery-worker kairos-temporal-activity-worker kairos-elicitation-worker kairos-backend-go kairos-frontend
	docker restart kairos-opa   # OPA only reads its policy at startup

stop:
	docker compose down

nuke:
	@echo "WARNING: This will destroy all local data volumes. Press Ctrl+C to cancel."
	@sleep 3
	docker compose down -v

logs:
	docker compose logs -f

ps:
	docker compose ps

# =============================================================================
# Initialisation (a container of its own, so the API need not be running)
# =============================================================================

API_RUN = docker compose run --rm --no-deps

init-neo4j:
	$(API_RUN) kairos-backend-api python scripts/init_neo4j.py

init-qdrant:
	$(API_RUN) kairos-backend-api python scripts/init_qdrant.py

# Needs DSQL_ENDPOINT in .env, and AWS credentials in this shell.
init-dsql:
	$(API_RUN) kairos-backend-api python scripts/init_dsql.py

# Local Elasticsearch is per-machine and never synced from the cloud stores, so a fresh clone
# always starts with an empty search index. db/snapshots/kairos-es-data.tar.gz is a checked-in
# snapshot of that index for the golden dataset — restoring it here means every laptop that
# clones this repo gets identical local search data with zero manual steps and zero OCR/NIM cost.
import-search-index:
	@if [ -f db/snapshots/kairos-es-data.tar.gz ]; then \
		docker compose stop kairos-elasticsearch; \
		docker run --rm -v kairos_kairos-elasticsearch_data:/data -v "$(PWD)/db/snapshots":/backup alpine \
			sh -c "rm -rf /data/* && tar xzf /backup/kairos-es-data.tar.gz -C /data"; \
		docker compose up -d kairos-elasticsearch; \
		echo "Local search index restored from db/snapshots/kairos-es-data.tar.gz"; \
	else \
		echo "No snapshot at db/snapshots/kairos-es-data.tar.gz — run 'make export-search-index' on a machine with real data first."; \
	fi

# Run this after `load-dataset`, whenever the golden dataset changes, then commit the updated
# tarball — it's how the snapshot above stays current.
export-search-index:
	docker compose stop kairos-elasticsearch
	@mkdir -p db/snapshots
	docker run --rm -v kairos_kairos-elasticsearch_data:/data -v "$(PWD)/db/snapshots":/backup alpine \
		tar czf /backup/kairos-es-data.tar.gz -C /data .
	docker compose up -d kairos-elasticsearch
	@echo "Wrote db/snapshots/kairos-es-data.tar.gz — commit it so every clone stays in sync."

# Schema only. It deliberately does not run import-search-index: every documented setup follows
# init-all with load-dataset, which indexes the corpus itself, and restoring the snapshot first
# left Elasticsearch holding a second copy under document IDs the other stores do not have.
# Run import-search-index on its own only when pointing a fresh clone at already-loaded cloud stores.
init-all: init-neo4j init-qdrant
	@echo "All datastores initialized."

# =============================================================================
# Seeding & golden dataset (a container of its own; load-dataset and load-showcase also call the running API)
# =============================================================================

seed:
	$(API_RUN) kairos-backend-api python scripts/seed_regulations.py
	$(API_RUN) kairos-backend-api python scripts/seed_users.py

# Load the canonical demo corpus (dataset/) through the real ingestion pipeline.
# Append ARGS=--fast to skip the document pipeline (structured backbone + events only).
load-dataset:
	$(API_RUN) kairos-backend-api python scripts/load_demo_dataset.py $(ARGS)

# Shift the demo events so the newest reads as "yesterday" (keeps order and spacing). Dry run by
# default; APPLY=1 WRITES TO THE CLOUD GOLDEN STORES — run it yourself, on demo day. See DATASET.md.
redate-demo:
	$(API_RUN) kairos-backend-api python scripts/redate_demo.py $(if $(APPLY),--apply,)

# Rewrite the showcase files (showcase_* beside the golden files in dataset/00_ to 05_) from the generator. Touches no
# store and no golden file. The dataset mount is read-only in the container, so dataset/ is mounted writable at /out.
generate-showcase:
	docker compose run --rm --no-deps -v "$(CURDIR)/dataset:/out" kairos-backend-api python scripts/generate_showcase.py /out $(ARGS)

# The showcase plant the public demo login works (docs/demo-data.md). All three are dry runs
# unless APPLY=1, and APPLY=1 writes to the CURRENT stores, so run it yourself. A load also needs
# SHOWCASE_CONFIRM=load-showcase-into-current-stores, a reset SHOWCASE_CONFIRM=reset-showcase-state.
load-showcase:
	$(API_RUN) -e SHOWCASE_CONFIRM kairos-backend-api python scripts/load_showcase.py $(if $(APPLY),--apply,)

# One real plant's public record, from dataset/real/<SITE>/ (docs/real-data.md). A dry run unless APPLY=1, which
# also needs REAL_SITE_CONFIRM=<its site_id>: `make load-real-site SITE=ciniza`.
load-real-site:
	$(API_RUN) -e REAL_SITE_CONFIRM kairos-backend-api python scripts/load_real_site.py $(SITE) $(if $(APPLY),--apply,)

# Shift the showcase plant's dates forward so it reads as recent (updates time columns of its own rows only).
redate-showcase:
	$(API_RUN) kairos-backend-api python scripts/redate_showcase.py $(if $(APPLY),--apply,)

# Put the showcase plant's state (events, briefs, conflicts, quarantine...) back to its seed. Never touches the vault.
reset-showcase:
	$(API_RUN) -e SHOWCASE_CONFIRM kairos-backend-api python scripts/reset_showcase.py $(if $(APPLY),--apply,)

# Undo a wrongful supersede (status, the edges it closed, both indexes), from its own audit row.
# Dry run by default; APPLY=1 also needs RESTORE_CONFIRM=<document id>. Run on each host (ES is per host).
restore-superseded:
	$(API_RUN) -e RESTORE_CONFIRM kairos-backend-api python scripts/restore_superseded.py $(DOC) $(if $(APPLY),--apply,)

# Delete what the integration tests left, in every store: only the prefixes and ids named in the script.
purge-test-data:
	$(API_RUN) kairos-backend-api python scripts/purge_test_data.py

# Empty Neo4j, Elasticsearch and Qdrant. Stops if `.env` names a hosted one. It leaves the tables, the files and the people.
wipe-local:
	$(API_RUN) -e WIPE_CONFIRM kairos-backend-api python scripts/wipe_local_stores.py

# One-shot pristine reset of local stores + reload the golden dataset.
reset-local: wipe-local seed load-dataset
	@echo "Local stores wiped, reseeded, and reloaded from the golden dataset."

# =============================================================================
# Tests (Executes inside containers)
# =============================================================================

test: test-api test-connectors

# The files in tests/unit.txt. The mounts are what the policy, workflow, schema and compose checks read;
# without them those checks skip, and KAIROS_UNIT_RUN turns a skip, or any use of the network, into a failure.
test-unit:
	docker compose run --rm --no-deps -e KAIROS_SKIP_TEST_CLEANUP=1 -e KAIROS_UNIT_RUN=1 \
		-v "$(CURDIR)/infra:/app/infra:ro" -v "$(CURDIR)/.github:/app/.github:ro" -v "$(CURDIR)/db:/app/db:ro" \
		-v "$(CURDIR)/docs:/app/docs:ro" \
		-v "$(CURDIR)/docker-compose.yml:/repo/docker-compose.yml:ro" \
		-v "$(CURDIR)/docker-compose.override.yml:/repo/docker-compose.override.yml:ro" \
		-v "$(CURDIR)/.env.example:/repo/.env.example:ro" \
		kairos-backend-api pytest -q -rs --timeout=120 @tests/unit.txt

test-api:
	docker compose exec kairos-backend-api pytest tests/ -v --tb=short

# A throwaway copy of Kairos for tests that write: tests/copy/compose.yml says what is real in it. It cannot reach a
# live store. Pause the normal stack first when Docker has 8 GB or less.
COPY = docker compose -f tests/copy/compose.yml

copy-up:
	@test -f tests/copy/.keys || { umask 077; { grep -E '^(NVIDIA_NIM_API_KEY|JINA_API_KEY)=' .env; echo "MOC_WEBHOOK_SECRET=$$(openssl rand -hex 16)"; \
		for role in ADMIN ENGINEER FIELD_WORKER RELIABILITY COMPLIANCE DEMO; do \
		echo "KAIROS_SEED_PASSWORD_$$role=Copy-$$(openssl rand -hex 8)-1A"; done; } > tests/copy/.keys; }
	$(COPY) up -d
	$(COPY) exec -T api python scripts/load_demo_dataset.py

copy-down:
	$(COPY) down --volumes

# The test files that are not in tests/unit.txt: they write, so they run on the copy only.
test-copy:
	$(COPY) exec -T api pytest -q -W ignore $$(ls tests/test_*.py | grep -vxFf tests/unit.txt) tests/copy/test_proof.py

test-connectors:
	docker run --rm -v "$(CURDIR)/backend/connectors:/src" -w /src golang:1.26-alpine go test ./...

# The mounts are what the check on the links in docs/ reads; without them it skips.
test-frontend:
	docker compose run --rm --no-deps \
		$(foreach p,docs backend benchmark db infra tests tools README.md .env.example,-v "$(CURDIR)/$(p):/$(p):ro") \
		kairos-frontend npx vitest run

# Per-layer smoke + latency table (append ARGS=--full for the slow LLM/VLM checks)
verify:
	docker compose exec kairos-backend-api python benchmark/verify_layers.py $(ARGS)

# The 46-question benchmark. Calls the model once per question; ARGS=--retrieval-only does not.
benchmark:
	docker compose exec kairos-backend-api python benchmark/run_benchmark.py $(ARGS)

# Layer-0 deployment gate. Exits non-zero when the candidate model regresses against the
# incumbent baseline, so it can gate a release:  make model-gate MODEL=nvidia/nemotron-3-nano-omni-30b-a3b-reasoning
# Reports only — halting extraction per asset class additionally requires MODEL_GATE_ENFORCE=true.
model-gate:
	$(API_RUN) kairos-backend-api python scripts/run_model_validation.py --model-name $(MODEL) $(ARGS)

# ARCHITECTURE.md §7 — query-performance regression check for graph schema changes.
# Asserts plan SHAPE (anchored queries resolve through an index seek), not timings: the
# regression this catches is `asset_id_unique` going missing and the Layer 4 hot path
# silently degrading to a NodeByLabelScan, which returns correct rows and fails nothing.
# Run it after any change to db/neo4j/init_schema.cypher or a hot-path query.
.PHONY: graph-perf editor-types
# Lets an ordinary VS Code window read the packages: copies them out of the images to ~/.cache, outside the project.
# Nothing there is installed or run. Run it again after a package changes, then reload the window.
EDITOR_TYPES = $(HOME)/.cache/kairos-editor
editor-types:
	mkdir -p $(EDITOR_TYPES)/python $(EDITOR_TYPES)/node_modules .vscode
	docker run --rm --entrypoint tar kairos-backend:local -C /opt/venv/lib/python3.12/site-packages -cf - . | tar -xf - -C $(EDITOR_TYPES)/python
	docker run --rm --entrypoint sh kairos-frontend:local -c 'cd /app/node_modules && find . -type f \( -name "*.d.ts" -o -name "*.d.mts" -o -name "*.d.cts" -o -name package.json \) | tar -cf - -T -' | tar -xf - -C $(EDITOR_TYPES)/node_modules
	ln -sfn $(EDITOR_TYPES)/node_modules frontend/node_modules
	@test -f .vscode/settings.json || printf '{\n  "python.analysis.extraPaths": ["backend", "benchmark", "$(EDITOR_TYPES)/python"]\n}\n' > .vscode/settings.json

graph-perf:
	docker compose run --rm --no-deps kairos-backend-api python scripts/verify_graph_perf.py

# =============================================================================
# Quality. One-off containers with the versions lint.yml pins; nothing has to be running.
# =============================================================================

RUFF = docker run --rm -v "$(CURDIR)/backend:/src" -w /src ghcr.io/astral-sh/ruff:0.16.0
GO_DIR = -v "$(CURDIR)/backend/connectors:/src" -w /src

lint:
	$(RUFF) check --no-cache .
	docker run --rm $(GO_DIR) golangci/golangci-lint:v2.14.0 golangci-lint run
	docker compose run --rm --no-deps kairos-frontend sh -c "npx tsc --noEmit && npm run lint"

format:
	$(RUFF) check --no-cache --fix .
	docker run --rm $(GO_DIR) golang:1.26-alpine gofmt -w .

# Rewrite the endpoint list in docs/API.md from the routes and the permission policy.
api-docs:
	docker compose run --rm --no-deps -v "$(CURDIR)/infra:/app/infra:ro" -v "$(CURDIR)/docs:/app/docs" \
		kairos-backend-api python scripts/api_table.py docs/API.md infra/policies/kairos.rego

# What CI gates, in one command. Run it before a push.
check: build-images lint test-unit test-connectors test-frontend

# An image older than the lock file or next.config.ts gives false results.
build-images:
	docker compose build -q kairos-backend-api kairos-frontend
