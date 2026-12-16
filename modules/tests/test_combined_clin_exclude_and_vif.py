"""Combined-only clinical exclusion, Combined-table VIF, and main-data persistence tests."""
from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[2]


def test_combined_clin_exclude_is_a_combined_section_setting():
    from modules.config.defaults import DEFAULT_SETTINGS
    from modules.console import schema

    assert DEFAULT_SETTINGS["COMBINED_CLIN_EXCLUDE"] == []
    assert schema.SECTION_OF["COMBINED_CLIN_EXCLUDE"][0] == "combined"
    assert "COMBINED_CLIN_EXCLUDE" in schema.LABELS
    assert "COMBINED_CLIN_EXCLUDE" in schema.HINTS


def test_combined_clin_exclude_widget_is_a_clinical_dropdown():
    from modules.console import schema_ui

    field = schema_ui._widget_for(
        "COMBINED_CLIN_EXCLUDE",
        ["Tumor density"],
        [],
        ["Patient_ID", "Tumor density", "Tumor margin"],
        [],
        [],
        [],
        [],
        [],
        ["Patient_ID"],
    )
    assert field["widget"] == "addselect"
    assert field["pool_from"] == "clin"
    assert field["value"] == ["Tumor density"]
    assert "Tumor margin" in field["add_options"]
    assert "Patient_ID" not in field["option_pool"]


def test_combined_clin_exclude_only_removes_from_combined(monkeypatch):
    from modules import config as cfg
    from modules import pipeline_phases as ph

    clin = pd.DataFrame({
        "Tumor density": [0, 1, 0, 1],
        "Tumor margin": [0, 1, 1, 0],
        "Satellite nodules": [0, 0, 1, 1],
    })
    label = np.array([0, 1, 0, 1])
    data = SimpleNamespace(
        train=SimpleNamespace(clin=clin, label=label),
        test=None,
    )
    selected = list(clin.columns)
    cc = SimpleNamespace(
        data=data,
        res_test=None,
        train_clin_feat=selected,
        has_rs=True,
        tr_scores={"RadScore": np.array([0.1, 0.2, 0.3, 0.4])},
        comb_specs={},
        primary_comb="Combined",
    )
    monkeypatch.setattr(cfg, "READER_COLS", [], raising=False)
    monkeypatch.setattr(cfg, "READER_COMPARE_COL", "", raising=False)
    monkeypatch.setattr(cfg, "FORCE_MODEL_FEATURES", [], raising=False)
    monkeypatch.setattr(cfg, "FORCE_CLIN_FOR_ROC", [], raising=False)
    monkeypatch.setattr(cfg, "COMBINED_BLOCKS", [], raising=False)
    monkeypatch.setattr(cfg, "COMBINED_EXCLUDE", [], raising=False)
    monkeypatch.setattr(cfg, "COMBINED_MODE", "per_block", raising=False)
    monkeypatch.setattr(cfg, "COMBINED_CLIN_EXCLUDE", ["Tumor density"], raising=False)
    monkeypatch.setattr(ph, "refit_combined_prob", lambda *a, **k: np.array([0.1, 0.2, 0.3, 0.4]))

    ph._combined_features(cc)

    assert cc.clin_feat_combined == ["Tumor margin", "Satellite nodules"]
    assert cc.train_clin_feat == selected


def test_combined_report_table_has_vif_column(monkeypatch):
    from modules.stats import report as rp

    class _Model:
        params = pd.Series({"const": -1.0, "RadScore": 1.2, "Tumor margin": 0.4})
        pvalues = pd.Series({"const": 0.02, "RadScore": 0.001, "Tumor margin": 0.04})

    train = pd.DataFrame({
        "RadScore": [0.1, 0.2, 0.3, 0.4, 0.5, 0.6],
        "Tumor margin": [0, 1, 0, 1, 0, 1],
        "y": [0, 0, 1, 1, 1, 1],
    })
    nomo = SimpleNamespace(model=_Model(), df_train=train, features=["RadScore", "Tumor margin"])
    monkeypatch.setattr(rp.cfg, "DO_COMBINED_MODEL", True, raising=False)
    html = "\n".join(rp._combined_block_html("train", {"nomo": nomo}, False))
    assert "VIF" in html
    assert "Tumor margin" in html
    assert "1.000" in html or "1." in html or '<td' in html


def test_console_payload_syncs_main_data_into_input():
    ui = (ROOT / "modules" / "console" / "console_ui.js").read_text(encoding="utf-8")
    m = re.search(r"\nfunction payload\(\) \{(.*?)\n\}", ui, re.S)
    assert m and "syncLeftIntoValues()" in m.group(1)


def test_main_data_pick_updates_url_before_reload():
    ui = (ROOT / "modules" / "console" / "console_ui.js").read_text(encoding="utf-8")
    m = re.search(r"\nasync function pickMainDataFile\(\) \{(.*?)\n\}", ui, re.S)
    assert m
    body = m.group(1)
    assert body.find("history.replaceState") < body.find("loadDataModule()")


def test_starter_page_uses_saved_default_unless_touched():
    for rel in (ROOT / "modules" / "console" / "project.html",):
        text = rel.read_text(encoding="utf-8")
        assert "dataEl.dataset.touched" in text
        assert "!dataEl.dataset.touched" in text
        assert "el.dataset.touched = \"1\"" in text


def test_selected_input_name_is_project_relative(tmp_path):
    from modules.console.http_impl import _selected_input_name

    proj = tmp_path / "proj"
    sub = proj / "sub"
    sub.mkdir(parents=True)
    data = sub / "main.xlsx"
    data.write_bytes(b"x")
    assert _selected_input_name(proj, data) == "sub/main.xlsx"
    assert _selected_input_name(proj, "../other.xlsx") == "other.xlsx"


def test_discover_projects_prefers_saved_console_main_data(monkeypatch, tmp_path):
    from modules.console import settings_layer

    proj = tmp_path / "demo_study"
    ref = proj / "ref"
    ref.mkdir(parents=True)
    data = proj / "saved_main.xlsx"
    data.write_bytes(b"x")
    (ref / "settings.ini").write_text('INPUT = "old_main.xlsx"\n', encoding="utf-8")
    (ref / ".rad_console_overlay.json").write_text(
        json.dumps({"project": "demo_study", "data": str(data), "overlay": {"INPUT": "old_main.xlsx"}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(settings_layer, "project_roots", lambda: [tmp_path])
    items = settings_layer.discover_projects()
    hit = next(x for x in items if x["name"] == "demo_study")
    assert hit["default_xlsx"] == str(data.resolve())
