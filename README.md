<img width="2048" height="918" alt="image" src="https://github.com/user-attachments/assets/92f54712-99e9-4e93-aadc-b3105b897372" /><div align="center">
</div>

<div align="center">

[Live Demo](https://kairos.deterium.xyz) · [Solution](./docs/ARCHITECTURE.md) · [Demo Video](https://drive.google.com/file/d/18ZO95MckNtESg-Z2ruRBNnKq6JyB57rP/view) · [Documentation](./docs/)

**Kairos turns a plant's scattered maintenance records and documents into cited answers, early warnings and pre-job briefs, so teams make repair and safety decisions on evidence instead of memory.**

A 13-layer platform organised into five planes: **perception, knowledge, governance, retrieval, and delivery**. A FastAPI core orchestrates five datastores, durable Temporal workflows, Celery workers, and Go OT connectors, with a Next.js interface on top.

![Python](https://img.shields.io/badge/Python-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)
![Go](https://img.shields.io/badge/Go-00ADD8?style=flat-square&logo=go&logoColor=white)
![Temporal](https://img.shields.io/badge/Temporal-111111?style=flat-square&logo=temporal&logoColor=white)
![Celery](https://img.shields.io/badge/Celery-37814A?style=flat-square&logo=celery&logoColor=white)
![OPA](https://custom-icon-badges.demolab.com/badge/OPA-7D9199?style=flat-square&logo=opa&logoColor=white)
![Neo4j](https://img.shields.io/badge/Neo4j-018BFF?style=flat-square&logo=neo4j&logoColor=white)
![Qdrant](https://img.shields.io/badge/Qdrant-FF0000?style=flat-square&logo=qdrant&logoColor=white)
![Elasticsearch](https://img.shields.io/badge/Elasticsearch-005571?style=flat-square&logo=elasticsearch&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?style=flat-square&logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-DC382D?style=flat-square&logo=redis&logoColor=white)
![Next.js](https://img.shields.io/badge/Next.js-000000?style=flat-square&logo=nextdotjs&logoColor=white)
![React](https://img.shields.io/badge/React-20232A?style=flat-square&logo=react&logoColor=61DAFB)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?style=flat-square&logo=typescript&logoColor=white)
![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-06B6D4?style=flat-square&logo=tailwindcss&logoColor=white)
![NVIDIA NIM](https://img.shields.io/badge/NVIDIA_NIM-76B900?style=flat-square&logo=nvidia&logoColor=white)
![Groq](https://custom-icon-badges.demolab.com/badge/Groq-F55036?style=flat-square&logo=groq&logoColor=white)
![Jina](https://img.shields.io/badge/Jina-009191?style=flat-square)
![AWS](https://custom-icon-badges.demolab.com/badge/AWS-232F3E?style=flat-square&logo=aws&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?style=flat-square&logo=docker&logoColor=white)
![Caddy](https://img.shields.io/badge/Caddy-1F88C0?style=flat-square&logo=caddy&logoColor=white)
![OpenTelemetry](https://img.shields.io/badge/OpenTelemetry-000000?style=flat-square&logo=opentelemetry&logoColor=white)
![Grafana](https://img.shields.io/badge/Grafana-F46800?style=flat-square&logo=grafana&logoColor=white)

</div>

---

## Table of Contents

- [Overview](#overview)
- [How It Works](#how-it-works)
- [Key Capabilities](#key-capabilities)
- [Tech Stack](#tech-stack)
- [Quick Start](#quick-start)
- [Supply-Chain Security](#supply-chain-security)
- [Repository Layout](#repository-layout)
- [License](#license)

---

## Overview

Asset-intensive facilities, such as refineries, plants, pipelines, and power stations, run on knowledge scattered across disconnected systems. P&IDs live in one archive, maintenance history in another, standard operating procedures in a third, inspection records and regulatory filings elsewhere again. A technician standing in front of a failing pump cannot see that the same seal failed twice before, that the OEM revised the spec eighteen months ago, or that an isolation valve is overdue for inspection. The most dangerous gaps are the ones nobody knows to query, and the people who hold that context in their heads are retiring faster than they are being replaced.

**Kairos** turns that fragmented, tribal knowledge into a single **governed, temporal knowledge graph** and delivers the right information to the right person at the exact moment it is needed, doing so *proactively* with a source citation behind every claim. It ingests heterogeneous documents, extracts and links their entities, records how every fact changes over time, and surfaces answers, briefs, root-cause analyses, and compliance evidence on any device.

Three principles run through the entire platform:

> **Never assert without provenance. Never auto-promote unverified input. Refuse rather than hedge on a safety-critical question.**

These principles are enforced in the data model (every fact is an edge that carries its own authority and verification status), in the ingestion pipeline (low-confidence extractions are quarantined for a human, never silently trusted), and in the copilot (safety-critical queries return an explicit refusal card instead of a plausible guess).

## How It Works

At its core Kairos is a pipeline: raw industrial artifacts go in one end, and governed, cited, point-of-action intelligence comes out the other. Between them sits a knowledge graph that remembers not just *what* is true but *when* it was true and *how sure* we are.

```mermaid
flowchart TB
    CLIENT["Point of action<br/>Next.js · field and desktop"]
    CORE["Application core<br/>FastAPI · OPA · Auth"]
    ORCH["Async orchestration<br/>Temporal · Celery · Go connector"]
    SVC["Intelligence services<br/>Perception · Synthesis · Governance"]
    DATA[("Knowledge and data stores<br/>Neo4j · Qdrant · Elasticsearch · Aurora DSQL · S3 · Cognito")]
    EXT["Model plane<br/>Nebius · NVIDIA NIM · Groq · Jina"]
    HUM(["Human authority<br/>review · promote · sign off"])
    OBS["Observability<br/>OTEL to Grafana Cloud"]

    CLIENT -->|HTTPS| CORE
    CORE -->|ingest and events| ORCH
    CORE -->|query| SVC
    ORCH --> SVC
    SVC <-->|read and write| DATA
    SVC -->|inference| EXT
    SVC <-->|nothing becomes canonical without this| HUM
    CORE -.-> OBS
    ORCH -.-> OBS

    classDef edge fill:#fff1ea,stroke:#d93400,color:#5c1600
    classDef core fill:#f6f5f3,stroke:#0b1015,color:#0b1015
    classDef work fill:#f0ede8,stroke:#6b6259,color:#3a342d
    classDef think fill:#fdf4e6,stroke:#a66a00,color:#4a3000
    classDef store fill:#edf1f4,stroke:#3e5c6b,color:#1e2e36
    classDef ext fill:#f7f5f2,stroke:#9a9086,color:#4a443d,stroke-dasharray:4 3
    classDef human fill:#e9f2ec,stroke:#2f6b3e,color:#1b3f25
    class CLIENT edge
    class CORE core
    class ORCH work
    class SVC think
    class DATA store
    class EXT ext
    class HUM human
    class OBS ext
```

1. **Ingest & perceive.** Documents, events, and voice notes enter through one gate. OCR and NER lift entities (including equipment tags, process parameters, regulatory clauses, people, and dates) out of unstructured text; P&ID drawings are parsed into a connected topology. Files are stored byte-for-byte in an immutable, SHA-256-deduplicated vault.
2. **Link into the graph.** Extracted facts become **edges** in a temporal knowledge graph. Each edge carries six governance properties (validity window, authority level, source document, confidence, verification status) so the graph can answer *what was known on any past date* and show how a fact was later superseded.
3. **Govern.** Nothing unverified reaches an operator by accident. Contradictions surface as conflicts (administrative ones resolve in-app; engineering ones route through Management of Change); low-confidence extractions sit in a one-way quarantine that only a human can promote; an SPC circuit breaker halts ingestion for an asset class whose override rate spikes; a model gate blocks extraction models that fail a precision/recall bar.
4. **Retrieve & deliver.** The copilot answers questions with hybrid retrieval (graph + vector + exact) and mandatory citations, refusing outright on safety-critical parameters. Operational events assemble **proactive briefs** — governed by an EEMUA-191 push ceiling so operators are never flooded — and everything reaches the field on a mobile-first, offline-capable interface built from the same component set as the desktop workspace.

For the full design, including the 13-layer breakdown, knowledge-graph mechanics, OT virtualization, and the dual-track governance model, see **[docs/ARCHITECTURE.md](./docs/ARCHITECTURE.md)**.

## Key Capabilities

- **Universal document ingestion:** PDFs, engineering drawings, scanned/handwritten forms, and multi-script (Hindi / Hinglish) text flow through an OCR → NER → graph-linking → indexing pipeline into an immutable, deduplicated vault.
- **Temporal knowledge graph:** every fact is a time-bounded edge with authority, provenance, confidence, and verification status; query the past, watch knowledge get superseded, never lose history.
- **Expert copilot:** hybrid retrieval with citations, confidence scores, phase-gated synthesis, and explicit refusal on safety-critical queries, on mobile for technicians, not just desktops for engineers.
- **Proactive briefs:** events (work orders, PTWs, tag-outs, inspections, alarms) assemble contextual briefs, rate-limited by an EEMUA-191 governor and suppressed by plant state. Permit-to-Work briefs require **two distinct authenticated signatures** — the issuing engineer acknowledges, a second authority countersigns.
- **Maintenance & RCA intelligence:** fuses work-order history, failure records, OEM manuals, and inspection findings into root-cause timelines and hypotheses, with a blast-radius view of everything a change affects.
- **Governed accuracy:** dual-track conflict resolution, human-only quarantine promotion, Management-of-Change, SLA escalation, an SPC circuit breaker, and a per-asset-class model gate. Extracted P&ID topology stays *candidate* until an engineer confirms it element by element.
- **Compliance cockpit:** regulatory clauses (OISD, ISO 45001, Factory Act, PESO) mapped against current procedures, automatic gap detection, and human-signed audit-evidence packs.
- **Knowledge capture at the cliff:** micro-interviews and voice capture pull undocumented expertise out of departing experts before it walks out the door.

## Tech Stack

| Layer | Technology |
|---|---|
| **Backend** | FastAPI (Python 3.12), Temporal (durable workflows), Celery (task queues), Go (Gin) OT connectors |
| **Datastores** | Neo4j Aura (graph, cloud), Qdrant Cloud (vector), Elasticsearch (exact), Redis Cloud (streams/cache), Aurora DSQL (tables), Amazon S3 (files), Amazon Cognito (sign-in) |
| **AI models** | Nebius Token Factory (LLM), NVIDIA NIM (LLM fallback · NER · OCR · drawings), Groq Whisper (STT), Jina (embeddings). Cloud-only, no local weights. Synthesis runs on Nemotron 3 through a provider cascade (`services/model_providers.py`): Nebius Token Factory serving Super 120B, then NVIDIA NIM serving Ultra 550B, then the fallbacks OpenRouter (Llama 3.1 70B), Gemini and Ollama. A tier with no key is skipped |
| **Frontend** | Next.js 16, React 19, Tailwind CSS v4, TypeScript (strict) |
| **Platform** | Docker Compose, AWS ([Lambda](./docs/DEPLOY.md#18-aws-lambda) for the API, [Amplify](./docs/DEPLOY.md#12-the-website-on-amplify) for the website, EC2 for search and workers), OPA (authz), AWS Parameter Store (secrets), OpenTelemetry → Grafana Cloud (traces + metrics), GitHub Actions (checks, and a deploy on every push to `main`) |

Prices, free limits, current use and how long it all lasts: **[docs/DEPLOY.md § 2](./docs/DEPLOY.md#2-services-limits-and-cost)**.

## Quick Start

Everything runs in Docker: no local Python, Node or Go.

**Prerequisites:** Docker Desktop · Make

```bash
# 1. Clone and configure
git clone https://github.com/kr7shnasomani/kairos.git
cd kairos
cp .env.example .env          # add your AWS, Neo4j, Qdrant, NVIDIA NIM and Jina keys (Groq for voice notes)

# 2. Make your AWS stores, and put the names these print in .env (docs/INFRA.md, First time on AWS)
tools/vault_bucket.sh YOUR-BUCKET http://localhost:3000   # files
tools/user_pool.sh                                        # sign-in
make init-dsql                                            # tables

# 3. Boot the full platform
make dev

# 4. Prepare your stores (writes to the ones named in .env)
make init-all
make seed                     # regulations and user accounts

# 5. Load the sample documents (ARGS=--fast: records and events only)
make load-dataset
```

Then open the frontend at **[http://localhost:3000](http://localhost:3000)**.

Before a push, run `make check`: it lints and runs every test that needs no stack. Ports, local stores and every other command are in [`docs/INFRA.md`](./docs/INFRA.md).

**User accounts** (made by `make seed`, sign in at `/login`):

| Email | Role | Sees |
|---|---|---|
| `admin@kairos.local` | admin | everything, incl. model gate / plant state / MDM |
| `engineer@kairos.local` | engineer | full desktop workspace |
| `reliability@kairos.local` | reliability | staff workspace **+ the one-way quarantine gate** — the only non-admin role that may promote unverified knowledge |
| `compliance@kairos.local` | compliance | read-only: compliance cockpit + audit trail |
| `field_worker@kairos.local` | field_worker | mobile-first field app (hamburger navigation) |
| `demo@kairos.local` | demo | the one-click demo: reads everything, changes only the showcase plant |

Passwords are not in the repository. Set one per role in your gitignored `.env`
(names in `.env.example`) before `make seed`, which refuses to run without them:
`KAIROS_SEED_PASSWORD_ADMIN`, `KAIROS_SEED_PASSWORD_ENGINEER`, `KAIROS_SEED_PASSWORD_FIELD_WORKER`,
`KAIROS_SEED_PASSWORD_RELIABILITY`, `KAIROS_SEED_PASSWORD_COMPLIANCE`, `KAIROS_SEED_PASSWORD_DEMO`.

## Supply-Chain Security

Compromised packages usually attack in one of three ways: through an install script, through a
malicious version installed within hours of its release, or by swapping the contents of a version
already in use. Kairos is set up so that none of these reach a developer machine, CI, Docker
or the server.

| Guard | Where | Effect |
|---|---|---|
| No install scripts | `.npmrc` `ignore-scripts=true`, `strict-allow-scripts=true` (frontend, deck) | npm dependencies cannot run code during install. |
| 7-day minimum age | `.npmrc` `min-release-age=7` | npm will not pick a version published less than a week ago. |
| Exact versions | `package.json` (no `^` ranges), `.npmrc` `save-exact=true` | Versions change only through a reviewed commit. |
| Lockfile installs only | `npm ci` in the Dockerfile and in CI | Every install gets exactly the committed versions. |
| Hash-locked Python | `backend/requirements.txt`, compiled from `requirements.in` by pip-compile | Every Python package, transitive ones included, is pinned with its sha256. The image installs with `--require-hashes`, so an unlisted or altered package fails the build. |
| Signature check | CI step `npm audit signatures` | Every npm package must carry a valid registry signature. |
| Vulnerability gates | `deps-audit.yml` (pip-audit, npm audit, govulncheck), `dependency-review.yml` on pull requests, Dependabot | A known high or critical advisory fails CI or blocks the pull request. |
| Update cooldown | `.github/dependabot.yml` `cooldown` | Dependabot proposes a version 7 days after release (14 for a major in pip, npm and Go). Security updates skip it. |
| Pinned base images | `FROM image:tag@sha256:...` in every Dockerfile | A re-pushed tag cannot change what we build on. Dependabot moves the digest. |
| Pinned service images | `docker-compose.yml` (Caddy, Redis, Postgres) | The server runs the image that was reviewed. Dependabot proposes the next one. |
| Pinned CI actions | `.github/workflows/*.yml` | Actions are pinned to commit SHAs, checkout does not keep the GitHub token, and every workflow defaults to a read-only token. |
| Image attestations | `docker-publish.yml`, `release.yml` | Published images carry SLSA provenance and an SBOM. `docker-publish.yml` also signs them with cosign. |

Node 24 (npm 11) runs everywhere, in Docker and in CI, so every `.npmrc` setting applies.
Go modules are verified against `go.sum` and the Go checksum database on every build.

Working rules:

- Everything runs in Docker, installs included: the host keeps no `node_modules` or Python packages.
  Install with `npm ci` and add or bump an npm package with `npm install <name>` inside the container,
  so `.npmrc` still applies. Do not pass `--ignore-scripts=false` or `--dangerously-allow-all-scripts` to get past an
  error. Find out why it failed first.
- Python: edit `backend/requirements.in`, then regenerate the lock with the pip-compile command in
  the header of `backend/requirements.txt`. Never edit the lock by hand.
- The deck's `./build.sh --assets` needs puppeteer's browser, which install scripts used to
  download. Fetch it once with `npx puppeteer browsers install` (see `deck/README.md`).
- Keep the dependency list short. Every package is code that runs on your machine.

**Exception: security patches.** A fix for a published advisory can be newer than 7 days. Such a version may be installed before the 7 days are up only when all of
these hold:

1. It fixes a published advisory (a GHSA or CVE, reported by `npm audit`, pip-audit or Dependabot)
   that affects a version we ship or build with.
2. It is the smallest bump that contains the fix, from the package's own registry entry.
3. The override applies to that one command and that one package:
   `npm install <name>@<version> --min-release-age=0`. Never change `.npmrc` for it.
4. The commit message names the advisory ID.

Dependabot security updates skip the cooldown on their own, so they need no exception. To report a
vulnerability in Kairos itself, see [`SECURITY.md`](SECURITY.md).

## Repository Layout

Kairos is a monorepo: a Python backend, a Next.js frontend, a shared demo dataset, and the infrastructure to run it all locally.

```text
kairos/
├── backend/            # Python platform (FastAPI API, Temporal workflows, Celery + Go OT workers)
│   └── scripts/        # In-container Python: init · seed · backfill · verification (`python scripts/X.py`)
├── frontend/           # Next.js point-of-action web app (field mobile + desktop)
├── benchmark/          # Retrieval/answer-quality harness + grader (results in RESULTS.md)
├── dataset/            # Golden demo + benchmark corpus (docs · events · telemetry)
├── db/                 # Neo4j Cypher schema · table schema · pending migrations
├── docs/               # Documentation
├── fixtures/           # Backend mock-by-design data (P&ID topology fallback, test audio)
├── infra/              # Caddy (HTTPS) · AWS Lambda · OPA policies · Temporal config · Grafana Cloud
├── tests/              # Backend tests (`make test-unit`; see docs/TESTS.md)
├── tools/              # Host-side dev tooling: authz-policy check · deploy scripts · diagram + screenshot renderers
├── docker-compose.yml  # Full local infrastructure
├── Makefile            # Project lifecycle commands
├── CLAUDE.md           # Rules for contributors and AI agents
└── README.md
```

Each major area has its own deep-dive in the docs folder.

## License

Proprietary, all rights reserved. Copyright (c) 2026 Krishna Somani. See [`LICENSE`](LICENSE); no use,
copying or redistribution is permitted without written permission from the copyright owner.
Files under `.claude/skills/` are third-party and keep the licence stated in each one.
