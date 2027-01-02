"""프로젝트 관리자가 부르는 ①~⑤ 모듈의 모양. 실제 모듈은 완성될 때마다 연결하고, 테스트는 가짜로 바꾼다."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


@dataclass
class AssembleResult:
    """④ 장면 조립 결과."""

    blend_path: Path
    object_names: list[str]
    absolute_paths: list[str] = field(default_factory=list)


@dataclass
class RenderResult:
    """⑤ 시점 하나 렌더 결과."""

    path: Path
    width: int
    height: int
    job_id: str | None = None
    cost_usd: float | None = None


class StageError(RuntimeError):
    """모듈이 사람이 읽을 수 있는 한국어 이유와 함께 실패를 알림."""

    def __init__(self, message_ko: str) -> None:
        super().__init__(message_ko)
        self.message_ko = message_ko


class PipelineModules(Protocol):
    """단계 실행에 쓰는 모듈 묶음."""

    versions: Mapping[str, str]

    def parse(
        self, source: Path, *, project_id: str, project_name: str, previous: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """① 도면 → 장면 명세 dict (리비전 정보는 프로젝트 관리자가 채움).

        previous: 다시 해석할 때 지금 장면. 마감재·가구 코드·시점을 같은 객체에 다시 적용한다.
        """

    def assemble(self, scene_path: Path, out_blend: Path) -> AssembleResult:
        """④ 장면 명세 → .blend."""

    def preview(self, blend_path: Path, cameras: list[dict[str, Any]], out_dir: Path) -> dict[str, Path]:
        """④ 미리보기 PNG (카메라 id → 파일)."""

    def render(
        self, blend_path: Path, camera: dict[str, Any], render: dict[str, Any], out_path: Path
    ) -> RenderResult:
        """⑤ 시점 하나 투시도."""


class UnconnectedModules:
    """아직 연결되지 않은 모듈. 부르면 한국어 안내와 함께 실패한다."""

    versions: Mapping[str, str] = {}

    def _fail(self, name: str) -> Any:
        raise StageError(f"{name} 모듈이 아직 연결되지 않았습니다. 개발 중인 기능입니다.")

    def parse(
        self, source: Path, *, project_id: str, project_name: str, previous: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """연결 전."""
        return self._fail("도면 읽기")

    def assemble(self, scene_path: Path, out_blend: Path) -> AssembleResult:
        """연결 전."""
        return self._fail("3D 장면 만들기")

    def preview(self, blend_path: Path, cameras: list[dict[str, Any]], out_dir: Path) -> dict[str, Path]:
        """연결 전."""
        return self._fail("미리보기")

    def render(
        self, blend_path: Path, camera: dict[str, Any], render: dict[str, Any], out_path: Path
    ) -> RenderResult:
        """연결 전."""
        return self._fail("투시도 만들기")


class ConnectedModules(UnconnectedModules):
    """실제 모듈 연결: ① 도면 해석기, ③ 라이브러리를 쓰는 ④ 장면 조립기, ⑤ 이 PC의 GPU 렌더."""

    def __init__(self, settings: Any = None, library: Any = None) -> None:
        from interior3d.common.settings import get_settings
        from interior3d.plan_parser.parser import PARSER_VERSION
        from interior3d.scene_builder.plan import PLAN_VERSION

        self.settings = settings or get_settings()
        self.library = library
        self.versions = {"parser": PARSER_VERSION, "assembler": PLAN_VERSION}

    def parse(
        self, source: Path, *, project_id: str, project_name: str, previous: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """① 도면 해석. 보고서 HTML은 도면 옆 `<이름>.report.html`."""
        from interior3d.plan_parser.parser import ParseError, parse_drawing
        from interior3d.plan_parser.report import write_report

        try:
            result = parse_drawing(
                [Path(source)],
                self.settings,
                project_id=project_id,
                project_name=project_name,
                previous=previous,
            )
        except ParseError as e:
            raise StageError(str(e)) from e
        write_report(result, Path(source).with_suffix(".report.html"))
        scene = result.scene.to_dict()
        if not scene["walls"] or not scene["rooms"]:
            raise StageError("도면에서 벽이나 실을 찾지 못했습니다. 평면도가 든 도면인지 확인해 주세요.")
        return scene

    def assemble(self, scene_path: Path, out_blend: Path) -> AssembleResult:
        """④ 장면 조립 → .blend. 객체 이름은 장면 id로 돌려준다 (실은 `R-001_floor` → `R-001`)."""
        from interior3d.scene_builder.plan import PlanError
        from interior3d.scene_builder.runner import BlenderError, assemble

        try:
            res = assemble(
                Path(scene_path),
                Path(out_blend),
                settings=self.settings,
                library=self.library,
                mode="final",
                bundle=self._bundle_dir(Path(out_blend)),
            )
        except PlanError as e:
            raise StageError(str(e)) from e
        except BlenderError as e:
            raise StageError(e.message_ko) from e
        names = set(res.object_names)
        names |= {n.rsplit("_", 1)[0] for n in res.object_names if n.endswith(("_floor", "_ceiling"))}
        return AssembleResult(
            blend_path=Path(out_blend), object_names=sorted(names), absolute_paths=res.absolute_paths
        )

    @staticmethod
    def _bundle_dir(blend: Path) -> Path:
        """`<프로젝트>/blend/rev-NNNN.blend` → `<프로젝트>/bundle/rev-NNNN`."""
        return blend.parent.parent / "bundle" / blend.stem

    def render(
        self, blend_path: Path, camera: dict[str, Any], render: dict[str, Any], out_path: Path
    ) -> RenderResult:
        """⑤ 시점 하나 투시도. 시간·메모리 기록은 `render_result_<시점>.json`."""
        from interior3d.render_cloud.local import LocalRenderer

        if self.settings.get("render", "target", "local") != "local":
            raise StageError("클라우드 렌더는 아직 쓸 수 없습니다. 관리자에게 문의해 주세요.")
        cid = camera["id"]
        res = LocalRenderer(self.settings).render(
            self._bundle_dir(Path(blend_path)),
            Path(out_path).parent,
            [cid],
            result_name=f"render_result_{cid}.json",
        )
        if res.status != "done":
            raise StageError(res.error_ko or "투시도를 만들지 못했습니다.")
        return RenderResult(
            path=Path(out_path),
            width=render["width"],
            height=render["height"],
            job_id=res.job_id,
            cost_usd=0.0,
        )

    def preview(self, blend_path: Path, cameras: list[dict[str, Any]], out_dir: Path) -> dict[str, Path]:
        """④ 미리보기 PNG (카메라마다 `preview_<id>.png`)."""
        from interior3d.scene_builder.runner import BlenderError, render_previews

        width = int(self.settings.get("render", "preview_width_px", 960))
        wanted = {c["id"]: Path(out_dir) / f"preview_{c['id']}.png" for c in cameras}
        try:
            return render_previews(Path(blend_path), wanted, width=width, settings=self.settings)
        except BlenderError as e:
            raise StageError(e.message_ko) from e
