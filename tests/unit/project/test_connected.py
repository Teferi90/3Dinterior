"""⑧ ↔ ① 실제 연결: 합성 도면으로 도면 읽기 단계를 끝까지 (Blender 없이)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from interior3d.common.settings import REPO_ROOT, load_settings
from interior3d.project import LibraryCatalog, ProjectManager
from interior3d.project.changes import ChangeRejected, apply_changes
from interior3d.project.modules import ConnectedModules

from ..asset_helpers import EXAMPLES, add_example, add_furniture, make_library
from .helpers import ledger, make_catalog

DXF = REPO_ROOT / "testdata" / "synthetic" / "dxf"


def test_connected_parse_and_reparse(tmp_path: Path) -> None:
    """c02 해석 → 리비전 0, 상담 변경 후 가벽을 옮긴 도면 다시 해석 → 바닥 마감 유지."""
    import sys

    sys.path.insert(0, str(REPO_ROOT / "tools"))
    from make_test_dxf import case_c02_reparse

    settings = load_settings(home=REPO_ROOT, env={})
    pm = ProjectManager(tmp_path / "data", modules=ConnectedModules(settings), library=make_catalog())
    src = tmp_path / "c02.dxf"
    shutil.copy(DXF / "c02_two_rooms.dxf", src)
    pid = pm.create("합성 c02")
    pm.add_source(pid, src, by="디자이너1")
    r = pm.run(pid, until="parse")
    assert r.executed == ["parse"], r
    scene = pm.load_revision(pid, 0)
    names = {x["name"]: x["id"] for x in scene["rooms"]}
    assert set(names) == {"회의실", "사무실"}
    assert (
        (pm.project_dir(pid) / ledger(pm, pid)["sources"][0]["stored_path"])
        .with_suffix(".report.html")
        .is_file()
    )
    pm.apply_changes(
        pid, 0, [{"target": names["회의실"], "field": "finishes.floor", "to": "FL-OAK-01"}], by="상담실"
    )
    moved = tmp_path / "c02_moved.dxf"
    case_c02_reparse(part_x=3100).save(moved)
    pm.add_source(pid, moved, by="디자이너1")
    pm.run(pid, until="parse")
    p = ledger(pm, pid)
    assert p["revisions"][-1]["via"] == "reparse"
    new = pm.load_revision(pid)
    room = next(x for x in new["rooms"] if x["name"] == "회의실")
    assert room["finishes"]["floor"] == "FL-OAK-01"


def test_cli_place_furniture(tmp_path: Path, monkeypatch, capsys) -> None:
    """명령만으로: 도면 읽기 → 가구 목록에서 번호 확인 → 승인한 가구 지정."""
    from interior3d.cli import main
    from interior3d.common.settings import get_settings
    from interior3d.library.store import Library

    (tmp_path / "config").mkdir()
    shutil.copy(REPO_ROOT / "config" / "settings.example.toml", tmp_path / "config")
    monkeypatch.setenv("INTERIOR3D_HOME", str(tmp_path))
    get_settings.cache_clear()
    try:
        dxf = str(DXF / "c07_furniture.dxf")
        assert main(["project", "create", "예시", "--id", "demo", "--drawing", dxf]) == 0
        assert main(["project", "run", "demo", "--until", "parse"]) == 0
        capsys.readouterr()
        assert main(["project", "furniture", "demo"]) == 0
        out = capsys.readouterr().out
        first = next(x for x in out.splitlines() if x.startswith("F-001"))
        assert "mm" in first and "회색 상자" in first and "모두" in out
        assert main(["project", "furniture", "demo", "--room", "없는실"]) == 0
        assert "모두 0개" in capsys.readouterr().out
        lib = Library.from_settings(get_settings())
        scene = json.loads((tmp_path / "data/projects/demo/scene/rev-0000.json").read_text(encoding="utf-8"))
        w, d = scene["furniture"][0]["size"][:2]
        add_furniture(lib, tmp_path, "SOFA-T01", size=(w + 11, d, 800))
        assert main(["project", "change", "demo", "F-001", "asset_code", "SOFA-T01"]) == 0
        out = capsys.readouterr().out
        assert "회색 상자 → SOFA-T01" in out and "버전 1" in out
    finally:
        get_settings.cache_clear()


def test_library_catalog_changes(tmp_path: Path) -> None:
    """⑧ ↔ ③ 실제 라이브러리로 가구 교체·색상 변경 검사, 에셋이 바뀌면 해시도 바뀜."""
    lib = make_library(tmp_path)
    add_example(lib, "SOFA-A01", tmp_path / "in")
    add_furniture(lib, tmp_path, "SOFA-B01", (5000, 950, 800))
    add_furniture(lib, tmp_path, "SOFA-B02", (2100, 900, 800))
    cat = LibraryCatalog(lib)
    scene = json.loads((EXAMPLES / "02-living-kitchen.json").read_text(encoding="utf-8"))

    def change(**kw: object) -> dict:
        return apply_changes(scene, [{"target": "F-001", **kw}], cat)[0]["furniture"][0]

    assert change(field="variant", to="charcoal")["variant"] == "charcoal"
    swapped = change(field="asset_code", to="SOFA-B02")
    assert swapped["asset_code"] == "SOFA-B02" and "variant" not in swapped
    for bad in ("SOFA-B01", "SOFA-Z99"):  # 자리보다 큼, 없는 코드
        with pytest.raises(ChangeRejected):
            change(field="asset_code", to=bad)
    before = cat.asset_hash("SOFA-A01")
    lib.update("SOFA-A01", {"name_ko": "바뀐 이름"})
    assert cat.asset_hash("SOFA-A01") != before and cat.asset_hash("SOFA-Z99") is None
