"""③ 에셋 라이브러리 AT-1~12 (docs/modules/03-asset-library.md 5장)."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from interior3d.library import AssetExists, AssetInvalid, AssetNotFound, Library, StatusError
from interior3d.library.defaults import DEFAULT_CODES, register_defaults

from ..asset_helpers import EXAMPLES, add_example, add_furniture, example_asset, example_files, make_library

CODES = ("SOFA-A01", "FL-OAK-01", "PT-WHITE-01")


@pytest.fixture
def lib(tmp_path: Path) -> Library:
    return make_library(tmp_path)


def test_at1_register_examples(lib: Library, tmp_path: Path) -> None:
    """AT-1 예시 3종 등록 → get으로 같은 내용(상태만 검수 대기), 파일이 폴더 안에 있음."""
    for code in CODES:
        src = example_asset(code)
        lib.add_draft(src, example_files(src, tmp_path / "in"))
        got = lib.get(code)
        skip = {"status", "approved_at", "approved_by"}
        assert {k: v for k, v in got.data.items() if k not in skip} == {
            k: v for k, v in src.items() if k not in skip
        }
        assert got.status == "draft"
        for role in src.get("files", {}):
            paths = got.sources if role == "sources" else [got.file(role)]
            assert all(p.is_file() and p.is_relative_to(got.folder) for p in paths)
    assert lib.verify() == []
    with pytest.raises(AssetNotFound):
        lib.get("SOFA-Z99")


def test_at1b_next_code(lib: Library, tmp_path: Path) -> None:
    """AT-1b 자동 코드: 처음 A01, A99 다음 B01, 폐기 코드 건너뜀, 동시에 불러도 다른 코드."""
    assert lib.next_code("furniture", "sofa") == "SOFA-A01"
    add_furniture(lib, tmp_path, "CHAIR-A02", (500, 500, 800), category="chair")
    lib.retire("CHAIR-A02")
    assert [lib.next_code("furniture", "chair") for _ in range(2)] == ["CHAIR-A01", "CHAIR-A03"]
    for n in range(1, 100):
        (lib.root / "furniture" / f"BED-A{n:02d}").mkdir(parents=True)
    assert lib.next_code("furniture", "bed") == "BED-B01"
    assert lib.next_code("finish", "floor", "Oak Natural") == "FL-OAK-01"
    assert lib.next_code("finish", "tile") == "TL-GEN-01"
    assert lib.next_code("paint") == "PT-GEN-01"
    with pytest.raises(AssetInvalid):
        lib.next_code("furniture", "spaceship")
    got: list[str] = []
    other = Library(lib.root)  # 화면과 명령줄이 따로 연 경우
    threads = [
        threading.Thread(target=lambda x=x: got.append(x.next_code("furniture", "deco")))
        for x in (lib, other) * 5
    ]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(set(got)) == 10


def test_at2_invalid_leaves_nothing(lib: Library, tmp_path: Path) -> None:
    """AT-2 스키마 위반·파일 누락·폴더 밖 경로면 예외, 폴더에 흔적 없음."""
    bad = example_asset("SOFA-A01")
    files = example_files(bad, tmp_path / "in")
    broken = {**bad, "dimensions": {"width": -1, "depth": 1, "height": 1}}
    with pytest.raises(AssetInvalid):
        lib.add_draft(broken, files)
    with pytest.raises(AssetInvalid, match="파일이 없습니다"):
        lib.add_draft(bad, {k: v for k, v in files.items() if k != "model"})
    with pytest.raises(AssetInvalid, match="경로"):
        lib.add_draft(bad, {**files, "../../evil.png": files["thumbnail"]})
    assert not list((lib.root / "furniture").iterdir())
    assert lib.search(status=None) == []


def test_at3_duplicate_code(lib: Library, tmp_path: Path) -> None:
    """AT-3 같은 코드 다시 등록 거부."""
    add_example(lib, "PT-WHITE-01", tmp_path / "in")
    with pytest.raises(AssetExists):
        lib.add_draft(example_asset("PT-WHITE-01"))
    assert lib.get("PT-WHITE-01").status == "approved"


def test_at4_status_transitions(lib: Library, tmp_path: Path) -> None:
    """AT-4 허용된 4가지 상태 변화만 성공 (검수 대기→승인·반려, 승인→폐기, 반려→검수 대기)."""
    steps = {
        "approved": lambda c: lib.approve(c, by="디자이너"),
        "rejected": lambda c: lib.reject(c, "다리 모양 다름"),
        "retired": lib.retire,
        "draft": lib.reopen,
    }
    reach = {
        "draft": (),
        "approved": ("approved",),
        "rejected": ("rejected",),
        "retired": ("approved", "retired"),
    }
    allowed = {("draft", "approved"), ("draft", "rejected"), ("approved", "retired"), ("rejected", "draft")}
    n = 0
    for start, path in reach.items():
        for to, act in steps.items():
            n += 1
            code = f"SOFA-C{n:02d}"
            add_furniture(lib, tmp_path, code, (1000, 800, 700), approve=False)
            for s in path:
                steps[s](code)
            if (start, to) in allowed:
                assert act(code).status == to
            else:
                with pytest.raises(StatusError):
                    act(code)
                assert lib.get(code).status == start
    assert lib.verify() == []


def test_approve_needs_variant_colors(lib: Library, tmp_path: Path) -> None:
    """② FR-A4: 색이 정해지지 않은 색상 변형이 있으면 승인 거부."""
    variants = [{"id": "v1", "name_ko": "베이지"}]
    add_furniture(lib, tmp_path, "SOFA-A01", (1, 1, 1), approve=False, variants=variants)
    with pytest.raises(StatusError, match="베이지"):
        lib.approve("SOFA-A01", by="x")


def test_at5_search(lib: Library, tmp_path: Path) -> None:
    """AT-5 승인된 것만, 한국어 이름·메이커·모델명 부분 일치."""
    add_furniture(lib, tmp_path, "SOFA-A01", (2200, 900, 800), name="3인 패브릭 소파", maker="한샘")
    add_furniture(lib, tmp_path, "SOFA-A02", (1800, 900, 800), name="2인 가죽 소파", model_name="LX-200")
    add_furniture(lib, tmp_path, "SOFA-A03", (900, 900, 800), name="1인 소파", approve=False)

    def codes(**kw) -> list[str]:
        return [a.code for a in lib.search(**kw)]

    assert codes(status="approved") == ["SOFA-A01", "SOFA-A02"]
    assert codes(status="draft") == ["SOFA-A03"]
    assert codes(text="패브") == ["SOFA-A01"] and codes(text="한샘") == ["SOFA-A01"]
    assert codes(text="lx-2") == ["SOFA-A02"] and codes(text="소파 가죽") == ["SOFA-A02"]
    assert codes(kind="finish") == [] and codes(category="sofa", status=None)[-1] == "SOFA-A03"
    assert codes(text="100%") == []


def test_at6_similar(lib: Library, tmp_path: Path) -> None:
    """AT-6 같은 분류에서 |ΔW|+|ΔD|+0.5|ΔH| 작은 순."""
    sizes = {
        "SOFA-A01": (2200, 950, 820),
        "SOFA-A02": (2100, 950, 820),  # 100
        "SOFA-A03": (2200, 950, 700),  # 60
        "SOFA-A04": (1800, 900, 820),  # 450
        "SOFA-A05": (2250, 980, 820),  # 80
    }
    for c, s in sizes.items():
        add_furniture(lib, tmp_path, c, s)
    add_furniture(lib, tmp_path, "CHAIR-A01", (2200, 950, 820), category="chair")
    assert [a.code for a in lib.similar("SOFA-A01")] == ["SOFA-A03", "SOFA-A05", "SOFA-A02", "SOFA-A04"]
    assert len(lib.similar("SOFA-A01", limit=2)) == 2


def test_at7_fits(lib: Library, tmp_path: Path) -> None:
    """AT-7 정확히 같으면 True, 1mm 초과면 False, 회전 허용."""
    add_furniture(lib, tmp_path, "SOFA-A01", (2200, 950, 820))
    assert lib.fits("SOFA-A01", (2200, 950))
    assert not lib.fits("SOFA-A01", (2199, 950)) and not lib.fits("SOFA-A01", (2200, 949))
    assert lib.fits("SOFA-A01", (2199, 950), margin_mm=1)
    assert not lib.fits("SOFA-A01", (950, 2200)) and lib.fits("SOFA-A01", (950, 2200), allow_rotate=True)


def test_at8_resolve_variant(lib: Library, tmp_path: Path) -> None:
    """AT-8 없는 변형 → 기본 변형 + LIB-010. 검수 대기는 is_approved=False."""
    add_example(lib, "SOFA-A01", tmp_path / "in", approve=False)
    r = lib.resolve("SOFA-A01", "charcoal")
    assert (r.variant, r.color_hex, r.material_slot) == ("charcoal", "#3C3C3E", "fabric")
    assert not r.is_approved and not r.is_default_variant and not r.notices
    r = lib.resolve("SOFA-A01", "purple")
    assert r.variant == "beige" and r.is_default_variant and [n.code for n in r.notices] == ["LIB-010"]
    assert lib.resolve("SOFA-A01").notices == []
    assert r.files["model"].is_file() and r.size_mm == (2200, 950, 820)


def test_at9_reindex(lib: Library, tmp_path: Path) -> None:
    """AT-9 색인을 지운 뒤 reindex → 검색 결과가 같음."""
    for c in CODES:
        add_example(lib, c, tmp_path / "in")
    before = [a.data for a in lib.search(status=None)]
    (lib.root / "index.sqlite").unlink()
    assert lib.search(status=None) == []
    assert {p.kind for p in lib.verify()} == {"index"}
    assert lib.reindex() == 3
    assert [a.data for a in lib.search(status=None)] == before


def test_at10_verify_missing_file(lib: Library, tmp_path: Path) -> None:
    """AT-10 파일 하나를 지우면 문제 1건."""
    add_example(lib, "SOFA-A01", tmp_path / "in")
    lib.get("SOFA-A01").file("thumbnail").unlink()
    problems = lib.verify()
    assert [(p.code, p.kind) for p in problems] == [("SOFA-A01", "missing_file")]
    assert "thumb.png" in problems[0].message_ko


def test_at11_search_speed(lib: Library) -> None:
    """AT-11 1,000개 색인에서 검색 1회 100ms 이내."""
    for i in range(1000):
        folder = lib.root / "furniture" / f"SOFA-X{i:04d}"
        folder.mkdir(parents=True)
        data = {
            "schema_version": "1.0", "code": folder.name, "kind": "furniture", "name_ko": f"소파 {i}",
            "category": "sofa", "status": "approved", "created_at": "2026-12-01T00:00:00+09:00",
            "dimensions": {"width": 1000 + i, "depth": 900, "height": 800}, "files": {},
        }  # fmt: skip
        (folder / "asset.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    assert lib.reindex() == 1000
    times = []
    for _ in range(3):
        t = time.perf_counter()
        assert len(lib.search(kind="furniture", text="소파")) == 1000
        times.append(time.perf_counter() - t)
    assert min(times) < 0.1


def test_at12_files_for_scene(lib: Library, tmp_path: Path) -> None:
    """AT-12 장면에 쓰인 코드의 렌더용 파일만 (경량 모델·원본 사진 제외)."""
    for c in CODES:
        add_example(lib, c, tmp_path / "in")
    add_furniture(lib, tmp_path, "TABLE-C02", (1200, 600, 400), category="table")
    add_furniture(lib, tmp_path, "BED-A01", (1500, 2000, 500), category="bed")  # 장면에 없음
    add_furniture(lib, tmp_path, "DTABLE-B01", (1600, 900, 720), category="dining_table", approve=False)
    scene = json.loads((EXAMPLES / "02-living-kitchen.json").read_text(encoding="utf-8"))
    got = {p.relative_to(lib.root).as_posix() for p in lib.files_for_scene(scene)}
    assert got == {
        "furniture/SOFA-A01/model.glb",
        "furniture/TABLE-C02/model.glb",
        "finish/FL-OAK-01/basecolor.png",
        "finish/FL-OAK-01/normal.png",
        "finish/FL-OAK-01/roughness.png",
    }


def test_suggest(lib: Library, tmp_path: Path) -> None:
    """FR-10 도면 이름·크기 추천: 이름 일치 → 같은 분류 → 크기 순, 승인된 것만."""
    register_defaults(lib)
    add_furniture(lib, tmp_path, "SHELF-A01", (800, 300, 2000), category="shelf", name="오픈 선반")
    add_furniture(lib, tmp_path, "SHELF-A02", (1200, 300, 2000), category="shelf", name="원목 책장")
    add_furniture(lib, tmp_path, "SHELF-A03", (1000, 300, 2000), category="shelf", name="철제 랙")
    add_furniture(lib, tmp_path, "APPL-A01", (540, 580, 1770), category="appliance", name="1도어 냉장고")
    add_furniture(lib, tmp_path, "APPL-A02", (900, 900, 1800), category="appliance", approve=False)
    assert [a.code for a in lib.suggest("책장", (1000, 300, 2000))] == ["SHELF-A02", "SHELF-A03", "SHELF-A01"]
    assert [a.code for a in lib.suggest("냉장고")] == ["APPL-A01"]
    assert lib.suggest("알수없음") == []
    assert lib.suggest("알수없음", (540, 580, 1700))[0].code == "APPL-A01"


def test_defaults_and_hash(lib: Library, tmp_path: Path) -> None:
    """FR-9 기본 에셋 자동 등록(두 번 해도 그대로), 파일만 바뀌어도 해시가 달라짐."""
    assert register_defaults(lib) == list(DEFAULT_CODES)
    assert register_defaults(lib) == []
    assert all(lib.get(c).status == "approved" for c in DEFAULT_CODES)
    before = lib.asset_hash("BOX-GRAY")
    add_furniture(lib, tmp_path, "SOFA-A01", (10, 20, 30))
    lib.update("BOX-GRAY", {}, {"model": lib.get("SOFA-A01").file("model")})
    assert lib.asset_hash("BOX-GRAY") != before and lib.asset_hash("SOFA-Z01") is None
    assert not [p for p in (lib.root / "furniture").iterdir() if p.name.startswith(".")]


def test_cli(tmp_path: Path, monkeypatch, capsys) -> None:
    """HC-1용 `library list` 한국어 출력과 오류 안내."""
    from interior3d.cli import main
    from interior3d.library import cli

    lib = make_library(tmp_path)
    monkeypatch.setattr(cli, "_lib", lambda: lib)
    assert main(["library", "init"]) == 0 and main(["library", "list"]) == 0
    out = capsys.readouterr().out
    assert "[승인] 회색 상자" in out and "500×500×500 mm" in out
    assert main(["library", "approve", "BOX-GRAY"]) == 2
    assert "'승인' 상태라" in capsys.readouterr().out
    assert main(["library", "verify"]) == 0
