"""DWG → DXF 변환 (FR-1). ODA File Converter 또는 LibreDWG `dwg2dxf`를 별도 프로세스로 부른다."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from interior3d.common.settings import Settings
from interior3d.common.warnings import Notices

log = logging.getLogger(__name__)

INSTALL_KO = {
    "oda": (
        "ODA File Converter를 설치해 주세요. 기본 위치(C:\\Program Files\\ODA)가 아닌 곳에 설치했다면 "
        "설정 [paths] oda_converter에 실행 파일 경로를 적어 주세요."
    ),
    "libredwg": "LibreDWG dwg2dxf를 설치하고(tools/setup_libredwg.sh) 설정 [paths] libredwg_dwg2dxf에 경로를 적어 주세요.",
}


class ConverterMissing(RuntimeError):
    """DWG 변환기가 없음."""


def default_oda(env: dict[str, str] | None = None) -> str | None:
    """Windows 기본 설치 위치의 ODAFileConverter.exe (가장 새 버전). 없으면 None."""
    root = (os.environ if env is None else env).get("ProgramFiles")
    if not root:
        return None
    found = sorted(Path(root).glob("ODA/ODAFileConverter*/ODAFileConverter.exe"))
    return str(found[-1]) if found else None


def find_converter(settings: Settings) -> tuple[str, Path] | None:
    """설정의 변환기 (종류, 실행 파일). 설정 경로 > PATH > Windows 기본 설치 위치. 없으면 None."""
    kind = (settings.get("paths", "dwg_converter") or "oda").lower()
    if kind == "libredwg":
        path = settings.get("paths", "libredwg_dwg2dxf") or shutil.which("dwg2dxf")
    else:
        path = settings.get("paths", "oda_converter") or shutil.which("ODAFileConverter") or default_oda()
    return (kind, Path(path)) if path and Path(path).exists() else None


def ensure_dxf(path: Path, settings: Settings, notices: Notices, work_dir: Path | None = None) -> Path:
    """DXF면 그대로, DWG면 변환한 DXF 경로를 돌려준다."""
    path = Path(path)
    if path.suffix.lower() == ".dxf":
        return path
    if path.suffix.lower() != ".dwg":
        raise ValueError(f"DWG 또는 DXF 파일이 아닙니다: {path.name}")
    conv = find_converter(settings)
    if conv is None:
        kind = (settings.get("paths", "dwg_converter") or "oda").lower()
        raise ConverterMissing(f"DWG 변환기를 찾을 수 없습니다. {INSTALL_KO.get(kind, INSTALL_KO['oda'])}")
    kind, exe = conv
    out_dir = Path(work_dir or tempfile.mkdtemp(prefix="interior3d-dxf-"))
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / (path.stem + ".dxf")
    if kind == "libredwg":
        cmd = [str(exe), "-y", "-o", str(out), str(path)]
    else:  # ODA: 입력 폴더, 출력 폴더, 버전, 형식, 하위 폴더, 검사, 필터
        src_dir = Path(tempfile.mkdtemp(prefix="interior3d-dwg-"))
        shutil.copy2(path, src_dir / path.name)
        cmd = [str(exe), str(src_dir), str(out_dir), "ACAD2018", "DXF", "0", "1", path.name]
    log.info("DWG 변환: %s", " ".join(cmd[:1]))
    proc = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600, check=False
    )
    if not out.is_file():
        raise RuntimeError(f"DWG 변환에 실패했습니다 ({kind}): {proc.stderr.strip()[:300]}")
    stderr = (proc.stderr or "").strip()
    if stderr:
        notices.add(
            "PLAN-090", "info", f"DWG 변환 중 경고가 있었습니다: {stderr.splitlines()[0][:200]}", path.name
        )
    return out
