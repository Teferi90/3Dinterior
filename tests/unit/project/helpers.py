"""프로젝트 관리자 테스트용 가짜 모듈과 카탈로그."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from PIL import Image

from interior3d.project import AssembleResult, DictCatalog, ProjectManager, RenderResult, StageError

ROOT = Path(__file__).resolve().parents[3]
EXAMPLES = ROOT / "schemas" / "examples"


def load_example(name: str) -> dict[str, Any]:
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


def _asset(code: str, kind: str, **extra: Any) -> dict[str, Any]:
    a = {
        "schema_version": "1.0",
        "code": code,
        "kind": kind,
        "name_ko": code,
        "status": "approved",
        "created_at": "2026-12-01T00:00:00+09:00",
    }
    a.update(extra)
    return a


def make_catalog() -> DictCatalog:
    cat = DictCatalog.from_dir(EXAMPLES / "assets")
    for code, w, d in (("TABLE-C02", 1200, 600), ("DTABLE-B01", 1600, 900)):
        cat.put(
            _asset(code, "furniture", category="table", dimensions={"width": w, "depth": d, "height": 720})
        )
    cat.put(
        _asset(
            "SOFA-A02", "furniture", category="sofa", dimensions={"width": 2000, "depth": 900, "height": 800}
        )
    )
    cat.put(
        _asset(
            "SOFA-XL", "furniture", category="sofa", dimensions={"width": 3600, "depth": 1100, "height": 800}
        )
    )
    cat.put(
        _asset(
            "SOFA-DRAFT",
            "furniture",
            category="sofa",
            status="draft",
            dimensions={"width": 1800, "depth": 800, "height": 800},
        )
    )
    for code in ("FL-GRAY-03", "TL-PORC-01", "WL-STONE-02", "FM-WHITE-01", "FM-STONE-03", "FL-DEFAULT"):
        cat.put(_asset(code, "finish"))
    return cat


def _png(path: Path, size: tuple[int, int]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGB", size, (200, 200, 200))
    im.putpixel((0, 0), (10, 20, 30))
    im.save(path)
    return path


class FakeModules:
    """①④⑤ 가짜. `fail`에 단계 이름(또는 'render:CAM-02')을 넣으면 실패."""

    versions = {"parser": "fake-1", "assembler": "fake-1"}

    def __init__(self, scene_name: str = "02-living-kitchen.json") -> None:
        self.scene = load_example(scene_name)
        self.calls: dict[str, int] = {"parse": 0, "assemble": 0, "preview": 0, "render": 0}
        self.render_calls: list[str] = []
        self.fail: set[str] = set()
        self.previous: dict[str, Any] | None = None

    def parse(
        self, source: Path, *, project_id: str, project_name: str, previous: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        self.calls["parse"] += 1
        self.previous = previous
        if "parse" in self.fail:
            raise StageError("가짜 도면 읽기 실패")
        return copy.deepcopy(self.scene)

    def assemble(self, scene_path: Path, out_blend: Path) -> AssembleResult:
        self.calls["assemble"] += 1
        if "assemble" in self.fail:
            raise StageError("가짜 조립 실패")
        scene = json.loads(scene_path.read_text(encoding="utf-8"))
        out_blend.write_bytes(b"BLENDER-fake")
        names = [o["id"] for g in ("walls", "openings", "rooms", "furniture", "builtins") for o in scene[g]]
        return AssembleResult(blend_path=out_blend, object_names=names)

    def preview(self, blend_path: Path, cameras: list[dict[str, Any]], out_dir: Path) -> dict[str, Path]:
        self.calls["preview"] += 1
        return {c["id"]: _png(out_dir / f"preview_{c['id']}.png", (96, 54)) for c in cameras}

    def render(
        self, blend_path: Path, camera: dict[str, Any], render: dict[str, Any], out_path: Path
    ) -> RenderResult:
        self.calls["render"] += 1
        self.render_calls.append(camera["id"])
        if "render" in self.fail or f"render:{camera['id']}" in self.fail:
            raise StageError("클라우드 GPU가 부족해 렌더를 시작하지 못했습니다.")
        _png(out_path, (render["width"], render["height"]))
        return RenderResult(
            path=out_path, width=render["width"], height=render["height"], job_id="job-1", cost_usd=0.04
        )


def stage(pm: ProjectManager, pid: str, sid: str):
    return next(s for s in pm.status(pid).stages if s.id == sid)


def ledger(pm: ProjectManager, pid: str) -> dict[str, Any]:
    return json.loads((pm.project_dir(pid) / "project.json").read_text(encoding="utf-8"))


def run_to_review(pm: ProjectManager, pid: str) -> None:
    pm.run(pid)
    pm.confirm(pid, "review_warnings", by="디자이너1")
    pm.run(pid)
    pm.confirm(pid, "cameras", by="디자이너1")
    pm.run(pid)
