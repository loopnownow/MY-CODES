# -*- coding: utf-8 -*-
"""t2766s12345: multiclass load without modeling must not force POSITIVE_GROUP_LABEL."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from modules import config as cfg
from modules.stats import data_io as dio
from modules.stats.data_io import (
    _BINARY_MODEL_GROUP_FLAGS,
    _binary_model_group_needed,
    _collapse_extra_groups_for_model,
)


def _turn_off_binary_modeling(monkeypatch) -> None:
    for key in _BINARY_MODEL_GROUP_FLAGS:
        monkeypatch.setattr(cfg, key, False, raising=False)


def _arm_load(monkeypatch, xlsx: Path, *, positive: str = "1") -> None:
    monkeypatch.setattr(cfg, "INPUT", str(xlsx), raising=False)
    monkeypatch.setattr(cfg, "CLIN_SHEET", "cln", raising=False)
    monkeypatch.setattr(cfg, "RAD_SHEET", "", raising=False)
    monkeypatch.setattr(cfg, "RAD_PATH", "", raising=False)
    monkeypatch.setattr(cfg, "CLIN_PATH", "", raising=False)
    monkeypatch.setattr(cfg, "DO_EXCLUDE_SAMPLES", False, raising=False)
    monkeypatch.setattr(cfg, "MODALITY_BLOCKS", [], raising=False)
    monkeypatch.setattr(cfg, "OUTCOME_COLS", ["Pathology"], raising=False)
    monkeypatch.setattr(cfg, "GROUP_SOURCE_COL", "Pathology", raising=False)
    monkeypatch.setattr(cfg, "GROUP_KEEP", [], raising=False)
    monkeypatch.setattr(cfg, "GROUP_FROM_ID", False, raising=False)
    monkeypatch.setattr(cfg, "POSITIVE_GROUP_LABEL", positive, raising=False)
    monkeypatch.setattr(cfg, "GROUP_COL_KEYWORD", "Group", raising=False)
    monkeypatch.setattr(cfg, "CLIN_ID_COL", "Patient_ID", raising=False)
    monkeypatch.setattr(cfg, "SPLIT_COL", "", raising=False)
    monkeypatch.setattr(cfg, "SKIP_CLIN_FEATURES", [], raising=False)
    monkeypatch.setattr(cfg, "TRAIN_RATIO", 1.0, raising=False)
    monkeypatch.setattr(cfg, "SEED", 66666, raising=False)
    monkeypatch.setattr(cfg, "EXTERNAL_TESTS", [], raising=False)
    monkeypatch.setattr(cfg, "SUBGROUP_COL", "", raising=False)
    monkeypatch.setattr(cfg, "SURVIVAL_TIME_COL", "", raising=False)
    monkeypatch.setattr(cfg, "TD_IPCW_STATUS_COL", "", raising=False)
    monkeypatch.setattr(cfg, "DO_READER_AGREEMENT", True, raising=False)
    dio._RAW_TABLE_CACHE.clear()


def _toy_multiclass_xlsx(tmp_path: Path) -> Path:
    labels = ["BCC", "CN", "SCC", "Other", "SK", "AK", "MM"]
    clin = pd.DataFrame(
        {
            "Patient_ID": [f"P{i}" for i in range(len(labels) * 2)],
            "Pathology": labels * 2,
            "Age": list(range(40, 40 + len(labels) * 2)),
            "D1_woAI": labels * 2,
        }
    )
    xlsx = tmp_path / "toy_multiclass.xlsx"
    with pd.ExcelWriter(xlsx) as w:
        clin.to_excel(w, sheet_name="cln", index=False)
    return xlsx


def test_binary_model_group_needed_off_when_agreement_only(monkeypatch):
    _turn_off_binary_modeling(monkeypatch)
    monkeypatch.setattr(cfg, "DO_READER_AGREEMENT", True, raising=False)
    assert _binary_model_group_needed() is False


def test_binary_model_group_needed_on_when_clin_modeling(monkeypatch):
    _turn_off_binary_modeling(monkeypatch)
    monkeypatch.setattr(cfg, "DO_CLIN", True, raising=False)
    assert _binary_model_group_needed() is True


def test_collapse_still_rejects_invalid_positive_when_modeling(monkeypatch):
    monkeypatch.setattr(cfg, "POSITIVE_GROUP_LABEL", "1", raising=False)
    monkeypatch.setattr(cfg, "GROUP_DISPLAY_NEG", "", raising=False)
    raw = pd.DataFrame(
        {"Group": ["BCC", "CN", "SCC", "Other", "SK", "AK", "MM"], "Age": range(7)}
    )
    with pytest.raises(ValueError, match="POSITIVE_GROUP_LABEL"):
        _collapse_extra_groups_for_model(raw)


def test_load_data_agreement_only_multiclass_without_valid_positive(
    tmp_path, monkeypatch
):
    """Agreement-only + multiclass + POSITIVE_GROUP_LABEL='1' must load."""
    xlsx = _toy_multiclass_xlsx(tmp_path)
    _arm_load(monkeypatch, xlsx, positive="1")
    _turn_off_binary_modeling(monkeypatch)

    data = dio.load_data(file=str(xlsx), ratio=1.0, seed=1)
    assert len(data.all.clin) == 14
    # Pathology kept on clin feature frame (agreement gold lives there).
    assert "Pathology" in data.all.clin.columns or "D1_woAI" in data.all.clin.columns
    # Modeling Group was not collapsed to one-vs-rest.
    assert set(data.all.label.tolist()) == {0}
    # prekeep / baseline still has all seven Pathology levels when available
    if data.baseline_group is not None:
        assert data.baseline_group.nunique() == 7


def test_load_data_modeling_on_multiclass_invalid_positive_still_rejected(
    tmp_path, monkeypatch
):
    """Modeling on + multiclass + invalid POSITIVE_GROUP_LABEL still raises."""
    xlsx = _toy_multiclass_xlsx(tmp_path)
    _arm_load(monkeypatch, xlsx, positive="1")
    _turn_off_binary_modeling(monkeypatch)
    monkeypatch.setattr(cfg, "DO_CLIN", True, raising=False)

    with pytest.raises(ValueError, match="POSITIVE_GROUP_LABEL"):
        dio.load_data(file=str(xlsx), ratio=1.0, seed=1)


def test_load_data_modeling_on_multiclass_valid_positive_collapses(
    tmp_path, monkeypatch
):
    xlsx = _toy_multiclass_xlsx(tmp_path)
    _arm_load(monkeypatch, xlsx, positive="SCC")
    _turn_off_binary_modeling(monkeypatch)
    monkeypatch.setattr(cfg, "DO_CLIN", True, raising=False)
    monkeypatch.setattr(cfg, "GROUP_DISPLAY_NEG", "non_SCC", raising=False)

    data = dio.load_data(file=str(xlsx), ratio=1.0, seed=1)
    assert set(data.all.label.tolist()) == {0, 1}
    assert int((data.all.label == 1).sum()) == 2  # SCC appears twice


def test_load_data_drops_gt50_missing_on_train(tmp_path, monkeypatch):
    """Analysis entry drops only >50% missing on train; protected/50% columns stay."""
    labels = ["BCC", "CN", "SCC", "Other", "SK", "AK", "MM"]
    n = len(labels) * 2
    clin = pd.DataFrame({
        "Patient_ID": [f"P{i}" for i in range(n)],
        "Pathology": labels * 2,
        "Age": list(range(40, 40 + n)),
        "Split": ["train"] * len(labels) + ["test"] * len(labels),
        "Sparse": [None] * len(labels) + [1.0] * len(labels),
        "Half": [None] * 4 + [1.0] * 3 + [None] * len(labels),
        "Keep": [None] * 3 + [1.0] * 4 + [None] * len(labels),
    })
    xlsx = tmp_path / "toy_split_missing.xlsx"
    with pd.ExcelWriter(xlsx) as w:
        clin.to_excel(w, sheet_name="cln", index=False)
    _arm_load(monkeypatch, xlsx, positive="1")
    _turn_off_binary_modeling(monkeypatch)
    monkeypatch.setattr(cfg, "SPLIT_COL", "Split", raising=False)
    monkeypatch.setenv("RAD_PROJECT", str(tmp_path))
    dio._RAW_TABLE_CACHE.clear()

    data = dio.load_data(file=str(xlsx), ratio=1.0, seed=1)
    cols = set(data.all.clin.columns)
    assert "Sparse" not in cols and "Half" not in cols  # train 100% / 57% > 50%
    assert "Keep" in cols  # train 43% (and whole-cohort 50%) stays
    receipt = tmp_path / "ref" / "qc_missingness_drop.json"
    assert receipt.is_file()
    text = receipt.read_text(encoding="utf-8")
    assert "Sparse" in text and "Half" in text
