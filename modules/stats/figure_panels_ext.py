"""External-validation composite panels.

When external evaluation exists, ResultsGroup.html uses this module instead of
the plain train | test panels.  Each figure kind is stitched as one horizontal
row in cohort order: training | test | external validation set(s), labelled
A, B, C, ... (external sets stay in one row).  A small metadata file lets the
HTML report render the same cohort legend without re-reading source plots.
"""
from __future__ import annotations

import json
import os
from html import escape
from typing import Any, Dict, List, Optional, Sequence

from modules import config as cfg
from modules.stats.figure_panels import _expect_internal_test, stitch_row

META_NAME = "panel_validation_meta.json"
_KINDS = (
    ("roc", "ROC"),
    ("dca", "DCA"),
    ("calibration", "Calibration"),
)


def _png_dir(out_dir: str) -> str:
    return os.path.join(out_dir, "PNG")


def _meta_path(out_dir: str) -> str:
    return os.path.join(_png_dir(out_dir), META_NAME)


def _kind_enabled(kind: str) -> bool:
    if kind == "roc":
        return bool(getattr(cfg, "DO_ROC", True))
    if kind == "dca":
        return bool(getattr(cfg, "DO_DCA", True))
    if kind == "calibration":
        return bool(getattr(cfg, "DO_CALIBRATION", False))
    return False


def _col_letter(i: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA (runs past 26 external sets)."""
    n = i + 1
    s = ""
    while n:
        n, rem = divmod(n - 1, 26)
        s = chr(65 + rem) + s
    return s


def _panel_labels(n: int) -> List[str]:
    if not bool(getattr(cfg, "FIGURE_PANEL_LABELS", True)):
        return [""] * n
    return [_col_letter(i) for i in range(n)]


def _external_name(rec: Dict[str, Any], index: int, token: str) -> str:
    name = rec.get("display") or rec.get("level") or token or f"external{index + 1}"
    return str(name)


def _sources(out_dir: str, external_results: Sequence[Dict[str, Any]], kind: str) -> List[Dict[str, Any]]:
    """Existing source panels in cohort order: training, test, externals."""
    png = _png_dir(out_dir)
    out: List[Dict[str, Any]] = []
    train = os.path.join(png, f"{kind}_train.png")
    if os.path.isfile(train):
        out.append({"path": train, "cohort": "Training", "external": False})
    if _expect_internal_test():
        test = os.path.join(png, f"{kind}_test.png")
        if os.path.isfile(test):
            out.append({"path": test, "cohort": "Test", "external": False})
    for i, rec in enumerate(list(external_results or [])):
        if not isinstance(rec, dict):
            continue
        token = str(rec.get("token") or "").strip()
        if not token:
            continue
        path = os.path.join(png, f"{kind}_ext_{token}.png")
        if os.path.isfile(path):
            out.append({
                "path": path,
                "cohort": _external_name(rec, i, token),
                "external": True,
            })
    return out


def _write_meta(out_dir: str, meta: Dict[str, Any]) -> None:
    png = _png_dir(out_dir)
    os.makedirs(png, exist_ok=True)
    path = _meta_path(out_dir)
    tmp = os.path.join(png, META_NAME + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def build_validation_panels(
    out_dir: Optional[str] = None,
    external_results: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Stitch ROC / DCA / calibration horizontally for the external-validation mode.

    Outputs (PNG dir): panel_roc_all.png, panel_dca_all.png,
    panel_calibration_all.png and panel_validation_meta.json.  External sets
    stay in the same row; only kinds with at least one external source are built.
    """
    out_dir = out_dir or cfg.OUT_DIR
    meta: Dict[str, Any] = {"panels": []}
    if not external_results:
        return meta
    png = _png_dir(out_dir)
    if not os.path.isdir(png):
        return meta
    if not cfg.figures_on():
        return meta
    _write_meta(out_dir, meta)
    for kind, title in _KINDS:
        if not _kind_enabled(kind):
            continue
        sources = _sources(out_dir, external_results, kind)
        if not sources or not any(item["external"] for item in sources):
            continue
        labels = _panel_labels(len(sources))
        stem = f"panel_{kind}_all"
        ok = stitch_row(
            [item["path"] for item in sources], stem, out_dir, labels=labels,
        )
        if not ok:
            continue
        meta["panels"].append({
            "kind": kind,
            "title": title,
            "stem": f"{stem}.png",
            "labels": labels,
            "cohorts": [item["cohort"] for item in sources],
        })
        legend = " | ".join(
            ("%s %s" % (lab, item["cohort"])).strip()
            for lab, item in zip(labels, sources)
        )
        print("  ✓ %s.png (%s: %s)" % (stem, title, legend), flush=True)
    _write_meta(out_dir, meta)
    return meta


def _read_meta(out_dir: str) -> Dict[str, Any]:
    try:
        with open(_meta_path(out_dir), "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {"panels": []}
    return data if isinstance(data, dict) else {"panels": []}


def _legend(labels: Sequence[Any], cohorts: Sequence[Any]) -> str:
    bits: List[str] = []
    for lab, cohort in zip(labels, cohorts):
        lab = str(lab or "").strip()
        cohort = str(cohort or "").strip()
        if not cohort:
            continue
        bits.append(f"{lab} {cohort}".strip())
    return " | ".join(bits)


def validation_figures_section_html(
    out_dir: str,
    external_results: Optional[Sequence[Any]] = None,
) -> str:
    """HTML section for the stitched ROC / DCA / calibration figures."""
    if not external_results or not cfg.figures_on():
        return ""
    meta = _read_meta(out_dir)
    panels = meta.get("panels") if isinstance(meta, dict) else None
    if not isinstance(panels, list) or not panels:
        return ""
    png = _png_dir(out_dir)
    rows: List[str] = []
    for item in panels:
        if not isinstance(item, dict):
            continue
        stem = str(item.get("stem") or "").strip()
        if not stem or not os.path.isfile(os.path.join(png, stem)):
            continue
        title = str(item.get("title") or item.get("kind") or "Figure")
        labels = item.get("labels") if isinstance(item.get("labels"), list) else []
        cohorts = item.get("cohorts") if isinstance(item.get("cohorts"), list) else []
        legend = _legend(labels, cohorts)
        rows.append(f"<h3>{escape(title)}</h3>")
        if legend:
            rows.append(f'<p class="note">Panels: {escape(legend)}.</p>')
        alt = f"{title} validation panel" + (f" ({legend})" if legend else "")
        rows.append(
            f'<img src="PNG/{escape(stem)}" alt="{escape(alt)}" class="fig">'
        )
    if not rows:
        return ""
    head = [
        '<section><h2>Validation figures — ROC, DCA, Calibration</h2>',
        '<p class="note">Training | test | external set(s) are stitched horizontally; '
        'letters match the cohort legend above each figure.</p>',
    ]
    return "\n".join(head + rows + ["</section>"])
