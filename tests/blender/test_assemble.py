"""④ 실행 층 AT-8, 9, 10, 15, 16(절대 경로), 19 (docs/modules/04-scene-assembler.md 8장)."""

from __future__ import annotations

import json
import math
import tempfile
from pathlib import Path

import bpy
from mathutils import Vector

from interior3d.scene_builder.blender import build as b
from interior3d.scene_builder.plan import build_plan

EXAMPLES = Path(__file__).resolve().parents[2] / "schemas" / "examples"


def _scene(name: str = "02-living-kitchen.json") -> dict:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def _assemble(name: str = "02-living-kitchen.json") -> dict:
    return b.build(json.loads(build_plan(_scene(name)).to_json()))


def _approx(a: float, e: float, tol: float = 0.001) -> None:
    assert abs(a - e) <= tol, f"{a} != {e} (±{tol})"


def test_at8_ids_and_collections() -> None:
    """AT-8 모든 id가 객체 이름으로 존재, 컬렉션 구성 FR-2대로."""
    scene = _scene()
    _assemble()
    want = {
        "Walls": [w["id"] for w in scene["walls"]],
        "Openings": [o["id"] for o in scene["openings"]],
        "Rooms": [f"{r['id']}_{s}" for r in scene["rooms"] for s in ("floor", "ceiling")],
        "Furniture": [f["id"] for f in scene["furniture"]],
        "Builtins": [x["id"] for x in scene["builtins"]],
        "Lights": ["SUN"]
        + [f"{o['id']}_light" for o in scene["openings"] if o["type"] == "window"]
        + ([x["id"] for x in scene.get("lights", [])] or [f"{r['id']}_light" for r in scene["rooms"]]),
        "Cameras": [c["id"] for c in scene["cameras"]],
    }
    assert [c.name for c in bpy.context.scene.collection.children] == list(b.COLLECTIONS)
    for col, names in want.items():
        got = sorted(o.name for o in bpy.data.collections[col].objects)
        assert got == sorted(names), (col, got, names)


def _hit(origin: tuple[float, float, float], direction: tuple[float, float, float]) -> str | None:
    dg = bpy.context.evaluated_depsgraph_get()
    ok, _loc, _n, _i, ob, _m = bpy.context.scene.ray_cast(dg, Vector(origin), Vector(direction), distance=5.0)
    return ob.name if ok else None


def test_at9_window_hole_ray() -> None:
    """AT-9 창 WIN-001 중심에서 벽 법선 방향 광선이 벽을 통과, 창 옆 300mm는 벽에 맞음."""
    scene = _scene()
    _assemble()
    win = next(o for o in scene["openings"] if o["id"] == "WIN-001")
    cx, cy = (v / 1000 for v in win["center"])
    z = (win["sill_height"] + win["head_height"]) / 2000
    start = cy - 0.4
    assert _hit((cx, start, z), (0, 1, 0)) != win["wall_id"]
    side = cx + win["width"] / 2000 + 0.3
    assert _hit((side, start, z), (0, 1, 0)) == win["wall_id"]


def test_at10_wall_bounds() -> None:
    """AT-10 벽 W-001 경계 상자 = 장면 명세 외곽 + 높이, ±1mm."""
    scene = _scene()
    _assemble()
    w = next(x for x in scene["walls"] if x["id"] == "W-001")
    ob = bpy.data.objects["W-001"]
    pts = [ob.matrix_world @ Vector(c) for c in ob.bound_box]
    _approx(min(p.x for p in pts), min(q[0] for q in w["outline"]) / 1000)
    _approx(max(p.x for p in pts), max(q[0] for q in w["outline"]) / 1000)
    _approx(min(p.y for p in pts), min(q[1] for q in w["outline"]) / 1000)
    _approx(max(p.y for p in pts), max(q[1] for q in w["outline"]) / 1000)
    _approx(min(p.z for p in pts), 0.0)
    _approx(max(p.z for p in pts), w["height"] / 1000)


def test_at15_workbench_png() -> None:
    """AT-15 Workbench 320×180 렌더가 PNG를 만들고 단색이 아님(표준편차 > 5)."""
    from PIL import Image, ImageStat

    _assemble()
    with tempfile.TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "p.png")
        b.render_preview(path, "CAM-01", width=320)
        img = Image.open(path).convert("L")
        assert img.size == (320, 180)
        assert ImageStat.Stat(img).stddev[0] > 5


def test_at16_no_absolute_paths() -> None:
    """AT-16(절대 경로) 저장한 .blend에 절대 경로 없음. 묶음 manifest는 test_final_render.py."""
    _assemble()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "s.blend"
        b.save_blend(str(path))
        assert path.is_file()
        assert b.absolute_paths() == []


def test_at19_assemble_twice_same() -> None:
    """AT-19 같은 장면 두 번 조립 → 객체 이름·위치 목록 동일."""
    first = _assemble()
    second = _assemble()
    assert first == second
    assert len(first["objects"]) > 10


def test_coffered_ceiling_and_camera() -> None:
    """FR-8·FR-20: 우물천장 높이와 카메라 수평 (Blender 값)."""
    _assemble()
    ceil = bpy.data.objects["R-001_ceiling"]
    zs = sorted({round(v.co.z, 3) for v in ceil.data.vertices})
    assert zs == [2.35, 2.5], zs
    cam = bpy.data.objects["CAM-01"]
    _approx(math.degrees(cam.rotation_euler.x), 90.0, 1e-3)
    assert cam.data.shift_y != 0.0
