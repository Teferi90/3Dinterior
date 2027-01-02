"""`interior3d render` 명령 (⑤)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from interior3d.common.settings import get_settings
from interior3d.render_cloud.local import LocalRenderer
from interior3d.scene_builder import bundle as bundles

RUNPOD_LATER = (
    "클라우드(RunPod) 렌더는 아직 만들지 않았습니다. 이 PC의 GPU로 렌더하려면 --target local을 쓰세요."
)


def _progress(e: dict[str, Any]) -> None:
    if e["event"] == "device" and e["names"]:
        kind = f" ({e['type']})" if e.get("type") not in (None, "CPU") else ""
        print(f"장치: {', '.join(e['names'])}{kind}", flush=True)
    elif e["event"] == "start":
        print(f"{e['camera']} 렌더 중...", flush=True)
    elif e["event"] == "done":
        print(f"{e['camera']} 완료 ({e['seconds']:.0f}초)", flush=True)


def _render(a: argparse.Namespace) -> int:
    settings = get_settings()
    folder = Path(a.bundle_dir)
    if (a.target or settings.get("render", "target", "local")) != "local":
        print(RUNPOD_LATER)
        return 1
    cams = None if a.cameras in (None, "all") else [c.strip() for c in a.cameras.split(",") if c.strip()]
    if a.estimate:
        job_file = folder / bundles.JOB
        if not job_file.is_file():
            print(f"렌더 묶음이 아닙니다: {folder}")
            return 1
        n = len(cams or json.loads(job_file.read_text(encoding="utf-8"))["cameras"])
        print(f"이 PC에서 {n}장 렌더: 비용 $0")
        return 0
    out = Path(a.out) if a.out else folder.resolve().parent.parent / "renders" / folder.resolve().name
    renderer = LocalRenderer(settings, on_event=_progress)
    try:
        res = renderer.render(
            folder, out, cams, samples=a.samples, width=a.width, height=a.height, device=a.device
        )
    except KeyboardInterrupt:
        print("렌더를 취소했습니다.")
        return 130
    for n in res.notices:
        if n.message_ko != res.error_ko:
            print(f"[{n.code}] {n.message_ko}")
    if res.driver:
        print(f"드라이버: {res.driver}")
    if res.gpu_memory:
        m = res.gpu_memory
        print(f"GPU 메모리: 최대 {m['peak']}MB / {m['total']}MB (렌더 전 {m['before']}MB)")
    if res.error_ko:
        print(res.error_ko)
    print(f"결과: {out}")
    return 0 if res.status == "done" else 1


def register(sub: argparse._SubParsersAction) -> None:
    """`render` 하위 명령을 붙인다."""
    p = sub.add_parser("render", help="렌더 묶음 → 투시도 PNG (⑤, 이 PC의 GPU)")
    p.add_argument("bundle_dir", help="렌더 묶음 폴더 (interior3d assemble --bundle 결과)")
    p.add_argument(
        "--cameras", help="CAM-01,CAM-02 처럼 (기본: 전부). 가구 번호(F-010)를 쓰면 그 가구를 앞에서 본 그림"
    )
    p.add_argument("--target", choices=("local", "runpod"), help="기본: 설정 render.target")
    p.add_argument("--estimate", action="store_true", help="렌더하지 않고 예상 비용만")
    p.add_argument("--out", help="PNG를 쓸 폴더 (기본: 묶음 옆 renders/rev-NNNN)")
    p.add_argument("--samples", type=int, help="샘플 수 (시험용, 기본: 장면 명세)")
    p.add_argument("--width", type=int, help="이미지 폭 px (시험용)")
    p.add_argument("--height", type=int, help="이미지 높이 px (시험용)")
    p.add_argument("--device", choices=("OPTIX", "CUDA", "CPU"), help="기본 OPTIX. CPU는 시험용 (매우 느림)")
    p.set_defaults(func=_render)
