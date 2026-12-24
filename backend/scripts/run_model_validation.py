"""
CLI: run NER model validation against the rolling validation corpus.

Usage (inside Docker):
    python scripts/run_model_validation.py --model-name nvidia/nemotron-3-nano-omni-30b-a3b-reasoning
    python scripts/run_model_validation.py --model-name <m> --no-persist   # don't write audit_log

Outputs per-entity-type precision, recall, F1 and overall metrics to stdout.

TWO THINGS THIS SCRIPT REPORTS BEYOND THE RAW F1
  1. Fallback count. `NERService.extract_entities` degrades to a regex last resort when the model
     call fails or its reply will not parse, and that resort only matches ASSET_TAG. Those documents
     then contribute *regex* output to a score labelled with the model's name — the same
     "authoritative-looking F1 attributed to a model that was never invoked" defect the model-gate
     already had once, surviving as a per-document failure mode. A run with any fallback is marked
     SUSPECT and its F1 is a ceiling, not a measurement.
  2. Persistence. Results are written to `audit_log` as `model_gate_result`, the same row shape the
     app writes, so a CLI run reaches /governance/model-gate instead of vanishing at stdout.
"""

import argparse
import json
import sys

sys.path.insert(0, "/app")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run NER model validation against validation_corpus")
    parser.add_argument("--model-name", required=True, help="Model identifier label for this run")
    parser.add_argument("--no-persist", action="store_true",
                        help="skip the audit_log write (dry run / experimenting)")
    args = parser.parse_args()

    # The worker's own run, so a CLI run is scored, compared and stored exactly like one from the app. It had
    # a copy that stored no regressed classes and compared with failed runs, which cleared a block by mistake.
    from api.services.http import run_with_client
    from workers.model_validation import _run_gate

    result = run_with_client(_run_gate(args.model_name, performed_by="cli", persist=not args.no_persist))
    print(json.dumps(result, indent=2))
    if result.get("fallback_extractions"):
        print(
            f"WARNING: {result['fallback_extractions']} extraction(s) fell back to a non-model path "
            f"{result['extraction_paths']}: F1 is a CEILING, not a measurement.", file=sys.stderr,
        )
    sys.exit(0 if result.get("passed") else 1)


if __name__ == "__main__":
    main()
