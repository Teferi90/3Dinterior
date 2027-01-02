"""낱선으로 그린 입면의 창 높이 읽기 (FR-16): 실제 도면 2에서 확인한 작도 방식."""

from __future__ import annotations

from typing import Any

import pytest
from shapely.geometry import Polygon, box

from interior3d.common.warnings import Notices
from interior3d.plan_parser.elevations import Elevation, apply_elevations
from interior3d.plan_parser.reader import Seg, ViewportRec
from interior3d.plan_parser.sheets import Sheet

W, H = 4000.0, 2400.0
ROOM = Polygon([(0, 0), (W, 0), (W, 3000), (0, 3000)])


def _seg(x0: float, y0: float, x1: float, y1: float, role: str = "builtin") -> Seg:
    return Seg((x0, y0), (x1, y1), "FUR", role, "CONTINUOUS", "1")


def _frame(x0: float, x1: float, bottom: float, top: float = H) -> list[Seg]:
    """창틀: 양쪽 세로선과 아래 가로선, 가운데 창짝 세로선."""
    mid = (x0 + x1) / 2
    return [
        _seg(x0, bottom, x0, top),
        _seg(x1, bottom, x1, top),
        _seg(mid, bottom, mid, top),
        _seg(x0, bottom, x1, bottom),
    ]


def _window(x0: float, x1: float, y: float = 3100.0, n: int = 1, wall: str = "W-009") -> dict[str, Any]:
    return {
        "id": f"WIN-{n:03d}",
        "type": "window",
        "wall_id": wall,
        "center": [(x0 + x1) / 2, y],
        "rotation": 0.0,
        "width": x1 - x0,
        "sill_height": 900.0,
        "head_height": 2100.0,
        "height_source": "default",
    }


def _apply(
    lines: list[Seg],
    openings: list[dict[str, Any]],
    view_center: tuple[float, float] = (W / 2, 2500.0),
    walls: dict[str, Polygon] | None = None,
) -> dict[str, Any]:
    """+Y를 보는 입면 하나 (종이 x = 평면 x)."""
    outline = [_seg(0, 0, W, 0, "elevation"), _seg(0, H, W, H, "elevation")]
    vp = ViewportRec((W / 2, 4000.0), W, 2000.0, view_center, 2000.0, 0.0, [], "2")
    sheet = Sheet("입면도", (-500, -500, 5000, 6000), "elevation", "거실 입면도", [vp], [], None, "거실")
    e = Elevation(sheet, (0.0, 0.0, W, H), 0.0, H, outline, [], [*outline, *lines], vp, "A")
    rooms = [{"id": "R-001", "name": "거실"}]
    out, _, _ = apply_elevations([e], rooms, {"R-001": ROOM}, walls or {}, openings, Notices())
    return out[0]


def _heights(o: dict[str, Any]) -> tuple[float, float, str]:
    return o["sill_height"], o["head_height"], o["height_source"]


@pytest.mark.parametrize(
    ("bottom", "top", "want"),
    [(0, 2355, (0, 2355)), (13, 2400, (0, 2400)), (450, 2400, (450, 2400))],
    ids=["balcony", "balcony-track", "raised"],
)
def test_reads_loose_line_window(bottom: float, top: float, want: tuple[float, float]) -> None:
    """바닥까지 내려오는 발코니 창과 띄운 창 모두, 가구 레이어의 낱선에서도 읽는다."""
    o = _window(200, 3800)
    item = _apply(_frame(200, 3800, bottom, top), [o])
    assert _heights(o) == (*want, "elevation")
    assert item["matched"] and item["wall_ids"] == ["W-009"]


def test_keeps_default_without_full_frame() -> None:
    """한쪽 세로틀만 있거나 아래 가로선이 없으면 추측하지 않는다."""
    full = _frame(1000, 3000, 450)
    for lines in (full[:1] + full[3:], full[:3], []):
        o = _window(1000, 3000)
        _apply(lines, [o])
        assert _heights(o) == (900, 2100, "default")


def test_ignores_window_behind_or_far() -> None:
    """입면이 보는 벽의 창만 읽는다: 반대쪽 벽과 발코니 건너 외창은 그대로."""
    back, far = _window(200, 3800, y=-100.0), _window(200, 3800, y=4500.0, n=2)
    _apply(_frame(200, 3800, 0), [back, far])
    assert back["height_source"] == far["height_source"] == "default"


def test_viewport_elsewhere_uses_room_width() -> None:
    """뷰포트가 평면의 다른 곳을 비춰도 실 폭이 입면 폭과 같으면 맞춰 읽는다."""
    o = _window(600, 2700)
    _apply(_frame(600, 2700, 450), [o], view_center=(90000.0, 2500.0))
    assert _heights(o) == (450, 2400, "elevation")


def test_stacked_window_shares_height() -> None:
    """덧벽의 창 자리와 바로 뒤 창은 같은 높이. 발코니 건너 창은 아님."""
    inner, outer, balcony = (
        _window(1000, 2000),
        _window(200, 2000, y=3250.0, n=2, wall="W-010"),
        _window(200, 2000, y=4600.0, n=3, wall="W-011"),
    )
    _apply(_frame(200, 2000, 0), [inner, outer, balcony], walls={"W-009": box(0, 3000, W, 3200)})
    assert _heights(outer) == _heights(inner) == (0, 2400, "elevation")
    assert balcony["height_source"] == "default"
