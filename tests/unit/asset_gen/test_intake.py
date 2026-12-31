"""② 접수·엑셀·AI 자동 채우기 AT-A1~A5 (docs/modules/02-asset-generator.md 7장)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from openpyxl import load_workbook

from interior3d.asset_gen import excel
from interior3d.asset_gen.intake import IntakeRejected, guess_views, validate_intake
from interior3d.asset_gen.spec_extract import (
    SpecExtractClient,
    SpecExtractDisabled,
    SpecExtractError,
    extract_spec,
    html_text,
)

from .conftest import SOFA, World, fixture

FURNITURE = {**SOFA, "photos": [{"file": "a.jpg", "view": "front"}]}
FINISH = {
    "kind": "finish",
    "category": "floor",
    "name_ko": "오크",
    "tile_mm": [190, 1200],
    "photos": [{"file": "a.jpg", "view": "sample"}],
}
PAINT = {"kind": "paint", "name_ko": "화이트", "color_hex": "#F5F4F0"}


@pytest.mark.parametrize(
    ("good", "required"),
    [
        (FURNITURE, ("photos", "category", "name_ko", "size_mm")),
        (FINISH, ("photos", "category", "name_ko", "tile_mm")),
        (PAINT, ("name_ko", "color_hex")),
    ],
)
def test_ata1_required_fields(good: dict, required: tuple[str, ...]) -> None:
    """AT-A1 정상 예시 통과, 필수 칸을 하나씩 빼면 그 칸 이름의 문제 1건."""
    assert validate_intake(good) == []
    for name in required:
        for bad in ({k: v for k, v in good.items() if k != name}, {**good, name: None}):
            problems = validate_intake(bad)
            assert [p.field for p in problems] == [name], (name, problems)
            assert problems[0].level == "error" and problems[0].message_ko


def test_ata1_sizes_and_choices() -> None:
    """FR-A1 치수 칸 하나만 비면 그 칸, 범위 밖이면 경고만. 목록에 없는 분류·같은 방향 두 장은 거부."""
    p = validate_intake({**FURNITURE, "size_mm": [2200, None, 820]})
    assert [x.field for x in p] == ["size_mm[1]"] and "깊이" in p[0].message_ko
    p = validate_intake({**FURNITURE, "size_mm": [220, 95, 40]})
    assert [(x.field, x.level) for x in p] == [("size_mm[2]", "warn")]
    p = validate_intake({**FURNITURE, "category": "rocket"}, {"furniture": ["sofa"]})
    assert [x.field for x in p] == ["category"]
    two = [{"file": "a.jpg", "view": "front"}, {"file": "b.jpg", "view": "front"}]
    assert [x.field for x in validate_intake({**FURNITURE, "photos": two})] == ["photos"]


def test_ata2_photo_views() -> None:
    """AT-A2 파일 이름의 방향 단어, 1장이면 front, 여러 장이면 null + ASSET-003."""
    assert guess_views(["정면.jpg", "IMG_LEFT_02.png", "소파 45도.jpeg"]) == ["front", "left", "45"]
    assert guess_views(["정면.jpg", "우측면.jpg", "후면.png"]) == [  # 맥에서 온 풀어진 한글
        "front",
        "right",
        "back",
    ]
    assert guess_views(["IMG_0412.jpg"]) == ["front"]
    assert guess_views(["IMG_1450.jpg", "IMG_0413.jpg"]) == [None, None]
    photos = [{"file": "a", "view": None}, {"file": "b", "view": None}]
    assert [p.code for p in validate_intake({**FURNITURE, "photos": photos})] == ["ASSET-003"]


def test_store_create(world: World) -> None:
    """접수 폴더에 사진 원본과 intake.json이 생기고, 문제가 있으면 흔적 없이 거부."""
    iid = world.sofa(("정면.jpg", "좌측.jpg"))
    d = world.intake.load(iid)
    assert [p["view"] for p in d["photos"]] == ["front", "left"] and d["code"] is None
    assert all((world.intake.folder(iid) / p["file"]).is_file() for p in d["photos"])
    assert world.intake.pending() == [iid]
    with pytest.raises(IntakeRejected):
        world.sofa(("a.jpg", "b.jpg"))
    assert world.intake.pending() == [iid]
    assert world.sofa() != iid


def _fill(world: World, path: Path, rows: list[dict]) -> Path:
    excel.write_template(path, world.lib.category_ko)
    wb = load_workbook(path)
    ws = wb[excel.SHEET]
    assert len(ws.data_validations.dataValidation) == 3
    for r in rows:
        ws.append([r.get(c) for c in excel.COLUMNS])
    wb.save(path)
    return path


def test_ata3_excel(world: World) -> None:
    """AT-A3 정상 3줄 + 문제 2줄 → 정상만 접수, 문제 줄은 줄 번호와 칸 이름."""
    for name in ("소파A/정면.jpg", "마루/sample.jpg", "의자/정면.png"):
        world.photo(name)
    rows = [
        {"사진폴더": "소파A", "종류": "가구", "분류": "소파", "이름": "3인 소파", "가로": 2200, "깊이": "950",
         "높이": 820, "메이커": "A", "색상": "베이지, 차콜(#3c3c3e)"},
        {"사진폴더": "마루", "종류": "마감재", "분류": "바닥", "이름": "오크", "무늬가로": 190, "무늬세로": 1200, "광택": "반광"},
        {"이름": "딥그린", "종류": "페인트", "색상": "#1F3D2B", "광택": "무광"},
        {"사진폴더": "없는폴더", "종류": "가구", "분류": "의자", "이름": "의자", "가로": 500, "깊이": 500, "높이": 800},
        {"사진폴더": "의자", "분류": "의자", "이름": "의자2", "가로": 500, "깊이": 500},
    ]  # fmt: skip
    path = _fill(world, world.home / "등록.xlsx", rows)
    got = excel.read_excel(path, world.home / "photos", world.intake, world.lib.category_ko)
    assert world.intake.pending() == []  # 읽기만 해서는 접수되지 않음
    ids = excel.commit_rows(got, world.intake)
    assert [r.ok for r in got] == [True, True, True, False, False] and len(ids) == 3
    sofa, floor, paint = (world.intake.load(i) for i in ids)
    assert (sofa["category"], sofa["size_mm"], sofa["source"]) == ("sofa", [2200, 950, 820], "excel")
    assert [v.get("color_hex") for v in sofa["variants"]] == [None, "#3C3C3E"]
    assert (floor["category"], floor["gloss"], floor["tile_mm"]) == ("floor", "satin", [190, 1200])
    assert (paint["color_hex"], paint["gloss"]) == ("#1F3D2B", "matte")
    assert got[3].messages() == ["5번째 줄 [사진폴더] 사진 폴더를 찾을 수 없습니다: 없는폴더"]
    assert len(got[4].messages()) == 1 and got[4].messages()[0].startswith("6번째 줄 [높이]")


class FakeSpecExtractClient(SpecExtractClient):
    def __init__(self, settings) -> None:
        super().__init__(settings)
        self.calls = 0

    def fetch_page(self, url: str) -> str:
        self.calls += 1
        return "제품 설명"

    def extract(self, content):
        self.calls += 1
        return fixture("spec_extract/sofa_cm.json"), 0.012


def test_ata4_spec_extract(world: World) -> None:
    """AT-A4 cm·m → mm, 못 읽은 칸(단위 없음 포함)은 null, 확인 전에는 접수 거부, 비용 기록."""
    world.settings["spec_extract"]["enabled"] = True
    client = FakeSpecExtractClient(world.settings)
    r = extract_spec(world.settings, world.guard, url="https://example.com/p", client=client)
    assert r.fields["size_mm"] == [2200, 950, None] and r.fields["model_name"] is None
    assert r.originals["height"] == "H82" and [n.code for n in r.notices] == ["ASSET-004"]
    assert set(r.fields["ai_filled"]["fields"]) == {"name_ko", "maker", "size_mm", "variants"}
    assert world.guard.month_total() == pytest.approx(0.012)
    data = {"kind": "furniture", "category": "sofa", **r.fields, "size_mm": [2200, 950, 820]}
    photo = [world.photo("정면.jpg")]
    with pytest.raises(IntakeRejected) as e:
        world.intake.create(data, photo)
    assert [p.field for p in e.value.problems] == ["ai_filled"]
    data["ai_filled"]["confirmed"] = True
    assert world.intake.create(data, photo)


def test_ata5_spec_extract_disabled(world: World) -> None:
    """AT-A5 설정에서 끄면 '사용 안 함' 오류, 외부 호출 0회."""
    client = FakeSpecExtractClient(world.settings)
    with pytest.raises(SpecExtractDisabled, match="사용하지 않도록"):
        extract_spec(world.settings, world.guard, url="https://example.com", client=client)
    assert client.calls == 0 and not world.guard.ledger_path.exists()


def test_spec_extract_page_failure(world: World, monkeypatch) -> None:
    """FR-A7 페이지를 못 읽으면 캡처 안내. HTML에서는 보이는 글자만."""
    import httpx

    def blocked(*_a, **_k):
        raise httpx.ConnectError("no")

    monkeypatch.setattr("interior3d.asset_gen.spec_extract.httpx.get", blocked)
    with pytest.raises(SpecExtractError, match="캡처"):
        SpecExtractClient(world.settings).fetch_page("https://example.com")
    assert html_text("<p>가로 220</p><script>x=1</script><style>a</style>") == "가로 220"
    json.dumps(fixture("spec_extract/sofa_cm.json"))
