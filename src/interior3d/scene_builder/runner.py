"""Blender 실행: 계획 층 결과를 Blender(또는 bpy가 있는 Python)에 넘겨 .blend·미리보기를 만든다."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from interior3d.common.scene_model import load_scene
from interior3d.common.settings import Settings
from interior3d.scene_builder.plan import BuildPlan, build_plan, write_plan

MAIN = Path(__file__).with_name("blender") / "main.py"
DEFAULT_TIMEOUT_S = 600


class BlenderError(RuntimeError):
    """Blender를 찾지 못했거나 실행이 실패함 (message_ko는 사용자에게 보임)."""

    def __init__(self, message_ko: str, log: str = "") -> None:
        super().__init__(message_ko)
        self.message_ko = message_ko
        self.log = log


@dataclass
class AssembleOutcome:
    """조립 결과."""

    plan: BuildPlan
    blend_path: Path | None
    images: dict[str, Path]
    objects: list[dict[str, Any]]
    absolute_paths: list[str] = field(default_factory=list)
    seconds: dict[str, float] = field(default_factory=dict)

    @property
    def object_names(self) -> list[str]:
        """Blender 객체 이름 목록."""
        return [o["name"] for o in self.objects]


def blender_command(settings: Settings | None = None, env: dict[str, str] | None = None) -> list[str]:
    """Blender 실행 명령 앞부분. 설정 `paths.blender_bin` > `BLENDER_BIN` > PATH의 blender > bpy가 있는 Python."""
    env = dict(os.environ if env is None else env)
    get = (lambda k: settings.get("paths", k) or "") if settings is not None else (lambda k: "")
    exe = get("blender_bin") or env.get("BLENDER_BIN") or shutil.which("blender")
    if exe:
        return [
            exe,
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            "--python",
            str(MAIN),
            "--",
        ]
    py = get("blender_python") or env.get("BLENDER_PYTHON")
    if py:
        return [py, str(MAIN)]
    raise BlenderError("Blender를 찾지 못했습니다. 설정의 Blender 경로(paths.blender_bin)를 확인해 주세요.")


def _run(cmd: list[str], timeout: int) -> None:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as e:
        raise BlenderError(f"Blender가 {timeout}초 안에 끝나지 않았습니다.") from e
    if proc.returncode != 0:
        tail = (proc.stdout or "")[-3000:] + (proc.stderr or "")[-3000:]
        raise BlenderError("Blender 실행이 실패했습니다. 기록을 확인해 주세요.", tail)


def assemble(
    scene: Path | dict[str, Any],
    out_blend: Path | None,
    *,
    previews: dict[str, Path] | None = None,
    width: int = 960,
    settings: Settings | None = None,
    timeout: int = DEFAULT_TIMEOUT_S,
) -> AssembleOutcome:
    """장면 명세 → .blend(+ 미리보기 PNG). previews는 {카메라 id 또는 'overview': PNG 경로}."""
    data = load_scene(Path(scene)).to_dict() if not isinstance(scene, dict) else scene
    plan = build_plan(data)
    previews = previews or {}
    with tempfile.TemporaryDirectory(prefix="i3d-") as tmp:
        plan_path = write_plan(plan, Path(tmp) / "plan.json")
        result_path = Path(tmp) / "result.json"
        cmd = blender_command(settings) + [
            "--plan",
            str(plan_path),
            "--result",
            str(result_path),
            "--width",
            str(width),
        ]
        if out_blend is not None:
            cmd += ["--blend", str(Path(out_blend).resolve())]
        for cam, path in previews.items():
            cmd += ["--png", f"{cam}={Path(path).resolve()}"]
        _run(cmd, timeout)
        result = json.loads(result_path.read_text(encoding="utf-8"))
    return AssembleOutcome(
        plan=plan,
        blend_path=Path(out_blend) if out_blend is not None else None,
        images={k: Path(v) for k, v in previews.items()},
        objects=result["objects"],
        absolute_paths=result.get("absolute_paths", []),
        seconds={
            "build": result.get("build_seconds", 0.0),
            **{r["camera"]: r["seconds"] for r in result["renders"]},
        },
    )


def render_previews(
    blend: Path,
    previews: dict[str, Path],
    *,
    width: int = 960,
    settings: Settings | None = None,
    timeout: int = DEFAULT_TIMEOUT_S,
) -> dict[str, Path]:
    """저장한 .blend를 열어 미리보기 PNG만 만든다."""
    with tempfile.TemporaryDirectory(prefix="i3d-") as tmp:
        result_path = Path(tmp) / "result.json"
        cmd = blender_command(settings) + [
            "--open",
            str(Path(blend).resolve()),
            "--result",
            str(result_path),
            "--width",
            str(width),
        ]
        for cam, path in previews.items():
            cmd += ["--png", f"{cam}={Path(path).resolve()}"]
        _run(cmd, timeout)
    return {k: Path(v) for k, v in previews.items()}
