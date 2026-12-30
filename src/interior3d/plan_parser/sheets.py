"""시트 판별 (FR-3), 평면 후보와 최종 평면 선택 (FR-4)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from shapely.geometry import LineString, Point
from shapely.strtree import STRtree

from interior3d.common.warnings import Notices
from interior3d.plan_parser.layer_map import LayerMap
from interior3d.plan_parser.reader import SpaceData, TextRec, ViewportRec

Box = tuple[float, float, float, float]
#: 도면틀 위 구분 이름을 찾는 거리 (FR-3)
TITLE_ABOVE_MM = 1500
#: 도면틀 위 구분 이름은 도면틀 높이의 이 비율까지 (실제 도면 2: 도면틀·뷰포트 위 약 4,800~7,400mm, 틀 높이 11,600~17,500)
TITLE_ABOVE_RATIO = 0.8
#: 시트 묶음을 멀리서 알아보게 적은 큰 구분 이름의 글자 높이
BIG_TITLE_MM = 1000
#: 평면 후보 묶음: 벽 도형끼리 이 거리 안이면 같은 평면
CLUSTER_GAP_MM = 1500
MIN_CANDIDATE_SEGMENTS = 8
MIN_CANDIDATE_SIZE_MM = 1500


@dataclass
class Sheet:
    """배치 공간 시트 (도면틀 하나)."""

    layout: str
    frame: Box
    kind: str | None
    title: str
    viewports: list[ViewportRec] = field(default_factory=list)
    texts: list[TextRec] = field(default_factory=list)
    #: 도면틀 + 도면틀 바로 밖에 붙은 뷰포트까지 (입면 시트는 평면 뷰포트를 도면틀 밖에 두기도 함)
    extent: Box | None = None
    #: 시트 제목의 실 이름 (도면틀 위 구분 이름이 시트 종류가 아닐 때, 또는 `입면도 리셉션`의 `리셉션`)
    room_name: str = ""

    def largest_viewport(self) -> ViewportRec | None:
        """종이 위 면적이 가장 큰 뷰포트."""
        return max(self.viewports, key=lambda v: v.width * v.height, default=None)

    def contains(self, p: tuple[float, float]) -> bool:
        """종이 위 점이 시트(확장 범위) 안인가."""
        return _inside(p, self.extent or self.frame)


@dataclass
class Candidate:
    """모형 공간의 평면 후보 (벽 도형 덩어리)."""

    number: int
    box: Box
    segment_count: int

    @property
    def area(self) -> float:
        return (self.box[2] - self.box[0]) * (self.box[3] - self.box[1])


def _inside(p: tuple[float, float], b: Box, margin: float = 0) -> bool:
    return b[0] - margin <= p[0] <= b[2] + margin and b[1] - margin <= p[1] <= b[3] + margin


def _box_dist(a: Box, b: Box) -> float:
    dx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
    dy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
    return (dx * dx + dy * dy) ** 0.5


def _vp_box(v: ViewportRec) -> Box:
    return (
        v.center[0] - v.width / 2,
        v.center[1] - v.height / 2,
        v.center[0] + v.width / 2,
        v.center[1] + v.height / 2,
    )


_NAME_STRIP = re.compile(r"[\s~\-_:()\[\]]+")


def _room_name_from(text: str, layer_map: LayerMap) -> str:
    """`입면도 리셉션` → `리셉션`, `거실화장실 입면도` → `거실화장실`. 시트 종류 낱말을 뺀 나머지."""
    t = text
    for titles in layer_map.sheet_titles.values():
        for title in titles:
            if (
                " " not in title.strip()
            ):  # `화장실 입면도` 같은 여러 낱말 제목은 지우지 않음 (`거실화장실 입면도`)
                t = t.replace(title, " ")
    t = _NAME_STRIP.sub(" ", t).strip()
    return t if 1 <= len(t) <= 20 and not re.fullmatch(r"[\d\s.]+", t) else ""


def find_sheets(layout: SpaceData, layer_map: LayerMap) -> list[Sheet]:
    """배치 공간 하나에서 도면틀마다 시트를 만든다."""
    frames: list[Box] = []
    for ins in layout.inserts:
        if ins.role == "sheet_frame" and ins.bbox and not ins.in_block:
            frames.append(ins.bbox)
    for poly in layout.polys:
        if poly.role == "sheet_frame" and not poly.in_block and not poly.hatch:
            xs, ys = [p[0] for p in poly.points], [p[1] for p in poly.points]
            frames.append((min(xs), min(ys), max(xs), max(ys)))
    # 도면틀 안의 안쪽 선(블록 안 사각형)은 이미 블록 외곽에 포함. 서로 거의 같은 틀은 하나로
    uniq: list[Box] = []
    for f in sorted(frames, key=lambda b: -(b[2] - b[0]) * (b[3] - b[1])):
        if not any(_inside((f[0], f[1]), u, 1) and _inside((f[2], f[3]), u, 1) for u in uniq):
            uniq.append(f)
    # 뷰포트 → 도면틀: 안에 있으면 그 틀, 밖이면 가장 가까운 틀 (틀 높이의 절반 이내)
    vps_of: dict[int, list[ViewportRec]] = {i: [] for i in range(len(uniq))}
    for v in layout.viewports:
        inside = [i for i, f in enumerate(uniq) if _inside(v.center, f)]
        if inside:
            vps_of[min(inside, key=lambda i: (uniq[i][2] - uniq[i][0]) * (uniq[i][3] - uniq[i][1]))].append(v)
            continue
        near = [(_box_dist(_vp_box(v), f), i) for i, f in enumerate(uniq)]
        near = [(d, i) for d, i in near if d <= 0.5 * (uniq[i][3] - uniq[i][1])]
        if near:
            vps_of[min(near)[1]].append(v)
    exts = []
    for i, f in enumerate(uniq):
        vps = vps_of[i]
        exts.append(
            (
                min([f[0], *(_vp_box(v)[0] for v in vps)]),
                min([f[1], *(_vp_box(v)[1] for v in vps)]),
                max([f[2], *(_vp_box(v)[2] for v in vps)]),
                max([f[3], *(_vp_box(v)[3] for v in vps)]),
            )
        )
    sheets = []
    for i, f in enumerate(uniq):
        vps = vps_of[i]
        ext = exts[i]
        reach = max(TITLE_ABOVE_MM, TITLE_ABOVE_RATIO * (f[3] - f[1]))
        inside = [t for t in layout.texts if _inside(t.pos, f)]
        above = [
            t
            for t in layout.texts
            if f[0] - 0.1 * (f[2] - f[0]) <= t.pos[0] <= f[2]
            and ext[3] < t.pos[1] <= ext[3] + reach
            and not any(_inside(t.pos, o) for j, o in enumerate(exts) if j != i)
        ]
        if not any(not layer_map.sheet_kind(t.text) and t.height >= BIG_TITLE_MM for t in above):
            # 큰 구분 이름은 더 위에 있기도 함 (실제 도면 2 `세탁실`: 틀 높이만큼 위)
            above += [
                t
                for t in layout.texts
                if t.height >= BIG_TITLE_MM
                and f[0] <= t.pos[0] <= f[2]
                and ext[3] + reach < t.pos[1] <= ext[3] + 1.1 * (f[3] - f[1])
                and not any(_inside(t.pos, o) for j, o in enumerate(exts) if j != i)
            ]
        above.sort(key=lambda t: (-t.height, t.pos[1]))
        kind, title = None, ""
        for group in (above, sorted(inside, key=lambda t: -t.height)):
            for t in group:
                k = layer_map.sheet_kind(t.text)
                if k:
                    kind, title = k, t.text
                    break
            if kind:
                break
        room_name = ""
        big_above = [t for t in above if t.height >= 0.5 * above[0].height] if above else []
        for t in big_above:
            if not layer_map.sheet_kind(t.text):
                room_name = _room_name_from(t.text, layer_map)
                if room_name:
                    break
        if not room_name and title:
            room_name = _room_name_from(title, layer_map)
        sheets.append(Sheet(layout.name, f, kind, title, vps, inside + above, ext, room_name))
    sheets.sort(key=lambda s: (s.layout, -s.frame[3], s.frame[0]))
    return sheets


def plan_candidates(model: SpaceData) -> list[Candidate]:
    """벽 레이어 도형이 모인 덩어리 = 평면 후보. 왼쪽부터 번호 1, 2, …"""
    segs = [s for s in model.segments if s.role in ("wall", "partition")]
    if not segs:
        return []
    geoms = [LineString([s.a, s.b]) if s.length > 0 else Point(s.a) for s in segs]
    tree = STRtree(geoms)
    parent = list(range(len(geoms)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, g in enumerate(geoms):
        for j in tree.query(g.buffer(CLUSTER_GAP_MM)):
            if j != i and g.distance(geoms[j]) <= CLUSTER_GAP_MM:
                a, b = find(i), find(int(j))
                if a != b:
                    parent[a] = b
    groups: dict[int, list[int]] = {}
    for i in range(len(geoms)):
        groups.setdefault(find(i), []).append(i)
    boxes = []
    for idx in groups.values():
        xs = [c for i in idx for c in (segs[i].a[0], segs[i].b[0])]
        ys = [c for i in idx for c in (segs[i].a[1], segs[i].b[1])]
        b = (min(xs), min(ys), max(xs), max(ys))
        if (
            len(idx) >= MIN_CANDIDATE_SEGMENTS
            and b[2] - b[0] >= MIN_CANDIDATE_SIZE_MM
            and b[3] - b[1] >= MIN_CANDIDATE_SIZE_MM
        ):
            boxes.append((b, len(idx)))
    boxes.sort(key=lambda x: (round(x[0][0]), round(x[0][1])))
    return [Candidate(i + 1, b, n) for i, (b, n) in enumerate(boxes)]


def _overlap(a: Box, b: Box) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


@dataclass
class PlanChoice:
    """최종 평면 선택 결과."""

    candidate: Candidate | None
    candidates: list[Candidate]
    plan_sheet: Sheet | None
    viewport: ViewportRec | None
    reason_ko: str


def select_plan(
    candidates: list[Candidate], sheets: list[Sheet], notices: Notices, override: int | None = None
) -> PlanChoice:
    """평면도 시트의 가장 큰 뷰포트가 가리키는 후보를 고른다. 없으면 가장 큰 후보 + PLAN-080."""
    plan_sheets = [s for s in sheets if s.kind == "plan" and s.viewports]
    best_vp, best_sheet = None, None
    for s in plan_sheets:
        vp = s.largest_viewport()
        if vp and (best_vp is None or vp.width * vp.height > best_vp.width * best_vp.height):
            best_vp, best_sheet = vp, s
    if override is not None:
        chosen = next((c for c in candidates if c.number == override), None)
        if chosen is None:
            raise ValueError(f"평면 후보 {override}번이 없습니다 (후보 {len(candidates)}개).")
        return PlanChoice(chosen, candidates, best_sheet, best_vp, f"사람이 고른 후보 {override}번")
    if best_vp is not None and candidates:
        view = best_vp.model_box()
        scored = [(_overlap(view, c.box), c) for c in candidates]
        score, chosen = max(scored, key=lambda x: x[0])
        if score > 0:
            return PlanChoice(
                chosen,
                candidates,
                best_sheet,
                best_vp,
                f"평면도 시트 '{best_sheet.title}'의 뷰포트가 가리키는 평면",
            )
    if not candidates:
        return PlanChoice(None, [], best_sheet, best_vp, "평면 후보 없음")
    chosen = max(candidates, key=lambda c: c.area)
    why = "평면도 시트가 없어" if best_vp is None else "평면도 시트의 뷰포트가 평면 후보와 겹치지 않아"
    notices.add(
        "PLAN-080",
        "warn",
        f"{why} 최종 평면을 정하지 못했습니다. 가장 큰 평면(후보 {chosen.number}번)을 사용했습니다. "
        "다른 평면이면 보고서의 후보 번호로 다시 해석하세요.",
    )
    return PlanChoice(chosen, candidates, None, None, "가장 큰 평면 후보")
