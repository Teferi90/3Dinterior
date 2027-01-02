"""GPU 메모리 확인 (nvidia-smi). 값은 이 PC 전체 사용량이다 (화면·다른 프로그램 포함)."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class GpuMemory:
    """GPU 메모리 (MB)."""

    used_mb: int
    total_mb: int

    @property
    def free_mb(self) -> int:
        """남은 메모리."""
        return self.total_mb - self.used_mb


def read_memory() -> GpuMemory | None:
    """첫 번째 NVIDIA GPU의 메모리. nvidia-smi가 없거나 실패하면 None."""
    exe = shutil.which("nvidia-smi")
    if exe is None:
        return None
    try:
        out = subprocess.run(
            [exe, "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
        used, total = out.splitlines()[0].split(",")
        return GpuMemory(int(used), int(total))
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None
