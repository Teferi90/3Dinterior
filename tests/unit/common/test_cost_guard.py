"""AT-0.3: 비용 장부."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from interior3d.common.cost_guard import BudgetExceeded, CostGuard


class FakeClock:
    def __init__(self, when: datetime) -> None:
        self.when = when

    def __call__(self) -> datetime:
        return self.when


def _spend(guard: CostGuard, usd: float):
    r = guard.reserve("tripo", usd)
    return r, guard.commit(r, usd)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(datetime(2026, 12, 5, 10, 0, tzinfo=UTC))


def test_at03_budget(tmp_path: Path, clock: FakeClock) -> None:
    """AT-0.3 $99 통과, $101 경고 1회, $130 도달 → BudgetExceeded, 달이 바뀌면 0부터."""
    guard = CostGuard(tmp_path / "ledger.jsonl", warn_usd=100, limit_usd=130, clock=clock)
    r, w = _spend(guard, 99)
    assert r.warning is None and w is None
    assert guard.month_total() == 99

    warnings = []
    r, w = _spend(guard, 2)  # 합계 101
    warnings += [x for x in (r.warning, w) if x]
    r, w = _spend(guard, 5)  # 합계 106: 다시 경고하지 않음
    warnings += [x for x in (r.warning, w) if x]
    assert len(warnings) == 1
    assert warnings[0].code == "COST-001" and warnings[0].level == "warn"

    _spend(guard, 24)  # 합계 130
    assert guard.month_total() == 130
    with pytest.raises(BudgetExceeded):
        guard.reserve("runpod", 0.01)

    clock.when = datetime(2027, 1, 1, 9, 0, tzinfo=UTC)
    assert guard.month_total() == 0
    r = guard.reserve("runpod", 1.0)
    assert r.warning is None


def test_reserve_that_would_cross_limit_is_blocked(tmp_path: Path, clock: FakeClock) -> None:
    guard = CostGuard(tmp_path / "ledger.jsonl", warn_usd=100, limit_usd=130, clock=clock)
    _spend(guard, 129)
    with pytest.raises(BudgetExceeded):
        guard.reserve("tripo", 2)
    guard.reserve("tripo", 1)  # 딱 130까지는 허용


def test_pending_reservations_count(tmp_path: Path, clock: FakeClock) -> None:
    guard = CostGuard(tmp_path / "ledger.jsonl", warn_usd=100, limit_usd=130, clock=clock)
    r1 = guard.reserve("tripo", 100)
    with pytest.raises(BudgetExceeded):
        guard.reserve("tripo", 31)
    guard.cancel(r1)
    guard.reserve("tripo", 31)


def test_ledger_persists(tmp_path: Path, clock: FakeClock) -> None:
    path = tmp_path / "ledger.jsonl"
    _spend(CostGuard(path, clock=clock), 12.5)
    assert CostGuard(path, clock=clock).month_total() == 12.5
