"""id 규칙: 종류별 접두어 + 번호 (docs/scene-spec.md "공통 약속")."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import TypeVar

T = TypeVar("T")

#: 종류 → (접두어, 자릿수)
ID_RULES: dict[str, tuple[str, int]] = {
    "wall": ("W", 3),
    "door": ("D", 3),
    "window": ("WIN", 3),
    "room": ("R", 3),
    "furniture": ("F", 3),
    "builtin": ("B", 3),
    "elevation": ("E", 2),
    "light": ("L", 3),
    "camera": ("CAM", 2),
    "source": ("S", 3),
    "output": ("O", 4),
}


def make_id(kind: str, number: int) -> str:
    """`make_id("wall", 1)` → `W-001`. 번호는 1부터."""
    if number < 1:
        raise ValueError("id 번호는 1부터입니다")
    prefix, width = ID_RULES[kind]
    return f"{prefix}-{number:0{width}d}"


def parse_id(value: str) -> tuple[str, int]:
    """`W-012` → (`wall`, 12). 모르는 접두어면 ValueError."""
    m = re.fullmatch(r"([A-Z]+)-([0-9]+)", value)
    if not m:
        raise ValueError(f"id 형식이 틀립니다: {value}")
    for kind, (prefix, _) in ID_RULES.items():
        if prefix == m.group(1):
            return kind, int(m.group(2))
    raise ValueError(f"모르는 id 접두어: {value}")


def next_id(kind: str, existing: Sequence[str]) -> str:
    """이미 있는 id 다음 번호."""
    numbers = [parse_id(e)[1] for e in existing if parse_id(e)[0] == kind]
    return make_id(kind, max(numbers, default=0) + 1)


def sort_key_min_yx(points: Sequence[Sequence[float]], ndigits: int = 0) -> tuple[float, float]:
    """id 정렬 기준: (최소 Y, 최소 X). 작은 좌표 흔들림에 순서가 바뀌지 않게 반올림한다."""
    return (round(min(p[1] for p in points), ndigits), round(min(p[0] for p in points), ndigits))


def assign_ids(kind: str, items: Sequence[T], key: Callable[[T], tuple]) -> list[tuple[str, T]]:
    """`key`로 정렬해 1부터 id를 붙인다 (같은 도면이면 항상 같은 id)."""
    ordered = sorted(items, key=key)
    return [(make_id(kind, i), item) for i, item in enumerate(ordered, start=1)]
