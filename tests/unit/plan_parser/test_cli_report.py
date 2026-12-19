"""`interior3d parse` 명령, 보고서, 레이어 대응표, DWG 변환 (AT-17)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from interior3d.cli import main
from interior3d.common.settings import get_settings, load_settings
from interior3d.common.warnings import Notices
from interior3d.plan_parser import LayerMap, norm_layer, parse_drawing
from interior3d.plan_parser.convert import ConverterMissing, ensure_dxf, find_converter

from .conftest import ROOT, SYN


def test_parse_cli_writes_scene_and_report(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("INTERIOR3D_HOME", str(ROOT))
    get_settings.cache_clear()
    out = tmp_path / "c02.scene.json"
    try:
        code = main(["parse", str(SYN / "dxf" / "c02_two_rooms.dxf"), "--project", "demo", "--out", str(out)])
    finally:
        get_settings.cache_clear()
    assert code == 0
    scene = json.loads(out.read_text(encoding="utf-8"))
    assert scene["project"]["id"] == "demo" and len(scene["rooms"]) == 2
    report = (tmp_path / "c02.report.html").read_text(encoding="utf-8")
    assert "<svg" in report and "회의실" in report and "PLAN-003" in report and "평면 후보 1개" in report
    assert "벽 5" in capsys.readouterr().out


def test_layer_map_normalization() -> None:
    lm = LayerMap.load()
    assert norm_layer("  I-BATH   화장실 ") == "i-bath 화장실"
    assert lm.role_of("I-BATH   화장실") == "sanitary"
    assert lm.role_of("A  WALL") == "wall"
    assert lm.role_of("목공") == "partition"
    assert lm.role_of("DIM") is None and lm.is_known("DIM")
    assert lm.role_of("모르는레이어") is None and not lm.is_known("모르는레이어")
    assert lm.ignores_linetype("partition", "목공", "hidden")
    assert lm.ignores_linetype("wall", "_WAL", "HIDDEN") and not lm.ignores_linetype("wall", "wall", "HIDDEN")
    assert lm.sheet_kind("실측 평면도") == "survey" and lm.sheet_kind("평면도") == "plan"
    assert lm.sheet_kind("입면도 리셉션") == "elevation"


def test_dwg_without_converter_gives_install_hint(tmp_path: Path) -> None:
    dwg = tmp_path / "x.dwg"
    dwg.write_bytes(b"AC1032")
    settings = load_settings(home=ROOT, env={})
    if find_converter(settings):
        pytest.skip("변환기가 설치된 환경")
    with pytest.raises(ConverterMissing, match="설치"):
        ensure_dxf(dwg, settings, Notices())


def test_at17_dwg_same_as_dxf(tmp_path: Path) -> None:
    """AT-17 (변환기가 있을 때만) c01을 DWG로 저장 → 해석 결과가 DXF 해석과 같음."""
    settings = load_settings(home=ROOT, env={})
    conv = find_converter(settings)
    dxf2dwg = shutil.which("dxf2dwg")
    if conv is None or dxf2dwg is None:
        pytest.skip("DWG 변환기(dwg2dxf·dxf2dwg)가 설치되지 않음")
    dwg = tmp_path / "c01_box_room.dwg"
    subprocess.run(
        [dxf2dwg, "-y", "-o", str(dwg), str(SYN / "dxf" / "c01_box_room.dxf")],
        check=True,
        capture_output=True,
    )
    a = parse_drawing([SYN / "dxf" / "c01_box_room.dxf"], settings, project_id="t").scene.to_dict()
    b = parse_drawing([dwg], settings, project_id="t", work_dir=tmp_path / "conv").scene.to_dict()
    for k in ("walls", "openings", "rooms"):
        assert a[k] == b[k]


def test_oda_found_in_windows_default_folder(tmp_path: Path) -> None:
    """설정이 없어도 Windows 기본 설치 위치의 ODA File Converter(가장 새 버전)를 찾음."""
    from interior3d.plan_parser.convert import default_oda

    for ver in ("ODAFileConverter 25.12.0", "ODAFileConverter 26.10.0"):
        exe = tmp_path / "ODA" / ver / "ODAFileConverter.exe"
        exe.parent.mkdir(parents=True)
        exe.write_bytes(b"")
    found = default_oda({"ProgramFiles": str(tmp_path)})
    assert found is not None and "26.10.0" in found
    assert default_oda({}) is None
