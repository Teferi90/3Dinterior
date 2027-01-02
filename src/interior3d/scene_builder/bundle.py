"""렌더 묶음 `bundle/rev-NNNN/` (docs/modules/04-scene-assembler.md FR-22): manifest.json과 render_job.json."""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from interior3d.common.scene_model import write_json_atomic
from interior3d.common.settings import Settings, get_settings

BLEND, MANIFEST, JOB = "scene.blend", "manifest.json", "render_job.json"


def sha256_file(path: Path) -> str:
    """파일 내용의 sha256."""
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def make_job_id(project_id: str, revision: int) -> str:
    """`p1-rev0003-20261215T142000` 모양의 작업 이름."""
    return f"{project_id}-rev{revision:04d}-{datetime.now():%Y%m%dT%H%M%S}"


def prepare(folder: Path) -> Path:
    """묶음 폴더를 비운다. 묶음이 만든 파일만 지운다."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    for name in (BLEND, MANIFEST, JOB):
        (folder / name).unlink(missing_ok=True)
    shutil.rmtree(folder / "library", ignore_errors=True)
    return folder


def finish(folder: Path, files: list[str], scene: dict[str, Any], settings: Settings | None = None) -> Path:
    """Blender가 `scene.blend`를 저장한 뒤 manifest와 작업 정보를 쓴다. files는 묶음 기준 상대 경로."""
    settings = settings or get_settings()
    folder = Path(folder)
    manifest = [
        {"path": f, "sha256": sha256_file(folder / f), "bytes": (folder / f).stat().st_size}
        for f in sorted(files)
    ]
    write_json_atomic(folder / MANIFEST, manifest)
    render, pid, rev = scene["render"], scene["project"]["id"], scene["revision"]["number"]
    job = {
        "job_id": make_job_id(pid, rev),
        "project_id": pid,
        "revision": rev,
        "blend": BLEND,
        "cameras": [c["id"] for c in scene.get("cameras", [])],
        "width": render["width"],
        "height": render["height"],
        "engine": render["engine"],
        "samples": render["samples"],
        "denoise": render.get("denoise", True),
        "device": settings.get("render", "device", "OPTIX"),
        "timeout_minutes": settings.get("render", "timeout_minutes", 30),
    }
    write_json_atomic(folder / JOB, job)
    return folder


def check(folder: Path) -> list[str]:
    """묶음에서 없거나 내용이 바뀐 파일 이름."""
    folder = Path(folder)
    bad = [n for n in (BLEND, MANIFEST, JOB) if not (folder / n).is_file()]
    if MANIFEST in bad:
        return bad
    for item in json.loads((folder / MANIFEST).read_text(encoding="utf-8")):
        p = folder / item["path"]
        if not p.is_file() or sha256_file(p) != item["sha256"]:
            bad.append(item["path"])
    return bad
