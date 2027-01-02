"""④ AT-14, 16(묶음), 20(시간 기록)과 ⑤ AT-8: 조명 프리셋, 렌더 묶음, 작업자 렌더."""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

import bpy
from PIL import Image, ImageStat
from test_library_assets import _add_tile, _library, _scene

from interior3d.common.settings import load_settings
from interior3d.render_cloud.worker import handler
from interior3d.scene_builder import bundle as bundles
from interior3d.scene_builder.blender import build as b
from interior3d.scene_builder.blender import final_render
from interior3d.scene_builder.plan import build_plan

PRESETS = ("day", "evening", "warm", "cool")


def _bundle(scene: dict, folder: Path, lib=None, **job: object) -> Path:
    """장면 → 묶음. job으로 작업 값을 바꾼다 (시험용 작은 크기, CPU)."""
    b.build(json.loads(build_plan(scene, library=lib, mode="final").to_json()))
    files = b.save_bundle(str(bundles.prepare(folder)), str(lib.root) if lib else None)
    bundles.finish(folder, files, scene, load_settings(home=folder, env={}))
    path = folder / bundles.JOB
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), **job}), encoding="utf-8")
    return folder


def _render(folder: Path, out: Path, *extra: str) -> tuple[int, list[dict]]:
    events = folder / "events.jsonl"
    events.unlink(missing_ok=True)
    code = handler.main(["--bundle", str(folder), "--out", str(out), "--events", str(events), *extra])
    return code, [json.loads(x) for x in events.read_text(encoding="utf-8").splitlines()]


def test_at14_lighting_presets() -> None:
    """AT-14 프리셋 4종이 오류 없이 적용, 광원 = 하늘 1 + 해 1 + 창 + 실, 프리셋마다 노출이 저장됨."""
    scene = _scene()
    windows = [o for o in scene["openings"] if o["type"] == "window"]
    for preset in PRESETS:
        scene["render"]["lighting_preset"] = preset
        plan = json.loads(build_plan(scene).to_json())
        b.build(plan)
        s = bpy.context.scene
        skies = [n for n in s.world.node_tree.nodes if n.type == "TEX_SKY"]
        lights = [o for o in bpy.data.objects if o.type == "LIGHT"]
        suns = [o for o in lights if o.data.type == "SUN"]
        assert (len(skies), len(suns)) == (1, 1)
        assert len(skies) + len(lights) == 1 + 1 + len(windows) + len(scene["rooms"]), preset
        assert s.view_settings.view_transform == "AgX"
        assert abs(s.view_settings.exposure - plan["lighting"]["exposure"]) < 1e-5


def test_at16_bundle_manifest() -> None:
    """AT-16 묶음에 절대 경로가 없고 manifest 해시가 실제 파일과 일치, 폴더를 옮겨도 이미지를 찾음."""
    scene = _scene("01-single-room.json")
    scene["rooms"][0]["finishes"]["floor"] = "TL-TEST-01"
    with _library() as (lib, root):
        _add_tile(lib, root)
        folder = _bundle(scene, root / "bundle" / "rev-0000", lib)
        manifest = json.loads((folder / bundles.MANIFEST).read_text(encoding="utf-8"))
        assert [x["path"] for x in manifest] == ["library/finish/TL-TEST-01/basecolor.png"]
        assert bundles.check(folder) == []
        original = next(i for i in bpy.data.images if "basecolor" in i.filepath)
        assert Path(bpy.path.abspath(original.filepath)).is_file(), "저장 뒤 원래 경로가 되돌아와야 함"
        moved = root / "elsewhere"
        folder.rename(moved)
        b.open_blend(str(moved / bundles.BLEND))
        assert b.absolute_paths() == []
        img = next(i for i in bpy.data.images if "basecolor" in i.filepath)
        assert Path(bpy.path.abspath(img.filepath)).resolve().is_relative_to(moved.resolve())
        (moved / "library" / "finish" / "TL-TEST-01" / "basecolor.png").write_bytes(b"x")
        assert bundles.check(moved) == ["library/finish/TL-TEST-01/basecolor.png"]


def test_m5_at08_worker_render() -> None:
    """⑤ AT-8 작업자로 01-single-room 묶음을 320×180 렌더 (Cycles CPU, 샘플 4). 2K 제한도 적용됨."""
    with tempfile.TemporaryDirectory() as tmp:
        scene = _scene("01-single-room.json")
        small = {"width": 320, "height": 180, "samples": 4, "device": "CPU"}
        folder = _bundle(scene, Path(tmp) / "bundle", **small)
        code, events = _render(folder, Path(tmp) / "out", "--texture-limit", "2048")
        cams = [c["id"] for c in scene["cameras"]]
        assert code == 0 and [e["camera"] for e in events if e["event"] == "done"] == cams
        for cam in cams:
            img = Image.open(Path(tmp) / "out" / f"{cam}.png").convert("L")
            assert img.size == (320, 180) and ImageStat.Stat(img).stddev[0] > 5
        assert bpy.context.scene.cycles.texture_limit_render == "2048"


def test_m5_no_gpu_does_not_fall_back() -> None:
    """⑤ FR-10 GPU가 없는 PC에서 OPTIX 작업은 CPU로 바꾸지 않고 멈춤. GPU가 있는 PC에서는 그 이름을 씀."""
    with tempfile.TemporaryDirectory() as tmp:
        folder = _bundle(
            _scene("01-single-room.json"), Path(tmp) / "bundle", width=320, height=180, samples=1
        )
        b.open_blend(str(folder / bundles.BLEND))
        if final_render.select_device("OPTIX"):
            return
        code, events = _render(folder, Path(tmp) / "out")
        assert code == 1 and events[-1] == {"event": "device", "names": [], "type": "OPTIX"}
        assert not (Path(tmp) / "out" / "CAM-01.png").exists()


def test_sunlight_passes_glass() -> None:
    """FR-19 해만 켰을 때 햇빛이 창유리를 통과해 실내가 밝아짐 (유리가 막으면 깜깜함)."""
    b.build(json.loads(build_plan(_scene()).to_json()))
    s = bpy.context.scene
    next(n for n in s.world.node_tree.nodes if n.type == "BACKGROUND").inputs["Strength"].default_value = 0
    for ob in bpy.data.objects:
        if ob.type == "LIGHT" and ob.name != "SUN":
            ob.data.energy = 0
    s.camera = bpy.data.objects["CAM-01"]
    s.cycles.samples = 4
    s.render.resolution_x, s.render.resolution_y = 160, 90
    with tempfile.TemporaryDirectory() as tmp:
        s.render.filepath = str(Path(tmp) / "s.png")
        bpy.ops.render.render(write_still=True)
        level = ImageStat.Stat(Image.open(s.render.filepath).convert("L")).mean[0]
    assert level > 30, level


def test_at20_eevee_preview_time() -> None:
    """AT-20 02-living-kitchen EEVEE 960px 미리보기 시간을 기록 (60초 기준은 GPU가 있는 개발 PC에서)."""
    b.build(json.loads(build_plan(_scene()).to_json()))
    with tempfile.TemporaryDirectory() as tmp:
        t0 = time.monotonic()
        b.render_preview(str(Path(tmp) / "p.png"), "CAM-01", width=960, engine="BLENDER_EEVEE")
        print(f"AT-20 EEVEE 960px: {time.monotonic() - t0:.1f}초")
        assert Image.open(Path(tmp) / "p.png").size == (960, 540)


def test_furniture_camera() -> None:
    """가구 번호 시점: 가구 앞쪽(-Y를 회전한 방향)에 서서 가구가 화면에 다 들어오고, 벽을 넘지 않음."""
    from bpy_extras.object_utils import world_to_camera_view
    from mathutils import Vector

    scene = _scene("01-single-room.json")
    f = scene["furniture"][0]
    xs, ys = zip(*scene["rooms"][0]["outline"], strict=True)
    f.pop("asset_code", None)
    f.update(size=[1000, 500, 700], position=[sum(xs) / len(xs), sum(ys) / len(ys), 0])
    for rot in (0, 90, 180):
        f["rotation"] = rot
        b.build(json.loads(build_plan(scene).to_json()))
        bpy.context.view_layer.update()
        ob = bpy.data.objects[f["id"]]
        cam = final_render.furniture_camera(ob)
        bpy.context.view_layer.update()
        front = ob.matrix_world.to_3x3() @ Vector((0, -1, 0))
        assert (cam.location - ob.location).normalized().dot(front) > 0.5, rot
        assert min(xs) < cam.location.x * 1000 < max(xs) and min(ys) < cam.location.y * 1000 < max(ys)
        for c in ob.bound_box:
            v = world_to_camera_view(bpy.context.scene, cam, ob.matrix_world @ Vector(c))
            assert 0 < v.x < 1 and 0 < v.y < 1 and v.z > 0, (rot, tuple(v))
