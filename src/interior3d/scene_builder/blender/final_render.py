"""묶음의 `scene.blend`를 최종 렌더한다 (⑤ 작업자가 부름). Blender 안에서만 돈다.

사람에게 보일 문구는 만들지 않는다. 결과는 사건(dict)으로 `emit`에 넘기고, 부모 프로세스가 한국어로 바꾼다.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import bpy

Emit = Callable[[dict[str, Any]], None]
ENGINES = {"CYCLES": "CYCLES", "EEVEE": "BLENDER_EEVEE", "WORKBENCH": "BLENDER_WORKBENCH"}
_MEM = re.compile(r"Mem:\s*([\d.]+)\s*([KMG])")


def select_device(device: str) -> list[str]:
    """Cycles 계산 장치를 켜고 이름 목록을 돌려준다. 없으면 빈 목록 (CPU로 바꾸지 않음, FR-10)."""
    if device == "CPU":
        bpy.context.scene.cycles.device = "CPU"
        return ["CPU"]
    prefs = bpy.context.preferences.addons["cycles"].preferences
    try:
        prefs.compute_device_type = device
    except TypeError:  # 이 Blender가 지원하지 않는 방식
        return []
    prefs.refresh_devices()
    names = []
    for d in prefs.devices:
        d.use = d.type == device
        if d.use:
            names.append(d.name)
    if names:
        bpy.context.scene.cycles.device = "GPU"
    return names


def _apply(job: dict[str, Any], texture_limit: int | None) -> None:
    scene = bpy.context.scene
    r, c = scene.render, scene.cycles
    r.engine = ENGINES[job["engine"]]
    r.resolution_x, r.resolution_y, r.resolution_percentage = job["width"], job["height"], 100
    r.image_settings.file_format = "PNG"
    r.image_settings.color_mode = "RGB"
    r.use_persistent_data = len(job["cameras"]) > 1  # 시점이 여러 개면 장면 준비를 한 번만
    c.samples = job["samples"]
    c.use_denoising = job.get("denoise", True)
    c.denoising_use_gpu = job["device"] != "CPU"
    if texture_limit:
        r.use_simplify = True
        c.texture_limit_render = str(texture_limit)


def run(
    job: dict[str, Any], folder: Path, out_dir: Path, emit: Emit, texture_limit: int | None = None
) -> int:
    """카메라마다 PNG를 만든다. 첫 실패에서 멈추고 1을 돌려준다."""
    emit({"event": "blender", "version": list(bpy.app.version)})
    bpy.ops.wm.open_mainfile(filepath=str(folder / job["blend"]))
    if job["engine"] == "CYCLES":
        names = select_device(job["device"])
        emit({"event": "device", "names": names, "type": job["device"]})
        if not names:
            return 1
    _apply(job, texture_limit)
    scene = bpy.context.scene
    state = {"mem": 0.0, "cancelled": False}

    def on_stats(text: Any, *_: Any) -> None:
        m = _MEM.search(str(text))
        if m:
            mb = float(m.group(1)) * {"K": 1 / 1024, "M": 1.0, "G": 1024.0}[m.group(2)]
            state["mem"] = max(state["mem"], mb)

    def on_cancel(*_: Any) -> None:
        state["cancelled"] = True

    bpy.app.handlers.render_stats.append(on_stats)
    bpy.app.handlers.render_cancel.append(on_cancel)
    for cam in job["cameras"]:
        ob = bpy.data.objects.get(cam)
        if ob is None or ob.type != "CAMERA":
            emit({"event": "error", "camera": cam, "kind": "no_camera", "detail": cam})
            return 1
        scene.camera = ob
        part = out_dir / f"{cam}.part.png"
        part.unlink(missing_ok=True)
        state.update(mem=0.0, cancelled=False)
        emit({"event": "start", "camera": cam})
        t0 = time.monotonic()
        try:
            scene.render.filepath = str(part)
            bpy.ops.render.render(write_still=True)
        except RuntimeError as e:
            emit({"event": "error", "camera": cam, "kind": "render", "detail": str(e)[-2000:]})
            return 1
        if state["cancelled"] or not part.is_file():
            emit({"event": "error", "camera": cam, "kind": "render", "detail": "render cancelled"})
            return 1
        os.replace(part, out_dir / f"{cam}.png")
        emit(
            {
                "event": "done",
                "camera": cam,
                "seconds": round(time.monotonic() - t0, 1),
                "cycles_memory_mb": round(state["mem"]),
            }
        )
    return 0
