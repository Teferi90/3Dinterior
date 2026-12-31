"""⑧ AT-5~13: 단계 실행."""

from __future__ import annotations

import json
import re
from pathlib import Path

from interior3d.project import ProjectManager

from .helpers import FakeModules, ledger, run_to_review, stage

HANGUL = re.compile(r"[가-힣]")


def _new(pm: ProjectManager, drawing: Path) -> str:
    pid = pm.create("예시")
    pm.add_source(pid, drawing, by="디자이너1")
    return pid


def test_at05_stops_at_human_stages(pm: ProjectManager, fake: FakeModules, drawing: Path) -> None:
    """AT-5 review_warnings → cameras → review_result에서 차례로 멈추고 각 단계 checks 기록."""
    pid = _new(pm, drawing)
    r = pm.run(pid)
    assert (r.stopped_at, r.stop_status) == ("review_warnings", "needs_human")
    pm.confirm(pid, "review_warnings", by="디자이너1")
    r = pm.run(pid)
    assert (r.stopped_at, r.stop_status) == ("cameras", "needs_human")
    pm.confirm(pid, "cameras", by="디자이너1")
    r = pm.run(pid)
    assert (r.stopped_at, r.stop_status) == ("review_result", "needs_human")
    assert r.executed == ["assemble", "preview", "render", "review_result"]
    for sid in ("upload", "parse", "review_warnings", "assets", "cameras", "assemble", "preview", "render"):
        s = stage(pm, pid, sid)
        assert s.status == "done", sid
        assert s.checks and all(c["passed"] for c in s.checks), sid
    pm.confirm(pid, "review_result", by="디자이너1")
    st = pm.status(pid)
    assert st.current_stage is None and st.next_action_ko == "상담에 쓸 수 있습니다."
    p = ledger(pm, pid)
    assert {o["kind"] for o in p["outputs"]} == {"preview", "render"}
    assert p["revisions"][0]["via"] == "parse" and p["revisions"][0]["blend_path"] == "blend/rev-0000.blend"


def test_at06_rerun_from_render_only(pm: ProjectManager, fake: FakeModules, drawing: Path) -> None:
    """AT-6 render 실패 후 run(from_stage='render') → 앞 단계는 다시 호출되지 않음."""
    pid = _new(pm, drawing)
    fake.fail.add("render")
    run_to_review(pm, pid)
    assert stage(pm, pid, "render").status == "failed"
    before = dict(fake.calls)
    fake.fail.clear()
    r = pm.run(pid, from_stage="render")
    assert r.stopped_at == "review_result"
    assert fake.calls["parse"] == before["parse"]
    assert fake.calls["assemble"] == before["assemble"]
    assert fake.calls["preview"] == before["preview"]
    assert fake.calls["render"] == before["render"] + 3


def test_at07_second_run_skips_everything(pm: ProjectManager, fake: FakeModules, drawing: Path) -> None:
    """AT-7 입력이 같으면 두 번째 run은 모든 단계 건너뜀 (호출 0회)."""
    pid = _new(pm, drawing)
    run_to_review(pm, pid)
    pm.confirm(pid, "review_result", by="디자이너1")
    before = dict(fake.calls)
    r = pm.run(pid)
    assert r.executed == [] and fake.calls == before
    r = pm.run(pid, from_stage="upload", until="review_warnings")
    assert fake.calls == before


def test_at08_reupload_marks_outdated(pm: ProjectManager, fake: FakeModules, drawing: Path) -> None:
    """AT-8 도면 다시 올림 → parse부터 뒤 단계 모두 outdated."""
    pid = _new(pm, drawing)
    run_to_review(pm, pid)
    drawing.write_bytes(b"AC1032 v2")
    pm.add_source(pid, drawing, by="디자이너1")
    st = {s.id: s.status for s in pm.status(pid).stages}
    assert st["upload"] == "done"
    for sid in (
        "parse",
        "review_warnings",
        "assets",
        "cameras",
        "assemble",
        "preview",
        "render",
        "review_result",
    ):
        assert st[sid] == "outdated", sid
    r = pm.run(pid)
    assert r.stopped_at == "review_warnings"
    p = ledger(pm, pid)
    assert [(r["number"], r["parent"], r["via"], r["source_id"]) for r in p["revisions"]] == [
        (0, None, "parse", "S-001"),
        (1, None, "reparse", "S-002"),
    ]


def test_reparse_passes_previous_scene(pm: ProjectManager, fake: FakeModules, drawing: Path) -> None:
    """도면을 다시 해석할 때 지금 장면(상담 변경 포함)을 ①에 넘김 (① AT-16 재적용 연결)."""
    pid = _new(pm, drawing)
    run_to_review(pm, pid)
    assert fake.previous is None
    n = pm.apply_changes(
        pid, 0, [{"target": "R-001", "field": "finishes.floor", "to": "FL-GRAY-03"}], by="상담실"
    )
    drawing.write_bytes(b"AC1032 v2")
    pm.add_source(pid, drawing, by="디자이너1")
    pm.run(pid)
    assert fake.previous is not None
    assert fake.previous["revision"]["number"] == n
    assert next(r for r in fake.previous["rooms"] if r["id"] == "R-001")["finishes"]["floor"] == "FL-GRAY-03"


def test_at09_finish_change_keeps_cameras(pm: ProjectManager, fake: FakeModules, drawing: Path) -> None:
    """AT-9 마감재만 바꾼 새 버전 → cameras done 유지, assemble 이후 outdated."""
    pid = _new(pm, drawing)
    run_to_review(pm, pid)
    pm.apply_changes(
        pid, 0, [{"target": "R-001", "field": "finishes.floor", "to": "FL-GRAY-03"}], by="상담실"
    )
    st = {s.id: s.status for s in pm.status(pid).stages}
    assert st["cameras"] == "done"
    assert st["review_warnings"] == "done" and st["parse"] == "done"
    for sid in ("assemble", "preview", "render", "review_result"):
        assert st[sid] == "outdated", sid
    before = dict(fake.calls)
    r = pm.run(pid)
    assert "cameras" in r.skipped and r.stopped_at == "review_result"
    assert fake.calls["assemble"] == before["assemble"] + 1 and fake.calls["parse"] == before["parse"]


def test_at10_only_failed_camera_rerendered(pm: ProjectManager, fake: FakeModules, drawing: Path) -> None:
    """AT-10 카메라 3개 중 1개 렌더 실패 → 다시 실행 시 그 카메라만 렌더."""
    pid = _new(pm, drawing)
    fake.fail.add("render:CAM-02")
    run_to_review(pm, pid)
    s = stage(pm, pid, "render")
    assert s.status == "failed" and "CAM-02" in s.error_ko
    assert "CAM-01" in s.next_action_ko and "다시 렌더하지 않습니다" in s.next_action_ko
    cams = ledger(pm, pid)["stages"][7]["cameras"]
    assert {k: v["status"] for k, v in cams.items()} == {
        "CAM-01": "done",
        "CAM-02": "failed",
        "CAM-03": "done",
    }
    fake.fail.clear()
    fake.render_calls.clear()
    r = pm.run(pid)
    assert fake.render_calls == ["CAM-02"]
    assert r.stopped_at == "review_result" and stage(pm, pid, "render").status == "done"


def test_at11_running_left_becomes_failed(pm: ProjectManager, drawing: Path) -> None:
    """AT-11 running으로 남은 장부를 열면 failed('중간에 멈췄습니다')."""
    pid = _new(pm, drawing)
    path = pm.project_dir(pid) / "project.json"
    p = json.loads(path.read_text(encoding="utf-8"))
    p["stages"][1]["status"] = "running"
    p["stages"][1]["attempts"] = 1
    path.write_text(json.dumps(p, ensure_ascii=False), encoding="utf-8")
    s = stage(pm, pid, "parse")
    assert s.status == "failed" and s.error_ko == "중간에 멈췄습니다."
    assert pm.run(pid, from_stage="parse").stopped_at == "review_warnings"


def test_at12_three_failures(pm: ProjectManager, fake: FakeModules, drawing: Path) -> None:
    """AT-12 같은 단계 3회 연속 실패 → PROJ-011, 안내 문구 변경."""
    pid = _new(pm, drawing)
    fake.fail.add("parse")
    r1 = pm.run(pid)
    msg1 = stage(pm, pid, "parse").next_action_ko
    r2 = pm.run(pid)
    r3 = pm.run(pid)
    assert all(r.stop_status == "failed" for r in (r1, r2, r3))
    assert "PROJ-011" not in {n.code for n in r1.notices + r2.notices}
    assert "PROJ-011" in {n.code for n in r3.notices}
    s = stage(pm, pid, "parse")
    assert s.attempts == 3 and "관리자에게 문의" in s.next_action_ko and s.next_action_ko != msg1
    assert "PROJ-011" in {n.code for n in pm.status(pid).notices}
    fake.fail.clear()
    pm.run(pid)
    assert stage(pm, pid, "parse").status == "done"


def test_at13_next_actions_are_korean_sentences(pm: ProjectManager, fake: FakeModules, drawing: Path) -> None:
    """AT-13 사람 확인·실패 상태의 next_action_ko가 비어 있지 않은 한국어 문장."""
    pid = _new(pm, drawing)
    seen = set()

    def check() -> None:
        st = pm.status(pid)
        assert st.next_action_ko and HANGUL.search(st.next_action_ko)
        for s in st.stages:
            if s.status in ("needs_human", "failed", "outdated"):
                seen.add(s.status)
                assert s.next_action_ko.strip() and HANGUL.search(s.next_action_ko), s
                assert s.next_action_ko.rstrip().endswith((".", "요.", "다.")), s.next_action_ko

    check()
    fake.fail.add("assemble")
    pm.run(pid)
    check()
    pm.confirm(pid, "review_warnings", by="디자이너1")
    pm.run(pid)
    check()
    pm.confirm(pid, "cameras", by="디자이너1")
    pm.run(pid)
    check()
    fake.fail.clear()
    pm.run(pid)
    check()
    assert seen == {"needs_human", "failed"}


def test_assets_needs_designer_for_unassigned_furniture(tmp_path: Path, catalog, drawing: Path) -> None:
    fake = FakeModules("01-single-room.json")  # 책장 가구에 코드 없음
    pm = ProjectManager(tmp_path / "data", modules=fake, library=catalog)
    pid = _new(pm, drawing)
    pm.run(pid)
    pm.confirm(pid, "review_warnings", by="디자이너1")
    r = pm.run(pid)
    assert (r.stopped_at, r.stop_status) == ("assets", "needs_human")
    assert "가구 1개" in stage(pm, pid, "assets").next_action_ko
    pm.confirm(pid, "assets", by="디자이너1")
    assert pm.run(pid).stopped_at == "cameras"


def test_assets_unapproved_code_fails(pm: ProjectManager, fake: FakeModules, drawing: Path, catalog) -> None:
    fake.scene["rooms"][0]["finishes"]["floor"] = "FL-NOPE-01"
    pid = _new(pm, drawing)
    pm.run(pid)
    pm.confirm(pid, "review_warnings", by="디자이너1")
    r = pm.run(pid)
    assert (r.stopped_at, r.stop_status) == ("assets", "failed")
    assert "FL-NOPE-01" in stage(pm, pid, "assets").error_ko
