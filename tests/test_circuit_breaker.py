"""The circuit breaker: strict weeks, flat baselines and no history.

Service-free: fakes only. No stack, no secrets, no network.
"""

import asyncio
from datetime import UTC, datetime, timedelta

from tests.fakes import Table

NOW = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)


def _ago(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat()


def test_weeks_are_strict_seven_day_windows():
    from api.services.circuit_breaker import _weekly_counts

    stamps = [_ago(0.1), _ago(6.9), _ago(7.1), _ago(13.9), _ago(14.1), _ago(20.9), _ago(21.1), _ago(27.9)]
    assert _weekly_counts(stamps, NOW) == [2, 2, 2, 2]


def test_the_oldest_window_is_not_nine_days_wide():
    """Days 28 to 30 used to be folded into the last bucket (`min(.., 3)`)."""
    from api.services.circuit_breaker import _weekly_counts

    assert _weekly_counts([_ago(28.5), _ago(29.9), _ago(60)], NOW) == [0, 0, 0, 0]


def test_a_future_timestamp_counts_as_the_current_week():
    from api.services.circuit_breaker import _weekly_counts

    assert _weekly_counts([(NOW + timedelta(minutes=5)).isoformat()], NOW) == [1, 0, 0, 0]


class _Db:
    def __init__(self, override_rows):
        self._rows = override_rows

    def table(self, name):
        return Table(self._rows if name == "extraction_overrides" else [])


def _check(per_week: list[int]):
    """Run `check` with `per_week[i]` overrides in week i (0 = current)."""
    from api.services.circuit_breaker import CircuitBreakerService

    # `check` reads the real clock, so the rows are dated from it, not from the fixed NOW above.
    now = datetime.now(UTC)
    rows = [{"created_at": (now - timedelta(days=w * 7 + 1)).isoformat()} for w, n in enumerate(per_week) for _ in range(n)]
    return asyncio.run(CircuitBreakerService(_Db(rows)).check("pump"))


def test_a_flat_baseline_can_trip():
    """`[1, 1, 1]` gave std 0 and a z-score of 0, so 50 overrides never halted."""
    out = _check([50, 1, 1, 1])
    assert out["halted"] is True
    assert out["override_count_7d"] == 50


def test_a_flat_baseline_does_not_trip_on_ordinary_noise():
    assert _check([3, 1, 1, 1])["halted"] is False  # mean + 2 is not exceeded
    assert _check([4, 1, 1, 1])["halted"] is True


def test_a_nearly_flat_baseline_does_not_trip_on_two_overrides():
    """`[0, 0, 1]` has std 0.58, so two overrides in a week halted extraction for a whole equipment class."""
    assert _check([2, 0, 0, 1])["halted"] is False
    assert _check([3, 0, 0, 1])["halted"] is True


def test_a_varying_baseline_keeps_the_z_score_rule():
    assert _check([9, 1, 2, 3])["halted"] is True  # mean 2, std 1, z = 7
    assert _check([3, 1, 2, 3])["halted"] is False


def test_no_history_is_not_a_halt():
    out = _check([40, 0, 0, 0])
    assert out["halted"] is False and out["reason"] == "insufficient_history"
