"""
How well the limits documents set are read (`api/services/limits.py`), on twenty passages the reader was not
built on: `benchmark/limits_unseen.json`, whose answers were fixed before the first run.

A passage is right when every expected limit is read and nothing else is. Graded by plain comparison, never by a
model. Touches no store. It calls the model the pipeline reads limits with, `NVIDIA_NIM_MODEL`, which is free.

    docker compose run --rm --no-deps kairos-backend-api python benchmark/run_limits_eval.py
"""

import asyncio
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = ["/app", str(HERE.parent / "backend")]

from api.config import get_settings  # noqa: E402
from api.services.limits import _parts, per_asset, read_limits, same_value  # noqa: E402
from api.services.ner import NERService  # noqa: E402

PAUSE_S = 1.7  # the free tier takes 40 calls a minute


async def main() -> None:
    data = json.loads(Path(sys.argv[1] if len(sys.argv) > 1 else HERE / "limits_unseen.json").read_text())
    for case in data["cases"]:  # [equipment, kind, name, value], or the kind and the name as one: MAX_OIL_LEVEL
        case["answers"] = [a if len(a) == 3 else [a[0], f"{a[1]}_{a[2]}", a[3]] for a in case["answers"]]
    names, ner, right, wrong, unread = {n: n for n in data["register"]}, NERService(get_settings().NVIDIA_NIM_MODEL), 0, 0, 0
    for n, case in enumerate(data["cases"], 1):
        limits, everything = await read_limits(case["text"], names, ner.ask)
        await asyncio.sleep(PAUSE_S)
        clear, unclear = per_asset(limits, None)
        got = [(r["asset_id"], r["parameter"], r["value"]) for r in clear]

        def hits(g: tuple, a: list) -> bool:
            """The same equipment, value and kind of limit, and a word of its name in common."""
            (kind_g, core_g, of_g, _), (kind_a, core_a, of_a, _) = _parts(g[1]), _parts(a[1])
            return g[0] == a[0] and kind_g == kind_a and bool((core_g | of_g) & (core_a | of_a)) and same_value(g[2], a[2]) is True

        extra = [g for g in got if not any(hits(g, a) for a in case["answers"])]
        missed = [a for a in case["answers"] if not any(hits(g, a) for g in got)]
        if case.get("either") and len(missed) < len(case["answers"]):
            missed = []
        ok = everything and not extra and not missed
        right, wrong, unread = right + ok, wrong + len(extra), unread + (not everything)
        print(f"{n:2} {'right' if ok else 'WRONG'} {case['text'].splitlines()[0][:60]}")
        for title, rows in (("not read", missed), ("should not be stored", extra), ("sent to a person", unclear)):
            for row in rows:
                print(f"     {title}: {row if not isinstance(row, dict) else (row['asset_id'], row['parameter'], row['value'])}")
    print(f"\n{right} of {len(data['cases'])} passages right, {wrong} wrong values stored, {unread} not answered by the model")


if __name__ == "__main__":
    asyncio.run(main())
