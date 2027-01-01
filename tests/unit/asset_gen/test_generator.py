"""② 가구·마감재 생성 AT-1~13b (docs/modules/02-asset-generator.md 7장). 실제 Tripo 호출 없음."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import httpx
import numpy as np
import pytest
import trimesh
from PIL import Image

from interior3d.asset_gen import finish_material, geometry
from interior3d.asset_gen.generator import MANUAL_TAG, GenerationError
from interior3d.asset_gen.tripo_client import TripoClient, TripoError
from interior3d.common.scene_model import schema_errors
from interior3d.common.settings import load_settings

from .conftest import FakeClock, World, fixture, y_up_box


def _codes(res) -> list[str]:
    return [n.code for n in res.notices]


def _ledger(w: World) -> list[dict]:
    if not w.guard.ledger_path.exists():
        return []
    return [json.loads(x) for x in w.guard.ledger_path.read_text(encoding="utf-8").splitlines()]


def test_at1_bad_intake_skipped(world: World) -> None:
    """AT-1 검사를 통과하지 못한 접수는 ASSET-002로 건너뛰고 나머지는 진행."""
    bad, good = world.sofa(), world.sofa()
    path = world.intake.folder(bad) / "intake.json"
    d = json.loads(path.read_text(encoding="utf-8"))
    del d["size_mm"]
    path.write_text(json.dumps(d), encoding="utf-8")
    r1, r2 = world.gen.generate()
    assert _codes(r1) == ["ASSET-002"] and not r1.ok
    assert r2.ok and r2.code == "SOFA-A01" and world.tripo.created == 1
    assert world.intake.pending() == [bad] and world.intake.state(good)["code"] == "SOFA-A01"


@pytest.mark.parametrize(
    ("photos", "mode", "uploads"),
    [
        (("정면.jpg",), "image_to_model", 1),
        (("정면.jpg", "좌측.jpg"), "multiview_to_model", 2),
        (("정면.jpg", "45도.jpg"), "image_to_model", 1),
    ],
)
def test_at2_mode(world: World, photos: tuple[str, ...], mode: str, uploads: int) -> None:
    """AT-2 사진 구성별 모드. 옆·뒷면이 없으면 45도 사진 1장을 정면 자리에 보낸다."""
    r = world.gen.generate([world.sofa(photos)])[0]
    assert world.tripo.modes == [mode]
    assert sum(k == "upload" for k, _ in world.tripo.calls) == uploads
    a = world.lib.get(r.code)
    assert a.data["generation"]["mode"] == mode
    names = {p.name for p in a.sources}
    sent = "45" if "45도.jpg" in photos else "front"
    assert f"nobg_{sent}.png" in names and "front.jpg" in names
    assert ("45.jpg" in names) == ("45도.jpg" in photos)
    assert ("upload", f"nobg_{sent}.png") in world.tripo.calls


def test_at3_task_states(world: World) -> None:
    """AT-3 진행→성공 저장, 실패면 ASSET-011 + 과금 0, 10분 초과면 시간 초과."""
    r = world.gen.generate([world.sofa()])[0]
    assert r.ok and r.cost_usd == pytest.approx(0.55)
    assert world.lib.get(r.code).file("raw").is_file()
    world.tripo.states = ["running", "failed"]
    iid = world.sofa()
    r = world.gen.generate([iid])[0]
    assert _codes(r) == ["ASSET-011"] and not r.ok and _ledger(world)[-1]["usd"] == 0
    assert world.intake.state(iid)["attempts"][0]["result"] == "failed"
    world.tripo.states = ["running"]
    world.tripo.fake_clock.t, world.tripo.fake_clock.sleeps = 0.0, []
    r = world.gen.generate([world.sofa()])[0]
    assert _codes(r) == ["ASSET-011"] and "10분" in r.notices[0].message_ko
    sleeps = world.tripo.fake_clock.sleeps
    assert sleeps[0] == 3 and max(sleeps) == 15 and sleeps == sorted(sleeps) and sum(sleeps) <= 600
    # 끝을 확인하지 못한 작업은 과금됐을 수 있으므로 예상 비용을 남긴다
    assert _ledger(world)[-1]["usd"] == pytest.approx(0.55)


def test_at4_budget(world: World) -> None:
    """AT-4 한도 직전이면 Tripo를 부르지 않고 ASSET-010."""
    hold = world.guard.reserve("runpod", 129.8)
    world.guard.commit(hold, 129.8)
    r = world.gen.generate([world.sofa()])[0]
    assert _codes(r) == ["ASSET-010"] and world.tripo.calls == []


def test_at5_axes_and_origin(world: World) -> None:
    """AT-5 Y 위 1000×500×800 모델 → Z 최소 0, X·Y 중심 0 (±0.5mm). 파일은 표준 glTF(Y 위, m)."""
    r = world.gen.generate([world.sofa()])[0]
    b = geometry.bounds(geometry.load_zup(world.lib.get(r.code).file("model")))
    assert b[0][2] == pytest.approx(0, abs=0.5)
    assert (b[0] + b[1])[:2] == pytest.approx([0, 0], abs=1.0)
    raw = trimesh.load(world.lib.get(r.code).file("model"), force="scene")
    assert raw.extents == pytest.approx([1.0, 0.8, 0.5], abs=1e-3)


def test_front_axis_and_rotation(world: World, tmp_path: Path) -> None:
    """FR-7 정면 축 설정: +x로 정면이 온 모델을 -Y로 돌림. 90도 돌리기는 앞뒤가 아니라 옆으로."""
    m = geometry.load_zup(_write(tmp_path / "a.glb", y_up_box(500, 1000, 800)))  # 정면 +X = 가로·깊이 바뀜
    turned = geometry.transform(m, geometry.rotation_z(geometry.FRONT_ROTATION["+x"]))
    assert geometry.extents(turned) == pytest.approx([1000, 500, 800], abs=0.5)
    x_front = geometry.rotation_z(geometry.FRONT_ROTATION["+x"])[:3, :3] @ [1, 0, 0]
    assert x_front == pytest.approx([0, -1, 0], abs=1e-9)
    # glTF +Z(정면) = Z 위 좌표의 -Y
    assert (geometry.Y_UP_TO_Z_UP[:3, :3] @ [0, 0, 1]).tolist() == [0, -1, 0]


def _write(p: Path, data: bytes) -> Path:
    p.write_bytes(data)
    return p


def test_at6_size_and_distortion(world: World) -> None:
    """AT-6 결과가 size_mm ±1mm. 배율 차 1.2면 ASSET-020, 맞으면 없음."""
    r = world.gen.generate([world.sofa(size_mm=[2000, 1000, 1600])])[0]
    assert "ASSET-020" not in _codes(r)
    r = world.gen.generate([world.sofa(size_mm=[2400, 1000, 1600])])[0]
    assert "ASSET-020" in _codes(r)
    a = world.lib.get(r.code)
    assert "ASSET-020" in a.data["notes"]
    for role in ("model", "model_lowpoly"):
        assert geometry.extents(geometry.load_zup(a.file(role))) == pytest.approx([2400, 1000, 1600], abs=1)


def test_at7_face_limits(world: World) -> None:
    """AT-7 경량 ≤ 20,000면, 렌더용 ≤ 상한, 둘 다 열림. 썸네일 512×512."""
    world.tripo.glb = y_up_box(1000, 500, 800, dense=True)  # 약 8만 면
    world.settings["asset_gen"]["max_faces"] = 30000
    r = world.gen.generate([world.sofa()])[0]
    a = world.lib.get(r.code)
    assert 1000 < geometry.face_count(geometry.load_zup(a.file("model_lowpoly"))) <= 20000
    assert 20000 < geometry.face_count(geometry.load_zup(a.file("model"))) <= 30000
    with Image.open(a.file("thumbnail")) as im:
        assert im.size == (512, 512) and im.getpixel((0, 0)) == (255, 255, 255)
        assert np.asarray(im.convert("L")).std() > 5


def test_simplify_keeps_texture() -> None:
    """면을 줄여도 무늬 좌표가 위치를 따라감 (UV = 위치인 평면에서 오차 작음)."""
    n = 80
    gx, gy = np.meshgrid(np.linspace(0, 1, n), np.linspace(0, 1, n))
    v = np.stack([gx.ravel(), gy.ravel(), 0.05 * np.sin(gx * 9).ravel()], axis=1)
    i = np.arange(n * n).reshape(n, n)
    q = np.stack([i[:-1, :-1], i[:-1, 1:], i[1:, 1:], i[1:, :-1]], axis=-1).reshape(-1, 4)
    f = np.concatenate([q[:, [0, 1, 2]], q[:, [0, 2, 3]]])
    mat = trimesh.visual.material.PBRMaterial(name="cloth", baseColorTexture=Image.new("RGB", (4, 4)))
    m = trimesh.Trimesh(v, f, visual=trimesh.visual.TextureVisuals(uv=v[:, :2], material=mat), process=False)
    low = geometry.limit_faces([m], 1500)[0]
    assert len(low.faces) <= 1500 and low.visual.material.name == "cloth"
    assert np.abs(low.visual.uv - low.vertices[:, :2]).max() < 0.05


def test_at8_regenerate_limit(world: World) -> None:
    """AT-8 4번째 시도 후 다시 요청하면 거부 + ASSET-030, 시도 기록 4건."""
    code = world.gen.generate([world.sofa()])[0].code
    for i in range(3):
        assert world.gen.regenerate(code, f"다리 모양 다름 {i}").ok
    a = world.lib.get(code)
    attempts = a.data["generation"]["attempts"]
    assert [x["result"] for x in attempts] == ["rejected"] * 3 + ["success"]
    assert attempts[0]["reject_reason"] == "다리 모양 다름 0"
    assert a.file("raw").name == "attempt-4.glb" and (a.folder / "raw/attempt-1.glb").is_file()
    with pytest.raises(GenerationError) as e:
        world.gen.regenerate(code, "또")
    assert e.value.notice.code == "ASSET-030" and world.tripo.created == 4
    assert len(world.lib.get(code).data["generation"]["attempts"]) == 4
    assert [x.code for x in world.gen.manual_list()] == [code]
    assert MANUAL_TAG in world.lib.get(code).data["tags"]


def test_regenerate_failure_and_states(world: World) -> None:
    """다시 생성 실패면 이전 3D 유지 + 시도 기록, 반려한 것은 검수 대기로 돌아옴, 승인된 것은 거부."""
    code = world.gen.generate([world.sofa()])[0].code
    before = world.lib.get(code).file("model").read_bytes()
    world.tripo.states = ["failed"]
    r = world.gen.regenerate(code, "x")
    assert not r.ok and _codes(r) == ["ASSET-011"]
    a = world.lib.get(code)
    assert a.file("model").read_bytes() == before
    assert [x["result"] for x in a.data["generation"]["attempts"]] == ["rejected", "failed"]
    world.tripo.states, world.tripo.glb = ["success"], b"not a glb"
    r = world.gen.regenerate(code, "x")
    assert not r.ok and world.lib.get(code).data["generation"]["attempts"][-1]["result"] == "failed"
    world.tripo.glb = y_up_box(1000, 500, 800)
    world.lib.reject(code, "비율")
    assert world.gen.regenerate(code, "비율").ok and world.lib.get(code).status == "draft"
    world.lib.approve(code, by="디자이너")
    assert world.lib.get(code).data["generation"]["attempts"][-1]["result"] == "approved"
    with pytest.raises(GenerationError):
        world.gen.regenerate(code, "x")


def test_at9_schema_and_draft(world: World) -> None:
    """AT-9 결과 asset.json이 스키마 통과, 상태 draft. 색상 변형 id와 재질 이름."""
    variants = [{"name_ko": "베이지"}, {"name_ko": "Dark Gray", "color_hex": "#3c3c3e"}]
    r = world.gen.generate([world.sofa(variants=variants)])[0]
    d = world.lib.get(r.code).data
    assert schema_errors(d, "asset.schema.json") == [] and d["status"] == "draft"
    assert [v["id"] for v in d["variants"]] == ["v1", "dark-gray"] and d["variants"][0]["default"]
    assert d["variants"][1]["color_hex"] == "#3C3C3E" and d["variants"][1]["material_slot"]
    d = world.lib.get(world.gen.generate([world.sofa()])[0].code).data
    assert d["variants"] == [{"id": "default", "name_ko": "기본", "default": True}]
    assert (
        world.gen.set_variant_color(r.code, "베이지", "#d8cbb3").data["variants"][0]["color_hex"] == "#D8CBB3"
    )
    assert world.lib.approve(r.code, by="x").status == "approved"


def test_at10_dry_run(world: World, monkeypatch, capsys) -> None:
    """AT-10 --dry-run은 API를 부르지 않고 예상 비용 합계를 출력."""
    from interior3d.asset_gen import cli
    from interior3d.cli import main

    monkeypatch.setattr(cli, "_gen", lambda: world.gen)
    world.sofa()
    world.sofa()
    world.intake.create({"kind": "paint", "name_ko": "흰색", "color_hex": "#FFFFFF"})
    assert main(["asset", "gen", "--all-pending", "--dry-run"]) == 0
    assert "합계 $1.10 (3건" in capsys.readouterr().out
    assert world.tripo.calls == [] and _ledger(world) == []
    assert main(["asset", "gen", "--all-pending"]) == 0 and world.tripo.created == 2
    assert main(["asset", "resize", "SOFA-A01", "2000x1000x900"]) == 0
    assert main(["asset", "gen", "--intake", "없음"]) == 1


def _sample(px: int = 900) -> Image.Image:
    """왼쪽이 어둡고 오른쪽이 밝은(이어 붙이면 티가 나는) 거친 무늬."""
    rng = np.random.default_rng(1)
    y, x = np.mgrid[0:px, 0:px] / px
    base = 90 + 80 * x + 30 * y + rng.normal(0, 6, (px, px))
    return Image.fromarray(np.clip(np.stack([base, base * 0.8, base * 0.6], -1), 0, 255).astype(np.uint8))


def test_at11_seamless() -> None:
    """AT-11 2×2로 이어 붙인 경계의 밝기 차이가 전체 인접 픽셀 차이 평균의 2배 이하."""
    img = finish_material.make_seamless(_sample())
    assert img.size == (1024, 1024)
    a = np.tile(np.asarray(img.convert("L"), dtype=float), (2, 2))
    for b in (a, a.T):
        typical = np.abs(np.diff(b, axis=1)).mean()
        left, right = b[:, 1022:1024].mean(axis=1), b[:, 1024:1026].mean(axis=1)
        assert np.abs(left - right).mean() <= 2 * typical
        assert abs(left.mean() - right.mean()) <= 2 * typical


def test_at12_normal_and_roughness(world: World, tmp_path: Path) -> None:
    """AT-12 normal 길이 0.9~1.1, roughness 평균 유광 < 반광 < 무광. FR-15·FR-16."""
    img = finish_material.make_seamless(_sample(), px=256)
    n = np.asarray(finish_material.normal_map(img), dtype=float) / 255 * 2 - 1
    length = np.linalg.norm(n, axis=-1)
    assert length.min() > 0.9 and length.max() < 1.1
    src = tmp_path / "sample.png"
    _sample().save(src)
    means = {}
    for gloss in ("glossy", "satin", "matte"):
        data = {"kind": "finish", "category": "tile", "name_ko": gloss, "tile_mm": [600, 300], "gloss": gloss}
        r = world.gen.generate([world.intake.create(data, [src])])[0]
        a = world.lib.get(r.code)
        assert a.data["finish"]["tile_width"] == 600 and a.data["finish"]["tile_height"] == 300
        with Image.open(a.file("roughness")) as im:
            means[gloss] = np.asarray(im).mean() / 255
    assert means["glossy"] < means["satin"] < means["matte"]
    assert means["matte"] == pytest.approx(0.8, abs=0.05)
    assert world.tripo.calls == [] and _ledger(world) == []
    small = world.photo("small.png", (300, 300))
    r = world.gen.generate([world.intake.create({**data, "name_ko": "작음"}, [small])])[0]
    assert r.ok and _codes(r) == ["ASSET-040"]
    assert world.gen.resize_asset(r.code, (300, 300)).data["finish"]["tile_width"] == 300


def test_at13_no_api_key_leak(tmp_path: Path, caplog) -> None:
    """AT-13 로그·저장 파일에 API 키 없음. 실제 클라이언트의 요청 형식도 확인 (가짜 통신)."""
    from interior3d.asset_gen.generator import AssetGenerator
    from interior3d.asset_gen.intake import IntakeStore
    from interior3d.common.cost_guard import CostGuard
    from interior3d.library import Library

    from .conftest import SOFA, FakeRemover

    key = "tsk_very-secret-key"
    caplog.set_level(logging.DEBUG)
    s = load_settings(home=tmp_path, env={"TRIPO_API_KEY": key})
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        path = req.url.path
        if req.url.host != "openapi.tripo3d.ai":
            return httpx.Response(200, content=y_up_box(1000, 500, 800))
        assert req.headers["Authorization"] == f"Bearer {key}"
        if path == "/v3/files":
            return httpx.Response(200, json={"code": 0, "data": {"file_token": f"t{len(seen)}"}})
        if path.startswith("/v3/generation/"):
            return httpx.Response(200, json={"code": 0, "data": {"task_id": "abc"}})
        return httpx.Response(200, json={"code": 0, "data": fixture("tripo/success.json")})

    clock = FakeClock()
    http = httpx.Client(transport=httpx.MockTransport(handler))
    tripo = TripoClient(s, http=http, clock=clock, sleep=clock.sleep)
    intake = IntakeStore.from_settings(s)
    gen = AssetGenerator(
        s, Library.from_settings(s), intake, CostGuard.from_settings(s), tripo=tripo, remover=FakeRemover()
    )
    photos = []
    for n in ("정면.jpg", "뒷면.jpg"):
        photos.append(tmp_path / n)
        Image.new("RGB", (1200, 900)).save(photos[-1])
    iid = intake.create(SOFA, photos)
    assert gen.generate([iid])[0].ok
    post = next(r for r in seen if r.url.path == "/v3/generation/multiview-to-model")
    body = json.loads(post.content)
    assert body["inputs"] == [{"front": "t1"}, {"back": "t2"}] and body["model"].startswith("v3")
    assert "upscale" not in body and body["texture_quality"] == "standard" and body["face_limit"] == 270000
    download = next(r for r in seen if r.url.host == "files.example.com")
    assert "Authorization" not in download.headers
    assert key not in caplog.text and key not in repr(s)
    for p in tmp_path.rglob("*"):
        if p.is_file():
            assert key.encode() not in p.read_bytes(), p


@pytest.mark.parametrize(
    ("status", "code", "word"),
    [(401, 2, "키"), (403, 2010, "잔액"), (429, 2000, "많습니다"), (500, None, "500")],
)
def test_tripo_errors(tmp_path: Path, status: int, code: int | None, word: str) -> None:
    """Tripo 오류를 한국어 이유로 알림."""
    s = load_settings(home=tmp_path, env={"TRIPO_API_KEY": "k"})
    t = httpx.MockTransport(lambda _r: httpx.Response(status, json={"code": code, "status": "error"}))
    with pytest.raises(TripoError, match=word):
        TripoClient(s, http=httpx.Client(transport=t)).get_task("x")
    with pytest.raises(TripoError, match="API 키가 없습니다"):
        TripoClient(load_settings(home=tmp_path, env={})).get_task("x")


def test_at13b_resize_and_rotate(world: World) -> None:
    """AT-13b 치수 고치기: 외부 호출 0회, ±1mm. 돌리기도 비용 없이 치수 유지."""
    code = world.gen.generate([world.sofa(size_mm=[500, 1000, 800])])[0].code
    a = world.lib.get(code)
    assert "90도 돌리기" in a.data["notes"]
    calls, ledger = list(world.tripo.calls), _ledger(world)
    a = world.gen.rotate_asset(code, 90)
    assert a.data["notes"] == "회전 보정: 90도"  # 비율이 맞아 형태 경고가 사라짐
    a = world.gen.resize_asset(code, (600, 1200, 960))
    assert a.size_mm == (600, 1200, 960) and a.data["notes"] == "회전 보정: 90도"
    for role in ("model", "model_lowpoly"):
        assert geometry.extents(geometry.load_zup(a.file(role))) == pytest.approx([600, 1200, 960], abs=1)
    assert (
        "notes" not in world.gen.rotate_asset(code, 270).data
        or "회전" not in world.lib.get(code).data["notes"]
    )
    assert world.tripo.calls == calls and _ledger(world) == ledger
    assert world.lib.verify() == []


def test_tripo_key_command(tmp_path: Path, monkeypatch, capsys) -> None:
    """키 입력 명령: 화면에 키를 보이지 않고 .env의 그 줄만 바꾸며, 글로벌 주소로 잔액만 확인."""
    from interior3d.asset_gen import cli as asset_cli
    from interior3d.cli import main
    from interior3d.common.settings import get_settings

    (tmp_path / ".env").write_text("WEBAPP_PASSWORD=x\nTRIPO_API_KEY=\n", encoding="utf-8-sig")
    monkeypatch.setenv("INTERIOR3D_HOME", str(tmp_path))
    monkeypatch.delenv("TRIPO_API_KEY", raising=False)
    monkeypatch.setattr(asset_cli, "read_secret", lambda _: " tsk_secret \n")
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        data = {"balance": 500, "currency": "USD", "balance_amount": "5.00"}
        return httpx.Response(200, json={"code": 0, "data": data})

    def client(s):
        return TripoClient(s, http=httpx.Client(transport=httpx.MockTransport(handler)))

    monkeypatch.setattr(asset_cli, "TripoClient", client)
    get_settings.cache_clear()
    try:
        assert main(["asset", "tripo-key"]) == 0
    finally:
        get_settings.cache_clear()
    out = capsys.readouterr().out
    assert "5.00 USD" in out and "tsk_secret" not in out
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "WEBAPP_PASSWORD=x\nTRIPO_API_KEY=tsk_secret\n"
    assert [str(r.url) for r in seen] == ["https://openapi.tripo3d.ai/v3/account/balance"]
    assert seen[0].headers["Authorization"] == "Bearer tsk_secret"
