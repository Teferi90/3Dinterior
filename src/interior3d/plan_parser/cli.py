"""`interior3d parse` 명령: 도면 → 장면 명세 JSON + 해석 보고서."""

from __future__ import annotations

import argparse
from pathlib import Path

from interior3d.common.scene_model import load_scene, save_scene
from interior3d.common.settings import get_settings
from interior3d.plan_parser.parser import parse_drawing
from interior3d.plan_parser.report import write_report


def _run(a: argparse.Namespace) -> int:
    paths = [Path(p) for p in a.files]
    result = parse_drawing(
        paths,
        get_settings(),
        project_id=a.project,
        project_name=a.name,
        plan_candidate=a.plan_candidate,
        previous=load_scene(Path(a.reapply_from)).to_dict() if a.reapply_from else None,
    )
    s = result.scene.to_dict()
    out = Path(a.out) if a.out else paths[0].with_suffix(".scene.json")
    save_scene(result.scene, out)
    report = Path(a.report) if a.report else out.with_name(out.stem.replace(".scene", "") + ".report.html")
    write_report(result, report)
    errors = [w for w in s["warnings"] if w["level"] == "error"]
    print(
        f"벽 {len(s['walls'])}, 문 {sum(o['type'] == 'door' for o in s['openings'])}, "
        f"창 {sum(o['type'] == 'window' for o in s['openings'])}, 실 {len(s['rooms'])} "
        f"(경고 {len(s['warnings'])}건, 오류 {len(errors)}건)"
    )
    if result.reapplied:
        print(f"이전 장면에서 이어 받음: {len(result.reapplied)}건")
    print(f"장면 명세: {out}")
    print(f"보고서: {report}")
    return 1 if errors else 0


def register(sub: argparse._SubParsersAction) -> None:
    """`parse` 하위 명령을 붙인다."""
    p = sub.add_parser("parse", help="도면(DWG/DXF) 해석 → 장면 명세 + 보고서 (①)")
    p.add_argument("files", nargs="+", help="DWG 또는 DXF 파일")
    p.add_argument("--project", default="parsed", help="프로젝트 id (영문 소문자·숫자·하이픈)")
    p.add_argument("--name", help="프로젝트 이름 (기본: 파일 이름)")
    p.add_argument("--plan-candidate", type=int, help="최종 평면 후보 번호 (보고서의 후보 목록)")
    p.add_argument("--reapply-from", help="이전 장면 명세 JSON (마감·가구 코드·시점을 이어 받음)")
    p.add_argument("--out", help="장면 명세 JSON 경로 (기본: <도면>.scene.json)")
    p.add_argument("--report", help="보고서 HTML 경로 (기본: 장면 명세 옆)")
    p.set_defaults(func=_run)
