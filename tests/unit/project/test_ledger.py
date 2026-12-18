"""⑧ AT-1~4: 장부와 작업 기록."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from interior3d.common import scene_model
from interior3d.project import ProjectManager, ledger_problems

from .helpers import ledger, run_to_review


def test_at01_create_and_add_source(pm: ProjectManager, drawing: Path) -> None:
    """AT-1 create → add_source → 장부가 스키마·일관성 검사 통과, 원래 파일 이름 보존."""
    pid = pm.create("예시 거실 주방", client="홍길동")
    pm.add_source(pid, drawing, by="디자이너1")
    p = ledger(pm, pid)
    assert ledger_problems(p) == []
    src = p["sources"][0]
    assert src["original_name"] == "2612_예시거실주방.dwg"
    assert src["source_id"] == "S-001" and src["active"] is True
    assert (pm.project_dir(pid) / src["stored_path"]).read_bytes() == drawing.read_bytes()
    assert src["stored_path"].startswith("input/S-001_")


def test_at01_after_full_run_ledger_consistent(pm: ProjectManager, drawing: Path) -> None:
    pid = pm.create("예시")
    pm.add_source(pid, drawing, by="디자이너1")
    run_to_review(pm, pid)
    assert ledger_problems(ledger(pm, pid)) == []


def test_at02_same_name_twice(pm: ProjectManager, drawing: Path) -> None:
    """AT-2 같은 이름으로 두 번 올리면 S-001, S-002 두 항목, 옛 파일 그대로."""
    pid = pm.create("예시")
    pm.add_source(pid, drawing, by="디자이너1")
    first = drawing.read_bytes()
    drawing.write_bytes(b"AC1032 changed drawing")
    pm.add_source(pid, drawing, by="디자이너1")
    p = ledger(pm, pid)
    assert [s["source_id"] for s in p["sources"]] == ["S-001", "S-002"]
    assert [s["active"] for s in p["sources"]] == [False, True]
    assert (pm.project_dir(pid) / p["sources"][0]["stored_path"]).read_bytes() == first
    assert p["sources"][0]["sha256"] != p["sources"][1]["sha256"]


def test_add_source_rejects_other_extension(pm: ProjectManager, tmp_path: Path) -> None:
    pid = pm.create("예시")
    bad = tmp_path / "x.pdf"
    bad.write_bytes(b"%PDF")
    with pytest.raises(Exception, match="DWG 또는 DXF"):
        pm.add_source(pid, bad, by="디자이너1")


def test_at03_events_ordered_json(pm: ProjectManager, drawing: Path) -> None:
    """AT-3 작업 기록이 시간 순서이고 모든 줄이 JSON."""
    pid = pm.create("예시")
    pm.add_source(pid, drawing, by="디자이너1")
    run_to_review(pm, pid)
    pm.apply_changes(
        pid, 0, [{"target": "R-001", "field": "finishes.floor", "to": "FL-GRAY-03"}], by="상담실"
    )
    pm.restore(pid, 0, by="상담실")
    lines = (pm.project_dir(pid) / "events.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in lines]
    assert len(events) > 10
    assert [e["at"] for e in events] == sorted(e["at"] for e in events)
    for e in events:
        assert {"at", "by", "type", "detail_ko"} <= set(e)
    types = {e["type"] for e in events}
    assert {
        "project_created",
        "source_added",
        "stage_started",
        "stage_done",
        "confirmed",
        "revision_created",
    } <= types
    assert pm.history(pid) == events


def test_at04_write_failure_keeps_old_ledger(pm: ProjectManager, drawing: Path, monkeypatch) -> None:
    """AT-4 장부 쓰기 중 예외가 나도 기존 project.json이 깨지지 않음."""
    pid = pm.create("예시")
    path = pm.project_dir(pid) / "project.json"
    before = path.read_bytes()

    real_dump = json.dump

    def broken_dump(obj, f, **kw):
        f.write('{"half": ')
        raise OSError("디스크 오류 흉내")

    monkeypatch.setattr(scene_model.json, "dump", broken_dump)
    with pytest.raises(OSError):
        pm.add_source(pid, drawing, by="디자이너1")
    monkeypatch.setattr(scene_model.json, "dump", real_dump)
    assert path.read_bytes() == before
    assert json.loads(before)["sources"] == []
    assert not [p for p in path.parent.iterdir() if p.name.endswith(".tmp")]
    pm.status(pid)  # 그대로 열림


def test_corrupted_ledger_reports_proj001(pm: ProjectManager) -> None:
    pid = pm.create("예시")
    (pm.project_dir(pid) / "project.json").write_text("{깨짐", encoding="utf-8")
    with pytest.raises(Exception) as e:
        pm.status(pid)
    assert e.value.notice.code == "PROJ-001"
