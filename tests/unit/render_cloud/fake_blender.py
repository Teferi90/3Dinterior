"""가짜 Blender: 작업자(handler.py)와 같은 인자를 받고, FAKE_MODE대로 행동한다."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from PIL import Image

# 사용자 PC(RTX 3060 Ti)의 첫 실행에서 나온 문구
OPTIX_ERROR = (
    "Error: Failed to load OptiX kernel from 'cycles/lib/kernel_optix.ptx.zst' "
    "(OPTIX_ERROR_INTERNAL_COMPILER_ERROR)"
)


def main() -> int:
    ap = argparse.ArgumentParser()
    for name in ("--bundle", "--job", "--out", "--events"):
        ap.add_argument(name, required=True)
    ap.add_argument("--texture-limit", type=int)
    a = ap.parse_args()
    mode = os.environ["FAKE_MODE"]
    job = json.loads(Path(a.job).read_text(encoding="utf-8"))
    out = Path(a.out)
    with open(os.environ["FAKE_CALLS"], "a", encoding="utf-8") as f:
        f.write(
            json.dumps(
                {
                    "pid": os.getpid(),
                    "limit": a.texture_limit,
                    "cameras": job["cameras"],
                    "device": job["device"],
                }
            )
            + "\n"
        )
    print("env:", sorted(os.environ.items()))

    def emit(**e: object) -> None:
        with open(a.events, "a", encoding="utf-8") as f:
            f.write(json.dumps(e) + "\n")

    emit(event="blender", version=[4, 5, 0] if mode == "old" else [5, 2, 6])
    if mode == "old":
        return 1
    emit(event="device", names=[] if mode == "no_gpu" else ["NVIDIA GeForce RTX 3060 Ti"])
    if mode == "no_gpu":
        return 1
    for i, cam in enumerate(job["cameras"]):
        if mode == "no_camera":
            emit(event="error", camera=cam, kind="no_camera", detail=cam)
            return 1
        emit(event="start", camera=cam)
        if mode == "hang_second" and i == 1:
            (out / f"{cam}.part.png").write_bytes(b"half")
            time.sleep(60)
        if (mode == "oom_once" and cam == "CAM-02" and not a.texture_limit) or mode == "oom_always":
            print("Error: System is out of GPU and shared host memory", flush=True)
            emit(event="error", camera=cam, kind="render", detail="render cancelled")
            return 1
        optix_bad = mode in ("optix_bad", "gpu_bad") or (mode == "optix_then_oom" and not a.texture_limit)
        if optix_bad and job["device"] == "OPTIX" and i == (mode == "optix_bad"):
            emit(event="error", camera=cam, kind="render", detail=OPTIX_ERROR)
            return 1
        if mode == "optix_then_oom" and not a.texture_limit:
            emit(event="error", camera=cam, kind="render", detail="Error: System is out of GPU memory")
            return 1
        if mode == "gpu_bad":
            emit(event="error", camera=cam, kind="render", detail="Failed to load CUDA kernel (CUDA_ERROR_X)")
            return 1
        if mode == "crash":
            print("Segmentation fault", flush=True)
            return 11
        size = (job["width"] // 2, job["height"]) if mode == "wrong_size" else (job["width"], job["height"])
        Image.new("RGB", size, (120, 110, 100)).save(out / f"{cam}.png")
        emit(event="done", camera=cam, seconds=1.5, cycles_memory_mb=900)
    return 0


if __name__ == "__main__":
    sys.exit(main())
