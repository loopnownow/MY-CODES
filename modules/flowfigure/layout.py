# -*- coding: utf-8 -*-
"""canonical spec v3 -> geometry（单一版式；英寸坐标，box id 稳定）。

顺序：screened -> inclusion/exclusion（右侧）-> included（可选）-> presplit 臂 ->
downsample -> cohorts（与臂同数同 n 且无降采样的臂不重复画队列）-> external（虚线
挂到方法行首格/训练队列）-> pipeline steps（横排，超宽折行）-> 结束（不再画 analyzed）。

新默认 A（study workflow，t3377u）：canonical 带 analysis_under_training 时，在
Training Cohort 正下方竖排分析框（框间竖直直线箭头）；有 children 的步骤在其下一行
横排等高子框，父 -> 子经正交总线箭头。validation_arrow 从 Test Cohort 画到评估框：
默认 / route=elbow 为水平-垂直直角折线；route=straight 只在两端对齐时合法，否则报错。
所有 connector（arrow / line / dashed）只允许水平或垂直段；几何层与渲染层都会
fail-closed 检查斜线和穿框。分析步骤存在时不叠加 pipeline 横排方法行。

筛选列（inclusion/exclusion）画在右侧，但它同样会推进竖直游标：有筛选列、无 included/arms
时，队列行排在 exclusion 框**下方**，不再与 criteria 框同排相压。
``build`` 收尾做框体重叠自检（fail-closed）：任意两框重叠超过 ``OVERLAP_TOL_IN`` 即抛
:class:`OverlapError`，调用方不得落盘。

geometry::

    {
      "layout": <来源标记>, "page_in": [w, h], "page_cm": [w_cm, h_cm],
      "scale_x": float,
      "boxes": [{"id", "x", "y", "w", "h", "lines", "fs", "align", "manual"}],
      "labels": [{"id", "text", "x", "y", "fs", "align"}],
      "edges": [{"id", "kind": "arrow" | "line" | "dashed", "a": [x, y], "b": [x, y]}],
      "warnings": [str]
    }

``overrides.text[boxId]`` 优先作为框内文字（按框宽重排，box.manual=True）。
页宽：目标 16 cm；内容更窄时横向铺满，内容更宽时按内容扩；超过 17.2 cm 仅 warning。
"""
from __future__ import annotations

import re
import textwrap

from matplotlib import font_manager
from matplotlib.font_manager import FontProperties
from matplotlib.textpath import TextPath

from modules.flowfigure import spec as spec_mod

# -- CONFIG -------------------------------------------------------------------
FS = spec_mod.DEFAULT_FONT_SIZE_PT
FS_SIDE = FS - 0.3
TEXT_WIDTH = 30
COL_GAP = 0.34
COHORT_GAP = 0.22
ROW_GAP = 0.20
STEP_GAP = 0.22
ANALYSIS_GAP = 0.34  # 分析框竖排间距（留箭头）
CHILD_GAP = 0.22  # Nomogram 子框横排间距
CHILD_DROP = 0.40  # 父框底 -> 子框顶
STEM_MIN = 0.70
OVERLAP_TOL_IN = 1e-3  # 0.025 mm：真重叠才算冲突，贴边不算
ORTHO_TOL_IN = 1e-6
PAGE_TARGET_IN = spec_mod.TARGET_WIDTH_CM / spec_mod.CM_PER_INCH
PAGE_MAX_CM = spec_mod.MAX_WIDTH_CM
PAGE_MARGIN_IN = spec_mod.MARGIN_IN
CHAIN_MAX_IN = PAGE_TARGET_IN - 2 * PAGE_MARGIN_IN
ANALYSIS_TEXT_WIDTH = 52

_N_EQ = re.compile(r"\bn\s*=\s*(\d+)\b", re.I)


class OverlapError(ValueError):
    """框体重叠：几何层 fail-closed，调用方不得落盘。"""


class EdgeGeometryError(ValueError):
    """Connector 斜线/穿框：几何层或渲染层 fail-closed，调用方不得落盘。"""


def box_overlaps(boxes: list[dict], tol: float = OVERLAP_TOL_IN) -> list[tuple[str, str, float]]:
    """两两相交的框体：``(id_a, id_b, 重叠面积 in²)``，按面积从大到小。"""
    found: list[tuple[str, str, float]] = []
    for index, left in enumerate(boxes):
        for right in boxes[index + 1:]:
            width = min(left["x"] + left["w"], right["x"] + right["w"]) - max(
                left["x"], right["x"],
            )
            height = min(left["y"] + left["h"], right["y"] + right["h"]) - max(
                left["y"], right["y"],
            )
            if width > tol and height > tol:
                found.append((str(left["id"]), str(right["id"]), width * height))
    found.sort(key=lambda item: -item[2])
    return found


def assert_no_overlap(boxes: list[dict], context: str = "",
                      tol: float = OVERLAP_TOL_IN) -> None:
    """重叠即抛 :class:`OverlapError`（最多列出三对，带面积）。"""
    hits = box_overlaps(boxes, tol)
    if not hits:
        return
    detail = "; ".join(f"{a} x {b} = {area:.3f} in^2" for a, b, area in hits[:3])
    where = f"{context}: " if context else ""
    raise OverlapError(
        f"{where}box overlap: {detail} ({len(hits)} pair(s)). "
        "Fix the spec/layout; do not ship overlapping boxes."
    )


def _font() -> str:
    for name in ("Arial", "Calibri", "Helvetica", "DejaVu Sans"):
        try:
            path = font_manager.findfont(name, fallback_to_default=False)
            if not path:
                continue
            if name != "DejaVu Sans" and "DejaVuSans" in path.replace("\\", "/"):
                continue
            return name
        except Exception:
            continue
    return "DejaVu Sans"


FONT = _font()


def _wrap(text: str, width: int = TEXT_WIDTH) -> str:
    text = " ".join((text or "").split())
    return textwrap.fill(text, width=width, break_long_words=False)


def _line_w(line: str, fs: float) -> float:
    fp = FontProperties(family=FONT, size=fs)
    tp = TextPath((0, 0), line or " ", size=fs, prop=fp)
    return max(0.06, tp.get_extents().width / 72.0)


def _box_wh(text: str, fs: float = FS, pad_x: float = 0.36, pad_y: float = 0.12,
            min_w: float = 1.2, max_w: float = 6.2) -> tuple[float, float]:
    lines = (text or " ").split("\n")
    w = min(max_w, max(min_w, max(_line_w(line, fs) for line in lines) + pad_x))
    h = max(0.36, 2 * pad_y + (fs / 72.0) * 1.42 * len(lines))
    return w, h


def _lines(text: str) -> list[str]:
    return str(text or "").split("\n")


def _wrap_block(text: str, width: int = TEXT_WIDTH) -> str:
    """保留显式换行，逐行 wrap（用于含 n= 多行的节点文字）。"""
    out: list[str] = []
    for raw in str(text or "").split("\n"):
        line = " ".join(raw.split())
        if not line:
            out.append("")
            continue
        out.extend(textwrap.fill(line, width=width, break_long_words=False).split("\n"))
    return "\n".join(out)


def _override_text(canonical: dict, box_id: str) -> str | None:
    overrides = canonical.get("overrides") if isinstance(canonical.get("overrides"), dict) else {}
    text_map = overrides.get("text") if isinstance(overrides.get("text"), dict) else {}
    if box_id not in text_map:
        return None
    value = text_map[box_id]
    return None if value is None else str(value)


def node_text(node: dict) -> str:
    """臂/队列/外验统一记法：label / n=N / PP n=… · non-PP n=…。"""
    lines = []
    label = str(node.get("text") or node.get("label") or "").strip()
    if label:
        lines.extend(_wrap(label).split("\n"))
    n = spec_mod.parse_n(node.get("n"))
    pp = spec_mod.parse_n(node.get("pp"))
    non_pp = spec_mod.parse_n(node.get("non_pp"))
    if n is not None:
        lines.append(f"n={n}")
    if pp is not None and non_pp is not None:
        lines.append(f"PP n={pp} · non-PP n={non_pp}")
    return "\n".join(lines)


def downsample_text(entry: dict) -> str:
    lines = []
    reason = str(entry.get("reason") or "").strip()
    if reason:
        lines.extend(_wrap(reason).split("\n"))
    n = spec_mod.parse_n(entry.get("n"))
    if n is not None:
        lines.append(f"n={n}")
    if not lines:
        lines = [f"n={n}" if n is not None else "Downsample"]
    return "\n".join(lines)


def exclusion_block(criteria: dict) -> str:
    items = criteria.get("exclusion") or []
    if not items:
        return ""
    values = [spec_mod.parse_n(item.get("n")) for item in items]
    title = "Exclusion criteria"
    if values and all(value is not None for value in values):
        title += f" (n={sum(values)})"
    lines = [title]
    for indexed, (item, value) in enumerate(zip(items, values), 1):
        reason = str(item.get("reason") or "").strip()
        if value is None:
            value = spec_mod.parse_n(reason)
        text = f"{reason} (n={value})" if value is not None else reason
        lines.append(_wrap(f"{indexed}. {text}", 36))
    return "\n".join(lines)


def inclusion_block(criteria: dict) -> str:
    items = [str(item).strip() for item in (criteria.get("inclusion") or []) if str(item).strip()]
    if not items:
        return ""
    lines = ["Inclusion criteria"]
    for indexed, item in enumerate(items, 1):
        lines.append(_wrap(f"{indexed}. {item}", 36))
    return "\n".join(lines)


# -- geometry recorder --------------------------------------------------------
class _Geo:
    def __init__(self) -> None:
        self.boxes: list[dict] = []
        self.labels: list[dict] = []
        self.edges: list[dict] = []
        self.warnings: list[str] = []

    def box(self, x, y, w, h, text, box_id: str, fs: float = FS,
            align: str = "center", manual: bool = False) -> dict:
        item = {
            "id": box_id, "x": float(x), "y": float(y),
            "w": float(w), "h": float(h), "lines": _lines(text),
            "fs": float(fs), "align": align, "manual": bool(manual),
        }
        self.boxes.append(item)
        return item

    def label(self, x, y, text, label_id: str, fs: float = FS,
              align: str = "left") -> dict:
        item = {
            "id": label_id, "text": str(text), "x": float(x), "y": float(y),
            "fs": float(fs), "align": align,
        }
        self.labels.append(item)
        return item

    def arrow(self, a, b) -> None:
        self.edges.append({"id": f"e-{len(self.edges)}", "kind": "arrow",
                           "a": [float(a[0]), float(a[1])], "b": [float(b[0]), float(b[1])]})

    def line(self, a, b) -> None:
        self.edges.append({"id": f"e-{len(self.edges)}", "kind": "line",
                           "a": [float(a[0]), float(a[1])], "b": [float(b[0]), float(b[1])]})

    def dashed(self, a, b) -> None:
        self.edges.append({"id": f"e-{len(self.edges)}", "kind": "dashed",
                           "a": [float(a[0]), float(a[1])], "b": [float(b[0]), float(b[1])]})

    def _bounds(self) -> tuple[float, float, float, float]:
        if not self.boxes:
            raise ValueError("no boxes to draw")
        xs0 = min(box["x"] for box in self.boxes)
        ys0 = min(box["y"] for box in self.boxes)
        xs1 = max(box["x"] + box["w"] for box in self.boxes)
        ys1 = max(box["y"] + box["h"] for box in self.boxes)
        for label in self.labels:
            width = max((_line_w(line, label["fs"]) for line in str(label["text"]).split("\n")),
                        default=0.0)
            height = (label["fs"] / 72.0) * 1.4 * len(str(label["text"]).split("\n"))
            xs0 = min(xs0, label["x"])
            xs1 = max(xs1, label["x"] + width)
            ys0 = min(ys0, label["y"])
            ys1 = max(ys1, label["y"] + height)
        for edge in self.edges:
            xs0 = min(xs0, edge["a"][0], edge["b"][0])
            ys0 = min(ys0, edge["a"][1], edge["b"][1])
            xs1 = max(xs1, edge["a"][0], edge["b"][0])
            ys1 = max(ys1, edge["a"][1], edge["b"][1])
        return xs0, ys0, xs1, ys1

    def fit_page(self) -> tuple[float, float, float]:
        x0, y0, x1, y1 = self._bounds()
        margin = PAGE_MARGIN_IN
        content_w = max(1e-6, x1 - x0)
        content_h = max(1e-6, y1 - y0)
        page_w = max(PAGE_TARGET_IN, content_w + 2 * margin)
        scale = 1.0
        if page_w <= PAGE_TARGET_IN + 1e-9:
            page_w = PAGE_TARGET_IN
            scale = (PAGE_TARGET_IN - 2 * margin) / content_w
        actual_cm = page_w * spec_mod.CM_PER_INCH
        if actual_cm > PAGE_MAX_CM + 1e-9:
            self.warnings.append(
                f"page width {actual_cm:.1f} cm exceeds MAX_WIDTH_CM {PAGE_MAX_CM:.1f} cm; "
                "drawn at content width"
            )
        page_h = content_h + 2 * margin

        def tx(value: float) -> float:
            return margin + (value - x0) * scale

        def ty(value: float) -> float:
            return margin + (value - y0)

        for box in self.boxes:
            box["x"] = tx(box["x"])
            box["y"] = ty(box["y"])
            box["w"] = box["w"] * scale
        for label in self.labels:
            label["x"] = tx(label["x"])
            label["y"] = ty(label["y"])
        for edge in self.edges:
            edge["a"] = [tx(edge["a"][0]), ty(edge["a"][1])]
            edge["b"] = [tx(edge["b"][0]), ty(edge["b"][1])]
        return page_w, page_h, scale

    def finish(self, layout: str) -> dict:
        page_w, page_h, scale = self.fit_page()
        assert_no_overlap(self.boxes, str(layout or ""))
        assert_orthogonal_edges(self.edges)
        assert_edges_clear_of_boxes(self.edges, self.boxes)
        return {
            "layout": layout,
            "page_in": [page_w, page_h],
            "page_cm": [page_w * spec_mod.CM_PER_INCH, page_h * spec_mod.CM_PER_INCH],
            "scale_x": scale,
            "boxes": self.boxes,
            "labels": self.labels,
            "edges": self.edges,
            "warnings": self.warnings,
        }


def _cx(box: dict) -> float:
    return box["x"] + box["w"] / 2


def _right(box: dict) -> float:
    return box["x"] + box["w"]


def _bottom(box: dict) -> float:
    return box["y"] + box["h"]


def _box_text(canonical: dict, box_id: str, default: str, fs: float,
              max_w: float, width: int = TEXT_WIDTH) -> tuple[str, float, float, bool]:
    """取 override.text 或默认文本，按框宽重排；返回 (text, w, h, manual)。"""
    override = _override_text(canonical, box_id)
    manual = override is not None
    text = override if manual else default
    wrapped = _wrap_block(text, width)
    w, h = _box_wh(wrapped, fs, max_w=max_w)
    return wrapped, w, h, manual


def _same_count(arm: dict, cohort: dict) -> bool:
    """无降采样臂与队列同 n（pp/non_pp 同时一致）→ 队列可省略。"""
    arm_n = spec_mod.parse_n(arm.get("n"))
    cohort_n = spec_mod.parse_n(cohort.get("n"))
    if arm_n is None or cohort_n is None or arm_n != cohort_n:
        return False
    for key in ("pp", "non_pp"):
        left = spec_mod.parse_n(arm.get(key))
        right = spec_mod.parse_n(cohort.get(key))
        if left is not None and right is not None and left != right:
            return False
    return True


# -- 新默认 A：Training 下竖排分析步骤 + Test -> 评估框 Validation 箭头 ----------
def _find_split_box(cohort_boxes: list[tuple[dict, dict]], role: str) -> dict | None:
    """role=training/test：先按 id/文字含 train|development、test；否则取最左/最右。"""
    if not cohort_boxes:
        return None
    words = ("train", "development") if role == "training" else ("test",)
    for cohort, box in cohort_boxes:
        hay = f"{cohort.get('id', '')} {cohort.get('label', '')}".lower()
        if any(word in hay for word in words):
            return box
    ordered = sorted((box for _c, box in cohort_boxes), key=lambda box: box["x"])
    if len(ordered) < 2:
        return ordered[0] if role == "training" else None
    return ordered[0] if role == "training" else ordered[-1]


def _segment_hits_box(a, b, box: dict, tol: float = 1e-6) -> bool:
    """线段 a-b 是否穿过 box 内部（Liang-Barsky）。"""
    x0, y0 = a
    x1, y1 = b
    dx, dy = x1 - x0, y1 - y0
    t_min, t_max = 0.0, 1.0
    for p, q in (
        (-dx, x0 - box["x"]), (dx, box["x"] + box["w"] - x0),
        (-dy, y0 - box["y"]), (dy, box["y"] + box["h"] - y0),
    ):
        if abs(p) < 1e-12:
            if q < -tol:
                return False
            continue
        t = q / p
        if p < 0:
            t_min = max(t_min, t)
        else:
            t_max = min(t_max, t)
    return t_max - t_min > 1e-6


def assert_orthogonal_edges(edges: list[dict]) -> None:
    """每条 connector 必须是水平或垂直段；斜线立即报错。"""
    for edge in edges:
        a, b = edge.get("a"), edge.get("b")
        if a is None or b is None:
            raise EdgeGeometryError(f"edge {edge.get('id')!r} 缺少 a/b 坐标")
        dx = abs(float(b[0]) - float(a[0]))
        dy = abs(float(b[1]) - float(a[1]))
        if dx > ORTHO_TOL_IN and dy > ORTHO_TOL_IN:
            raise EdgeGeometryError(
                f"non-orthogonal edge {edge.get('id')!r}: "
                f"a={tuple(a)} b={tuple(b)} (dx={dx:.6g}, dy={dy:.6g})"
            )


def assert_edges_clear_of_boxes(edges: list[dict], boxes: list[dict]) -> None:
    """水平/垂直段不得穿过任何框体内部（端点贴边允许）。"""
    for edge in edges:
        a, b = edge.get("a"), edge.get("b")
        if a is None or b is None:
            continue
        if abs(float(b[0]) - float(a[0])) <= ORTHO_TOL_IN and abs(float(b[1]) - float(a[1])) <= ORTHO_TOL_IN:
            continue
        for box in boxes:
            if _segment_hits_box(a, b, box):
                raise EdgeGeometryError(
                    f"edge {edge.get('id')!r} from {tuple(a)} to {tuple(b)} "
                    f"crosses box {box.get('id')!r}"
                )


def validate_geometry(geometry: dict) -> None:
    """渲染前复核正交与穿框；不重新排版。"""
    assert_orthogonal_edges(geometry.get("edges") or [])
    assert_edges_clear_of_boxes(geometry.get("edges") or [], geometry.get("boxes") or [])


def _fan_connect(g: "_Geo", sources: list[tuple[float, float]],
                targets: list[tuple[float, float]], bus_y: float | None = None) -> None:
    """父/多源 -> 子/单目标的正交连接。

    单一来源且与目标中线对齐时保留一条竖直箭头。其余情况：来源竖段到
    层间横向总线，总线再以竖直箭头进入每个目标顶边中点。
    """
    if not sources or not targets:
        return
    sources = [(float(x), float(y)) for x, y in sources]
    targets = [(float(x), float(y)) for x, y in targets]
    if len(sources) == 1 and len(targets) == 1:
        (sx, sy), (tx, ty) = sources[0], targets[0]
        if ty <= sy + ORTHO_TOL_IN:
            raise ValueError(
                f"orthogonal connector target must be below source: "
                f"source_y={sy:.6g}, target_y={ty:.6g}"
            )
        if abs(sx - tx) <= ORTHO_TOL_IN:
            g.arrow((sx, sy), (tx, ty))
            return
    max_source_y = max(y for _x, y in sources)
    min_target_y = min(y for _x, y in targets)
    if min_target_y <= max_source_y + ORTHO_TOL_IN:
        raise ValueError(
            "orthogonal bus requires target tops below all source bottoms: "
            f"max_source_y={max_source_y:.6g}, min_target_y={min_target_y:.6g}"
        )
    if bus_y is None:
        bus_y = (max_source_y + min_target_y) / 2.0
    if not (max_source_y + ORTHO_TOL_IN < bus_y < min_target_y - ORTHO_TOL_IN):
        raise ValueError(
            f"orthogonal bus y={bus_y:.6g} is not strictly between "
            f"sources ({max_source_y:.6g}) and targets ({min_target_y:.6g})"
        )
    for sx, sy in sources:
        if abs(sy - bus_y) > ORTHO_TOL_IN:
            g.line((sx, sy), (sx, bus_y))
    xs = [x for x, _y in sources] + [x for x, _y in targets]
    x0, x1 = min(xs), max(xs)
    if x1 - x0 > ORTHO_TOL_IN:
        g.line((x0, bus_y), (x1, bus_y))
    for tx, ty in targets:
        g.arrow((tx, bus_y), (tx, ty))


def _analysis_sources(canonical: dict, cohort_boxes: list[tuple[dict, dict]]) -> list[dict]:
    """分析列挂在哪些队列框下方：默认 Training Cohort；analysis_anchor=all 取全部 cohort。"""
    anchor = canonical.get(spec_mod.ANALYSIS_ANCHOR_KEY) or "training"
    if anchor == "all":
        sources = [box for _cohort, box in cohort_boxes]
        if not sources:
            raise ValueError("analysis_anchor=all 需要至少一个队列框")
        return sources
    train_box = _find_split_box(cohort_boxes, "training")
    if train_box is None:
        raise ValueError("analysis_under_training 需要 Training Cohort 队列框")
    return [train_box]


def _draw_analysis(g: "_Geo", canonical: dict, cohort_boxes: list[tuple[dict, dict]],
                   fs: float) -> tuple[dict[str, dict], float]:
    """队列框下方竖排分析框；返回 (box id -> box, 分析区底部)。"""
    steps = canonical.get(spec_mod.ANALYSIS_KEY) or []
    sources = _analysis_sources(canonical, cohort_boxes)
    center = sum(_cx(box) for box in sources) / len(sources)
    cursor = max(_bottom(box) for box in sources)
    boxes: dict[str, dict] = {}
    bottom = cursor
    for index, step in enumerate(steps):
        top = cursor + ANALYSIS_GAP
        default = _wrap_block(str(step.get("label") or ""), ANALYSIS_TEXT_WIDTH)
        body, w, h, manual = _box_text(canonical, step["id"], default, fs, 4.2, ANALYSIS_TEXT_WIDTH)
        box = g.box(center - w / 2, top, w, h, body, step["id"], fs, "center", manual)
        boxes[step["id"]] = box
        # 首个分析框：多来源走共用横向总线；后续步骤：上一框底部一条竖直箭头。
        if index == 0:
            _fan_connect(
                g,
                [(_cx(source), _bottom(source)) for source in sources],
                [(center, top)],
            )
        else:
            g.arrow((center, cursor), (center, top))
        cursor = _bottom(box)
        children = step.get("children") or []
        if children:
            fitted = []
            for child in children:
                default_c = _wrap_block(str(child.get("label") or ""), 20)
                cbody, cw, ch, cmanual = _box_text(canonical, child["id"], default_c, fs, 2.6, 20)
                fitted.append((child, cbody, cw, ch, cmanual))
            total = sum(item[2] for item in fitted) + CHILD_GAP * (len(fitted) - 1)
            x = center - total / 2
            child_top = cursor + CHILD_DROP
            height = max(item[3] for item in fitted)
            child_boxes: list[dict] = []
            for child, cbody, cw, _ch, cmanual in fitted:
                cbox = g.box(x, child_top, cw, height, cbody, child["id"], fs, "center", cmanual)
                boxes[child["id"]] = cbox
                child_boxes.append(cbox)
                x += cw + CHILD_GAP
            _fan_connect(
                g,
                [(center, cursor)],
                [(_cx(cbox), child_top) for cbox in child_boxes],
            )
            cursor = child_top + height
        bottom = cursor
    return boxes, bottom


def _draw_validation_arrow(g: "_Geo", canonical: dict, cohort_boxes: list[tuple[dict, dict]],
                           analysis_boxes: dict[str, dict], fs: float) -> None:
    arrow = canonical.get(spec_mod.VALIDATION_ARROW_KEY)
    if not arrow:
        return
    names = spec_mod.analysis_box_ids(canonical)
    target_id = names.get(str(arrow.get("to") or "").strip())
    target = analysis_boxes.get(target_id or "")
    if target is None:
        raise ValueError(f"validation_arrow.to={arrow.get('to')!r} 对应的分析框没有画出")
    source_name = str(arrow.get("from") or "test").strip().lower()
    source = None
    for cohort, box in cohort_boxes:
        if source_name in (str(cohort.get("id") or "").lower(),
                           str(cohort.get("label") or "").strip().lower()):
            source = box
            break
    if source is None:
        source = _find_split_box(cohort_boxes, "test" if source_name == "test" else "training")
    if source is None:
        raise ValueError(f"validation_arrow.from={arrow.get('from')!r} 找不到对应的队列框")
    text = str(arrow.get("label") or spec_mod.VALIDATION_ARROW_LABEL)
    route = str(arrow.get("route") or "elbow").strip().lower()
    source_cx = _cx(source)
    source_bottom = _bottom(source)
    source_mid_y = source["y"] + source["h"] / 2
    target_cx = _cx(target)
    target_mid_y = target["y"] + target["h"] / 2
    label_h = (fs / 72.0) * 1.4

    if route == "elbow":
        # 先向下到评估框中线，再水平进入最近侧边；评估框正下方时直接竖直到顶。
        if target["y"] > source_bottom + 0.05 and \
                target["x"] - 0.05 <= source_cx <= _right(target) + 0.05:
            g.arrow((source_cx, source_bottom), (source_cx, target["y"]))
            g.label(source_cx + 0.10, (source_bottom + target["y"]) / 2 - label_h / 2,
                    text, "validation-arrow-label", fs, "left")
            return
        if target_mid_y <= source_bottom + 0.05:
            raise ValueError(
                "validation_arrow route=elbow：评估框须在来源下方，无法先向下"
            )
        if _right(target) < source_cx - 0.05:
            g.line((source_cx, source_bottom), (source_cx, target_mid_y))
            g.arrow((source_cx, target_mid_y), (_right(target), target_mid_y))
            width = _line_w(text, fs)
            g.label(source_cx - width - 0.05,
                    target["y"] - label_h - 0.05, text, "validation-arrow-label", fs, "left")
            return
        if target["x"] > source_cx + 0.05:
            g.line((source_cx, source_bottom), (source_cx, target_mid_y))
            g.arrow((source_cx, target_mid_y), (target["x"], target_mid_y))
            width = _line_w(text, fs)
            g.label(source_cx + 0.05,
                    target["y"] - label_h - 0.05, text, "validation-arrow-label", fs, "left")
            return
        raise ValueError(
            "validation_arrow route=elbow：评估框须在来源下方或侧方，当前位置无法用直角连接"
        )

    if route == "straight":
        if target["y"] > source_bottom + 0.05 and \
                abs(source_cx - target_cx) <= ORTHO_TOL_IN:
            g.arrow((source_cx, source_bottom), (target_cx, target["y"]))
            g.label(source_cx + 0.10, (source_bottom + target["y"]) / 2 - label_h / 2,
                    text, "validation-arrow-label", fs, "left")
            return
        if abs(source_mid_y - target_mid_y) <= ORTHO_TOL_IN:
            if _right(target) <= source["x"] + 0.05:
                g.arrow((source["x"], source_mid_y), (_right(target), target_mid_y))
            elif target["x"] >= _right(source) - 0.05:
                g.arrow((_right(source), source_mid_y), (target["x"], target_mid_y))
            else:
                raise ValueError(
                    "validation_arrow route=straight：来源与评估框水平重叠，无法用单条水平线连接"
                )
            g.label((source_cx + target_cx) / 2 - _line_w(text, fs) / 2,
                    source_mid_y - label_h - 0.06, text, "validation-arrow-label", fs, "left")
            return
        raise ValueError(
            "validation_arrow route=straight：来源与评估框未对齐，禁止斜线；请改用 route=elbow"
        )

    raise ValueError(f"validation_arrow.route={route!r} 非法；必须是 straight 或 elbow")


def build(canonical: dict) -> dict:
    """canonical v3 -> geometry（单一版式；layout 仅来源标记）。"""
    g = _Geo()
    fs = float(canonical.get("font_size") or FS)
    fs_side = max(1.0, fs - 0.3)
    spine = 0.0
    y = 0.0
    last_bottom = 0.0

    # 1 screened
    screened = canonical.get("screened") or {}
    text = str(screened.get("text") or "").strip()
    screened_n = spec_mod.parse_n(screened.get("n"))
    if not text and screened_n is not None:
        text = f"{screened_n} patients screened"
    screened_box = None
    if text:
        body, w, h, manual = _box_text(canonical, "screened", text, fs, 8.4, 46)
        screened_box = g.box(spine - w / 2, y, w, h, body, "screened", fs, "center", manual)
        y = _bottom(screened_box)
        last_bottom = y

    # 2 criteria 右侧
    criteria = canonical.get("criteria") or {}
    inc_txt = inclusion_block(criteria)
    exc_txt = exclusion_block(criteria)
    if inc_txt or exc_txt:
        x_side = spine + 0.55
        cursor = y + 0.14
        if inc_txt:
            body, w, h, manual = _box_text(canonical, "inclusion", inc_txt, fs_side, 4.8, 36)
            box = g.box(x_side, cursor, w, h, body, "inclusion", fs_side, "left", manual)
            g.arrow((box["x"], box["y"] + box["h"] / 2), (spine, box["y"] + box["h"] / 2))
            cursor = _bottom(box) + 0.22
        if exc_txt:
            body, w, h, manual = _box_text(canonical, "exclusion", exc_txt, fs_side, 4.8, 36)
            box = g.box(x_side, cursor, w, h, body, "exclusion", fs_side, "left", manual)
            g.arrow((spine, box["y"] + box["h"] / 2), (box["x"], box["y"] + box["h"] / 2))
            cursor = _bottom(box)
        stem_end = max(cursor, y + 0.70) + 0.15
        g.line((spine, y), (spine, stem_end))
        y = stem_end
        last_bottom = max(last_bottom, stem_end)
    else:
        g.line((spine, y), (spine, y + STEM_MIN))
        y += STEM_MIN
        last_bottom = max(last_bottom, y)

    # 3 included（可选）
    included = canonical.get("included") or {}
    inc_text = str(included.get("text") or "").strip()
    inc_n = spec_mod.parse_n(included.get("n"))
    included_box = None
    if inc_text or inc_n is not None:
        lines = []
        if inc_text:
            lines.extend(_wrap_block(inc_text, 40).split("\n"))
        else:
            lines.append("Patients included")
        if inc_n is not None:
            lines.append(f"n={inc_n}")
        pp = spec_mod.parse_n(included.get("pp"))
        non_pp = spec_mod.parse_n(included.get("non_pp"))
        if pp is not None and non_pp is not None:
            lines.append(f"PP n={pp} · non-PP n={non_pp}")
        body = "\n".join(lines)
        body, w, h, manual = _box_text(canonical, "included", body, fs, 6.0, 40)
        included_box = g.box(spine - w / 2, y, w, h, body, "included", fs, "center", manual)
        y = _bottom(included_box)
        last_bottom = y

    # 4 presplit 臂
    arms = canonical.get("presplit") or []
    downsample = canonical.get("downsample") or []
    ds_by_arm = {str(entry.get("arm")): entry for entry in downsample}
    arm_boxes: dict[str, dict] = {}
    arm_bottoms: dict[str, float] = {}
    if arms:
        arm_y = y + 0.18
        fitted = []
        for arm in arms:
            default = node_text(arm)
            body, w, h, manual = _box_text(canonical, arm["id"], default, fs, 3.6)
            fitted.append((arm, body, w, h, manual))
        total = sum(item[2] for item in fitted) + COL_GAP * (len(fitted) - 1)
        x = spine - total / 2
        height = max(item[3] for item in fitted)
        for arm, body, width, _h, manual in fitted:
            box = g.box(x, arm_y, width, height, body, arm["id"], fs, "center", manual)
            arm_boxes[arm["id"]] = box
            arm_bottoms[arm["id"]] = _bottom(box)
            x += width + COL_GAP
        _fan_connect(
            g,
            [(spine, y)],
            [(_cx(arm_boxes[arm["id"]]), arm_y) for arm in arms],
        )
        last_bottom = max(arm_bottoms.values())

    # 5 downsample
    ds_boxes: dict[str, dict] = {}
    for arm in arms:
        entry = ds_by_arm.get(arm["id"])
        if entry is None:
            continue
        default = downsample_text(entry)
        box_id = f"downsample-{list(arms).index(arm)}"
        body, w, h, manual = _box_text(canonical, box_id, default, fs, 3.6)
        arm_box = arm_boxes[arm["id"]]
        ds_y = arm_bottoms[arm["id"]] + 0.26
        g.arrow((_cx(arm_box), arm_bottoms[arm["id"]]), (_cx(arm_box), ds_y))
        box = g.box(_cx(arm_box) - w / 2, ds_y, w, h, body, box_id, fs, "center", manual)
        ds_boxes[arm["id"]] = box
        arm_bottoms[arm["id"]] = _bottom(box)
    if ds_boxes:
        last_bottom = max(arm_bottoms.values())

    # 6 cohorts（无降采样且同 n 的臂不再重复画队列）
    cohorts = canonical.get("cohorts") or []
    drawn_cohorts: list[tuple[dict, dict | None]] = []
    if cohorts:
        paired = len(cohorts) == len(arms)
        for index, cohort in enumerate(cohorts):
            arm = arms[index] if paired else None
            if arm is not None and arm["id"] not in ds_by_arm and _same_count(arm, cohort):
                continue
            drawn_cohorts.append((cohort, arm))
        if drawn_cohorts:
            cohort_y = last_bottom + 0.30
            fitted = []
            for cohort, _arm in drawn_cohorts:
                default = node_text(cohort)
                body, w, h, manual = _box_text(canonical, cohort["id"], default, fs, 3.2)
                fitted.append((cohort, body, w, h, manual))
            total = sum(item[2] for item in fitted) + COHORT_GAP * (len(fitted) - 1)
            x = spine - total / 2
            height = max(item[3] for item in fitted)
            cohort_boxes: list[tuple[dict, tuple[float, float]]] = []
            for cohort, body, width, _h, manual in fitted:
                box = g.box(x, cohort_y, width, height, body, cohort["id"], fs, "center", manual)
                arm = next((item_arm for item_cohort, item_arm in drawn_cohorts if item_cohort is cohort), None)
                if arm is not None and arm["id"] in arm_bottoms:
                    source_point = (
                        _cx(arm_boxes[arm["id"]]) if arm["id"] in arm_boxes else spine,
                        arm_bottoms[arm["id"]],
                    )
                else:
                    source_point = (spine, last_bottom)
                cohort_boxes.append((box, source_point))
                x += width + COHORT_GAP
            groups: dict[tuple[float, float], list[dict]] = {}
            for box, source_point in cohort_boxes:
                key = (round(source_point[0], 9), round(source_point[1], 9))
                groups.setdefault(key, []).append(box)
            for source_point, boxes in groups.items():
                _fan_connect(
                    g,
                    [source_point],
                    [(_cx(box), box["y"]) for box in boxes],
                )
            last_bottom = cohort_y + height

    # 7 external（左侧，虚线挂到方法行首格/训练队列）
    external = canonical.get("external") or []
    external_bracket: dict | None = None
    if external:
        fitted = []
        for entry in external:
            default = node_text(entry)
            body, w, h, manual = _box_text(canonical, entry["id"], default, fs, 3.2)
            fitted.append((entry, body, w, h, manual))
        ext_width = max(item[2] for item in fitted)
        left = min((box["x"] for box in g.boxes), default=spine) - 0.8 - ext_width
        top = (last_bottom + 0.30) if not cohorts else (last_bottom + 0.30)
        # 与队列同排：用最后一个内容 bottom 上方 0.30 已等于队列下一行；改为对齐最后一行顶部
        if cohorts and drawn_cohorts:
            last_cohort = next(
                (box for box in g.boxes if box["id"] == drawn_cohorts[-1][0]["id"]), None
            )
            if last_cohort is not None:
                top = last_cohort["y"]
        y_ext = top
        ext_boxes = []
        for entry, body, _w, h, manual in fitted:
            box = g.box(left, y_ext, ext_width, h, body, entry["id"], fs, "center", manual)
            ext_boxes.append(box)
            y_ext = _bottom(box) + 0.18
        bracket_x = left - 0.3
        top_y = ext_boxes[0]["y"]
        bottom_y = _bottom(ext_boxes[-1])
        g.dashed((bracket_x, top_y), (bracket_x, bottom_y))
        g.label(bracket_x, top_y - 0.3, "External validation", "external-label", fs, "left")
        for box in ext_boxes:
            g.dashed((bracket_x, box["y"] + box["h"] / 2), (box["x"], box["y"] + box["h"] / 2))
        external_bracket = {
            "x": bracket_x,
            "y": (top_y + bottom_y) / 2,
            "top": top_y,
            "bottom": bottom_y,
        }
        last_bottom = max(last_bottom, bottom_y)

    # 7b 新默认 A：Training 下竖排分析步骤（存在时不叠加 pipeline 横排）
    analysis_steps = canonical.get(spec_mod.ANALYSIS_KEY) or []
    analysis_boxes: dict[str, dict] = {}
    if analysis_steps:
        split_boxes: list[tuple[dict, dict]] = []
        for cohort, arm in drawn_cohorts:
            box = next((item for item in g.boxes if item["id"] == cohort["id"]), None)
            if box is not None:
                split_boxes.append((cohort, box))
        if not split_boxes and arms:
            for index, arm in enumerate(arms):
                if arm["id"] in arm_boxes:
                    cohort = cohorts[index] if index < len(cohorts) else arm
                    split_boxes.append((cohort, arm_boxes[arm["id"]]))
        analysis_boxes, analysis_bottom = _draw_analysis(g, canonical, split_boxes, fs)
        _draw_validation_arrow(
            g, canonical, split_boxes, analysis_boxes, fs,
        )
        last_bottom = max(last_bottom, analysis_bottom)

    # 8 pipeline 横排（balance 排首；超宽折行，箭头连续）
    pipeline = canonical.get("pipeline") or {}
    if analysis_steps:
        pipeline = {}
    balance = pipeline.get("balance")
    nodes: list[dict] = []
    anchor_box = None
    if cohorts and drawn_cohorts:
        for cohort, arm in drawn_cohorts:
            if arm is not None and arm["id"] in ds_by_arm:
                anchor_box = next((box for box in g.boxes if box["id"] == cohort["id"]), None)
                break
        if anchor_box is None:
            anchor_box = next((box for box in g.boxes if box["id"] == drawn_cohorts[0][0]["id"]), None)
    if anchor_box is None:
        anchor_box = included_box or screened_box
    anchor_center = _cx(anchor_box) if anchor_box is not None else spine
    prev_bottom = _bottom(anchor_box) if anchor_box is not None else last_bottom

    def add_node(box_id: str, default: str, fs_node: float = FS, max_w: float = 3.2) -> None:
        body, w, h, manual = _box_text(canonical, box_id, default, fs_node, max_w)
        nodes.append({"id": box_id, "text": body, "w": w, "h": h,
                      "fs": fs_node, "manual": manual})

    if balance in spec_mod.BALANCE_KEYS:
        label = "Downsample" if balance == "downsample" else "SMOTE"
        n_balance = spec_mod.parse_n(pipeline.get("balance_n"))
        add_node("balance", f"{label}\nn={n_balance}" if n_balance is not None else label)
    step_index = 0
    for step in pipeline.get("steps") or []:
        if not step.get("enabled"):
            continue
        kind = str(step.get("kind") or "")
        label = str(step.get("label") or "").strip() or spec_mod.STEP_LABELS.get(kind, kind)
        if kind in ("models", "explain"):
            items = [str(item) for item in (step.get("items") or [])]
            if not items:
                items = list(spec_mod.MODEL_KEYS) if kind == "models" else list(spec_mod.EXPLAIN_KEYS)
            prefix = "model" if kind == "models" else "explain"
            for item in items:
                text = {
                    "clinical": "Clinical model", "radiomics": "Radiomics model",
                    "nomogram": "Nomogram", "dag": "DAG", "mediation": "Mediation",
                }.get(item, item)
                add_node(f"{prefix}-{item}", text, FS, 3.0)
        else:
            add_node(f"step-{step_index}", _wrap(label, 24), FS, 3.4)
        step_index += 1

    first_node_box = None
    if nodes:
        rows: list[list[dict]] = []
        current: list[dict] = []
        width = 0.0
        for node in nodes:
            extra = node["w"] + (STEP_GAP if current else 0.0)
            if current and width + extra > CHAIN_MAX_IN:
                rows.append(current)
                current = []
                width = 0.0
                extra = node["w"]
            current.append(node)
            width += extra
        if current:
            rows.append(current)
        row_y = prev_bottom + 0.35 if prev_bottom else last_bottom + 0.35
        for row in rows:
            total = sum(node["w"] for node in row) + STEP_GAP * (len(row) - 1)
            x = anchor_center - total / 2
            height = max(node["h"] for node in row)
            for node in row:
                node["box"] = g.box(x, row_y, node["w"], height, node["text"],
                                    node["id"], node["fs"], "center", node["manual"])
                if first_node_box is None:
                    first_node_box = node["box"]
                x += node["w"] + STEP_GAP
            row_y += height + ROW_GAP
        # 行内箭头
        for row in rows:
            for left_node, right_node in zip(row, row[1:]):
                g.arrow(
                    (_right(left_node["box"]), left_node["box"]["y"] + left_node["box"]["h"] / 2),
                    (right_node["box"]["x"], right_node["box"]["y"] + right_node["box"]["h"] / 2),
                )
        # 折行连接
        for upper, lower in zip(rows, rows[1:]):
            last = upper[-1]["box"]
            first = lower[0]["box"]
            _fan_connect(
                g,
                [(_cx(last), _bottom(last))],
                [(_cx(first), first["y"])],
            )
        # anchor -> 首节点
        first = nodes[0]["box"]
        if anchor_box is not None:
            _fan_connect(
                g,
                [(_cx(anchor_box), _bottom(anchor_box))],
                [(_cx(first), first["y"])],
            )
        last_bottom = max(_bottom(node["box"]) for node in nodes)
    else:
        first_node_box = None

    # 9 外验虚线终点：方法行首格 -> 训练队列 -> 起始节点（不再指 analyzed）
    if external_bracket is not None:
        target = first_node_box or anchor_box
        if target is not None:
            bx, by = external_bracket["x"], external_bracket["y"]
            tx = target["x"]
            target_mid_y = target["y"] + target["h"] / 2
            # 正交引出：目标在外部框下方时走 bracket 竖线后水平进入目标左侧；
            # 同行时从外部框上方绕行，再竖直落到目标顶边。
            if tx > bx + ORTHO_TOL_IN and \
                    target_mid_y > external_bracket["bottom"] + 0.05:
                points = [(bx, by), (bx, target_mid_y), (tx, target_mid_y)]
            else:
                y_above = min(target["y"], external_bracket["top"]) - 0.10
                points = [(bx, by), (bx, y_above), (tx, y_above), (tx, target["y"])]
            for start, end in zip(points, points[1:]):
                if abs(end[0] - start[0]) > ORTHO_TOL_IN or \
                        abs(end[1] - start[1]) > ORTHO_TOL_IN:
                    g.dashed(start, end)

    return g.finish(str(canonical.get("layout") or ""))
