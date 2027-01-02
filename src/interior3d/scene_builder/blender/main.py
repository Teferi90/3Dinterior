"""Blender 안에서 실행하는 진입점.

blender --background --factory-startup --python-exit-code 1 --python main.py -- --plan plan.json ...
<bpy가 설치된 python> main.py --plan plan.json ...        (PyPI bpy, 개발·CI용)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))  # src/

from interior3d.scene_builder.blender import build as b  # noqa: E402


def main(argv: list[str]) -> int:
    """계획 JSON → .blend / 미리보기 PNG / 결과 JSON."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", help="계획 JSON (장면을 새로 만듦)")
    ap.add_argument("--open", help="이미 만든 .blend를 열어 렌더만 함")
    ap.add_argument("--blend")
    ap.add_argument("--bundle", help="렌더 묶음 폴더")
    ap.add_argument("--library", help="라이브러리 폴더 (묶음 안의 상대 경로 기준)")
    ap.add_argument("--png", action="append", default=[], help="CAMERA=경로 또는 overview=경로")
    ap.add_argument("--width", type=int, default=960)
    ap.add_argument("--engine", default="BLENDER_WORKBENCH")
    ap.add_argument("--result")
    a = ap.parse_args(argv)
    t0 = time.monotonic()
    if a.plan:
        plan = json.loads(Path(a.plan).read_text(encoding="utf-8"))
        out = b.build(plan)
    elif a.open:
        out = b.open_blend(str(Path(a.open).resolve()))
    else:
        ap.error("--plan 또는 --open이 필요합니다")
    out["build_seconds"] = round(time.monotonic() - t0, 3)
    if a.bundle:
        out["bundle_files"] = b.save_bundle(str(Path(a.bundle).resolve()), a.library)
    if a.blend:
        Path(a.blend).parent.mkdir(parents=True, exist_ok=True)
        b.save_blend(str(Path(a.blend).resolve()))
        out["absolute_paths"] = b.absolute_paths()
    renders = []
    for spec in a.png:
        cam, _, path = spec.partition("=")
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        t1 = time.monotonic()
        b.render_preview(
            str(Path(path).resolve()),
            None if cam == "overview" else cam,
            a.width,
            cam == "overview",
            a.engine,
        )
        renders.append({"camera": cam, "path": path, "seconds": round(time.monotonic() - t1, 3)})
    out["renders"] = renders
    if a.result:
        Path(a.result).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
    sys.exit(main(args))
