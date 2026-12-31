"""④ 계획 층 AT-1~7 (docs/modules/04-scene-assembler.md 8장)."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path

import pytest

from interior3d.scene_builder import runner
from interior3d.scene_builder.plan import PlanError, build_plan, camera_transform

EXAMPLES = Path(__file__).resolve().parents[3] / "schemas" / "examples"


def _example(name: str) -> dict:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def _bbox(verts: list) -> tuple[list[float], list[float]]:
    return [min(v[i] for v in verts) for i in range(3)], [max(v[i] for v in verts) for i in range(3)]


def test_at1_single_room_counts_and_units() -> None:
    """AT-1 벽 4, 바닥 1, 천장 1, 개구부 2, 단위 m (W-001 길이 4.3m)."""
    plan = build_plan(_example("01-single-room.json"))
    by = {}
    for x in plan.meshes:
        by.setdefault(x.collection, []).append(x.name)
    assert len(by["Walls"]) == 4
    assert [n for n in by["Rooms"] if n.endswith("_floor")] == ["R-001_floor"]
    assert [n for n in by["Rooms"] if n.endswith("_ceiling")] == ["R-001_ceiling"]
    assert sorted(by["Openings"]) == ["D-001", "WIN-001"] and len(plan.cutters) == 2
    lo, hi = _bbox(plan.mesh("W-001").verts)
    assert hi[0] - lo[0] == pytest.approx(4.3, abs=0.001)
    assert hi[2] == pytest.approx(2.4, abs=0.001)


def test_at2_cutter_matches_opening() -> None:
    """AT-2 개구부 빼기 상자의 크기·위치·회전이 장면 명세와 ±1mm."""
    scene = _example("02-living-kitchen.json")
    plan = build_plan(scene)
    walls = {w["id"]: w for w in scene["walls"]}
    for o in scene["openings"]:
        c = next(c for c in plan.cutters if c.opening_id == o["id"])
        assert c.center[0] == pytest.approx(o["center"][0] / 1000, abs=0.001)
        assert c.center[1] == pytest.approx(o["center"][1] / 1000, abs=0.001)
        assert c.center[2] == pytest.approx((o["sill_height"] + o["head_height"]) / 2000, abs=0.001)
        assert c.size[0] == pytest.approx(o["width"] / 1000, abs=0.001)
        assert c.size[2] == pytest.approx((o["head_height"] - o["sill_height"]) / 1000, abs=0.001)
        xs = [p[0] for p in walls[o["wall_id"]]["outline"]]
        ys = [p[1] for p in walls[o["wall_id"]]["outline"]]
        thickness = (max(ys) - min(ys)) if o["rotation"] % 180 == 0 else (max(xs) - min(xs))
        assert c.size[1] == pytest.approx((thickness + 20) / 1000, abs=0.001)
        assert c.rotation_z == pytest.approx(o["rotation"], abs=0.01)
        assert o["wall_id"] in c.targets


def test_at3_base_cabinet_doors_and_top() -> None:
    """AT-3 B-001(하부장): 문짝 4개, 폭 합 + 틈 = 전체 폭 ±1mm, 상판 높이 = 850+20mm."""
    plan = build_plan(_example("02-living-kitchen.json"))
    b = plan.mesh("B-001")
    doors = [p for p in b.props["parts"] if p["part"] == "door"]
    assert len(doors) == 4
    total = sum(d["width"] for d in doors) + b.props["door_gap"] * (len(doors) - 1)
    assert total == pytest.approx(2400, abs=1)
    top = next(p for p in b.props["parts"] if p["part"] == "countertop")
    assert top["top"] == pytest.approx(870, abs=1)
    lo, hi = _bbox(b.verts)
    assert hi[2] == pytest.approx(0.87, abs=0.001)


def test_at4_coffered_ceiling_heights() -> None:
    """AT-4 R-001 천장: 우물 부분 Z = 2.5m, 나머지 2.35m."""
    scene = _example("02-living-kitchen.json")
    plan = build_plan(scene)
    ceil = plan.mesh("R-001_ceiling")
    zone = scene["rooms"][0]["ceiling_zones"][0]["outline"]
    zx = (min(p[0] for p in zone) / 1000, max(p[0] for p in zone) / 1000)
    zy = (min(p[1] for p in zone) / 1000, max(p[1] for p in zone) / 1000)
    inside_top = outside = 0
    for f in ceil.faces:
        pts = [ceil.verts[i] for i in f]
        zs = {round(p[2], 3) for p in pts}
        if len(zs) > 1:
            continue  # 우물 옆면
        cx = sum(p[0] for p in pts) / len(pts)
        cy = sum(p[1] for p in pts) / len(pts)
        z = zs.pop()
        if zx[0] < cx < zx[1] and zy[0] < cy < zy[1]:
            assert z == pytest.approx(2.5, abs=0.001)
            inside_top += 1
        else:
            assert z == pytest.approx(2.35, abs=0.001)
            outside += 1
    assert inside_top and outside
    assert any(len({round(ceil.verts[i][2], 3) for i in f}) == 2 for f in ceil.faces)  # 옆면 있음


def test_at5_wall_finish_priority() -> None:
    """AT-5 W-005의 R-001 쪽 면 = WL-STONE-02, R-002 쪽 면 = #F2EFE9."""
    plan = build_plan(_example("02-living-kitchen.json"))
    w = plan.mesh("W-005")
    assert w.props["face_finish_by_room"] == {"R-001": "WL-STONE-02", "R-002": "#F2EFE9"}
    side = {}
    for f, mi in zip(w.faces, w.face_materials, strict=True):
        pts = [w.verts[i] for i in f]
        if len({round(p[2], 3) for p in pts}) == 2:
            xs = {round(p[0], 3) for p in pts}
            if len(xs) == 1:
                side[xs.pop()] = w.materials[mi]
    assert side[4.5] == "WL-STONE-02" and side[4.6] == "#F2EFE9"


def test_at6_plan_is_deterministic() -> None:
    """AT-6 같은 장면 두 번 계획 → 결과 완전히 같음."""
    scene = _example("02-living-kitchen.json")
    assert build_plan(scene).to_json() == build_plan(copy.deepcopy(scene)).to_json()


def test_at7_camera_vertical_correction() -> None:
    """AT-7 수직 보정: 카메라 회전 X = 90도, 목표점이 화면 안."""
    for cam in _example("02-living-kitchen.json")["cameras"]:
        c = camera_transform(cam)
        assert c.rotation[0] == pytest.approx(90.0) and c.rotation[1] == 0.0
        (px, py, pz), (tx, ty, tz) = cam["position"], cam["target"]
        yaw = math.radians(c.rotation[2] + 90)
        forward = (tx - px) * math.cos(yaw) + (ty - py) * math.sin(yaw)
        lateral = -(tx - px) * math.sin(yaw) + (ty - py) * math.cos(yaw)
        assert forward > 0
        # 센서 위 좌표(센서 폭 기준 비율). 시프트만큼 화면 중심이 옮겨짐
        u = c.lens_mm * lateral / forward / c.sensor_mm
        v = c.lens_mm * (tz - pz) / forward / c.sensor_mm - c.shift_y
        assert abs(u) < 0.5 and abs(v) < 0.5 * 9 / 16
        assert v == pytest.approx(0.0, abs=1e-4)
    tilted = dict(_example("02-living-kitchen.json")["cameras"][0], vertical_correction=False)
    c = camera_transform(tilted)
    assert c.rotation[0] != pytest.approx(90.0) and c.shift_y == 0.0


def test_semantic_failure_stops() -> None:
    """FR-4 의미 검사 실패면 조립하지 않음 (SCENE-001)."""
    scene = _example("01-single-room.json")
    scene["openings"][0]["wall_id"] = "W-999"
    with pytest.raises(PlanError):
        build_plan(scene)


def test_parsed_synthetic_scene_plans() -> None:
    """① 합성 도면 결과(c16: 우물천장·조명)가 계획 층을 통과."""
    from interior3d.common.settings import load_settings
    from interior3d.plan_parser.layer_map import LayerMap
    from interior3d.plan_parser.parser import parse_drawing

    root = EXAMPLES.parent.parent
    settings = load_settings(home=root, env={})
    layer_map = LayerMap.load(root / "config" / "layer-map.example.toml")
    dxf = Path(__file__).resolve().parents[3] / "testdata" / "synthetic" / "dxf" / "c16_ceiling_lights.dxf"
    scene = parse_drawing([dxf], settings, layer_map, project_id="test").scene.to_dict()
    plan = build_plan(scene)
    assert {x.name for x in plan.meshes} >= {w["id"] for w in scene["walls"]}
    assert len(plan.lights) == len(scene["lights"])
    zs = {
        round(plan.mesh("R-001_ceiling").verts[i][2], 3) for f in plan.mesh("R-001_ceiling").faces for i in f
    }
    assert zs == {2.4, 2.55}


def test_blender_command_order(tmp_path: Path) -> None:
    """Blender 찾기: BLENDER_BIN > BLENDER_PYTHON, 둘 다 없으면 한국어 오류."""
    cmd = runner.blender_command(None, {"BLENDER_BIN": "/opt/blender", "PATH": ""})
    assert cmd[0] == "/opt/blender" and "--background" in cmd and cmd[-1] == "--"
    cmd = runner.blender_command(None, {"BLENDER_PYTHON": "/opt/py", "PATH": ""})
    assert cmd == ["/opt/py", str(runner.MAIN)]
    if runner.shutil.which("blender") is None:
        with pytest.raises(runner.BlenderError):
            runner.blender_command(None, {"PATH": ""})


def test_blender_found_in_windows_default_folder(tmp_path: Path) -> None:
    """설정이 없어도 Windows 기본 설치 위치(ProgramFiles)의 Blender 5.2를 찾음."""
    for ver in ("Blender 4.5", "Blender 5.2", "Blender 5.3"):
        exe = tmp_path / "Blender Foundation" / ver / "blender.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"")
    found = runner.default_blender({"ProgramFiles": str(tmp_path)})
    assert found is not None and Path(found).parent.name == "Blender 5.2"
    assert runner.default_blender({}) is None
