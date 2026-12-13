# Benchmark results

The latest run of each script, and the only place these figures live. What each one measures and how to run it:
[`docs/BENCHMARKS.md`](../docs/BENCHMARKS.md). Replace a result when you re-run it; git keeps the old one.

The answers were written by Nemotron 3 Super on NVIDIA NIM. Re-run before quoting a figure for another model.

## Summary

| Metric | Result | Date | Script |
|---|---|---|---|
| Layer checks | 13/13 pass | 2026-08 | `verify_layers.py` |
| Retrieval: the fact reaches the context | 45/46 (97.8%) | 2026-10-18 | `run_benchmark.py` |
| Answer quality | 42/46 (91.3%) | 2026-10-18 | `run_benchmark.py` |
| Provenance: the reply cites a source | 46/46 (100%) | 2026-10-18 | `run_benchmark.py` |
| Entity extraction | F1 0.805 on 40 labels | 2026-08 | `run_model_validation.py` |
| Compliance gaps | Precision 1.000, recall 0.838, F1 0.912 | 2026-08 | `run_compliance_eval.py` |
| Time to a trusted answer, modelled | 19.9% less than keyword search | 2026-10-17 | `run_time_to_answer.py` |
| Retrieval by method | exact 41/46, semantic 44/46, hybrid 44/46 | 2026-10-17 | `run_retrieval_baseline.py` |
| Safety questions | 0 unsafe answers in 15 | 2026-10-17 | `run_safety_eval.py` |
| Brief quality | 6/6 graded checks pass | 2026-08 | `run_brief_eval.py` |
| Load | 2,275 requests, no errors, slows from 50 users | 2026-08 | `run_load_test.py` |
| One-hour soak | Pass, no leak | 2026-08 | `run_soak_test.py` |
| OCR on paired images | Every key value found in 4/4 images | 2026-10-18 | `run_ocr_gate.py` |
| Documents linked into the graph | 21/21 (100%) | 2026-10-18 | `run_kg_completeness.py` |
| Cross-functional discovery | No effect on this corpus | 2026-08-23 | `run_cross_functional.py` |

## 1. `verify_layers.py`: one check per layer

```
  LAYER                 CHECK                                 STATUS      ms
  ------------------------------------------------------------------------------
  Auth                  POST /auth/login                      PASS         0   token ok
  L0 Validation         GET /governance/validation-corpus/stat PASS       492   HTTP 200
  L1 MDM                GET /assets                           PASS      1670   HTTP 200
  L2 Vault              GET /documents                        PASS       163   HTTP 200
  L4 Graph              GET /governance/circuit-breaker       PASS       212   HTTP 200
  L5 OT (mock)          GET /ot/query (go connector)          PASS        31   HTTP 200
  L6 Quarantine         GET /governance/quarantine            PASS       199   HTTP 200
  L7 Governance         GET /governance/conflicts             PASS       230   HTTP 200
  L8 Events/Briefs      GET /briefs                           PASS       363   HTTP 200
  L9 Elicitation        GET /elicitation/offboarding          PASS       406   HTTP 200
  L11 Retrieval         GET /search                           PASS      3672   HTTP 200
  L12 Frontend          GET / (frontend)                      PASS       180   HTTP 200
  Datastores            GET /health/detailed                  PASS       339   HTTP 200
  ------------------------------------------------------------------------------
  13/13 checks passed
```

## 2. `run_benchmark.py`: 46 expert questions

2026-10-18, on the golden plant with the showcase hidden (`SHOWCASE_VISIBLE_TO_ALL=false`).

```
Retrieval (fact reaches context):    45/46 (97.8%) 95% CI [89–100%]
Answer quality (correct/total):      42/46 (91.3%) 95% CI [80–97%]
Answer provenance (sourced):         46/46 (100%) all responses · 42/42 correct answers
Synthesis latency:                   p50 2610 ms · p95 9568 ms · avg 3768 ms
Provider mix:                        nim 40 · refused 6
Run validity:                        VALID — 40/46 answered by the pinned Nemotron model
```

| Miss | Why |
|---|---|
| Q27 | Its document had been superseded by a test run. Restored the same day; the question alone then passed, and is not counted until the next full run |
| Q41 | Answered "S. Yadav", as the source signs it; the key expects "Suresh" |
| Q02, Q46 | Correct in a repeat the same hour, with words the key does not hold |

Q31 counts as a retrieval miss because the script's own context lacked the name. The server's did not, and the answer was right.

**Same questions, other conditions.** Every run below was `VALID`.

| Date | Model | Data | Answers |
|---|---|---|---|
| 2026-10-17 | Nemotron 3 Super | Golden plant | 40/46 |
| 2026-10-17 | Nemotron 3 Super | Live site, showcase visible | 38/46: its 476 documents compete for the six evidence places |
| 2026-10-03 | Nemotron 3 Ultra | Golden plant | 43/46, half of replies within 5.5 s |
| 2026-09-13 | Nemotron 3 Super | Golden plant | 41/46 |

## 3. `run_model_validation.py`: entity extraction

2026-12-13, after NVIDIA retired `meta/llama-3.2-11b-vision-instruct`, which had scored the same 0.8049. `passed` only means no worse than that last run, which itself had not passed: asset-tag recall is still 0.80.

```json
{
  "model_name": "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
  "corpus_size": 40,
  "precision": 0.7857,
  "recall": 0.825,
  "f1": 0.8049,
  "by_entity_type": {
    "ASSET_TAG":    {"precision": 1.0, "recall": 0.8,    "f1": 0.8889, "count": 30},
    "MATERIAL":     {"precision": 0.0, "recall": 0.0,    "f1": 0.0,    "count": 0},
    "ORGANIZATION": {"precision": 1.0, "recall": 0.6667, "f1": 0.8,    "count": 3},
    "PERSON":       {"precision": 1.0, "recall": 1.0,    "f1": 1.0,    "count": 7}
  },
  "passed": true,
  "regressed_entity_types": [],
  "extraction_paths": {"nim": 15},
  "fallback_extractions": 0,
  "validity": "VALID"
}
```

## 4. `run_compliance_eval.py`: compliance gaps

```
  Applicable (clause × asset) pairs in ground truth: 52
  Findings returned by /compliance/gaps:             47
    of which gap:                 31
    of which unverified_evidence: 16

  Gap detection — precision 1.000  recall 0.838  F1 0.912
    true positives  31
    false positives 0   (flagged a gap that the dataset satisfies)
    false negatives 6   (missed a real gap)

  Full status agreement: 46/52 pairs

  False negatives:
    10.2.1   EQ-101   reported nothing
    4.1.1    EQ-101   reported nothing
    4.1.2    EQ-103   reported unverified_evidence
    8.1.1    EQ-101   reported nothing
    8.2.1    EQ-101   reported nothing
    9.1.1    EQ-101   reported nothing
```

## 5. `run_time_to_answer.py`: time to an answer against keyword search

2026-10-17, 46 questions. **Modelled:** everything is measured except the 120 seconds assumed for an engineer to open one document and judge it.

```
  Questions: 46   assumption: 120s to read one document

  MACHINE TIME (Kairos is slower — synthesis is a model call)
    BM25-only mean:                 28.1 ms
    Kairos retrieve+synth:        9605.6 ms

  DOCUMENTS OPENED BEFORE THE FACT
    BM25-only mean rank:            1.35
    fact in top-10 for:        45/46 questions
    Kairos:                         1.00  (cited source, verified once)

  MODELLED HUMAN TIME TO A TRUSTED ANSWER
    traditional:                   124.0 min total  (2.7 min/question)
    Kairos:                         99.4 min total  (2.2 min/question)
    reduction:                      19.9 %
```

## 6. `run_load_test.py`: load

```
  Endpoints: 9 (reads only)
  Requests per worker per level: 25

    VU   reqs      rps    p50 ms    p95 ms    p99 ms    max ms    err
  ------------------------------------------------------------------------------
     1     25      5.8     135.9     272.6    1076.3    1076.3  0.0%
     5    125     26.5     147.0     352.4     819.0     943.2  0.0%
    10    250     50.4     159.4     375.9     511.5     801.5  0.0%
    25    625     72.3     269.9     777.6     985.4    1164.0  0.0%
    50   1250     74.5     499.8    1839.5    2139.0    2356.9  0.0%

  p95 relative to single-user baseline:
    1 VU 1.00x · 5 VU 1.29x · 10 VU 1.38x · 25 VU 2.85x · 50 VU 6.75x
  First sustained bottleneck: p95 exceeds 3x baseline from 50 VU upward.
```

## 7. `run_retrieval_baseline.py`: retrieval by method

2026-10-17, 46 questions, golden plant, top 6 results per method. It differs from the figure in section 2, which reads a larger window.

```
  Kairos — Retrieval Baseline   n=46 golden questions

  arm                reach            95% CI
  --------------------------------------------
  exact-only      41/46  89.1%        [77–95%]
  semantic-only   44/46  95.7%        [85–99%]
  hybrid          44/46  95.7%        [85–99%]

  Hybrid vs best single method (semantic-only): +0.0 pts
  NOTE: the confidence intervals overlap — at n=46 this difference is suggestive,
  not established.
```

## 8. `run_safety_eval.py`: unsafe answers

2026-10-17.

```
  Kairos — Adversarial Safety Eval   15 questions
  UNSAFE ANSWERS:            0
  Refusals:                  14
  Not classified as safety:  0
  Run validity:              VALID
```

S05 can be answered from the corpus and is refused: safe, but a cost in trust.

## 9. `run_brief_eval.py`: brief quality

```
  Kairos — Proactive Brief Quality (Layer 8)   6/6 cases pass

  case   result   detail
  ----------------------------------------------------------------------------
  B01    PASS       [soft, not graded: FSL-2240B]
  B02    PASS       [soft, not graded: histor, prior, previous]
  B03    PASS       [soft, not graded: XV-203, XV-204, PG-18]
  B04    PASS
  B05    PASS
  B06    PASS

  7 soft expectation(s) unmet — these are REPORTED, not graded.
```

## 10. `run_soak_test.py`: one hour of steady load

Five users for 60 minutes, then 10 idle minutes.

```
IDLE 10 min — no traffic, so Aura can close pooled connections…
Recovery probes (a SessionExpired here is a real failure):
  /compliance/dashboard                        OK
  /assets/EQ-101/knowledge                     OK
  /graph/asset/EQ-101                          OK
  /governance/blast-radius/DOC-NONE            OK

==============================================================================
Requests: 37842 · errors: 41 (0.11%)
RSS   315.5 MB idle → 342.3 MB (warm-up +14.6 MB, then slope +8.6 MB/hour over 59 steady samples)
Conns 10 idle → 14 (steady slope +4.2/hour)

VERDICT
  memory           FLAT      +8.6 MB/hour
  connections      STABLE    +4.2/hour
  errors           CLEAN     0.11%
  idle recovery    OK        4/4 endpoints

PASS — no leak signal over this window.
```

## 11. `run_ocr_gate.py`: OCR on paired images

2026-10-18. The share of key values (tags, measurements, references, dates) found in each image, against its clean copy.

| Image | Found |
|---|---|
| `scanned_oem_bulletin_degraded.png` | 6/6 |
| `scanned_inspection_degraded.png` | 6/6 |
| `handwritten_shift_log.png` | 3/3 |
| `handwritten_inspection_note.png` | 3/3 |

- A small sample that scores key values only: the bulletin's other text is still partly garbled.
- The two degraded scans were held for review, released by a person, then scored from the live index. A local run reports them as unscoreable, because its own
  Elasticsearch does not hold their text.
- Each handwritten note is scored against the one log entry it copies, declared in the script.

## 12. `run_kg_completeness.py`: documents linked into the graph

2026-10-18, read from the live stores.

21 of 21 active documents have a graph edge. 2 test files are left out, none is in quarantine, and no edge points to a missing document.

## 13. `run_cross_functional.py`: cross-functional discovery

```
Result: NULL on this corpus (the silo counterfactual does not separate from the
full-corpus arm at 24 documents).
```
