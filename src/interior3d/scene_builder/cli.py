"""`interior3d assemble` / `interior3d preview` 명령 (④)."""

from __future__ import annotations

import argparse
from pathlib import Path

from interior3d.common.scene_model import load_scene
from interior3d.common.settings import get_settings
from interior3d.library.defaults import open_library
from interior3d.scene_builder.plan import PlanError
from interior3d.scene_builder.runner import BlenderError, assemble


def _paths(scene_path: Path) -> tuple[Path, Path, Path]:
    scene = load_scene(scene_path).to_dict()
    n = scene["revision"]["number"]
    base = scene_path.parent
    name = f"rev-{n:04d}"
    return base / "blend" / f"{name}.blend", base / "renders" / name, base / "bundle" / name


def _run(a: argparse.Namespace) -> int:
    scene_path = Path(a.scene)
    blend, renders, bundle = _paths(scene_path)
    settings = get_settings()
    width = a.width or int(settings.get("render", "preview_width_px", 960))
    previews = {}
    cams = a.camera or []
    if a.command == "assemble" and a.preview and not cams:
        cams = ["overview"]
    for c in cams:
        previews[c] = renders / f"preview_{c}.png"
    out = None if (a.command == "preview" and not a.blend) else Path(a.blend or blend)
    try:
        mode = "preview" if a.preview else "final"
        library = open_library(settings)
        res = assemble(
            scene_path,
            out,
            previews=previews,
            width=width,
            settings=settings,
            library=library,
            mode=mode,
            bundle=bundle if getattr(a, "bundle", False) else None,
            engine={"eevee": "BLENDER_EEVEE", "workbench": "BLENDER_WORKBENCH"}.get(a.engine or ""),
        )
    except PlanError as e:
        print(f"SCENE-001 {e}")
        for i in e.issues[:10]:
            print(f"  - {getattr(i, 'message_ko', i)}")
        return 1
    except BlenderError as e:
        print(e.message_ko)
        if e.log:
            print(e.log)
        return 1
    print(f"객체 {len(res.objects)}개, 조립 {res.seconds.get('build', 0):.1f}초")
    for w in res.plan.warnings:
        print(f"[{w['code']}] {w['message_ko']}")
    if res.blend_path:
        print(f".blend: {res.blend_path}")
    if res.bundle_dir:
        print(f"렌더 묶음: {res.bundle_dir}")
    for c, p in res.images.items():
        print(f"미리보기 {c}: {p} ({res.seconds.get(c, 0):.1f}초)")
    if res.absolute_paths:
        print(f"절대 경로 {len(res.absolute_paths)}개가 남았습니다 (실패)")
        return 1
    return 0


def register(sub: argparse._SubParsersAction) -> None:
    """`assemble`, `preview` 하위 명령을 붙인다."""
    p = sub.add_parser("assemble", help="장면 명세 → Blender .blend (④)")
    p.add_argument("scene", help="장면 명세 JSON")
    p.add_argument("--blend", help=".blend 경로 (기본: 장면 명세 옆 blend/rev-NNNN.blend)")
    p.add_argument(
        "--preview",
        action="store_true",
        help="미리보기: 검수 대기 에셋도 쓰고 가벼운 모델로, PNG도 만듦 (카메라를 안 주면 위에서 본 그림)",
    )
    p.add_argument(
        "--camera", action="append", help="미리보기 카메라 id (여러 번 가능, overview = 위에서 본 그림)"
    )
    p.add_argument("--width", type=int, help="미리보기 폭 px (기본: 설정 render.preview_width_px)")
    p.add_argument(
        "--bundle",
        action="store_true",
        help="투시도 렌더용 묶음(bundle/rev-NNNN)도 만듦 (interior3d render에 씀)",
    )
    p.set_defaults(func=_run)
    q = sub.add_parser("preview", help="장면 명세 → 미리보기 PNG (④)")
    q.add_argument("scene", help="장면 명세 JSON")
    q.add_argument("--camera", action="append", required=True, help="카메라 id 또는 overview (여러 번 가능)")
    q.add_argument("--blend", help="같이 저장할 .blend 경로")
    q.add_argument("--width", type=int, help="미리보기 폭 px")
    for x in (p, q):
        x.add_argument(
            "--engine", choices=("workbench", "eevee"), help="미리보기 방식 (eevee = 조명까지 표시)"
        )
    q.set_defaults(func=_run, preview=True)
