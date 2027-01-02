"""GPU 메모리·드라이버 확인 (nvidia-smi). 값은 이 PC 전체 사용량이다 (화면·다른 프로그램 포함)."""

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


def _query(fields: str) -> list[str] | None:
    """첫 번째 NVIDIA GPU의 값. nvidia-smi가 없거나 실패하면 None."""
    exe = shutil.which("nvidia-smi")
    if exe is None:
        return None
    try:
        out = subprocess.run(
            [exe, f"--query-gpu={fields}", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
        return [x.strip() for x in out.splitlines()[0].split(",")]
    except (OSError, subprocess.SubprocessError, IndexError):
        return None


def read_memory() -> GpuMemory | None:
    """첫 번째 NVIDIA GPU의 메모리. 알 수 없으면 None."""
    try:
        used, total = _query("memory.used,memory.total") or ()
        return GpuMemory(int(used), int(total))
    except ValueError:
        return None


def read_driver() -> str | None:
    """NVIDIA 드라이버 버전 (예: 591.44). 알 수 없으면 None."""
    got = _query("driver_version")
    return got[0] if got and got[0][:1].isdigit() else None
