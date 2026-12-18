"""⑧ ↔ ① 실제 연결: 합성 도면으로 도면 읽기 단계를 끝까지 (Blender 없이)."""

from __future__ import annotations

import shutil
from pathlib import Path

from interior3d.common.settings import REPO_ROOT, load_settings
from interior3d.project import ProjectManager
from interior3d.project.modules import ConnectedModules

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
