"""장면 명세에서 쓰는 마감·에셋 코드 모으기 (③ 라이브러리와 ⑧ 프로젝트 관리자가 함께 쓴다)."""

from __future__ import annotations

from typing import Any


def finishes_map(scene: dict[str, Any]) -> dict[str, str]:
    """`"R-001.floor": "FL-OAK-01"`, `"W-005@R-001": ...`, `"B-001.finish": ...` 형식의 마감 표."""
    out: dict[str, str] = {}
    for r in scene.get("rooms", []):
        for part in ("floor", "wall", "ceiling"):
            out[f"{r['id']}.{part}"] = r["finishes"][part]
    for w in scene.get("walls", []):
        for ov in w.get("finish_overrides") or []:
            out[f"{w['id']}@{ov['room_id']}"] = ov["finish"]
    for b in scene.get("builtins", []):
        out[f"{b['id']}.finish"] = b["finish"]
        if b.get("countertop_finish"):
            out[f"{b['id']}.countertop"] = b["countertop_finish"]
    return out


def used_codes(scene: dict[str, Any]) -> list[tuple[str, str | None, str]]:
    """(코드, 변형, 쓰는 곳) 목록. 가구·문·창 → 마감 순. `#RRGGBB` 페인트는 에셋이 아니므로 뺀다."""
    out: list[tuple[str, str | None, str]] = []
    for f in scene.get("furniture", []):
        if f.get("asset_code"):
            out.append((f["asset_code"], f.get("variant"), f["id"]))
    for o in scene.get("openings", []):
        if o.get("asset_code"):
            out.append((o["asset_code"], None, o["id"]))
    for where, code in finishes_map(scene).items():
        if not code.startswith("#"):
            out.append((code, None, where))
    return out
