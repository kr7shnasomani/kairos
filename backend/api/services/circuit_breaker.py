"""
Circuit Breaker Service — Layer 7: SPC-Based Extraction Gate.
Z-score test on the latest 7-day override count vs. a baseline of the three weeks before it.
Halts graph writes for an asset_class when z_score > 2.0.
"""

import asyncio
import statistics
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog

from api.config import Settings, get_settings

log = structlog.get_logger(__name__)

_WEEKS = 4  # week 0 is the current 7 days, weeks 1 to 3 are the baseline
_MIN_STD = 1.0
EVERY_CLASS = "All classes"
_NO_CLASS = "unclassified"  # the gate's name for corpus documents with no asset; linking calls that class "unknown"


def _weekly_counts(timestamps: list[str], now: datetime) -> list[int]:
    """Count timestamps into `_WEEKS` strict 7-day windows, window 0 being the latest 7 days.

    Anything older than `_WEEKS * 7` days is dropped rather than folded into the last window
    (that made the oldest bucket 9 days wide). A future timestamp counts as the current week.
    """
    counts = [0] * _WEEKS
    for ts in timestamps:
        days_ago = (now - datetime.fromisoformat(ts.replace("Z", "+00:00"))).total_seconds() / 86400
        week = max(int(days_ago // 7), 0)
        if week < _WEEKS:
            counts[week] += 1
    return counts


class CircuitBreakerService:
    def __init__(self, db, settings: Settings | None = None) -> None:
        self.db = db
        self.settings = settings or get_settings()

    async def _gate_blocked(self) -> frozenset[str]:
        """
        The asset classes the extraction model in use may not write to the graph (Layer 0 model gate).

        Decided here, from the setting and the runs as they stand, and never stored with a run: the
        newest run of *this* model that really reached the model counts. So a candidate's failure
        blocks nothing, a new model name is not covered by the old one's pass, and a run scored on the
        regex fallback (SUSPECT) neither blocks nor releases. A later passing run releases by itself.

        Enforcement goes through the circuit breaker because it is already what halts linking per asset
        class; a second mechanism would be two places to check and two ways to disagree.
        """
        if not self.settings.MODEL_GATE_ENFORCE:
            return frozenset()
        # An error here is raised: with the gate on, "could not check" must not read as "passed".
        result = await asyncio.to_thread(
            lambda: self.db.table("audit_log")
            .select("details")
            .eq("action", "model_gate_result")
            .eq("entity_id", self.settings.NVIDIA_NIM_NER_MODEL)
            .eq("details->>validity", "VALID")
            .order("timestamp", desc=True)
            .limit(1)
            .execute()
        )
        if not result.data:
            return frozenset({EVERY_CLASS})  # this model has never been through the gate
        run = result.data[0].get("details") or {}
        regressed = set(run.get("regressed_asset_classes") or [])
        named = regressed - {_NO_CLASS}
        if not run.get("passed") and not named:
            return frozenset({EVERY_CLASS})  # it did worse, and no class can be singled out
        return frozenset(named | ({"unknown"} if _NO_CLASS in regressed else set()))

    async def model_gate_block(self, asset_class: str) -> bool:
        """Whether the Layer 0 model gate holds this asset class out of the graph."""
        blocked = await self._gate_blocked()
        return asset_class in blocked or EVERY_CLASS in blocked

    async def check(self, asset_class: str) -> dict[str, Any]:
        """
        Halt decision for an asset class — two independent inputs, one mechanism.

        1. SPC: rolling Z-score over human override rates (drift during production operation).
        2. Layer 0 model gate: a model that regressed on this class at its deployment gate.

        The architecture wants both contained the same way — route new inputs of that class to
        human-only processing until the model is retrained and passes validation.
        """
        if await self.model_gate_block(asset_class):
            log.warning("circuit_breaker.halted_by_model_gate", asset_class=asset_class)
            return {
                "halted": True,
                "z_score": 0.0,
                "reason": "model_gate_regression",
                "override_count_7d": 0,
            }

        now = datetime.now(UTC)
        window_start = (now - timedelta(days=_WEEKS * 7)).isoformat()

        all_rows = await asyncio.to_thread(
            lambda: self.db.table("extraction_overrides")
            .select("created_at")
            .eq("asset_class", asset_class)
            .gte("created_at", window_start)
            .execute()
        )
        week_counts = _weekly_counts([r["created_at"] for r in (all_rows.data or [])], now)
        current_7d = week_counts[0]
        historical = week_counts[1:]  # the older weeks are the baseline; week 0 is the test value

        if all(c == 0 for c in historical):
            return {
                "halted": False,
                "z_score": 0.0,
                "reason": "insufficient_history",
                "override_count_7d": current_7d,
            }

        mean = statistics.mean(historical)
        # Floored at one override a week, the smallest spread a count series can show. A flat baseline
        # ([1, 1, 1], std 0) could never halt, and a nearly flat one ([0, 0, 1], std 0.58) halted a whole
        # equipment class on two overrides.
        std = max(statistics.stdev(historical), _MIN_STD)
        z_score = (current_7d - mean) / std
        halted = z_score > 2.0

        if halted:
            log.warning(
                "circuit_breaker.halted",
                asset_class=asset_class,
                z_score=z_score,
                current_7d=current_7d,
                mean=mean,
            )

        return {
            "halted": halted,
            "z_score": round(z_score, 3),
            "reason": "z_score_exceeded" if halted else "within_normal_range",
            "override_count_7d": current_7d,
        }

    async def record_override(
        self,
        asset_class: str,
        document_id: str | None,
        override_type: str,
    ) -> None:
        """Insert an extraction_overrides row for SPC tracking."""
        await asyncio.to_thread(
            lambda: self.db.table("extraction_overrides").insert({
                "asset_class": asset_class,
                "document_id": document_id,
                "override_type": override_type,
            }).execute()
        )
        log.info(
            "circuit_breaker.override_recorded",
            asset_class=asset_class,
            override_type=override_type,
        )

    async def get_all_states(self) -> list[dict[str, Any]]:
        """Current breaker state per asset class with an override inside the `_WEEKS` window, or held by the model gate.

        Only the window is read (a whole-table scan hit PostgREST's 1000-row cap), and the
        per-class checks run together rather than one after another.
        """
        window_start = (datetime.now(UTC) - timedelta(days=_WEEKS * 7)).isoformat()
        result = await asyncio.to_thread(
            lambda: self.db.table("extraction_overrides")
            .select("asset_class")
            .gte("created_at", window_start)
            .execute()
        )
        # A class the model gate holds is listed too, or its halt would show nowhere.
        classes = sorted({r["asset_class"] for r in (result.data or []) if r.get("asset_class")} | await self._gate_blocked())
        checked = await asyncio.gather(*(self.check(ac) for ac in classes))
        return [{**state, "asset_class": ac} for ac, state in zip(classes, checked, strict=True)]
