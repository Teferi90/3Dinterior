"""상담 변경 검사와 적용 (FR-14~17). 장면 명세 dict를 받아 새 dict를 돌려주고, 파일은 쓰지 않는다."""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from typing import Any

from interior3d.common.scene_model import CHANGE_FIELDS
from interior3d.common.warnings import Notice
from interior3d.project.catalog import AssetCatalog

FINISH_REF = re.compile(r"^((FL|WL|CL|TL|FM|PT)-[A-Z0-9]+(-[A-Z0-9]+)*|#[0-9A-F]{6})$")
ASSET_CODE = re.compile(r"^[A-Z][A-Z0-9]*-[A-Z0-9]+(-[A-Z0-9]+)*$")
LIGHTING = {"day": "낮", "evening": "저녁", "warm": "따뜻하게", "cool": "시원하게"}
PART_KO = {"floor": "바닥", "wall": "벽", "ceiling": "천장"}
CATEGORY_KO = {
    "sofa": "소파",
    "chair": "의자",
    "table": "테이블",
    "dining_table": "식탁",
    "bed": "침대",
    "shelf": "선반",
    "lighting": "조명",
    "appliance": "가전",
    "deco": "소품",
}
#: 필드 → 바꿀 수 있는 객체 묶음
TARGET_GROUPS: dict[str, tuple[str, ...]] = {
    "finishes.floor": ("rooms",),
    "finishes.wall": ("rooms",),
    "finishes.ceiling": ("rooms",),
    "lighting_preset": ("rooms",),
    "asset_code": ("furniture", "openings"),
    "variant": ("furniture",),
    "finish": ("builtins",),
    "countertop_finish": ("builtins",),
    "finish_overrides": ("walls",),
}
DRAWING_ONLY_KO = (
    "벽·문·창·치수·실 경계·천장고는 상담 화면에서 바꿀 수 없습니다. 도면에서 디자이너가 수정해야 합니다."
)


class ChangeRejected(ValueError):
    """변경 요청 중 하나 이상이 검사에 걸림. 아무것도 바꾸지 않았다."""

    def __init__(self, notices: list[Notice]) -> None:
        super().__init__("\n".join(n.message_ko for n in notices))
        self.notices = notices


class NoChanges(ValueError):
    """바뀌는 내용이 없음."""


@dataclass
class _Ctx:
    scene: dict[str, Any]
    catalog: AssetCatalog | None
    fit_margin_mm: float = 0.0

    def find(self, target: str) -> tuple[str, dict[str, Any]] | None:
        for group in ("rooms", "furniture", "openings", "builtins", "walls"):
            for obj in self.scene.get(group, []):
                if obj["id"] == target:
                    return group, obj
        return None

    def room_name(self, room_id: str) -> str:
        for r in self.scene.get("rooms", []):
            if r["id"] == room_id:
                return r["name"]
        return room_id

    def asset(self, code: str | None) -> dict[str, Any] | None:
        if not code or self.catalog is None:
            return None
        return self.catalog.get(code)


def _reject(code: str, msg: str, ref: str | None) -> Notice:
    return Notice(code=code, level="error", message_ko=msg, ref=ref)


def _norm(value: Any) -> Any:
    if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        return value.upper()
    return value


def _check_library_code(ctx: _Ctx, code: str, ref: str, kind: str | None = None) -> Notice | None:
    if code.startswith("#"):
        return None
    if ctx.catalog is None:
        return _reject("PROJ-021", f"에셋 라이브러리가 연결되지 않아 {code}를 확인할 수 없습니다.", ref)
    a = ctx.catalog.get(code)
    if a is None:
        return _reject("PROJ-021", f"라이브러리에 {code}가 없습니다.", ref)
    if a.get("status") != "approved":
        return _reject(
            "PROJ-021", f"{code}는 아직 승인되지 않은 에셋입니다. 검수 후 사용할 수 있습니다.", ref
        )
    if kind and a.get("kind") != kind:
        return _reject("PROJ-021", f"{code}는 이 자리에 쓸 수 있는 종류가 아닙니다.", ref)
    return None


def _variant_name(asset: dict[str, Any] | None, variant: str | None) -> str:
    variants = (asset or {}).get("variants") or []
    if variant is None:
        default = next((v for v in variants if v.get("default")), None)
        return default["name_ko"] if default else "기본"
    found = next((v for v in variants if v["id"] == variant), None)
    return found["name_ko"] if found else variant


def _furniture_name(ctx: _Ctx, f: dict[str, Any]) -> str:
    if f.get("label"):
        return f["label"]
    a = ctx.asset(f.get("asset_code"))
    if a:
        return CATEGORY_KO.get(a.get("category", ""), a.get("name_ko", f["id"]))
    return f["id"]


def _footprint(ctx: _Ctx, f: dict[str, Any]) -> tuple[float, float] | None:
    if f.get("size"):
        return (f["size"][0], f["size"][1])
    a = ctx.asset(f.get("asset_code"))
    dims = (a or {}).get("dimensions")
    return (dims["width"], dims["depth"]) if dims else None


def _validate(ctx: _Ctx, ch: dict[str, Any]) -> Notice | None:
    target, field_, to = ch.get("target"), ch.get("field"), ch.get("to")
    if field_ not in CHANGE_FIELDS:
        return _reject("PROJ-020", f"{target}의 '{field_}'는 바꿀 수 없습니다. {DRAWING_ONLY_KO}", target)
    found = ctx.find(str(target))
    if found is None or found[0] not in TARGET_GROUPS[field_]:
        return _reject("PROJ-020", f"{target}에는 '{field_}'를 바꿀 수 없습니다.", target)
    group, obj = found
    if group == "furniture" and obj.get("locked"):
        return _reject("PROJ-020", f"{target}는 고정된 가구라 상담 화면에서 바꿀 수 없습니다.", target)

    if field_ in (
        "finishes.floor",
        "finishes.wall",
        "finishes.ceiling",
        "finish",
        "countertop_finish",
        "finish_overrides",
    ):
        if field_ == "finish_overrides":
            room_id = ch.get("room_id")
            if room_id not in {r["id"] for r in ctx.scene.get("rooms", [])}:
                return _reject(
                    "PROJ-020", f"{target}의 어느 실 쪽 벽면인지(room_id)를 정해야 합니다.", target
                )
            if to is None:
                return None
        if to is None and field_ == "countertop_finish":
            return None
        if not isinstance(to, str) or not FINISH_REF.match(to):
            return _reject("PROJ-021", f"'{to}'는 마감재 코드나 #RRGGBB 색상 코드가 아닙니다.", target)
        return _check_library_code(ctx, to, target)
    if field_ == "lighting_preset":
        if to not in LIGHTING:
            return _reject("PROJ-021", f"조명 분위기는 {', '.join(LIGHTING)} 중 하나여야 합니다.", target)
        return None
    if field_ == "asset_code":
        if to is None:
            return None
        if not isinstance(to, str) or not ASSET_CODE.match(to):
            return _reject("PROJ-021", f"'{to}'는 에셋 코드 형식이 아닙니다.", target)
        bad = _check_library_code(ctx, to, target, kind="furniture" if group == "furniture" else None)
        if bad:
            return bad
        if group == "furniture":
            footprint = _footprint(ctx, obj)
            if (
                footprint
                and ctx.catalog is not None
                and not ctx.catalog.fits(to, footprint, ctx.fit_margin_mm)
            ):
                return _reject(
                    "PROJ-021",
                    f"{to}는 {_furniture_name(ctx, obj)} 자리({footprint[0]:.0f}×{footprint[1]:.0f}mm)에 들어가지 않습니다.",
                    target,
                )
        return None
    if field_ == "variant":
        asset = ctx.asset(obj.get("asset_code"))
        if not obj.get("asset_code"):
            return _reject("PROJ-021", f"{target}에 에셋이 지정되지 않아 색상을 바꿀 수 없습니다.", target)
        if to is None:
            return None
        if asset is None or to not in {v["id"] for v in asset.get("variants") or []}:
            return _reject("PROJ-021", f"{obj['asset_code']}에는 '{to}' 색상 변형이 없습니다.", target)
        return None
    return None


def _apply_one(ctx: _Ctx, ch: dict[str, Any]) -> list[dict[str, Any]]:
    """변경 하나를 ctx.scene에 적용하고 revision.changes 항목(0~2개)을 돌려준다."""
    target, field_, to = ch["target"], ch["field"], ch.get("to")
    group, obj = ctx.find(target)  # type: ignore[misc]
    records: list[dict[str, Any]] = []

    def rec(field_name: str, before: Any, after: Any, label: str) -> None:
        if before != after:
            records.append(
                {"target": target, "field": field_name, "from": before, "to": after, "label_ko": label}
            )

    if field_.startswith("finishes."):
        part = field_.split(".")[1]
        before = obj["finishes"][part]
        obj["finishes"][part] = to
        rec(field_, before, to, f"{obj['name']} {PART_KO[part]} {before} → {to}")
    elif field_ == "lighting_preset":
        before = obj.get("lighting_preset", "day")
        obj["lighting_preset"] = to
        rec(field_, before, to, f"{obj['name']} 조명 분위기 {LIGHTING[before]} → {LIGHTING[to]}")
    elif field_ == "finish":
        before = obj["finish"]
        obj["finish"] = to
        rec(field_, before, to, f"{obj['label']} 문짝 {before} → {to}")
    elif field_ == "countertop_finish":
        before = obj.get("countertop_finish")
        if to is None:
            obj.pop("countertop_finish", None)
        else:
            obj["countertop_finish"] = to
        rec(field_, before, to, f"{obj['label']} 상판 {before or '없음'} → {to or '없음'}")
    elif field_ == "finish_overrides":
        room_id = ch["room_id"]
        overrides = [o for o in obj.get("finish_overrides") or [] if o["room_id"] != room_id]
        before = next(
            (o["finish"] for o in obj.get("finish_overrides") or [] if o["room_id"] == room_id), None
        )
        if to is not None:
            overrides.append({"room_id": room_id, "finish": to})
        if overrides:
            obj["finish_overrides"] = sorted(overrides, key=lambda o: o["room_id"])
        else:
            obj.pop("finish_overrides", None)
        name = ctx.room_name(room_id)
        rec(field_, before, to, f"{name} 쪽 벽({target}) {before or '실 벽 마감'} → {to or '실 벽 마감'}")
    elif field_ == "asset_code":
        before = obj.get("asset_code")
        name = _furniture_name(ctx, obj) if group == "furniture" else target
        if to is None:
            obj.pop("asset_code", None)
        else:
            obj["asset_code"] = to
        rec(field_, before, to, f"{name} {before or '회색 상자'} → {to or '회색 상자'}")
        variant = obj.get("variant")
        if group == "furniture" and variant and before != to:
            asset = ctx.asset(to)
            if asset is None or variant not in {v["id"] for v in asset.get("variants") or []}:
                obj.pop("variant", None)
                rec("variant", variant, None, f"{name} 색상 {variant} → 기본 (에셋 교체)")
    elif field_ == "variant":
        before = obj.get("variant")
        asset = ctx.asset(obj.get("asset_code"))
        if to is None:
            obj.pop("variant", None)
        else:
            obj["variant"] = to
        rec(
            field_,
            before,
            to,
            f"{_furniture_name(ctx, obj)} {obj['asset_code']} 색상 "
            f"{_variant_name(asset, before)} → {_variant_name(asset, to)}",
        )
    return records


def apply_changes(
    scene: dict[str, Any],
    changes: list[dict[str, Any]],
    catalog: AssetCatalog | None,
    fit_margin_mm: float = 0.0,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """변경 목록을 검사하고 적용한 새 장면과 revision.changes 목록을 돌려준다.

    가구는 도면 자리보다 `fit_margin_mm`까지 커도 들어가는 것으로 본다. 하나라도 검사에 걸리면 `ChangeRejected` (장면은 그대로). 바뀌는 것이 없으면 `NoChanges`.
    """
    ctx = _Ctx(copy.deepcopy(scene), catalog, fit_margin_mm)
    notices: list[Notice] = []
    records: list[dict[str, Any]] = []
    for raw in changes:
        ch = {**raw, "to": _norm(raw.get("to"))}
        bad = _validate(ctx, ch)
        if bad:
            notices.append(bad)
            continue
        records += _apply_one(ctx, ch)  # 뒤 변경은 앞 변경이 적용된 상태로 검사 (예: 에셋 교체 후 색상)
    if notices:
        raise ChangeRejected(notices)
    if not records:
        raise NoChanges("바뀌는 내용이 없습니다.")
    return ctx.scene, records


def diff_changes(
    before: dict[str, Any], after: dict[str, Any], catalog: AssetCatalog | None
) -> list[dict[str, Any]]:
    """두 장면의 상담 변경 필드 차이를 revision.changes 형식으로 (되돌리기용)."""
    ctx = _Ctx(copy.deepcopy(before), catalog)
    wanted: list[dict[str, Any]] = []
    a_rooms = {r["id"]: r for r in after.get("rooms", [])}
    for r in before.get("rooms", []):
        b = a_rooms.get(r["id"])
        if not b:
            continue
        for part in ("floor", "wall", "ceiling"):
            if r["finishes"][part] != b["finishes"][part]:
                wanted.append({"target": r["id"], "field": f"finishes.{part}", "to": b["finishes"][part]})
        if r.get("lighting_preset", "day") != b.get("lighting_preset", "day"):
            wanted.append(
                {"target": r["id"], "field": "lighting_preset", "to": b.get("lighting_preset", "day")}
            )
    a_walls = {w["id"]: w for w in after.get("walls", [])}
    for w in before.get("walls", []):
        b = a_walls.get(w["id"])
        if not b:
            continue
        old = {o["room_id"]: o["finish"] for o in w.get("finish_overrides") or []}
        new = {o["room_id"]: o["finish"] for o in b.get("finish_overrides") or []}
        for room_id in sorted(set(old) | set(new)):
            if old.get(room_id) != new.get(room_id):
                wanted.append(
                    {
                        "target": w["id"],
                        "field": "finish_overrides",
                        "to": new.get(room_id),
                        "room_id": room_id,
                    }
                )
    for group, fields in (
        ("furniture", ("asset_code", "variant")),
        ("openings", ("asset_code",)),
        ("builtins", ("finish", "countertop_finish")),
    ):
        a_objs = {o["id"]: o for o in after.get(group, [])}
        for o in before.get(group, []):
            b = a_objs.get(o["id"])
            if not b:
                continue
            for f in fields:
                if o.get(f) != b.get(f):
                    wanted.append({"target": o["id"], "field": f, "to": b.get(f)})
    records: list[dict[str, Any]] = []
    for ch in wanted:
        records += _apply_one(ctx, ch)
    return records
