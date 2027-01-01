"""접수 → 생성 → 라이브러리 검수 대기 등록, 그리고 다시 생성·회전·치수 고치기 (FR-1~FR-16)."""

from __future__ import annotations

import logging
import re
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import trimesh
from PIL import Image, ImageOps

from interior3d.asset_gen import finish_material, front_check, geometry, photo
from interior3d.asset_gen.background import BackgroundError, BackgroundRemover, RembgRemover
from interior3d.asset_gen.intake import IntakeStore, Problem, blocking
from interior3d.asset_gen.thumbnail import write_thumbnail
from interior3d.asset_gen.tripo_client import VIEW_ORDER, TripoClient, TripoError
from interior3d.common.cost_guard import BudgetExceeded, CostGuard
from interior3d.common.settings import Settings
from interior3d.common.warnings import Notice
from interior3d.library import Asset, Library, LibraryError

log = logging.getLogger(__name__)

MANUAL_TAG = "수작업보완"
APPLIES_TO = {
    "floor": ["floor"],
    "wall": ["wall"],
    "ceiling": ["ceiling"],
    "tile": ["floor", "wall"],
    "film": ["cabinet", "countertop"],
}
VIEW_KO = {"front": "정면", "left": "왼쪽", "back": "뒷면", "right": "오른쪽", "45": "45도"}
_SIDES = ("left", "back", "right")
_TURN_NOTE = "회전 보정"
_SHAPE_NOTE = "ASSET-020"


@dataclass
class GenResult:
    """접수 하나(또는 다시 생성 하나)의 결과."""

    intake_id: str | None
    code: str | None = None
    ok: bool = False
    cost_usd: float = 0.0
    notices: list[Notice] = field(default_factory=list)


@dataclass(frozen=True)
class Estimate:
    """예상 비용 한 줄."""

    intake_id: str
    name_ko: str
    kind: str
    mode: str | None
    usd: float
    problems: tuple[Problem, ...] = ()


class GenerationError(RuntimeError):
    """생성 관련 오류. `notice`를 화면에 보인다."""

    def __init__(self, code: str, message_ko: str, ref: str | None = None) -> None:
        super().__init__(message_ko)
        level = "warn" if code == "ASSET-030" else "error"
        self.notice = Notice(code=code, level=level, message_ko=message_ko, ref=ref)


def _now() -> datetime:
    return datetime.now().astimezone()


def choose_mode(views: Sequence[str | None]) -> str:
    """정면 + 옆·뒷면이 있으면 다중 사진, 아니면 단일 사진 (FR-3). 45도 사진은 세지 않는다."""
    return "multiview_to_model" if set(_SIDES) & set(views) else "image_to_model"


def pick_photos(photos: Mapping[str, Path], use: str = "auto") -> dict[str, Path]:
    """Tripo에 보낼 사진을 고른다 (FR-3). 없으면 빈 dict.

    auto: 옆·뒷면이 있으면 정면과 함께 여러 장, 없으면 45도 사진 1장, 45도도 없으면 정면 1장.
    front·45: 그 사진 1장만.
    """
    if use != "auto":
        return {use: photos[use]} if use in photos else {}
    if "front" in photos and any(v in photos for v in _SIDES):
        return {v: photos[v] for v in VIEW_ORDER if v in photos}
    one = next((v for v in ("45", "front") if v in photos), None)
    return {one: photos[one]} if one else {}


def variant_ids(variants: Sequence[dict[str, Any]], slot: str | None) -> list[dict[str, Any]]:
    """색상 변형에 id를 붙인다 (FR-12). 영문 이름이면 그대로, 아니면 v1, v2…"""
    if not variants:
        return [{"id": "default", "name_ko": "기본", "default": True}]
    out: list[dict[str, Any]] = []
    has_default = any(v.get("default") for v in variants)
    for i, v in enumerate(variants):
        vid = re.sub(r"[^a-z0-9]+", "-", v["name_ko"].lower()).strip("-")
        if not vid or vid in {o["id"] for o in out} or vid == "default":
            vid = f"v{i + 1}"
        item = {"id": vid, "name_ko": v["name_ko"]}
        if v.get("color_hex"):
            item["color_hex"] = v["color_hex"].upper()
        if slot:
            item["material_slot"] = slot
        if v.get("default") or (i == 0 and not has_default):
            item["default"] = True
        out.append(item)
    return out


def _join_notes(notes: str | None, drop_prefix: tuple[str, ...], add: Sequence[str]) -> str | None:
    lines = [x for x in (notes or "").splitlines() if x and not x.startswith(drop_prefix)]
    return "\n".join([*lines, *add]) or None


def _mark_failed(attempts: list[dict[str, Any]]) -> None:
    """받은 3D 파일을 쓸 수 없었던 시도는 실패로 남긴다."""
    if attempts and attempts[-1]["result"] == "success":
        attempts[-1]["result"] = "failed"


class AssetGenerator:
    """접수된 에셋을 만든다. 외부 호출은 `tripo` 하나뿐이고 비용은 `guard`를 거친다."""

    def __init__(
        self,
        settings: Settings,
        library: Library,
        intake: IntakeStore,
        guard: CostGuard,
        *,
        tripo: TripoClient | None = None,
        remover: BackgroundRemover | None = None,
        clock: Callable[[], datetime] = _now,
    ) -> None:
        self.settings = settings
        self.library = library
        self.intake = intake
        self.guard = guard
        self.tripo = tripo or TripoClient(settings)
        self.remover = remover or RembgRemover(str(self._g("background_model", "birefnet-general-lite")))
        self.clock = clock

    @classmethod
    def from_settings(cls, settings: Settings) -> AssetGenerator:
        """설정의 데이터 폴더로 만든다."""
        return cls(
            settings,
            Library.from_settings(settings),
            IntakeStore.from_settings(settings),
            CostGuard.from_settings(settings),
        )

    def _g(self, key: str, default: Any) -> Any:
        return self.settings.get("asset_gen", key, default)

    @property
    def max_attempts(self) -> int:
        """첫 생성을 포함한 최대 시도 횟수."""
        return int(self.settings.get("tripo", "max_retries_per_asset", 3)) + 1

    # ================================================================ 비용

    def unit_cost(self) -> float:
        """가구 1회 생성 예상 비용 (USD)."""
        t = self.settings["tripo"]
        credits = t["credits_base"]
        if t["geometry_quality"] == "detailed":
            credits += t["credits_detailed_geometry"]
        if t["texture_quality"] == "detailed":
            credits += t["credits_hd_texture"]
        elif t["texture_quality"] == "extreme":
            credits += t["credits_8k_texture"]
        return round(credits * t["usd_per_credit"], 4)

    def estimate(self, intake_ids: Sequence[str] | None = None) -> list[Estimate]:
        """외부 호출 없이 예상 비용만 계산한다 (FR `--dry-run`)."""
        out = []
        for iid in intake_ids if intake_ids is not None else self.intake.pending():
            d = self.intake.load(iid)
            bad = tuple(blocking(self.intake.validate(d)))
            paid = d.get("kind") == "furniture" and not bad
            mode = choose_mode([p["view"] for p in d["photos"]]) if paid else None
            out.append(
                Estimate(
                    iid,
                    d.get("name_ko", ""),
                    d.get("kind", ""),
                    mode,
                    self.unit_cost() if paid else 0.0,
                    bad,
                )
            )
        return out

    # ================================================================ 생성

    def generate(self, intake_ids: Sequence[str] | None = None) -> list[GenResult]:
        """접수들을 차례로 만들어 검수 대기로 등록한다. 하나가 실패해도 나머지는 계속한다."""
        results = []
        for iid in intake_ids if intake_ids is not None else self.intake.pending():
            res = GenResult(iid)
            results.append(res)
            try:
                data = self.intake.load(iid)
            except KeyError:
                res.notices.append(self._error("ASSET-002", f"접수 번호를 찾을 수 없습니다: {iid}", iid))
                continue
            done = self.intake.state(iid)
            if done["status"] == "registered":
                res.code, res.ok = done.get("code"), True
                continue
            bad = blocking(self.intake.validate(data))
            if bad:
                text = " ".join(p.message_ko for p in bad)
                res.notices.append(self._error("ASSET-002", f"{iid} 접수 정보를 채워 주세요: {text}", iid))
                continue
            try:
                if data["kind"] == "furniture":
                    self._furniture(iid, data, res)
                elif data["kind"] == "finish":
                    self._finish(iid, data, res)
                else:
                    res.code = self._paint(data).code
            except GenerationError as e:
                res.notices.append(e.notice)
            except BackgroundError as e:
                res.notices.append(self._error("ASSET-011", e.message_ko, iid))
            except LibraryError as e:
                res.notices.append(self._error("ASSET-002", e.message_ko, iid))
            except Exception as e:  # 깨진 사진 등. 기록하고 다음 접수로 넘어간다
                log.exception("접수 %s 처리 중 오류", iid)
                res.notices.append(
                    self._error("ASSET-011", f"예상하지 못한 오류: {type(e).__name__}: {e}", iid)
                )
            res.ok = res.code is not None
            self.intake.set_state(
                iid, status="registered" if res.ok else "failed", **({"code": res.code} if res.ok else {})
            )
        return results

    @staticmethod
    def _error(code: str, message_ko: str, ref: str | None) -> Notice:
        return Notice(code=code, level="error", message_ko=message_ko, ref=ref)

    # ---------------------------------------------------------------- 가구

    def _call_tripo(
        self, photos: dict[str, Path], work: Path, attempts: list[dict[str, Any]], note: str, res: GenResult
    ) -> Path:
        """Tripo 한 번 호출. 시도 기록을 `attempts`에 더하고 원본 GLB 경로를 돌려준다."""
        mode = choose_mode(list(photos))
        try:
            hold = self.guard.reserve("tripo", self.unit_cost(), note=note)
        except BudgetExceeded as e:
            raise GenerationError("ASSET-010", str(e), res.code or res.intake_id) from e
        if hold.warning:
            res.notices.append(hold.warning)
        started = self.clock().isoformat(timespec="seconds")
        task_id = None

        def record(result: str, usd: float) -> None:
            if task_id:
                attempts.append(
                    {"task_id": task_id, "started_at": started, "result": result, "cost_usd": usd}
                )
            res.cost_usd += usd

        spent: float | None = None
        try:
            # 단일 사진은 방향을 따지지 않으므로 45도 사진도 정면 자리에 보낸다
            slots = photos if mode == "multiview_to_model" else {"front": next(iter(photos.values()))}
            tokens = {v: self.tripo.upload(p) for v, p in slots.items()}
            task_id = self.tripo.create_task(mode, tokens)
            done = self.tripo.wait(task_id)
            rate = float(self.settings["tripo"]["usd_per_credit"])
            spent = hold.est_usd if done.credits is None else round(done.credits * rate, 4)
            raw = self.tripo.download(done.model_url, work / "raw.glb")
        except TripoError as e:
            # 만드는 데 성공했거나(내려받기 실패) 끝을 확인하지 못했으면 과금됐을 수 있으므로 비용을 남긴다
            usd = spent if spent is not None else (hold.est_usd if e.maybe_charged else 0.0)
            self.guard.commit(hold, usd)
            record("failed", usd)
            raise GenerationError("ASSET-011", e.message_ko, res.code or res.intake_id) from e
        except BaseException:
            self.guard.commit(hold, hold.est_usd if task_id else 0.0)
            raise
        over = self.guard.commit(hold, spent)
        if over:
            res.notices.append(over)
        record("success", spent)
        return raw

    def _model_files(
        self, raw: Path, size: tuple[float, float, float], work: Path, turn: float = 0.0
    ) -> tuple[dict[str, Path], geometry.FitResult]:
        """원본 GLB → 치수 맞춘 렌더용·경량 GLB와 썸네일."""
        front = geometry.FRONT_ROTATION[self.settings["tripo"]["front_axis"]]
        meshes = geometry.load_zup(raw)
        geometry.name_materials(meshes)
        fit = geometry.fit_to_size(geometry.transform(meshes, geometry.rotation_z(front + turn)), size)
        return self._write_models(fit.meshes, size, work), fit

    def _write_models(
        self, meshes: list[trimesh.Trimesh], size: tuple[float, float, float], work: Path
    ) -> dict[str, Path]:
        high = geometry.limit_faces(meshes, int(self._g("max_faces", 300000)))
        low = geometry.limit_faces(high, int(self._g("lowpoly_faces", 20000)))
        # 면을 줄이면 가장자리가 조금 움직이므로 다시 치수에 맞춘다
        high = geometry.fit_to_size(high, size).meshes
        low = geometry.fit_to_size(low, size).meshes
        return {
            "model": geometry.save_glb(high, work / "model.glb"),
            "model_lowpoly": geometry.save_glb(low, work / "model_lowpoly.glb"),
            "thumbnail": write_thumbnail(low, work / "thumb.png"),
        }

    def _shape_notice(self, fit: geometry.FitResult, code: str) -> Notice | None:
        limit = float(self._g("distortion_warn", 1.15))
        if fit.distortion <= limit:
            return None
        text = f"사진으로 만든 형태와 입력한 치수의 비율이 다릅니다 (축별 배율 차 {fit.distortion:.2f}배)."
        if fit.distortion_if_turned <= limit:
            text += " 가로와 깊이가 바뀐 것 같으니 90도 돌리기를 해 보세요."
        else:
            text += " 치수와 3D 형태를 확인해 주세요."
        return Notice(code="ASSET-020", level="warn", message_ko=text, ref=code)

    def _furniture(self, iid: str, data: dict[str, Any], res: GenResult) -> None:
        folder = self.intake.folder(iid)
        attempts: list[dict[str, Any]] = list(self.intake.state(iid).get("attempts", []))
        if len(attempts) >= self.max_attempts:
            raise GenerationError(
                "ASSET-030", f"{iid}: {self.max_attempts}번 시도해 수작업 보완이 필요합니다.", iid
            )
        size = tuple(float(v) for v in data["size_mm"])
        with tempfile.TemporaryDirectory(prefix="i3d-gen-") as tmp:
            work = Path(tmp)
            files: dict[str, Path] = {}
            originals: dict[str, Path] = {}
            n45 = 0
            for p in data["photos"]:
                src, view = folder / p["file"], p["view"]
                notice = self._check_photo(src, iid)
                if notice:
                    res.notices.append(notice)
                name = view
                if view == "45":
                    n45 += 1
                    name = "45" if n45 == 1 else f"45-{n45}"
                files[f"source/{name}{src.suffix.lower()}"] = src
                originals.setdefault(view, src)
            nobg = {
                v: self._prepare(p, v, size, work, iid, res.notices).path
                for v, p in pick_photos(originals).items()
            }
            files |= {f"source/nobg_{v}.png": p for v, p in nobg.items()}
            try:
                raw = self._call_tripo(nobg, work, attempts, f"{iid} {data['name_ko']}", res)
                made, fit = self._try_models(raw, size, work, iid)
            except GenerationError:
                _mark_failed(attempts)
                raise
            finally:
                if attempts:
                    self.intake.set_state(iid, attempts=attempts)
            files |= {**made, "raw": raw}
            code = data.get("code") or self.library.next_code("furniture", data["category"])
            shape = self._shape_notice(fit, code)
            asset: dict[str, Any] = {
                "code": code,
                "kind": "furniture",
                "name_ko": data["name_ko"],
                "category": data["category"],
                "dimensions": dict(zip(("width", "depth", "height"), size, strict=True)),
                "variants": variant_ids(data.get("variants") or [], geometry.main_material(fit.meshes)),
                "generation": {
                    "provider": "tripo",
                    "mode": choose_mode(list(nobg)),
                    "model_version": self.settings["tripo"]["model"],
                    "attempts": attempts,
                },
            }
            for k in ("maker", "model_name"):
                if data.get(k):
                    asset[k] = data[k]
            if shape:
                res.notices.append(shape)
                asset["notes"] = f"{_SHAPE_NOTE}: {shape.message_ko}"
            res.code = self.library.add_draft(asset, files).code

    def _try_models(
        self, raw: Path, size: tuple[float, float, float], work: Path, ref: str, turn: float = 0.0
    ) -> tuple[dict[str, Path], geometry.FitResult]:
        try:
            return self._model_files(raw, size, work, turn)
        except Exception as e:  # 받은 GLB가 비었거나 깨진 경우. 비용은 이미 기록됨
            raise GenerationError(
                "ASSET-011", f"받은 3D 파일을 정리하지 못했습니다 ({type(e).__name__}: {e}).", ref
            ) from e

    def _prepare(
        self, src: Path, view: str, size: Sequence[float], work: Path, ref: str, notices: list[Notice]
    ) -> photo.Prepared:
        """보낼 사진 한 장. 배경 제거를 믿을 수 없어 원본을 쓰면 `ASSET-005`로 알린다."""
        remover = self.remover if self._g("background", "keep") == "auto" else None
        p = photo.prepare(src, work / f"nobg_{view}.png", view, size, remover)
        if p.kept_original:
            notices.append(
                Notice(
                    code="ASSET-005",
                    level="warn",
                    message_ko=f"{VIEW_KO[view]} 사진에서 배경을 지웠더니 {p.reason_ko}. 원본 사진을 그대로 씁니다.",
                    ref=ref,
                )
            )
        return p

    def check_photos(
        self, folder: Path, photos: Mapping[str, Path], size: Sequence[float], ref: str
    ) -> tuple[dict[str, Path], list[Notice]]:
        """Tripo에 보낼 사진을 folder에 만들어 본다 (비용 없음). 돈을 쓰기 전에 눈으로 확인하는 용도."""
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob("nobg_*.png"):
            old.unlink()
        notices: list[Notice] = []
        out = {v: self._prepare(p, v, size, folder, ref, notices).path for v, p in photos.items()}
        return out, notices

    def check_intake(self, intake_id: str) -> tuple[dict[str, Path], list[Notice]]:
        """접수한 가구의 보낼 사진 확인."""
        d = self.intake.load(intake_id)
        folder = self.intake.folder(intake_id)
        found: dict[str, Path] = {}
        for p in d["photos"]:
            found.setdefault(p["view"], folder / p["file"])
        return self.check_photos(
            self.intake.root.parent / "photo-check" / intake_id, pick_photos(found), d["size_mm"], intake_id
        )

    def source_photos(self, code: str, use: str = "auto") -> dict[str, Path]:
        """다시 만들 때 보낼 사진 {방향: 원본}. use = auto | front | 45 (`pick_photos` 참고)."""
        a = self._furniture_asset(code)
        found = pick_photos({p.stem: p for p in a.sources if p.stem in VIEW_KO and p.is_file()}, use)
        if not found:
            what = "45도" if use == "45" else "정면"
            raise GenerationError("ASSET-002", f"{code}에 {what} 사진이 없습니다.", code)
        return found

    def check_asset(self, code: str, use: str = "auto") -> tuple[dict[str, Path], list[Notice]]:
        """다시 만들 때 보낼 사진 확인 (비용 없음)."""
        a = self._furniture_asset(code)
        return self.check_photos(
            self.intake.root.parent / "photo-check" / code, self.source_photos(code, use), a.size_mm, code
        )

    def front_check(self, code: str) -> Path:
        """3D의 네 방향을 제품 사진과 나란히 놓은 확인 화면(HTML)을 만든다 (FR-7). 비용 없음."""
        a = self._furniture_asset(code)
        photos = {p.stem: p for p in a.sources if p.stem in VIEW_KO and p.is_file()}
        meshes = geometry.load_zup(a.file("model_lowpoly") or a.file("model"))
        out = self.intake.root.parent / "photo-check" / code / "front.html"
        return front_check.write_page(out, code, a.data["name_ko"], photos, meshes)

    def _check_photo(self, path: Path, ref: str) -> Notice | None:
        with Image.open(path) as im:
            longest = max(im.size)
        need = int(self._g("min_photo_px", 1000))
        if longest >= need:
            return None
        return Notice(
            code="ASSET-001",
            level="warn",
            message_ko=f"사진이 작습니다 ({path.name}, 긴 변 {longest}px). {need}px 이상이면 형태가 더 정확합니다.",
            ref=ref,
        )

    # ---------------------------------------------------------------- 마감재·페인트

    def _finish(self, iid: str, data: dict[str, Any], res: GenResult) -> None:
        src = self.intake.folder(iid) / data["photos"][0]["file"]
        with Image.open(src) as im:
            img = ImageOps.exif_transpose(im).convert("RGB")
        need = int(self._g("min_finish_px", 500))
        if min(img.size) < need:
            res.notices.append(
                Notice(
                    code="ASSET-040",
                    level="warn",
                    message_ko=f"마감재 사진이 작습니다 (짧은 변 {min(img.size)}px). {need}px 이상을 권합니다.",
                    ref=iid,
                )
            )
        gloss = data.get("gloss") or "satin"
        with tempfile.TemporaryDirectory(prefix="i3d-fin-") as tmp:
            base = finish_material.make_seamless(
                img, int(self._g("finish_px", 1024)), float(self._g("finish_blend_ratio", 0.12))
            )
            files: dict[str, Path] = finish_material.write_maps(
                base,
                gloss,
                Path(tmp),
                normal_strength=float(self._g("normal_strength", 2.0)),
                roughness=self._g("roughness_by_gloss", None),
            )
            files[f"source/sample{src.suffix.lower()}"] = src
            asset = {
                "code": data.get("code")
                or self.library.next_code("finish", data["category"], data.get("model_name")),
                "kind": "finish",
                "name_ko": data["name_ko"],
                "category": data["category"],
                "finish": {
                    "tile_width": data["tile_mm"][0],
                    "tile_height": data["tile_mm"][1],
                    "gloss": gloss,
                    "applies_to": data.get("applies_to") or APPLIES_TO.get(data["category"], ["wall"]),
                },
                **{k: data[k] for k in ("maker", "model_name") if data.get(k)},
            }
            res.code = self.library.add_draft(asset, files).code

    def _paint(self, data: dict[str, Any]) -> Asset:
        paint = {"color_hex": data["color_hex"].upper(), "gloss": data.get("gloss") or "matte"}
        if data.get("maker_color_code"):
            paint["maker_color_code"] = data["maker_color_code"]
        asset = {
            "code": data.get("code") or self.library.next_code("paint"),
            "kind": "paint",
            "name_ko": data["name_ko"],
            "category": data.get("category") or "wall",
            "paint": paint,
            **({"maker": data["maker"]} if data.get("maker") else {}),
        }
        return self.library.add_draft(asset)

    # ================================================================ 검수 화면 기능

    def _furniture_asset(self, code: str) -> Asset:
        a = self.library.get(code)
        if a.kind != "furniture" or a.size_mm is None:
            raise GenerationError("ASSET-002", f"{code}는 가구가 아닙니다.", code)
        return a

    def regenerate(self, code: str, reason: str, use: str = "auto") -> GenResult:
        """같은 사진으로 다시 만든다 (FR-11). 검수 대기·반려 상태만, 첫 생성 포함 4회까지.

        배경 제거부터 다시 한다. use는 `source_photos` 참고.
        """
        a = self._furniture_asset(code)
        gen = a.data.get("generation")
        if not gen:
            raise GenerationError("ASSET-002", f"{code}는 사진으로 만든 가구가 아닙니다.", code)
        if a.status not in ("draft", "rejected"):
            raise GenerationError(
                "ASSET-002", f"{code}는 검수 대기나 반려 상태가 아니라 다시 만들 수 없습니다.", code
            )
        attempts = [dict(x) for x in gen["attempts"]]
        if len(attempts) >= self.max_attempts:
            tags = sorted({*a.data.get("tags", []), MANUAL_TAG})
            self.library.update(code, {"tags": tags})
            raise GenerationError(
                "ASSET-030",
                f"{code}는 {self.max_attempts}번 만들어 더 만들 수 없습니다. '수작업 보완 필요' 목록에 넣었습니다.",
                code,
            )
        originals = self.source_photos(code, use)
        res = GenResult(None, code=code)
        with tempfile.TemporaryDirectory(prefix="i3d-gen-") as tmp:
            work = Path(tmp)
            before = len(attempts)
            try:
                photos = {
                    v: self._prepare(p, v, a.size_mm, work, code, res.notices).path
                    for v, p in originals.items()
                }
            except BackgroundError as e:
                raise GenerationError("ASSET-011", e.message_ko, code) from e
            if attempts and attempts[-1]["result"] == "success":
                attempts[-1].update(result="rejected", reject_reason=reason)
            try:
                raw = self._call_tripo(photos, work, attempts, f"{code} 다시 생성", res)
                made, fit = self._try_models(raw, a.size_mm, work, code)
            except GenerationError as e:
                _mark_failed(attempts)
                if len(attempts) > before:  # 실패한 시도도 기록 (3D는 이전 것 그대로)
                    self.library.update(code, {"generation": {**gen, "attempts": attempts}})
                res.notices.append(e.notice)
                return res
            shape = self._shape_notice(fit, code)
            if shape:
                res.notices.append(shape)
            slot = geometry.main_material(fit.meshes)
            variants = [
                {**v, "material_slot": slot} if "material_slot" in v and slot else v
                for v in a.data.get("variants", [])
            ]
            self.library.update(
                code,
                {
                    "generation": {**gen, "mode": choose_mode(list(photos)), "attempts": attempts},
                    "variants": variants or None,
                    "notes": _join_notes(
                        a.data.get("notes"),
                        (_SHAPE_NOTE, _TURN_NOTE),
                        [f"{_SHAPE_NOTE}: {shape.message_ko}"] if shape else [],
                    ),
                },
                {**made, "raw": raw, **{f"source/nobg_{v}.png": p for v, p in photos.items()}},
            )
        if a.status == "rejected":
            self.library.reopen(code)
        res.ok = True
        return res

    def rotate_asset(self, code: str, degrees: int) -> Asset:
        """정면 방향을 90도 단위로 돌리고 다시 치수에 맞춘다 (FR-7). 비용 없음."""
        if degrees % 90:
            raise ValueError("90도 단위로만 돌릴 수 있습니다")
        a = self._furniture_asset(code)
        m = re.search(rf"^{_TURN_NOTE}: (\d+)도", a.data.get("notes") or "", re.M)
        turn = ((int(m.group(1)) if m else 0) + degrees) % 360
        return self._refit(a, a.size_mm, spin=degrees, turn=turn)

    def resize_asset(self, code: str, size_mm: Sequence[float]) -> Asset:
        """치수만 고친다 (FR-12b). 가구는 (가로, 깊이, 높이), 마감재는 무늬 (가로, 세로). 비용 없음."""
        a = self.library.get(code)
        if any(not v > 0 for v in size_mm):
            raise GenerationError("ASSET-002", "치수는 0보다 커야 합니다.", code)
        if a.kind == "finish":
            if len(size_mm) != 2:
                raise GenerationError("ASSET-002", "마감재는 무늬 가로·세로 두 값을 넣어 주세요.", code)
            finish = {**a.data["finish"], "tile_width": size_mm[0], "tile_height": size_mm[1]}
            return self.library.update(code, {"finish": finish})
        if len(size_mm) != 3:
            raise GenerationError("ASSET-002", "가구는 가로·깊이·높이 세 값을 넣어 주세요.", code)
        a = self._furniture_asset(code)
        m = re.search(rf"^{_TURN_NOTE}: (\d+)도", a.data.get("notes") or "", re.M)
        return self._refit(a, tuple(float(v) for v in size_mm), spin=0, turn=int(m.group(1)) if m else 0)

    def rebuild_asset(self, code: str) -> Asset:
        """받아 둔 Tripo 원본으로 렌더용·경량 모델과 썸네일을 다시 만든다. 비용 없음."""
        a = self._furniture_asset(code)
        return self.resize_asset(code, a.size_mm)

    def _refit(self, a: Asset, size: tuple[float, float, float], *, spin: int, turn: int) -> Asset:
        """원본(raw)이 있으면 원본부터, 없으면 지금 모델을 돌려 치수에 맞춘다."""
        raw = a.file("raw")
        with tempfile.TemporaryDirectory(prefix="i3d-fit-") as tmp:
            work = Path(tmp)
            notes: list[str] = [f"{_TURN_NOTE}: {turn}도"] if turn else []
            if raw is not None and raw.is_file():
                files, fit = self._try_models(raw, size, work, a.code, turn)
                shape = self._shape_notice(fit, a.code)
                if shape:
                    notes.append(f"{_SHAPE_NOTE}: {shape.message_ko}")
            else:
                meshes = geometry.transform(geometry.load_zup(a.file("model")), geometry.rotation_z(spin))
                files = self._write_models(geometry.fit_to_size(meshes, size).meshes, size, work)
            return self.library.update(
                a.code,
                {
                    "dimensions": dict(zip(("width", "depth", "height"), size, strict=True)),
                    "notes": _join_notes(a.data.get("notes"), (_SHAPE_NOTE, _TURN_NOTE), notes),
                },
                files,
            )

    def set_variant_color(self, code: str, variant: str, color_hex: str) -> Asset:
        """색상 변형의 색을 정한다 (엑셀로 이름만 들어온 색상, FR-A4)."""
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", color_hex):
            raise GenerationError("ASSET-002", "색상 코드는 #RRGGBB 형식입니다.", code)
        a = self.library.get(code)
        variants = [dict(v) for v in a.data.get("variants", [])]
        hit = next((v for v in variants if v["id"] == variant or v["name_ko"] == variant), None)
        if hit is None:
            raise GenerationError("ASSET-002", f"{code}에 '{variant}' 색상이 없습니다.", code)
        hit["color_hex"] = color_hex.upper()
        return self.library.update(code, {"variants": variants})

    def manual_list(self) -> list[Asset]:
        """'수작업 보완 필요' 목록."""
        return [a for a in self.library.search(status=None) if MANUAL_TAG in a.data.get("tags", [])]
