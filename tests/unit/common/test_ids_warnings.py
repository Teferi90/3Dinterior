"""id 규칙과 경고 모음."""

from __future__ import annotations

import pytest

from interior3d.common.ids import assign_ids, make_id, next_id, parse_id, sort_key_min_yx
from interior3d.common.warnings import Notice, Notices


def test_make_and_parse_id() -> None:
    assert make_id("wall", 1) == "W-001"
    assert make_id("window", 12) == "WIN-012"
    assert make_id("camera", 3) == "CAM-03"
    assert make_id("elevation", 1) == "E-01"
    assert make_id("output", 7) == "O-0007"
    assert parse_id("WIN-012") == ("window", 12)
    assert next_id("source", ["S-001", "S-002"]) == "S-003"
    with pytest.raises(ValueError):
        parse_id("X-1")


def test_assign_ids_stable_order() -> None:
    polys = [[(0, 100), (10, 110)], [(50, 0), (60, 10)], [(0, 0), (10, 10)]]
    out = assign_ids("room", polys, key=sort_key_min_yx)
    assert [i for i, _ in out] == ["R-001", "R-002", "R-003"]
    assert out[0][1] == polys[2] and out[1][1] == polys[1]


def test_notices() -> None:
    n = Notices()
    n.add("PLAN-001", "warn", "벽 선의 짝을 못 찾았습니다.", "abc")
    n.add("PLAN-001", "warn", "벽 선의 짝을 못 찾았습니다.", "abc")
    n.add("PLAN-010", "error", "문이 벽에 없습니다.")
    assert len(n) == 2 and n.codes() == {"PLAN-001", "PLAN-010"}
    assert n.to_list()[1] == {"code": "PLAN-010", "level": "error", "message_ko": "문이 벽에 없습니다."}
    assert len(n.errors()) == 1
    with pytest.raises(ValueError):
        Notice(code="plan-1", level="info", message_ko="x")
