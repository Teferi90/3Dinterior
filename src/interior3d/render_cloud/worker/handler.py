"""렌더 작업자: Blender 안에서 묶음 하나를 렌더한다 (FR-4). PC와 (전환하면) RunPod가 같은 파일을 쓴다.

blender --background --factory-startup --python-exit-code 1 --python handler.py -- --bundle <폴더> --job job.json ...

`bpy`는 `scene_builder/blender/final_render.py`에서만 쓴다 (CLAUDE.md 규칙).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))  # src/

from interior3d.scene_builder.blender import final_render  # noqa: E402


def main(argv: list[str]) -> int:
    """작업 JSON대로 렌더하고, 진행 사건을 `--events` 파일에 한 줄씩 쓴다."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True, help="렌더 묶음 폴더")
    ap.add_argument("--job", help="작업 JSON (기본: 묶음의 render_job.json)")
    ap.add_argument("--out", required=True, help="PNG를 쓸 폴더")
    ap.add_argument("--events", required=True, help="진행 사건 파일 (JSON Lines)")
    ap.add_argument("--texture-limit", type=int)
    a = ap.parse_args(argv)
    folder, out = Path(a.bundle).resolve(), Path(a.out).resolve()
    job = json.loads(Path(a.job or folder / "render_job.json").read_text(encoding="utf-8"))
    out.mkdir(parents=True, exist_ok=True)
    with open(a.events, "a", encoding="utf-8") as f:

        def emit(event: dict[str, Any]) -> None:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
            f.flush()

        return final_render.run(job, folder, out, emit, a.texture_limit)


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
    sys.exit(main(args))
