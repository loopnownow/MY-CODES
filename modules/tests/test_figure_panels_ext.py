"""External-validation composite panels (train | test | external ...)."""
from __future__ import annotations

from types import SimpleNamespace

import pandas as pd
from PIL import Image


def _make_png(path, size=(40, 30)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (240, 240, 240)).save(path)


def _cfg(monkeypatch, cfg, **overrides):
    defaults = {
        "DO_FIGURE_PANELS": True,
        "DO_PLOT_TIFF": False,
        "DO_PLOT_PDF": False,
        "FIGURE_PANEL_DPI": 72,
        "FIGURE_PANEL_GAP_PX": 12,
        "FIGURE_PANEL_LABELS": True,
        "DO_ROC": True,
        "DO_DCA": True,
        "DO_CALIBRATION": True,
        "DO_NOMOGRAM": False,
        "DO_LANDMARK_ROC": False,
        "DO_TIME_DEPENDENT_ROC": False,
        "DO_SHAP": False,
        "SPLIT_COL": "Split",
        "TRAIN_RATIO": 0.7,
    }
    defaults.update(overrides)
    for key, val in defaults.items():
        monkeypatch.setattr(cfg, key, val, raising=False)


def test_build_validation_panels_stitches_all_cohorts_in_one_row(tmp_path, monkeypatch):
    from modules.stats import figure_panels_ext as fpe

    _cfg(monkeypatch, fpe.cfg)
    png = tmp_path / "PNG"
    for kind in ("roc", "dca", "calibration"):
        for suffix in ("train", "test", "ext_extA", "ext_extB"):
            _make_png(png / f"{kind}_{suffix}.png")
    ext = [
        {"token": "extA", "display": "extA"},
        {"token": "extB", "display": "extB"},
    ]

    meta = fpe.build_validation_panels(str(tmp_path), ext)

    assert [p["kind"] for p in meta["panels"]] == ["roc", "dca", "calibration"]
    for p in meta["panels"]:
        assert p["labels"] == ["A", "B", "C", "D"]
        assert p["cohorts"] == ["Training", "Test", "extA", "extB"]
        im = Image.open(png / p["stem"])
        assert im.size == (40 * 4 + 12 * 3, 30)

    html = fpe.validation_figures_section_html(str(tmp_path), ext)
    assert html.index("<h3>ROC</h3>") < html.index("<h3>DCA</h3>") < html.index("<h3>Calibration</h3>")
    assert "Panels: A Training | B Test | C extA | D extB." in html
    assert "PNG/panel_roc_all.png" in html
    assert "PNG/panel_dca_all.png" in html
    assert "PNG/panel_calibration_all.png" in html
    assert fpe.validation_figures_section_html(str(tmp_path), []) == ""


def test_validation_panels_skip_kinds_without_external_and_omit_missing_test(tmp_path, monkeypatch):
    from modules.stats import figure_panels_ext as fpe

    _cfg(monkeypatch, fpe.cfg, SPLIT_COL="", TRAIN_RATIO=1)
    png = tmp_path / "PNG"
    for suffix in ("train", "ext_extA", "ext_extB"):
        _make_png(png / f"roc_{suffix}.png")
    for suffix in ("train", "test"):
        _make_png(png / f"dca_{suffix}.png")
    ext = [{"token": "extA", "display": "extA"}, {"token": "extB", "display": "extB"}]

    meta = fpe.build_validation_panels(str(tmp_path), ext)

    assert [p["kind"] for p in meta["panels"]] == ["roc"]
    roc = meta["panels"][0]
    assert roc["labels"] == ["A", "B", "C"]
    assert roc["cohorts"] == ["Training", "extA", "extB"]
    assert not (png / "panel_dca_all.png").exists()


def test_report_external_mode_hides_old_three_but_keeps_nomogram(tmp_path, monkeypatch):
    from modules.stats import report as rp

    _cfg(monkeypatch, rp.cfg, DO_NOMOGRAM=True)
    png = tmp_path / "PNG"
    png.mkdir()
    for name in ("panel_roc.png", "panel_dca.png", "panel_calibration.png", "panel_nomogram.png"):
        (png / name).write_bytes(b"png")

    normal = rp._figures_section_html(str(tmp_path))
    assert 'src="PNG/panel_roc.png"' in normal
    assert 'src="PNG/panel_dca.png"' in normal
    assert 'src="PNG/panel_calibration.png"' in normal

    external = rp._figures_section_html(str(tmp_path), external_mode=True)
    assert 'src="PNG/panel_nomogram.png"' in external
    assert 'src="PNG/panel_roc.png"' not in external
    assert 'src="PNG/panel_dca.png"' not in external
    assert 'src="PNG/panel_calibration.png"' not in external


def test_external_section_hides_images_when_composite_mode(tmp_path, monkeypatch):
    from modules.stats import report as rp

    _cfg(monkeypatch, rp.cfg, DO_CALIBRATION=False)
    png = tmp_path / "PNG"
    png.mkdir()
    for name in ("roc_ext_ext.png", "calibration_ext_ext.png", "dca_ext_ext.png"):
        (png / name).write_bytes(b"png")
    rows = [{
        "display": "ext",
        "level": "ext",
        "token": "ext",
        "val_mode": "lock_threshold",
        "splits": {"ext": {
            "n": 10, "n1": 5, "n0": 5, "auc": 0.8,
            "panel": "roc_ext_ext.png",
            "cal": "calibration_ext_ext.png",
            "dca": "dca_ext_ext.png",
        }},
    }]

    normal = rp._external_section_html(rows, str(tmp_path))
    assert 'src="PNG/roc_ext_ext.png"' in normal
    assert 'src="PNG/calibration_ext_ext.png"' in normal
    assert 'src="PNG/dca_ext_ext.png"' in normal

    hidden = rp._external_section_html(rows, str(tmp_path), hide_panels=True)
    assert 'src="PNG/roc_ext_ext.png"' not in hidden
    assert 'src="PNG/calibration_ext_ext.png"' not in hidden
    assert 'src="PNG/dca_ext_ext.png"' not in hidden
    assert "External validation" in hidden
    assert "0.800" in hidden


def test_build_outcome_panels_external_routes_to_new_module(tmp_path, monkeypatch):
    from modules.stats import figure_panels as fp
    from modules.stats import figure_panels_ext as fpe

    _cfg(monkeypatch, fp.cfg, DO_DCA=False, DO_CALIBRATION=False)
    png = tmp_path / "PNG"
    png.mkdir()
    ext = [{"token": "ext", "display": "ext"}]
    called = []
    legacy = []
    monkeypatch.setattr(fpe, "build_validation_panels", lambda out_dir, ext_results: called.append((out_dir, ext_results)))
    monkeypatch.setattr(fp, "stitch_external_panels", lambda *a, **k: legacy.append("external"))
    monkeypatch.setattr(fp, "stitch_train_ext", lambda *a, **k: legacy.append("train_ext"))

    fp.build_outcome_panels(str(tmp_path), external_results=ext)

    assert called == [(str(tmp_path), ext)]
    assert legacy == []
    assert not (png / "panel_roc.png").exists()


def test_composite_section_is_between_last_tables_and_correlation(tmp_path, monkeypatch):
    from modules.stats import report as rp
    from modules.stats import figure_panels_ext as fpe
    from modules.utils import html_to_pdf

    _cfg(monkeypatch, rp.cfg, DRY_RUN=False, SAVE_TABLES=False)
    monkeypatch.setattr(rp.cfg, "GROUP_KEEP", [], raising=False)
    monkeypatch.setattr(rp.cfg, "GROUP_SOURCE_COL", "", raising=False)
    monkeypatch.setattr(rp.cfg, "OUTCOME_COLS", [], raising=False)
    monkeypatch.setattr(rp.cfg, "GROUP_DISPLAY_POS", "", raising=False)
    monkeypatch.setattr(rp.cfg, "GROUP_DISPLAY_NEG", "", raising=False)
    monkeypatch.setattr(rp.cfg, "OUTCOME_OUT_SUBDIR", False, raising=False)
    monkeypatch.setattr(rp.cfg, "DO_CORR", True, raising=False)
    monkeypatch.setattr(html_to_pdf, "write_results_pdf", lambda *a, **k: None)

    calls = {}
    def _fig(*a, **k):
        calls["fig"] = k
        return "<section>D-FIG</section>"
    def _ext(*a, **k):
        calls["ext"] = k
        return "<section>EXTERNAL-TABLES</section>"
    monkeypatch.setattr(rp, "_build_panel", lambda *a, **k: "<section>BASE</section>")
    monkeypatch.setattr(rp, "_assoc_sections_html", lambda *a, **k: [])
    monkeypatch.setattr(rp, "_table1_train_test_section", lambda *a, **k: "")
    monkeypatch.setattr(rp, "_table2_train_test_section", lambda *a, **k: "")
    monkeypatch.setattr(rp, "_block_cat_section", lambda *a, **k: "")
    monkeypatch.setattr(rp, "_figures_section_html", _fig)
    monkeypatch.setattr(rp, "_survival_section_html", lambda *a, **k: "")
    monkeypatch.setattr(rp, "_subgroup_section_html", lambda *a, **k: "")
    monkeypatch.setattr(rp, "_external_section_html", _ext)
    monkeypatch.setattr(rp, "_nri_idi_section_html", lambda *a, **k: "<section>NRI-TABLES</section>")
    monkeypatch.setattr(rp, "_agreement_section_html", lambda *a, **k: "<section>AGREEMENT-TABLES</section>")
    monkeypatch.setattr(rp, "_dag_section_html", lambda *a, **k: "<section>DAG</section>")
    monkeypatch.setattr(rp, "_mediation_section_html", lambda *a, **k: "<section>MEDIATION</section>")
    monkeypatch.setattr(fpe, "validation_figures_section_html", lambda *a, **k: "<section>VALIDATION-FIGURES</section>")

    corr = pd.DataFrame({
        "predictor": ["Score"], "ref": ["Age"], "spearman_rho": [0.5],
        "p_value": [0.01], "ci_lower": [0.2], "ci_upper": [0.7],
    })
    data = SimpleNamespace(all=None, train=None, test=None)
    html = rp.generate_results_html(
        data,
        {"rad": None, "clin": None},
        out_dir=str(tmp_path),
        corr_ref_tables=[corr],
        external_results=[{"token": "ext", "display": "ext", "splits": {"ext": {}}}],
    )

    assert calls["fig"]["external_mode"] is True
    assert calls["ext"]["hide_panels"] is True
    assert html.index("AGREEMENT-TABLES") < html.index("VALIDATION-FIGURES")
    assert html.index("VALIDATION-FIGURES") < html.index("G. Correlation")
    assert html.index("G. Correlation") < html.index("DAG")
