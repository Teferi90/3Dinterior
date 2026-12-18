"""다시 해석 (FR-21): 이전 장면의 마감재·가구 코드·변형·카메라를 위치(200mm 이내)와 종류가 맞는 새 객체에 다시 적용."""

from __future__ import annotations

import math
from typing import Any

from shapely.geometry import Polygon

NEAR_MM = 200.0
SIZE_TOL_MM = 50.0


def _centroid(outline: list[list[float]]) -> tuple[float, float]:
    c = Polygon(outline).centroid
    return (c.x, c.y)


def _best(
    item: dict[str, Any], olds: list[dict[str, Any]], key, ok=lambda a, b: True
) -> dict[str, Any] | None:
    p = key(item)
    cands = [(math.dist(p, key(o)), o) for o in olds if ok(item, o)]
    cands = [(d, o) for d, o in cands if d <= NEAR_MM]
    return min(cands, key=lambda x: x[0])[1] if cands else None


def reapply(scene: dict[str, Any], previous: dict[str, Any]) -> list[str]:
    """scene(새 해석 결과)을 직접 고친다. 다시 적용한 항목 설명 목록을 돌려준다."""
    done: list[str] = []
    room_map: dict[str, str] = {}
    for r in scene["rooms"]:
        o = _best(r, previous.get("rooms", []), lambda x: _centroid(x["outline"]))
        if o is None:
            continue
        room_map[o["id"]] = r["id"]
        if o.get("finishes") and o["finishes"] != r["finishes"]:
            r["finishes"] = dict(o["finishes"])
            done.append(f"{r['id']} 마감")
        if o.get("lighting_preset"):
            r["lighting_preset"] = o["lighting_preset"]
    for w in scene["walls"]:
        o = _best(
            w,
            previous.get("walls", []),
            lambda x: _centroid(x["outline"]),
            lambda a, b: a["kind"] == b["kind"],
        )
        if o and o.get("finish_overrides"):
            ov = [
                {"room_id": room_map[f["room_id"]], "finish": f["finish"]}
                for f in o["finish_overrides"]
                if f["room_id"] in room_map
            ]
            if ov:
                w["finish_overrides"] = ov
                done.append(f"{w['id']} 벽면 마감")

    def same_furniture(a: dict[str, Any], b: dict[str, Any]) -> bool:
        if a.get("label") != b.get("label"):
            return False
        sa, sb = a.get("size"), b.get("size")
        if sa and sb:
            return all(abs(x - y) <= SIZE_TOL_MM for x, y in zip(sa, sb, strict=False))
        return True

    for f in scene["furniture"]:
        o = _best(f, previous.get("furniture", []), lambda x: tuple(x["position"][:2]), same_furniture)
        if o is None:
            continue
        for k in ("asset_code", "variant", "locked"):
            if k in o:
                f[k] = o[k]
        if "asset_code" in o:
            done.append(f"{f['id']} 가구 {o['asset_code']}")
    for b in scene["builtins"]:
        o = _best(
            b,
            previous.get("builtins", []),
            lambda x: _centroid(x["outline"]),
            lambda a, c: a["kind"] == c["kind"],
        )
        if o is None:
            continue
        for k in ("finish", "countertop_finish", "door_count", "front_edge"):
            if k in o:
                b[k] = o[k]
        done.append(f"{b['id']} 붙박이 마감")
    if previous.get("cameras"):
        cams = []
        for c in previous["cameras"]:
            c = dict(c)
            if c.get("room_id") and c["room_id"] not in room_map:
                c.pop("room_id")
            elif c.get("room_id"):
                c["room_id"] = room_map[c["room_id"]]
            cams.append(c)
        scene["cameras"] = cams
        done.append(f"시점 {len(cams)}개")
    if previous.get("render"):
        scene["render"] = dict(previous["render"])
    return done
