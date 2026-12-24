# System diagrams

Seven diagrams of the system: one overview and one drill-down for each of its parts. This page is their only home. The landing page's **System design** section is a separate,
animated map ([FRONTEND.md](./FRONTEND.md#the-system-map-on-the-landing-page)).

The overview carries **block names only**: every box in it has its own diagram below. Keep that split, or the overview stops being readable and repeats a drill-down that says it better.

---

## Palette

Built from the landing page's own tokens, not invented. `--lp-bg`/`--lp-surface` `#ffffff`,
`--lp-ink` `#0b1015`, `--lp-line` `#e5e3df`, accent `#ff3c00` / `#d93400` / `#cc3100`.

The landing page is **deliberately single-theme light** — `--lp-bg` is defined once and never
redefined under `[data-theme="dark"]` — so these are tuned for a white ground only. If that ever
changes, the fills need a dark set.

Colour carries meaning rather than decoration, and it is the same meaning on every tab:

| Class | Role | Fill / stroke |
|---|---|---|
| `edge` | Where a human touches the system | `#fff1ea` / `#d93400` — accent family |
| `core` | Request path | `#f6f5f3` / `#0b1015` |
| `work` | Async and background | `#f0ede8` / `#6b6259` |
| `think` | Model-backed reasoning | `#fdf4e6` / `#a66a00` |
| `store` | Persistent state | `#edf1f4` / `#3e5c6b` — the one cool hue, so storage separates at a glance |
| `ext` | Outside Kairos | `#f7f5f2` / `#9a9086`, dashed |
| `human` | Human authority gate | `#e9f2ec` / `#2f6b3e` |
| `stop` | Refusal / hard gate | `#f5e1dc` / `#9a3324` |

Green and brick appear **only** on the human gate and the refusal path. That is the point: the two
places the system declines to act on its own are the two places the eye should land.

---

## `overview` — the complete architecture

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

---

## `client` — Point of action

```mermaid
flowchart TB
    subgraph SHELL["App shell"]
        ROLE["use-role.ts<br/>one central guard, not per page"]
        NAV["every page · 6 roles"]
        ROLE --> NAV
    end

    subgraph FIELD["Field · mobile-first"]
        BRIEF["Briefs and acknowledgement"]
        VOICE["Voice capture"]
        DEV["Physical deviation flag"]
        ELIC["Interview answers"]
        QUEUE[("IndexedDB write queue<br/>syncs when the radio returns")]
        BRIEF ~~~ VOICE ~~~ DEV ~~~ ELIC --> QUEUE
    end

    subgraph DESK["Desktop workspace"]
        COP["Copilot<br/>multi-turn, per-turn as-of"]
        GRAPH["Knowledge graph · React Flow"]
        GOV["Governance<br/>conflicts · quarantine · MoC"]
        COMP["Compliance cockpit<br/>gaps · audit packs"]
        COP ~~~ GRAPH ~~~ GOV ~~~ COMP
    end

    API["FastAPI"]

    NAV --> FIELD
    NAV --> DESK
    FIELD -->|"live data only, no sample data to fall back to"| API
    DESK --> API

    classDef edge fill:#fff1ea,stroke:#d93400,color:#5c1600
    classDef core fill:#f6f5f3,stroke:#0b1015,color:#0b1015
    classDef store fill:#edf1f4,stroke:#3e5c6b,color:#1e2e36
    class ROLE,NAV,BRIEF,VOICE,DEV,ELIC,COP,GRAPH,GOV,COMP edge
    class QUEUE store
    class API core
```

---

## `core` — Application core

```mermaid
flowchart TB
    IN["HTTPS request"] --> MW

    subgraph MW["Middleware · outermost first"]
        TEL["OTEL telemetry"]
        RL["Rate limit"]
        OPA["OPA authorization<br/>fails closed · gates reads and writes<br/>OPTIONS never gated"]
        TEL --> RL --> OPA
    end

    MW --> DEP

    subgraph DEP["Request dependencies"]
        TOK["resolve_token · RS256<br/>one verifier, cached"]
        SITE["site_scope<br/>from the token, never the query string"]
        TOK --> SITE
    end

    DEP --> R

    subgraph R["Routers"]
        R1["assets · documents · search"]
        R2["events · briefs · governance"]
        R3["compliance · elicitation · annotations · audit"]
    end

    R --> S["Services<br/>routers stay thin, logic lives here"]

    classDef edge fill:#fff1ea,stroke:#d93400,color:#5c1600
    classDef core fill:#f6f5f3,stroke:#0b1015,color:#0b1015
    classDef stop fill:#f5e1dc,stroke:#9a3324,color:#5c1a12
    class IN edge
    class RL,TEL,TOK,SITE,R1,R2,R3,S core
    class OPA stop
```

---

## `orch` — Async orchestration

```mermaid
flowchart TB
    subgraph TMP["Temporal · durable ingestion, resumes after a crash"]
        direction TB
        T1["store_in_vault<br/>SHA-256"]
        T2["run_ocr<br/>native · OCR · P&amp;ID vision"]
        T3["run_ner"]
        T4["link_to_graph"]
        T5["index_vectors"]
        T6["index_text"]
        T7["mark_complete"]
        T1 --> T2 --> T3 --> T4
        T4 --> T5 --> T7
        T4 --> T6 --> T7
    end

    subgraph CEL["Celery · 6 queues"]
        Q["ingestion · extraction<br/>attribution · transcription<br/>elicitation · validation"]
        BRIEFS["Brief engine"]
        Q ~~~ BRIEFS
    end

    subgraph BUS["Events · posted to the API"]
        EV["8 kinds of event<br/>work order · PTW · handover · alarm<br/>tag-out · inspection · deviation · plant state"]
        NORM["Normalization<br/>dedup and correlate"]
        EV --> NORM
    end

    subgraph GO["Go connector"]
        OT["/ot/query · /ot/connectors"]
        EAM["EAM sync"]
        EAM ~~~ OT
    end

    HIST[("Plant historian")]
    GOVR["EEMUA governor, in the inbox<br/>6 briefs per operator per hour<br/>PTW always exempt"]

    NORM --> BRIEFS --> GOVR
    OT <-->|"queried in memory, never stored"| HIST

    classDef work fill:#f0ede8,stroke:#6b6259,color:#3a342d
    classDef core fill:#f6f5f3,stroke:#0b1015,color:#0b1015
    classDef store fill:#edf1f4,stroke:#3e5c6b,color:#1e2e36
    classDef ext fill:#f7f5f2,stroke:#9a9086,color:#4a443d,stroke-dasharray:4 3
    classDef edge fill:#fff1ea,stroke:#d93400,color:#5c1600
    class T1,T2,T3,T4,T5,T6,T7,Q,EV,NORM work
    class GOVR,BRIEFS edge
    class OT,EAM core
    class HIST ext
```

---

## `svc` — Intelligence services

```mermaid
flowchart TB
    subgraph P["Perception · Layer 3"]
        direction LR
        P1["PyMuPDF native path"]
        P2["NIM Nemotron OCR"]
        P3["P&amp;ID vision to topology JSON"]
        P4["NER · NIM to Ollama to regex"]
        P5["Groq Whisper"]
    end

    subgraph RET["Retrieval and synthesis · Layer 11"]
        direction TB
        R1["Exact · Elasticsearch"]
        R2["Semantic · Qdrant"]
        R3["Graph links · Neo4j<br/>only when an asset is given"]
        RRF["RRF fusion, then authority re-rank"]
        GATE{"Safety gate<br/>evidence, then result"}
        SYN["Answer with mandatory citations"]
        REF["Refusal card<br/>sources returned, no answer"]
        R1 --> RRF
        R2 --> RRF
        R3 --> RRF
        RRF --> GATE
        GATE -->|clears| SYN
        GATE -->|insufficient evidence| REF
    end

    subgraph G["Governance · Layers 6 and 7"]
        direction TB
        G1["Quarantine · one-way gate"]
        G2["Conflicts · administrative vs engineering"]
        G3["MoC · signature-verified webhook"]
        G4["Model gate and SPC circuit breaker"]
        G2 --> G3
    end

    HUM(["Human authority"])
    CANON[("Canonical graph")]

    P4 -->|confidence below 0.7| G1
    P --> RET
    G1 <--> HUM
    G3 <--> HUM
    G3 -->|only after sign-off| CANON

    classDef think fill:#fdf4e6,stroke:#a66a00,color:#4a3000
    classDef core fill:#f6f5f3,stroke:#0b1015,color:#0b1015
    classDef store fill:#edf1f4,stroke:#3e5c6b,color:#1e2e36
    classDef human fill:#e9f2ec,stroke:#2f6b3e,color:#1b3f25
    classDef stop fill:#f5e1dc,stroke:#9a3324,color:#5c1a12
    class P1,P2,P3,P4,P5,RRF,SYN think
    class R1,R2,R3,G1,G2,G3,G4 core
    class GATE,REF stop
    class HUM human
    class CANON store
```

---

## `data` — Knowledge and data stores

```mermaid
flowchart LR
    NEO[("Neo4j Aura<br/>temporal graph")]
    QD[("Qdrant Cloud<br/>vectors")]
    ES[("Elasticsearch<br/>exact match")]
    SUPA[("Aurora DSQL: tables<br/>S3: files · Cognito: login")]

    N1["6 node types · every KNOWLEDGE_EDGE carries all six:<br/>valid_from · valid_to · authority_level<br/>document_id · confidence · verification_status"]
    Q1["payload indexes are mandatory<br/>a filter without one returns 400, silently"]
    E1["tag numbers · clause references · document ids"]
    S1["the vault is immutable<br/>supersede by closing valid_to, never delete"]

    NEO --- N1
    QD --- Q1
    ES --- E1
    SUPA --- S1

    classDef store fill:#edf1f4,stroke:#3e5c6b,color:#1e2e36
    classDef note fill:#f6f5f3,stroke:#c9c4bc,color:#3a342d
    class NEO,QD,ES,SUPA store
    class N1,Q1,E1,S1 note
```

---

## `ext` — Model plane

```mermaid
flowchart LR
    subgraph SYNTH["Synthesis cascade · redundancy across different failure modes"]
        direction TB
        A["Nebius Token Factory<br/>nemotron-3-super-120b"]
        B["NVIDIA NIM<br/>nemotron-3-ultra-550b"]
        C["OpenRouter<br/>different model, fallback"]
        D["Gemini<br/>different model family"]
        E["Ollama<br/>offline fallback"]
        A -->|unavailable| B -->|timeout| C -->|quota| D -->|air-gapped| E
    end

    OCR["NIM nemotron-ocr-v2<br/>scanned documents"]
    NER["NIM nemotron-3-nano-omni<br/>entity extraction"]
    VLM["NIM nemotron-3.5-super-vl<br/>P&amp;ID topology"]
    STT["Groq whisper-large-v3<br/>voice capture"]
    EMB["Jina jina-embeddings-v3<br/>1024-dim"]

    GRAPHW[("Graph writes")]
    VEC[("Qdrant vectors")]

    OCR --> NER
    STT --> NER
    NER --> GRAPHW
    VLM --> GRAPHW
    EMB --> VEC

    classDef ext fill:#f7f5f2,stroke:#9a9086,color:#4a443d,stroke-dasharray:4 3
    classDef think fill:#fdf4e6,stroke:#a66a00,color:#4a3000
    classDef store fill:#edf1f4,stroke:#3e5c6b,color:#1e2e36
    class A,B,C,D,E ext
    class OCR,NER,VLM,STT,EMB think
    class GRAPHW,VEC store
```

---

## Changing a diagram

Edit the text above, then render only the ones you changed:

```bash
./tools/render_diagrams.sh core orch
```

It runs in Docker and writes `frontend/public/diagrams/<id>.svg`. The website shows those pictures, so no visitor downloads a diagram library.

- **`overview` and `svc` come out slightly different on every run.** If you did not change them, do not commit them.
- **Keep them narrow.** `A ~~~ B` is an invisible link that stacks two boxes instead of putting them side by side. The page is narrow and the picture is scaled to fit, so a narrower diagram has larger labels. That is why `data` and `ext` run left to right and the rest run top to bottom. If you add a box, compare the width in the `viewBox` before and after.
- **`direction TB` inside `TMP` in `orch` matters.** Without it the seven steps lie side by side and the picture is twice as wide. The steps stay seven boxes because each
  one can fail and resume on its own.
- **No `%%` comments inside a block.** They show up as a stray box.
- **Each diagram states a real rule,** such as the refusal branch in `svc` or the write queue in `client`. Update it when that layer changes in
  [ARCHITECTURE.md](./ARCHITECTURE.md).

They show the product itself, as Docker Compose runs it. Where each part is hosted is in [`DEPLOY.md`](./DEPLOY.md).
