"""해석 보고서 HTML: 추출 평면 그림(SVG) + 경고 표 + 평면 후보 목록 + 시트 목록 (01 지시서 3장)."""

from __future__ import annotations

import html
import math
from pathlib import Path
from typing import Any

from interior3d.plan_parser.parser import ParseResult

KIND_KO = {
    "plan": "평면도",
    "ceiling": "천장도",
    "elevation": "입면도",
    "survey": "실측",
    "structure": "구조도",
    "wallpaper": "도배마감",
    "floor_pattern": "패턴도",
    "detail": "상세",
    None: "기타",
}
LEVEL_KO = {"error": "오류", "warn": "경고", "info": "정보"}


def _svg(scene: dict[str, Any], box: tuple[float, float, float, float], width: int = 900) -> str:
    x0, y0, x1, y1 = box
    pad = 600
    x0, y0, x1, y1 = x0 - pad, y0 - pad, x1 + pad, y1 + pad
    w, h = x1 - x0, y1 - y0
    height = int(width * h / w) if w else width

    def pts(poly: list[list[float]]) -> str:
        return " ".join(f"{p[0] - x0:.1f},{y1 - p[1]:.1f}" for p in poly)

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.0f} {h:.0f}" width="{width}" height="{height}" '
        'style="background:#fff;border:1px solid #ccc">'
    ]
    for r in scene["rooms"]:
        parts.append(f'<polygon points="{pts(r["outline"])}" fill="#f3f6fb" stroke="none"/>')
    for wl in scene["walls"]:
        fill = "#222" if wl["kind"] == "wall" else "#555"
        parts.append(f'<polygon points="{pts(wl["outline"])}" fill="{fill}" stroke="#000" stroke-width="4"/>')
    fs = max(w, h) / 60
    for r in scene["rooms"]:
        for z in r.get("ceiling_zones", []):
            parts.append(
                f'<polygon points="{pts(z["outline"])}" fill="none" stroke="#8e24aa" '
                f'stroke-width="{fs / 8:.0f}" stroke-dasharray="{fs / 3:.0f}"/>'
            )
    for b in scene.get("builtins", []):
        parts.append(
            f'<polygon points="{pts(b["outline"])}" fill="#d7ccc8" stroke="#6d4c41" stroke-width="{fs / 8:.0f}"/>'
        )
    for f in scene.get("furniture", []):
        parts.append(
            f'<polygon points="{pts(_rect(f))}" fill="#c8e6c9" stroke="#2e7d32" stroke-width="{fs / 8:.0f}"/>'
        )
        if f.get("label"):
            cx, cy = f["position"][0] - x0, y1 - f["position"][1]
            parts.append(
                f'<text x="{cx:.1f}" y="{cy:.1f}" font-size="{fs * 0.6:.0f}" fill="#2e7d32" text-anchor="middle">'
                f"{html.escape(f['label'])}</text>"
            )
    for lt in scene.get("lights", []):
        cx, cy = lt["position"][0] - x0, y1 - lt["position"][1]
        parts.append(
            f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{fs / 4:.0f}" fill="#fbc02d" stroke="#f57f17"/>'
        )
    for o in scene["openings"]:
        cx, cy = o["center"][0] - x0, y1 - o["center"][1]
        color = "#1565c0" if o["type"] == "door" else "#4fc3f7"
        a = math.radians(o["rotation"])
        dx, dy = math.cos(a) * o["width"] / 2, -math.sin(a) * o["width"] / 2
        parts.append(
            f'<line x1="{cx - dx:.1f}" y1="{cy - dy:.1f}" x2="{cx + dx:.1f}" y2="{cy + dy:.1f}" '
            f'stroke="{color}" stroke-width="{fs / 2:.0f}"/>'
        )
        parts.append(
            f'<text x="{cx:.1f}" y="{cy - fs:.1f}" font-size="{fs * 0.8:.0f}" fill="{color}" text-anchor="middle">'
            f"{html.escape(o['id'])}</text>"
        )
    for r in scene["rooms"]:
        xs = [p[0] for p in r["outline"]]
        ys = [p[1] for p in r["outline"]]
        cx, cy = (min(xs) + max(xs)) / 2 - x0, y1 - (min(ys) + max(ys)) / 2
        area = _area(r["outline"]) / 1e6
        parts.append(
            f'<text x="{cx:.1f}" y="{cy:.1f}" font-size="{fs:.0f}" text-anchor="middle" fill="#333">'
            f"{html.escape(r['name'])} ({html.escape(r['id'])})</text>"
            f'<text x="{cx:.1f}" y="{cy + fs * 1.2:.1f}" font-size="{fs * 0.7:.0f}" text-anchor="middle" fill="#666">'
            f"{area:.2f}㎡</text>"
        )
    for c in scene.get("cameras", []):
        px, py = c["position"][0] - x0, y1 - c["position"][1]
        tx, ty = c["target"][0] - x0, y1 - c["target"][1]
        parts.append(
            f'<line x1="{px:.1f}" y1="{py:.1f}" x2="{tx:.1f}" y2="{ty:.1f}" stroke="#e65100" stroke-width="{fs / 6:.0f}" '
            f'stroke-dasharray="{fs / 2:.0f}"/><circle cx="{px:.1f}" cy="{py:.1f}" r="{fs / 3:.0f}" fill="#e65100"/>'
        )
    parts.append("</svg>")
    return "".join(parts)


def _rect(f: dict[str, Any]) -> list[list[float]]:
    """가구 위치·크기·회전 → 평면 네 꼭짓점."""
    (cx, cy), (sw, sd) = f["position"][:2], f["size"][:2]
    a = math.radians(f.get("rotation", 0))
    c, s = math.cos(a), math.sin(a)
    return [
        [cx + dx * c - dy * s, cy + dx * s + dy * c]
        for dx, dy in ((-sw / 2, -sd / 2), (sw / 2, -sd / 2), (sw / 2, sd / 2), (-sw / 2, sd / 2))
    ]


def _area(poly: list[list[float]]) -> float:
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(poly, poly[1:] + poly[:1], strict=True)) / 2)


def write_report(result: ParseResult, out: Path) -> Path:
    """보고서 HTML을 쓴다."""
    s = result.scene.to_dict()
    box = result.choice.candidate.box if result.choice.candidate else (0, 0, 1000, 1000)
    rows = "".join(
        f"<tr class='{w['level']}'><td>{w['code']}</td><td>{LEVEL_KO[w['level']]}</td>"
        f"<td>{html.escape(w['message_ko'])}</td><td>{html.escape(w.get('ref') or '')}</td></tr>"
        for w in sorted(s["warnings"], key=lambda w: ("error", "warn", "info").index(w["level"]))
    )
    cands = "".join(
        f"<tr><td>{c.number}{' ✔' if result.choice.candidate and c.number == result.choice.candidate.number else ''}</td>"
        f"<td>{(c.box[2] - c.box[0]) / 1000:.1f} × {(c.box[3] - c.box[1]) / 1000:.1f} m</td>"
        f"<td>({c.box[0]:.0f}, {c.box[1]:.0f})</td><td>{c.segment_count}</td></tr>"
        for c in result.choice.candidates
    )
    sheets = "".join(
        f"<tr><td>{html.escape(sh.layout)}</td><td>{KIND_KO.get(sh.kind, sh.kind)}</td><td>{html.escape(sh.title)}</td>"
        f"<td>{len(sh.viewports)}</td><td>{html.escape(', '.join(sorted({f for v in sh.viewports for f in v.frozen})))}</td></tr>"
        for sh in result.sheets
    )
    rooms = "".join(
        f"<tr><td>{r['id']}</td><td>{html.escape(r['name'])}</td><td>{_area(r['outline']) / 1e6:.2f}</td>"
        f"<td>{r['ceiling_height']:.0f} ({r['ceiling_source']})</td>"
        f"<td>{len(r.get('ceiling_zones', []))}</td><td>{html.escape(r['finishes']['floor'])}</td></tr>"
        for r in s["rooms"]
    )
    room_names = {r["id"]: r["name"] for r in s["rooms"]}
    elevs = "".join(
        f"<tr><td>{e['id']}</td><td>{html.escape(e.get('sheet') or '')}</td><td>{html.escape(e.get('face') or '')}</td>"
        f"<td>{html.escape(room_names.get(e.get('room_id'), '-'))}</td><td>{'예' if e.get('matched') else '아니오'}</td>"
        f"<td>{', '.join(e.get('wall_ids', []))}</td><td>{e.get('floor_to_ceiling') or '-'}</td></tr>"
        for e in s.get("elevations", [])
    )
    counts = (
        f"벽 {len(s['walls'])} · 문 {sum(o['type'] == 'door' for o in s['openings'])} · "
        f"창 {sum(o['type'] == 'window' for o in s['openings'])} · 실 {len(s['rooms'])} · 시점 초안 {len(s['cameras'])} · "
        f"가구 {len(s.get('furniture', []))} · 붙박이 {len(s.get('builtins', []))} · 조명 {len(s.get('lights', []))} · "
        f"입면 {len(s.get('elevations', []))}"
    )
    doc = f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><title>도면 해석 보고서 - {html.escape(s["project"]["name"])}</title>
<style>
body{{font-family:sans-serif;margin:24px;color:#222}} table{{border-collapse:collapse;margin:8px 0 24px}}
td,th{{border:1px solid #ccc;padding:4px 8px;font-size:14px;text-align:left}} th{{background:#f5f5f5}}
tr.error td{{background:#ffebee}} tr.warn td{{background:#fff8e1}} .legend span{{margin-right:16px}}
</style></head><body>
<h1>도면 해석 보고서</h1>
<p>파일: {html.escape(", ".join(s["source"]["files"]))} · 해석기 {html.escape(s["source"]["parser_version"])} ·
{html.escape(s["source"]["parsed_at"])}</p>
<p><b>최종 평면:</b> {html.escape(result.choice.reason_ko)} · {counts}</p>
<p class="legend"><span>■ 벽(검정)·가벽(회색)</span><span style="color:#1565c0">━ 문</span>
<span style="color:#4fc3f7">━ 창</span><span style="color:#e65100">● 시점 초안</span>
<span style="color:#2e7d32">□ 가구</span><span style="color:#6d4c41">■ 붙박이</span>
<span style="color:#f57f17">● 조명</span><span style="color:#8e24aa">┅ 우물천장</span></p>
{_svg(s, box)}
<h2>경고 {len(s["warnings"])}건</h2>
<table><tr><th>코드</th><th>수준</th><th>내용</th><th>위치</th></tr>{rows}</table>
<h2>실 {len(s["rooms"])}개</h2>
<table><tr><th>id</th><th>이름</th><th>면적(㎡)</th><th>천장고 mm (출처)</th><th>우물천장</th><th>바닥</th></tr>{rooms}</table>
<h2>입면도 {len(s.get("elevations", []))}장</h2>
<table><tr><th>id</th><th>시트</th><th>면</th><th>실</th><th>뷰포트 짝</th><th>벽</th><th>바닥~천장 mm</th></tr>{elevs}</table>
<h2>평면 후보 {len(result.choice.candidates)}개</h2>
<p>다른 평면을 쓰려면 후보 번호로 다시 해석합니다 (<code>--plan-candidate 번호</code>).</p>
<table><tr><th>번호</th><th>크기</th><th>왼쪽 아래</th><th>벽 선 수</th></tr>{cands}</table>
<h2>시트 {len(result.sheets)}장</h2>
<table><tr><th>배치</th><th>종류</th><th>제목</th><th>뷰포트</th><th>뷰포트에서 끈 레이어</th></tr>{sheets}</table>
</body></html>
"""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(doc, encoding="utf-8")
    return out
