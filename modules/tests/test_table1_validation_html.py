"""B. Table 1 Validation block built from pipeline external layers."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd

from modules import config as cfg
from modules.stats import data_io as dio
from modules.stats import report as report_mod
from modules.stats.report import (
    _table1_multiheader_html,
    _table1_train_test_section,
    _table1_validation_tables,
)


def _tbl(cell_mhe: str, cell_non: str, p: str) -> pd.DataFrame:
    return pd.DataFrame({
        "Variable": ["Age (y)"],
        "MHE=4": [cell_mhe],
        "non-MHE=4": [cell_non],
        "P value": [p],
        "_is_level": [False],
    })


def test_multiheader_accepts_validation_block():
    train = _tbl("72.00±1.00", "70.00±1.00", "0.010")
    test = _tbl("73.00±1.00", "71.00±1.00", "0.020")
    validation = _tbl("74.00±1.00", "72.00±1.00", "0.030")
    html = _table1_multiheader_html(
        train, test, validation_tables=[("Validation", validation)],
    )
    assert 'colspan="2">Validation</th>' in html
    assert "P value (Validation)" in html
    assert "P value (Train)" in html and "P value (Test)" in html
    assert "<th>MHE</th>" in html and "<th>non-MHE</th>" in html
    assert "74.00±1.00" in html and "72.00±1.00" in html
    assert "0.030" in html


def test_multiheader_no_validation_keeps_old_layout():
    train = _tbl("72.00±1.00", "70.00±1.00", "0.010")
    test = _tbl("73.00±1.00", "71.00±1.00", "0.020")
    html = _table1_multiheader_html(train, test)
    assert "Validation" not in html
    assert "P value (Train)" in html and "P value (Test)" in html


def test_validation_table_built_from_external_layer(monkeypatch):
    monkeypatch.setattr(cfg, "GROUP_DISPLAY_POS", "MHE", raising=False)
    monkeypatch.setattr(cfg, "GROUP_DISPLAY_NEG", "non-MHE", raising=False)
    monkeypatch.setattr(dio, "CLIN_VAR_TYPES", {"Age (y)": "continuous"})
    layer = SimpleNamespace(
        clin=pd.DataFrame({"Age (y)": [72.0, 74.0, 70.0, 72.0, 70.0, 71.0, 69.0, 70.0]}),
        label=np.array([1, 1, 1, 1, 0, 0, 0, 0]),
        group=pd.Series(["MHE"] * 4 + ["non-MHE"] * 4),
    )
    tables = _table1_validation_tables([{"name": "ext", "data": layer}])
    assert [label for label, _ in tables] == ["Validation"]
    df = tables[0][1]
    assert "MHE=4" in df.columns and "non-MHE=4" in df.columns
    assert "P value" in df.columns
    assert df.loc[df["Variable"] == "Age (y)", "MHE=4"].iloc[0] == "72.00±1.63"


def test_multiple_external_layers_use_layer_names(monkeypatch):
    monkeypatch.setattr(cfg, "GROUP_DISPLAY_POS", "MHE", raising=False)
    monkeypatch.setattr(cfg, "GROUP_DISPLAY_NEG", "non-MHE", raising=False)
    monkeypatch.setattr(dio, "CLIN_VAR_TYPES", {"Age (y)": "continuous"})
    layer = SimpleNamespace(
        clin=pd.DataFrame({"Age (y)": [72.0, 74.0, 70.0, 72.0, 70.0, 71.0, 69.0, 70.0]}),
        label=np.array([1, 1, 1, 1, 0, 0, 0, 0]),
        group=pd.Series(["MHE"] * 4 + ["non-MHE"] * 4),
    )
    tables = _table1_validation_tables([
        {"name": "ext1", "data": layer},
        {"name": "ext2", "data": layer},
    ])
    assert [label for label, _ in tables] == ["Validation (ext1)", "Validation (ext2)"]


def test_train_test_section_includes_validation_block(monkeypatch):
    monkeypatch.setattr(cfg, "DO_BASELINE_TRAIN_TEST", True, raising=False)
    monkeypatch.setattr(cfg, "GROUP_DISPLAY_POS", "MHE", raising=False)
    monkeypatch.setattr(cfg, "GROUP_DISPLAY_NEG", "non-MHE", raising=False)
    monkeypatch.setattr(dio, "CLIN_VAR_TYPES", {"Age (y)": "continuous"})
    train = SimpleNamespace(table1=_tbl("72.00±1.00", "70.00±1.00", "0.010"))
    test = SimpleNamespace(table1=_tbl("73.00±1.00", "71.00±1.00", "0.020"))
    layer = SimpleNamespace(
        clin=pd.DataFrame({"Age (y)": [72.0, 74.0, 70.0, 72.0, 70.0, 71.0, 69.0, 70.0]}),
        label=np.array([1, 1, 1, 1, 0, 0, 0, 0]),
        group=pd.Series(["MHE"] * 4 + ["non-MHE"] * 4),
    )
    html = _table1_train_test_section(
        {"clin": train}, {"clin": test},
        external_layers=[{"name": "ext", "data": layer}],
    )
    assert "B. Table 1" in html
    assert 'colspan="2">Validation</th>' in html
    assert "P value (Validation)" in html
    assert "<th>MHE</th>" in html and "<th>non-MHE</th>" in html
    assert "<th>n=4</th>" in html
    assert "Age (y)" in html


def test_generate_results_html_forwards_external_layers(monkeypatch, tmp_path):
    monkeypatch.setattr(cfg, "DO_CORR", False, raising=False)
    monkeypatch.setattr(cfg, "DO_PARTIAL", False, raising=False)
    monkeypatch.setattr(cfg, "DO_HEATMAP", False, raising=False)
    monkeypatch.setattr(cfg, "DO_NRI", False, raising=False)
    monkeypatch.setattr(cfg, "DRY_RUN", False, raising=False)
    captured = {}

    def fake_section(res_train, res_test, data=None, external_layers=None):
        captured["external_layers"] = external_layers
        return ""

    monkeypatch.setattr(report_mod, "_table1_train_test_section", fake_section)
    layer = SimpleNamespace(clin=pd.DataFrame(), label=np.array([]),
                            group=pd.Series(dtype=str), rad=None)
    data = SimpleNamespace(
        all=SimpleNamespace(), train=SimpleNamespace(), test=SimpleNamespace(),
    )
    out = report_mod.generate_results_html(
        data,
        {"clin": SimpleNamespace(table1=pd.DataFrame()), "rad": None},
        external_layers=[{"name": "ext", "data": layer}],
        out_dir=str(tmp_path),
    )
    assert out
    assert captured["external_layers"][0]["name"] == "ext"
