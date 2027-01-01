"""첫 실제 생성(밝은 3인 소파)에서 나온 문제의 재발 방지: 벌어진 이음매, 방석만 남은 배경 제거, 붙여넣기."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import trimesh
from PIL import Image, ImageDraw

from interior3d.asset_gen import geometry, photo
from interior3d.asset_gen.generator import GenerationError
from interior3d.asset_gen.secret_input import read_masked
from interior3d.cli import main
from interior3d.common.settings import get_settings

from .conftest import World

SOFA_MM = (3200, 1100, 800)


def _charted_sphere() -> trimesh.Trimesh:
    """Tripo 모델처럼 무늬 조각마다 꼭짓점이 따로 있는 닫힌 모델."""
    m = trimesh.creation.icosphere(subdivisions=5)
    m.apply_scale([1600, 500, 400])
    cell = np.floor(m.triangles_center / [1600, 500, 400] / 0.35).astype(int)
    chart = np.unique(cell, axis=0, return_inverse=True)[1].ravel()
    corner = np.stack([np.repeat(chart, 3), m.faces.ravel()], axis=1)
    pairs, index = np.unique(corner, axis=0, return_inverse=True)
    v = m.vertices[pairs[:, 1]]
    # 조각마다 UV 자리가 다르다 (정수 부분 = 조각 번호)
    uv = np.column_stack([pairs[:, 0] + (v[:, 0] + 1600) / 3300, (v[:, 2] + 400) / 810])
    return trimesh.Trimesh(
        v, index.reshape(-1, 3), visual=trimesh.visual.TextureVisuals(uv=uv), process=False
    )


def test_simplify_keeps_seams_closed() -> None:
    """면을 줄여도 조각 경계가 벌어지지 않고, 한 면의 UV가 두 조각에 걸치지 않는다."""
    low = geometry.limit_faces([_charted_sphere()], 3000)[0]
    assert 2000 < len(low.faces) <= 3000
    shape = trimesh.Trimesh(np.round(low.vertices, 3), low.faces, process=False)
    shape.merge_vertices()
    assert shape.is_watertight
    chart = np.floor(np.asarray(low.visual.uv)[low.faces][:, :, 0])
    assert (chart == chart[:, :1]).all()
    # UV가 제자리의 값: 가로 위치로 되돌려 비교
    x = (np.asarray(low.visual.uv)[:, 0] % 1.0) * 3300 - 1600
    assert np.median(np.abs(x - low.vertices[:, 0])) < 30


def _photo(path: Path, sofa: tuple[int, int, int], wall: tuple[int, int, int]) -> Path:
    """위쪽이 벽, 아래쪽이 바닥인 사진 속 소파."""
    im = Image.new("RGB", (1200, 500), wall)
    d = ImageDraw.Draw(im)
    d.rectangle((0, 380, 1200, 500), fill=tuple(max(0, c - 60) for c in wall))
    d.rectangle((100, 120, 1100, 400), fill=sofa)
    im.save(path)
    return path


class Cutter:
    """정한 네모만 남기는 가짜 배경 제거."""

    def __init__(self, box: tuple[int, int, int, int]) -> None:
        self.box = box

    def remove(self, src: Path, dest: Path) -> Path:
        im = Image.open(src).convert("RGBA")
        alpha = Image.new("L", im.size, 0)
        ImageDraw.Draw(alpha).rectangle(self.box, fill=255)
        im.putalpha(alpha)
        im.save(dest)
        return dest


def test_prepare_rejects_bad_cutout(tmp_path: Path) -> None:
    """제품 일부만 남으면 원본을 쓰고, 제대로 지워졌으면 지운 사진을 쓴다."""
    src = _photo(tmp_path / "a.png", (60, 60, 60), (200, 190, 180))

    def run(box: tuple[int, int, int, int], path: Path = src) -> photo.Prepared:
        return photo.prepare(path, tmp_path / "out.png", "front", SOFA_MM, Cutter(box))

    good = run((100, 120, 1100, 400))
    assert good.method == "removed" and Image.open(good.path).mode == "RGBA"
    for box in ((150, 250, 1050, 300), (500, 200, 600, 260), (150, 180, 1050, 390)):
        bad = run(box)  # 방석만, 쿠션 하나만, 비율은 맞지만 소파 한가운데를 자름
        assert bad.kept_original and bad.reason_ko, box
        assert Image.open(bad.path).mode == "RGB" and Image.open(bad.path).size == (1200, 500)


class Never:
    """불리면 안 되는 배경 제거."""

    def remove(self, src: Path, dest: Path) -> Path:
        raise AssertionError("배경 제거를 불렀음")


def test_prepare_keeps_plain_and_transparent(tmp_path: Path) -> None:
    """단색 배경이거나 이미 배경이 투명하면 배경 제거를 부르지 않는다."""
    im = Image.new("RGB", (1200, 500), (250, 250, 250))
    ImageDraw.Draw(im).rectangle((100, 120, 1100, 400), fill=(235, 230, 222))
    im.save(tmp_path / "plain.png")
    Image.new("RGBA", (1200, 500)).save(tmp_path / "clear.png")
    for name, method in (("plain", "plain"), ("clear", "transparent")):
        p = photo.prepare(tmp_path / f"{name}.png", tmp_path / "o.png", "front", SOFA_MM, Never())
        assert p.method == method


def test_photos_are_sent_untouched_by_default(world: World) -> None:
    """기본은 배경을 지우지 않는다: 보낸 사진의 픽셀이 원본과 같다."""
    src = _photo(world.home / "정면.png", (60, 60, 60), (200, 190, 180))
    world.gen.remover = Cutter((500, 200, 600, 260))
    data = {"kind": "furniture", "category": "sofa", "name_ko": "소파", "size_mm": list(SOFA_MM)}
    sent, notices = world.gen.check_intake(world.intake.create(data, [src]))
    assert not notices
    assert (np.asarray(Image.open(sent["front"])) == np.asarray(Image.open(src))).all()


def test_texture_cost(world: World) -> None:
    """재질 품질별 1회 비용."""
    costs = {}
    for q in ("standard", "detailed", "extreme"):
        world.settings["tripo"]["texture_quality"] = q
        costs[q] = world.gen.unit_cost()
    assert costs == {"standard": 0.55, "detailed": 0.65, "extreme": 0.75}


def test_regenerate_choices_and_rebuild(world: World) -> None:
    """다시 만들 때 사진을 고를 수 있고, 배경 제거부터 다시 한다. rebuild는 비용이 없다."""
    code = world.gen.generate([world.sofa(("정면.jpg", "왼쪽.jpg", "45도.jpg"))])[0].code
    assert world.tripo.modes == ["multiview_to_model"]
    photos, _ = world.gen.check_asset(code)
    assert set(photos) == {"front", "left"} and world.tripo.created == 1
    assert list(world.gen.source_photos(code, "45")) == ["45"]
    assert world.gen.source_photos(code, "45")["45"].stem == "45"
    assert world.gen.regenerate(code, "등받이 칸 수가 다름", "45").ok
    assert world.tripo.modes[-1] == "image_to_model"
    assert world.lib.get(code).data["generation"]["mode"] == "image_to_model"
    created = world.tripo.created
    world.lib.get(code).file("model").unlink()
    (world.lib.get(code).folder / "model.glb").write_bytes(b"broken")
    world.gen.rebuild_asset(code)
    size = geometry.extents(geometry.load_zup(world.lib.get(code).file("model")))
    assert size == pytest.approx([1000, 500, 800], abs=1) and world.tripo.created == created
    only_front = world.gen.generate([world.sofa()])[0].code
    with pytest.raises(GenerationError, match="45도 사진이 없습니다"):
        world.gen.source_photos(only_front, "45")


def test_cutout_warning_and_dry_run(world: World, monkeypatch, capsys) -> None:
    """비용을 쓰기 전에 보낼 사진과 ASSET-005를 보여 준다."""
    from interior3d.asset_gen import cli as asset_cli

    world.settings["asset_gen"]["background"] = "auto"
    world.gen.remover = Cutter((500, 200, 600, 260))
    src = _photo(world.home / "정면.png", (60, 60, 60), (200, 190, 180))
    data = {"kind": "furniture", "category": "sofa", "name_ko": "소파", "size_mm": list(SOFA_MM)}
    world.intake.create(data, [src])
    monkeypatch.setattr(asset_cli, "_gen", lambda: world.gen)
    assert main(["asset", "gen", "--all-pending", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "ASSET-005" in out and "정면 nobg_front.png" in out and "$0.55" in out
    assert world.tripo.created == 0
    assert world.intake.pending()


def test_masked_input_paste() -> None:
    """Ctrl+V로 붙여 넣고 지우기·방향키를 처리한다. 화면에는 키가 나오지 않는다."""
    shown: list[str] = []
    keys = iter("a\bx\x16\xe0K\r")
    got = read_masked("키: ", lambda: next(keys), lambda: " tsk_abc\r\n", shown.append)
    assert got == "xtsk_abc" and "tsk" not in "".join(shown)
    with pytest.raises(KeyboardInterrupt):
        read_masked("", lambda: "\x03", str, shown.append)


def test_dotenv_rejects_control_characters(tmp_path: Path) -> None:
    """붙여넣기가 실패해 들어온 Ctrl+V 글자를 키로 저장하지 않는다."""
    from interior3d.common.settings import write_dotenv

    get_settings.cache_clear()
    with pytest.raises(ValueError, match="보이지 않는"):
        write_dotenv(tmp_path / ".env", "TRIPO_API_KEY", "\x16")


def test_regen_45_same_conditions_as_platform(world: World, monkeypatch, capsys) -> None:
    """45도 사진 1장을 그대로, 보통 재질로 보낸다. 끝나면 Tripo 원본 위치를 알려 주고 HD는 선택."""
    from interior3d.asset_gen import cli as asset_cli

    front = _photo(world.home / "정면.png", (60, 60, 60), (200, 190, 180))
    angled = _photo(world.home / "45도.png", (90, 60, 60), (180, 190, 200))
    data = {"kind": "furniture", "category": "sofa", "name_ko": "소파", "size_mm": list(SOFA_MM)}
    code = world.gen.generate([world.intake.create(data, [front, angled])])[0].code
    monkeypatch.setattr(asset_cli, "_gen", lambda: world.gen)
    sent: list[np.ndarray] = []
    upload = world.tripo.upload
    monkeypatch.setattr(
        world.tripo, "upload", lambda p: (sent.append(np.asarray(Image.open(p))), upload(p))[1]
    )
    assert main(["asset", "regen", code, "--reason", "비교", "--use", "45"]) == 0
    assert len(sent) == 1 and (sent[0] == np.asarray(Image.open(angled))).all()
    out = capsys.readouterr().out
    raw = world.lib.get(code).file("raw")
    assert str(raw) in out and raw.read_bytes() == world.tripo.glb and raw.name == "attempt-2.glb"
    assert main(["asset", "regen", code, "--reason", "x", "--dry-run", "--texture", "detailed"]) == 0
    assert "$0.65" in capsys.readouterr().out


def test_45_photo_is_preferred(world: World) -> None:
    """옆·뒷면이 없으면 45도 사진을 보내고, 미리 보기와 다시 만들기도 같은 사진을 고른다."""
    iid = world.sofa(("정면.jpg", "45도.jpg"))
    assert list(world.gen.check_intake(iid)[0]) == ["45"]
    code = world.gen.generate([iid])[0].code
    assert ("create", ("image_to_model", {"front": "token-nobg_45"})) in world.tripo.calls
    assert list(world.gen.source_photos(code)) == ["45"]
    assert list(world.gen.source_photos(code, "front")) == ["front"]


def _l_sofa() -> list[trimesh.Trimesh]:
    """앉는 면이 정면(-Y), 등받이(빨강)가 뒤(+Y)인 소파."""
    out = []
    for size, at, color in (
        ((1000, 500, 300), (0, 0, 150), [60, 60, 200, 255]),
        ((1000, 100, 500), (0, 200, 550), [200, 40, 40, 255]),
    ):
        m = trimesh.creation.box(extents=size)
        m.apply_translation(at)
        material = trimesh.visual.material.PBRMaterial(baseColorFactor=color)
        m.visual = trimesh.visual.TextureVisuals(material=material)
        out.append(m)
    return out


def test_front_check_page(world: World, monkeypatch, capsys) -> None:
    """네 방향 중 앞면 그림에 적힌 각도로 돌리면 그 면이 정면이 된다."""
    from interior3d.asset_gen import cli as asset_cli
    from interior3d.asset_gen.front_check import front_views

    def seat(img: Image.Image) -> int:  # 앉는 면(파랑)이 가장 넓게 보이는 쪽이 앞
        a = np.asarray(img, dtype=int)
        return int((a[..., 2] > a[..., 0] + 40).sum())

    backwards = geometry.transform(_l_sofa(), geometry.rotation_z(180))
    views = front_views(backwards)
    assert list(views) == [0, 90, 180, 270] and max(views, key=lambda t: seat(views[t])) == 180

    world.tripo.glb = geometry.save_glb(backwards, world.home / "b.glb").read_bytes()
    monkeypatch.setattr(asset_cli, "_gen", lambda: world.gen)
    world.sofa(("정면.jpg", "45도.jpg"))
    assert main(["asset", "gen", "--all-pending"]) == 0
    page = world.home / "data" / "photo-check" / "SOFA-A01" / "front.html"
    assert str(page) in capsys.readouterr().out
    text = page.read_text(encoding="utf-8")
    assert text.count("<img") == 6 and "asset rotate SOFA-A01 180" in text
    assert main(["asset", "rotate", "SOFA-A01", "180"]) == 0
    views = front_views(geometry.load_zup(world.lib.get("SOFA-A01").file("model")))
    assert max(views, key=lambda t: seat(views[t])) == 0
    assert main(["asset", "front", "SOFA-A01"]) == 0 and world.tripo.created == 1
