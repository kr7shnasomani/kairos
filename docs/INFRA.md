# Running Kairos locally

Containers, ports, stores and commands. For the live site, prices and free limits see [`DEPLOY.md`](./DEPLOY.md), for tests [`TESTS.md`](./TESTS.md).

## Start

```bash
cp .env.example .env   # then add your keys
aws login              # your AWS sign-in; the containers share it and renew its keys
make dev               # build and start everything
```

The tables, the files and the people are on AWS, with no local version. Fill `DSQL_ENDPOINT`, `DSQL_USER=admin`, `S3_VAULT_HOST`, `COGNITO_USER_POOL_ID` and
`COGNITO_CLIENT_ID` in `.env` ([DATABASE.md](./DATABASE.md#aurora-dsql)). The containers read `~/.aws/config` and `~/.aws/login`. Sign in before the first `make` command: with no `~/.aws/config`, Docker makes an empty folder by that name and `aws login` cannot write its file (remove the folder, then sign in). When pages answer "Server Unavailable", the AWS sign-in has ended: run `aws login` again. If that is not enough, `docker restart kairos-backend-api`.

### First time on AWS

Skip this if the stores exist already. It makes three of your own, with your own AWS sign-in:

1. **Tables.** Create an Aurora DSQL cluster in the AWS console and put its address in `DSQL_ENDPOINT`. Then run `make init-dsql`.
2. **Files.** `tools/vault_bucket.sh YOUR-BUCKET http://localhost:3000` makes the bucket and prints `S3_VAULT_HOST`.
3. **Sign-in.** `tools/user_pool.sh` makes the user pool and prints `COGNITO_USER_POOL_ID` and `COGNITO_CLIENT_ID`.

The two scripts end by giving the live site's AWS roles access. Before the first deploy those roles do not exist, so each script stops there with `NoSuchEntity`. Your own
machine does not need them. Run both again after the first deploy.

### Fill the stores

🛑 **The next commands write to the AWS, Neo4j and Qdrant stores named in `.env`.** Run them only on stores of your own.

```bash
make init-all          # graph schema and vector collections
make seed              # regulations and user accounts
make load-dataset      # the golden documents (ARGS=--fast: records and events only)
```

To start again from nothing: `make nuke`, then all of the above. `make nuke` deletes the local volumes only.

If the cloud stores already hold the data and only your search index is empty, run `make import-search-index`. It restores Elasticsearch from `db/snapshots/` and
writes nowhere else.

The first minutes are slow: the frontend compiles each page on its first visit. A "signal timed out" message then goes away on retry.

## Containers

| Container | Port | What it does |
|---|---|---|
| `kairos-frontend` | [3000](http://localhost:3000) | Next.js website |
| `kairos-backend-api` | [8000](http://localhost:8000/docs) | FastAPI |
| `kairos-celery-worker` | | Background jobs. On the server it also runs the schedule |
| `kairos-temporal-activity-worker` | | The document pipeline |
| `kairos-elicitation-worker` | | Interviews and off-boarding |
| `kairos-backend-go` | 8090 | Plant data connector (Go) |
| `kairos-elasticsearch` | 9200 | Word search |
| `kairos-redis` | 6379 | Cache, event streams and job queue |
| `kairos-temporal`, `kairos-temporal_postgres` | 7233 | Workflow engine and its database |
| `kairos-temporal_ui` | [8088](http://localhost:8088) | Workflow screen |
| `kairos-opa` | 8181 | Permission rules |
| `kairos-neo4j`, `kairos-qdrant` | 7474, 6333 | Only with `--profile local-stores` |
| `kairos-caddy` | 80, 443 | HTTPS on the server, only with `--profile prod` |

**Hosted, not in a container:** Aurora DSQL (tables), Amazon S3 (files), Amazon Cognito (sign-in), Neo4j Aura (graph), Qdrant Cloud (vectors), Grafana Cloud (traces and metrics) and the model
providers. Their keys are in `.env`.

- Every port is open to your own machine only.
- `/health/` is open. `/health/detailed` needs a signed-in user and shows every service.
- The connector wants the `X-Connector-Secret` header on every route but `/health`. Its value is `CONNECTOR_SHARED_SECRET`.
- Between containers use the container name (`http://kairos-opa:8181`), never `localhost`.

### Use local Neo4j and Qdrant

```bash
docker compose --profile local-stores up -d
```

Then in `.env`:

```bash
NEO4J_URI=bolt://kairos-neo4j:7687
NEO4J_USERNAME=neo4j
NEO4J_PASSWORD=kairos_dev_password   # the value of NEO4J_LOCAL_PASSWORD
NEO4J_DATABASE=neo4j
QDRANT_URL=http://kairos-qdrant:6333
QDRANT_API_KEY=
```

## Open the code in VS Code

Nothing is installed on the laptop, so VS Code underlines every import it cannot read. Run this once, and again after a package changes, then choose **Developer: Reload Window**:

```bash
make editor-types
```

It copies the package files out of the two images to `~/.cache/kairos-editor`, outside the project, for VS Code to read. Nothing there is installed or run. It also adds a link `frontend/node_modules` and a `.vscode/settings.json` if there is none (git ignores both). Go files are not covered. Run the code and the tests through Docker as usual.

To run and debug with the VS Code buttons as well, use **Dev Containers: Reopen in Container**. `.devcontainer/` holds the Python, Node and Go packages in one container, because a window can only join one. It starts from `kairos-backend:local`, so build that first. VS Code treats it as another computer, so extensions and chats from the ordinary window are not in it. `.env` looks empty there and there is no AWS sign-in, so no Run or Test button can reach a live store.

## Two Compose files

| File | Used by | What it sets |
|---|---|---|
| `docker-compose.yml` | Server and laptop | Built images, no root, memory limits. Opens 3000 and 8000 to the machine itself |
| `docker-compose.override.yml` | Laptop only, added automatically | Source folders mounted, reload on save, the other ports |

`make prod` names the first file alone and adds Caddy, so the second is never used on the server.

The API and the three Python workers share one image. Containers sit on two networks: `edge` (frontend, API, Caddy) and `internal` (everything behind them), so the
frontend cannot reach a store.

Memory limits add up to about 12 GB. Real use is far lower, but give Docker at least 8 GB.

## What to restart after a change

| You changed | Run |
|---|---|
| Python, TypeScript or Go code | Nothing for the API and frontend, they reload. Workers: `docker compose restart kairos-celery-worker kairos-temporal-activity-worker kairos-elicitation-worker` |
| `.env` | `docker compose up -d --force-recreate kairos-backend-api` and the workers that read it |
| `infra/policies/kairos.rego` | `docker compose restart kairos-opa` |
| `frontend/package.json` | `docker compose up -d --no-deps --build -V kairos-frontend` |
| `backend/requirements.txt` | `docker compose up -d --build` |
| Anything, to match the live images | `make local-refresh` |

## What is in each store

Names are settings in `backend/api/config.py`. Tables and the graph schema are in [`DATABASE.md`](./DATABASE.md).

| Store | Holds |
|---|---|
| Qdrant | `kairos_documents` (document pieces), 1,024 dimensions |
| Elasticsearch | `kairos_assets`, `kairos_documents` |
| Redis database 0 | Cache, counters and the event streams `kairos:events:*` |
| Redis database 1 | Celery |

The showcase plant has its own copies, with `_demo` added to the name. The API creates missing collections and indexes when it starts, and logs an error if it cannot.

**Redis Cloud:** set `REDIS_CLOUD_URL` in `.env` and recreate the containers to use it for both the cache and Celery. Leave it blank for the local container. Its free plan has one
database and does not save to disk.

## Traces and metrics

The API and the Celery worker send traces and metrics to Grafana Cloud when `OTEL_EXPORTER_OTLP_ENDPOINT` is set (`api/middleware/telemetry.py`). Blank turns it off.

| Metric | Counts | Labels |
|---|---|---|
| `kairos_briefs_delivered_total` | Briefs sent | `priority`, `trigger_event_type` |
| `kairos_governor_suppressed_total` | Briefs held back | `reason`: hourly limit or plant state |
| `kairos_ingestion_duration_seconds` | Time from upload to the start of the pipeline | `document_type` |
| `kairos_conflicts_open` | Open conflicts | `track` |

The two dashboards are in `infra/grafana/dashboards-import/`. To load one, use **Import** in Grafana and choose the data sources it asks for.

## Commands

`make help` lists the everyday ones. The rest:

| Command | Does | Writes |
|---|---|---|
| `make verify` | Checks every layer | No |
| `make copy-up`, `test-copy`, `copy-down` | Starts, tests and deletes a throwaway copy of Kairos ([Tests](./TESTS.md#the-throwaway-copy)) | Only in the copy |
| `make graph-perf` | Checks that graph queries use their indexes. Run it after a schema change | No |
| `make model-gate MODEL=<id>` | Scores an extraction model | A result row |
| `make init-dsql` | Creates the tables on Aurora DSQL ([DATABASE.md](./DATABASE.md#aurora-dsql)) | Empty tables only |
| `make sync-check` | Compares this machine, GitHub, the server and the website | No |
| `make generate-showcase` | Rebuilds the showcase files in `dataset/` | Files only |
| `make load-real-site SITE=<folder>` | Loads one real plant's public record from `dataset/real/` ([Real data](./real-data.md)) | Only with `APPLY=1` |
| `make load-showcase`, `redate-showcase`, `reset-showcase`, `redate-demo` | Loads, re-dates or resets the demo data | Only with `APPLY=1` |
| `make restore-superseded DOC=<id>` | Undoes a mistaken supersede | Only with `APPLY=1` |
| `make purge-test-data` | Deletes what the integration tests left | **Yes, at once** |
| `make reset-local` | Empties the graph, vector and search stores, then reloads them. Stops if `.env` names a hosted store | **Yes, at once** |

The scripts behind them are listed in [`BACKEND.md`](./BACKEND.md).

## Files

| Path | What |
|---|---|
| `infra/policies/kairos.rego` | Permission rules |
| `infra/caddy/Caddyfile` | HTTPS, the 30 MB upload limit and security headers |
| `infra/lambda/` | The AWS Lambda package (`DEPLOY.md` §18) |
| `infra/temporal/` | Temporal settings |
| `infra/grafana/` | Dashboards |
