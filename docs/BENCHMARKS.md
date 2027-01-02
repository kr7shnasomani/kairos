# Benchmarks

How each figure is measured and how to run it. The figures themselves are in [`benchmark/RESULTS.md`](../benchmark/RESULTS.md).

Grading uses no model. A model judging a model would give a different score each time, so every answer is checked against fixed key facts.
Only the text under test varies: expect a question or two of difference between runs.

## What each script measures

| Script | Question it answers | Model calls |
|---|---|---|
| `run_benchmark.py` | Are the answers right, sourced and found? 46 questions in 15 categories (`questions.json`) | Yes |
| `run_safety_eval.py` | Does a safety question ever get an unsafe answer? | Yes |
| `run_time_to_answer.py` | How long to a trusted answer, against keyword search? | Yes |
| `scripts/run_model_validation.py` | Does the extractor find the right names and tags? | Yes |
| `run_brief_eval.py` | Does a brief contain what the technician needs? | Embeddings |
| `run_retrieval_baseline.py` | What does each search method find alone? | Embeddings |
| `run_cross_functional.py` | Which questions need documents from more than one department? | Embeddings |
| `run_compliance_eval.py` | Are the compliance gaps the right ones? | No |
| `run_kg_completeness.py` | Is every document linked into the graph? | No |
| `run_limits_eval.py` | Are the limits a document sets read correctly, in wording the reader was not built on? | Yes, a free model |
| `run_ocr_gate.py` | Did OCR read the key values in a scan? | No |
| `verify_layers.py` | Does every layer answer? | Only with `--full` |
| `run_load_test.py` | Where does it slow down as users are added? | Only with `--include-models` |
| `run_soak_test.py` | Does memory or the connection count grow over an hour? | No |

## Run them

Start the stack first (`make dev`). These read the stores named in `.env`. The benchmark adds audit-log rows; everything else it does is a read.

**Before quoting a figure**, set `SHOWCASE_VISIBLE_TO_ALL=false` in `.env` and recreate `kairos-backend-api`. The showcase's documents compete with the golden
ones and lower the score. Set it back afterwards.

```bash
make benchmark ARGS=--retrieval-only   # no model calls
make benchmark                         # the full run: one model call per question
make verify                            # one check per layer
make graph-perf                        # the graph queries still use their indexes
```

The other scripts run inside the API container:

```bash
docker exec kairos-backend-api python benchmark/run_compliance_eval.py
```

For a long run, save as you go, and do not edit `backend/` or `tests/` meanwhile (each save restarts the API):

```bash
docker exec -d kairos-backend-api python benchmark/run_benchmark.py --checkpoint /app/.benchmark_runs/run.jsonl
```

`run_benchmark.py --selftest` checks the grader itself. CI runs it.

## How answers are graded

- **Answer quality:** the answer must state the required facts and not deny them ("not 16.2 bar" is wrong). `must_all` needs every fact, `answer_any` needs one.
- **Retrieval:** the fact is in the text the script gathers from search, the asset's graph and the aliases. The server gathers its own evidence for the answer, so the two
  can differ for a question.
- **Provenance:** every reply lists its sources. A refusal counts, because it is the right reply to a safety question without good evidence.
- **Validity:** quote only a `VALID` run. It is `SUSPECT` when more than 10% of answers came from a fallback model or a question timed out, and `INVALID` when a provider
  refused or returned nothing.
- **Range:** each rate has a 95% Wilson interval. Most categories have 2 or 3 questions, so one answer moves a category a lot.

## What the figures do not show

- **Time to answer is modelled.** It assumes 120 seconds to open and judge one document (`SECONDS_PER_DOCUMENT`). On machine time alone keyword search wins; Kairos saves
  the reading.
- **Compliance** is checked against a table built from the dataset's manifest, apart from the query under test. It shows that the system finds the evidence it was told to look for, not that
  our reading of each regulation is right. No vessel or compressor is in the dataset, so 4 of the 12 clauses are never used.
- **Entity extraction** has only three organisation labels, because the dataset names few.
- **Cross-functional discovery** shows no effect, because a department has about four documents and can search them all.
- **The graph figure counts documents, not assets.** The asset count includes assets left by tests.
- **Load** was measured on a laptop, not on the live server.
