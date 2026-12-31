"""비용 장부: 돈이 드는 외부 호출(Tripo, RunPod, Claude API)은 모두 여기를 거친다.

사용법::

    guard = CostGuard.from_settings(settings)
    r = guard.reserve("tripo", 0.30, note="SOFA-A01 생성")   # 한도 넘으면 BudgetExceeded
    ... 실제 호출 ...
    guard.commit(r, actual_usd=0.28)                       # 실패하면 guard.cancel(r)

장부는 `data/ledger.jsonl`(한 줄에 호출 하나, 추가만). 월 합계는 그 달(로컬 기준 연-월) 기록의 합.
월 합계가 경고선(기본 $100)을 넘으면 그 달에 한 번 경고, 한도(기본 $130)에 닿으면 새 호출을 막는다.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from filelock import FileLock

from interior3d.common.warnings import Notice

log = logging.getLogger(__name__)

Clock = Callable[[], datetime]


class BudgetExceeded(RuntimeError):
    """월 예산 한도에 닿아 새 호출을 막음."""

    def __init__(self, month_total: float, est_usd: float, limit: float) -> None:
        self.month_total = month_total
        self.est_usd = est_usd
        self.limit = limit
        super().__init__(
            f"이번 달 외부 서비스 비용이 ${month_total:.2f}입니다. 이 작업(예상 ${est_usd:.2f})을 하면 "
            f"월 한도 ${limit:.2f}를 넘어 실행하지 않았습니다. 관리자에게 예산 확인을 요청하세요."
        )


@dataclass
class Reservation:
    """`reserve`가 돌려주는 예약. `commit` 또는 `cancel`로 끝낸다."""

    id: str
    provider: str
    est_usd: float
    month: str
    note: str = ""
    warning: Notice | None = None
    done: bool = field(default=False, repr=False)


def _now() -> datetime:
    return datetime.now().astimezone()


class CostGuard:
    """월 예산 장부."""

    def __init__(
        self,
        ledger_path: Path,
        *,
        warn_usd: float = 100.0,
        limit_usd: float = 130.0,
        clock: Clock = _now,
    ) -> None:
        self.ledger_path = Path(ledger_path)
        self.warn_usd = float(warn_usd)
        self.limit_usd = float(limit_usd)
        self.clock = clock
        self._pending: dict[str, Reservation] = {}
        self._mutex = threading.Lock()
        self._lock = FileLock(str(self.ledger_path) + ".lock")

    @classmethod
    def from_settings(cls, settings: Any, clock: Clock = _now) -> CostGuard:
        """설정의 `[budget]`과 `data_dir`로 만든다."""
        return cls(
            settings.data_dir / "ledger.jsonl",
            warn_usd=settings.get("budget", "monthly_warn_usd", 100),
            limit_usd=settings.get("budget", "monthly_limit_usd", 130),
            clock=clock,
        )

    # ------------------------------------------------------------ 장부 읽기

    def _month(self) -> str:
        return self.clock().strftime("%Y-%m")

    def _records(self) -> list[dict[str, Any]]:
        if not self.ledger_path.is_file():
            return []
        out = []
        for line in self.ledger_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                log.warning("비용 장부에 읽을 수 없는 줄이 있어 건너뜁니다.")
        return out

    def month_total(self, month: str | None = None) -> float:
        """그 달(기본 이번 달)의 확정 비용 합계 (USD)."""
        month = month or self._month()
        return round(
            sum(
                r.get("usd", 0.0)
                for r in self._records()
                if r.get("type") == "cost" and r.get("month") == month
            ),
            6,
        )

    def _pending_total(self, month: str) -> float:
        return sum(r.est_usd for r in self._pending.values() if r.month == month)

    def _warned(self, month: str) -> bool:
        return any(r.get("type") == "warning" and r.get("month") == month for r in self._records())

    def _append(self, record: dict[str, Any]) -> None:
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with self.ledger_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    # ------------------------------------------------------------ 예약·확정

    def reserve(self, provider: str, est_usd: float, note: str = "") -> Reservation:
        """호출 전에 예상 비용을 예약한다. 한도에 닿으면 `BudgetExceeded`."""
        if est_usd < 0:
            raise ValueError("예상 비용은 0 이상이어야 합니다")
        month = self._month()
        with self._mutex, self._lock:
            used = self.month_total(month) + self._pending_total(month)
            if used >= self.limit_usd or used + est_usd > self.limit_usd:
                log.warning("월 예산 한도로 %s 호출을 막았습니다 (합계 $%.2f).", provider, used)
                raise BudgetExceeded(used, est_usd, self.limit_usd)
            r = Reservation(
                id=uuid.uuid4().hex[:12], provider=provider, est_usd=est_usd, month=month, note=note
            )
            self._pending[r.id] = r
            r.warning = self._maybe_warn(month, used + est_usd)
            return r

    def commit(self, reservation: Reservation, actual_usd: float) -> Notice | None:
        """호출 후 실제 비용을 장부에 기록한다. 이 기록으로 경고선을 처음 넘으면 경고를 돌려준다."""
        if reservation.done:
            raise ValueError("이미 끝난 예약입니다")
        with self._mutex, self._lock:
            self._pending.pop(reservation.id, None)
            reservation.done = True
            self._append(
                {
                    "type": "cost",
                    "at": self.clock().isoformat(timespec="seconds"),
                    "month": reservation.month,
                    "provider": reservation.provider,
                    "usd": round(float(actual_usd), 6),
                    "est_usd": reservation.est_usd,
                    "note": reservation.note,
                    "reservation": reservation.id,
                }
            )
            return self._maybe_warn(reservation.month, self.month_total(reservation.month))

    def cancel(self, reservation: Reservation) -> None:
        """호출이 일어나지 않았을 때 예약을 지운다 (장부에 남지 않음)."""
        with self._mutex:
            self._pending.pop(reservation.id, None)
            reservation.done = True

    def _maybe_warn(self, month: str, total: float) -> Notice | None:
        if total <= self.warn_usd or self._warned(month):
            return None
        self._append({"type": "warning", "at": self.clock().isoformat(timespec="seconds"), "month": month})
        notice = Notice(
            code="COST-001",
            level="warn",
            message_ko=(
                f"이번 달 외부 서비스 비용이 경고선 ${self.warn_usd:.0f}를 넘었습니다 (약 ${total:.2f}). "
                f"${self.limit_usd:.0f}에 닿으면 새 작업이 막힙니다."
            ),
        )
        log.warning(notice.message_ko)
        return notice
