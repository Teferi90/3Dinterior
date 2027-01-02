"""⑧ AT-14~18: 변경 적용, 되돌리기, 버전 요약."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from interior3d.project import ChangeRejected, ProjectManager
from interior3d.project.design import assets_used, design_summary

from .helpers import load_example, make_catalog, run_to_review


def _files(pm: ProjectManager, pid: str) -> dict[str, bytes]:
    root = pm.project_dir(pid)
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and p.name != "events.jsonl" and not p.name.endswith(".lock")
    }


@pytest.fixture
def pid(pm: ProjectManager, drawing: Path) -> str:
    pid = pm.create("예시")
    pm.add_source(pid, drawing, by="디자이너1")
    run_to_review(pm, pid)
    return pid


def test_at14_floor_change_creates_revision(pm: ProjectManager, pid: str) -> None:
    """AT-14 바닥 마감 교체 → 새 버전 파일, from/to/label_ko 자동, 부모 그대로, current_revision 이동."""
    parent_path = pm.project_dir(pid) / "scene" / "rev-0000.json"
    parent_before = parent_path.read_bytes()
    n = pm.apply_changes(
        pid, 0, [{"target": "R-001", "field": "finishes.floor", "to": "FL-GRAY-03"}], by="상담실", label="A안"
    )
    assert n == 1
    assert parent_path.read_bytes() == parent_before
    scene = pm.load_revision(pid, 1)
    assert scene["revision"]["parent"] == 0 and scene["revision"]["label"] == "A안"
    assert scene["revision"]["changes"] == [
        {
            "target": "R-001",
            "field": "finishes.floor",
            "from": "FL-OAK-01",
            "to": "FL-GRAY-03",
            "label_ko": "거실 바닥 FL-OAK-01 → FL-GRAY-03",
        }
    ]
    assert scene["rooms"][0]["finishes"]["floor"] == "FL-GRAY-03"
    assert pm.status(pid).current_revision == 1
    rev = pm.info(pid).revisions[1]
    assert rev["via"] == "consult" and rev["change_count"] == 1 and rev["parent"] == 0


def test_at14_variant_and_paint_normalized(pm: ProjectManager, pid: str) -> None:
    n = pm.apply_changes(
        pid,
        0,
        [
            {"target": "F-001", "field": "variant", "to": "charcoal"},
            {"target": "R-002", "field": "finishes.wall", "to": "#a1b2c3"},
        ],
        by="상담실",
    )
    changes = pm.load_revision(pid, n)["revision"]["changes"]
    assert changes[0]["label_ko"] == "소파 SOFA-A01 색상 베이지 → 차콜"
    assert changes[1]["to"] == "#A1B2C3"


@pytest.mark.parametrize(
    "change",
    [
        {"target": "W-001", "field": "outline", "to": "[[0,0],[1,0],[1,1]]"},
        {"target": "D-001", "field": "width", "to": "1000"},
        {"target": "R-001", "field": "ceiling_height", "to": "2600"},
        {"target": "R-001", "field": "outline", "to": "x"},
    ],
    ids=["wall_outline", "door_width", "ceiling_height", "room_outline"],
)
def test_at15_drawing_changes_refused(pm: ProjectManager, pid: str, change: dict) -> None:
    """AT-15 벽 외곽·문 폭·천장고 변경 → PROJ-020, 파일 변화 없음."""
    before = _files(pm, pid)
    with pytest.raises(ChangeRejected) as e:
        pm.apply_changes(pid, 0, [change], by="상담실")
    assert [n.code for n in e.value.notices] == ["PROJ-020"]
    assert "도면에서 디자이너가 수정" in e.value.notices[0].message_ko
    assert _files(pm, pid) == before


@pytest.mark.parametrize(
    "change",
    [
        {"target": "F-001", "field": "asset_code", "to": "SOFA-DRAFT"},
        {"target": "F-001", "field": "asset_code", "to": "SOFA-XL"},
        {"target": "F-001", "field": "variant", "to": "pink"},
        {"target": "R-001", "field": "finishes.floor", "to": "FL-NOPE-01"},
    ],
    ids=["unapproved", "does_not_fit", "no_variant", "missing_finish"],
)
def test_at16_bad_assets_refused(pm: ProjectManager, pid: str, change: dict) -> None:
    """AT-16 미승인 에셋, 자리에 안 들어가는 가구, 없는 변형 → PROJ-021."""
    before = _files(pm, pid)
    with pytest.raises(ChangeRejected) as e:
        pm.apply_changes(pid, 0, [change], by="상담실")
    assert [n.code for n in e.value.notices] == ["PROJ-021"]
    assert _files(pm, pid) == before


def test_furniture_swap_that_fits(pm: ProjectManager, pid: str) -> None:
    n = pm.apply_changes(pid, 0, [{"target": "F-001", "field": "asset_code", "to": "SOFA-A02"}], by="상담실")
    scene = pm.load_revision(pid, n)
    f = scene["furniture"][0]
    assert f["asset_code"] == "SOFA-A02" and "variant" not in f  # SOFA-A02에는 beige가 없어 기본으로
    assert [c["field"] for c in scene["revision"]["changes"]] == ["asset_code", "variant"]


def test_slightly_larger_furniture_allowed_within_margin(pm: ProjectManager, pid: str) -> None:
    """도면의 가구 크기는 어림값이라 설정한 여유 안에서는 조금 큰 제품도 놓을 수 있다."""
    size = pm.load_revision(pid, 0)["furniture"][0].get("size")
    w, d = size[:2] if size else (pm.library.get("SOFA-A01")["dimensions"][k] for k in ("width", "depth"))
    pm.library.get("SOFA-A02")["dimensions"].update(width=w + 11, depth=d)
    change = [{"target": "F-001", "field": "asset_code", "to": "SOFA-A02"}]
    with pytest.raises(ChangeRejected):
        pm.apply_changes(pid, 0, change, by="상담실")
    pm.fit_margin_mm = 10
    with pytest.raises(ChangeRejected):
        pm.apply_changes(pid, 0, change, by="상담실")
    pm.fit_margin_mm = 50
    n = pm.apply_changes(pid, 0, change, by="상담실")
    assert pm.load_revision(pid, n)["furniture"][0]["asset_code"] == "SOFA-A02"


def test_at17_restore(pm: ProjectManager, pid: str) -> None:
    """AT-17 restore(0) → 새 버전 내용이 버전 0과 같고(revision 제외) via: restore."""
    pm.apply_changes(
        pid, 0, [{"target": "R-001", "field": "finishes.floor", "to": "FL-GRAY-03"}], by="상담실"
    )
    pm.apply_changes(pid, 1, [{"target": "F-001", "field": "variant", "to": "charcoal"}], by="상담실")
    n = pm.restore(pid, 0, by="상담실")
    assert n == 3
    a, b = pm.load_revision(pid, 0), pm.load_revision(pid, 3)
    a.pop("revision"), b.pop("revision")
    assert a == b
    rev = pm.info(pid).revisions[3]
    assert rev["via"] == "restore" and rev["parent"] == 2
    labels = [c["label_ko"] for c in pm.load_revision(pid, 3)["revision"]["changes"]]
    assert labels == ["거실 바닥 FL-GRAY-03 → FL-OAK-01", "소파 SOFA-A01 색상 차콜 → 베이지"]


def test_at18_assets_used_and_design_match_examples() -> None:
    """AT-18 버전별 assets_used·design이 장면 명세와 일치 (examples 02, 03 ↔ 프로젝트 예시)."""
    cat = make_catalog()
    project = json.loads(
        (
            Path(__file__).resolve().parents[3]
            / "schemas/examples/projects/example-living-kitchen.project.json"
        ).read_text(encoding="utf-8")
    )
    expected = {r["number"]: r for r in project["revisions"]}
    for number, name in ((0, "02-living-kitchen.json"), (2, "03-living-kitchen-rev2.json")):
        scene = load_example(name)
        assert design_summary(scene) == expected[number]["design"], name
        got = assets_used(scene, cat.asset_hash)

        def key(items):
            return {(a["code"], a.get("variant")): sorted(a["used_by"]) for a in items}

        assert key(got) == key(expected[number]["assets_used"]), name
        for a in got:
            assert a["asset_hash"] == cat.asset_hash(a["code"])


def test_at18_ledger_records_summary(pm: ProjectManager, pid: str) -> None:
    n = pm.apply_changes(
        pid, 0, [{"target": "R-001", "field": "finishes.floor", "to": "FL-GRAY-03"}], by="상담실"
    )
    rev = pm.info(pid).revisions[n]
    scene = pm.load_revision(pid, n)
    assert rev["design"] == design_summary(scene)
    assert rev["design"]["finishes"]["R-001.floor"] == "FL-GRAY-03"
    assert {a["code"] for a in rev["assets_used"]} >= {"FL-GRAY-03", "SOFA-A01", "WL-STONE-02"}
