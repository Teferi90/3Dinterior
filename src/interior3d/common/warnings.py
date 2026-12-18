"""사용자에게 보여 줄 경고 `{code, level, message_ko, ref}` (장면 명세 `warnings` 항목과 같은 모양)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator

Level = Literal["info", "warn", "error"]
_CODE = re.compile(r"^[A-Z]+-[0-9]{3}$")


class Notice(BaseModel):
    """경고 한 건. `code`는 `PLAN-012`처럼 모듈 접두어 + 3자리 번호."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str
    level: Level
    message_ko: str
    ref: str | None = None

    @field_validator("code")
    @classmethod
    def _check_code(cls, v: str) -> str:
        if not _CODE.match(v):
            raise ValueError(f"경고 코드 형식이 틀립니다: {v}")
        return v

    def to_dict(self) -> dict[str, str]:
        """장면 명세에 넣을 dict (ref가 없으면 키를 뺀다)."""
        return self.model_dump(exclude_none=True)


class Notices:
    """경고 모음. 같은 (code, ref, message) 는 한 번만 담는다."""

    def __init__(self, items: Iterable[Notice] = ()) -> None:
        self._items: list[Notice] = []
        for n in items:
            self.append(n)

    def add(self, code: str, level: Level, message_ko: str, ref: str | None = None) -> Notice:
        """경고 하나를 만들어 담고 돌려준다."""
        notice = Notice(code=code, level=level, message_ko=message_ko, ref=ref)
        self.append(notice)
        return notice

    def append(self, notice: Notice) -> None:
        """이미 만든 경고를 담는다 (중복은 무시)."""
        if notice not in self._items:
            self._items.append(notice)

    def extend(self, notices: Iterable[Notice]) -> None:
        """여러 경고를 담는다."""
        for n in notices:
            self.append(n)

    def codes(self) -> set[str]:
        """담긴 경고 코드 집합."""
        return {n.code for n in self._items}

    def errors(self) -> list[Notice]:
        """error 수준만."""
        return [n for n in self._items if n.level == "error"]

    def to_list(self) -> list[dict[str, str]]:
        """장면 명세 `warnings`에 넣을 목록."""
        return [n.to_dict() for n in self._items]

    def __iter__(self) -> Iterator[Notice]:
        return iter(self._items)

    def __len__(self) -> int:
        return len(self._items)
