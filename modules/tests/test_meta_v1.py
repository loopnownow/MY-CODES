# -*- coding: utf-8 -*-
"""Data standard v1 meta sheet: reader, legacy tolerance, outcome gate, Cox drop."""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from modules import config as cfg
from modules.stats import data_io as dio
from modules.stats.data_io import _BINARY_MODEL_GROUP_FLAGS
from modules.utils.u_meta import META_FIELDS, read_meta_workbook, validate_outcomes


def _meta_df(rows) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=list(META_FIELDS))


def _write_cln(xlsx: Path, clin: pd.DataFrame) -> None:
    with pd.ExcelWriter(xlsx) as w:
        clin.to_excel(w, sheet_name="cln", index=False)


def _write_meta(xlsx: Path, rows, *, sheet: str = "meta") -> None:
    meta = _meta_df(rows)
    with pd.ExcelWriter(xlsx, mode="a", engine="openpyxl") as w:
        meta.to_excel(w, sheet_name=sheet, index=False)


def _toy_clin_multiclass() -> pd.DataFrame:
    labels = ["BCC", "CN", "SCC", "Other", "SK", "AK", "MM"]
    return pd.DataFrame({
        "Patient_ID": [f"P{i}" for i in range(len(labels) * 2)],
        "Pathology": labels * 2,
        "Age": list(range(40, 40 + len(labels) * 2)),
    })


def _turn_off_binary_modeling(monkeypatch) -> None:
    for key in _BINARY_MODEL_GROUP_FLAGS:
        monkeypatch.setattr(cfg, key, False, raising=False)


def _arm_load(monkeypatch, xlsx: Path) -> None:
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
    monkeypatch.setattr(cfg, "POSITIVE_GROUP_LABEL", "1", raising=False)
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


def test_read_meta_workbook_parses_workbook_and_columns(tmp_path):
    xlsx = tmp_path / "meta_v1.xlsx"
    rows = [
        {"scope": "workbook", "name": "standard_version", "value": "v1"},
        {"scope": "workbook", "name": "release_date", "value": None},
        {"scope": "column", "name": "Group", "outcome_candidate": "TRUE"},
        {"scope": "column", "name": "Age", "dtype": "numeric", "outcome_candidate": "false"},
        {"scope": "column", "name": "Time_to_Event", "outcome_candidate": " True "},
        {"scope": "column", "name": "NoteCol"},
    ]
    meta = _meta_df(rows)
    # Header is case/space tolerant, and the sheet name is matched case-insensitively.
    meta.columns = [c.replace("_", " ").title() for c in META_FIELDS]
    with pd.ExcelWriter(xlsx) as w:
        meta.to_excel(w, sheet_name="Meta", index=False)

    parsed = read_meta_workbook(xlsx)
    assert parsed is not None
    assert parsed["workbook"]["standard_version"] == "v1"
    assert parsed["workbook"]["release_date"] is None
    cols = parsed["columns"]
    assert cols["Group"]["outcome_candidate"] is True
    assert cols["Age"]["outcome_candidate"] is False
    assert cols["Age"]["dtype"] == "numeric"
    assert cols["Time_to_Event"]["outcome_candidate"] is True
    # Missing cell is None, not an invented False.
    assert cols["NoteCol"]["outcome_candidate"] is None


def test_legacy_meta_sheet_is_not_v1(tmp_path):
    old = tmp_path / "legacy_meta.xlsx"
    with pd.ExcelWriter(old) as w:
        pd.DataFrame({"key": ["run_date"], "value": ["2025-01-01"]}).to_excel(
            w, sheet_name="meta", index=False
        )
    assert read_meta_workbook(old) is None

    # A meta sheet with scope/name but no outcome_candidate is also not v1.
    no_outcome = tmp_path / "meta_no_outcome.xlsx"
    with pd.ExcelWriter(no_outcome) as w:
        pd.DataFrame({"scope": ["workbook"], "name": ["standard_version"]}).to_excel(
            w, sheet_name="meta", index=False
        )
    assert read_meta_workbook(no_outcome) is None


def test_header_only_v1_meta_is_detected(tmp_path):
    xlsx = tmp_path / "meta_header_only.xlsx"
    with pd.ExcelWriter(xlsx) as w:
        _meta_df([]).to_excel(w, sheet_name="meta", index=False)
    parsed = read_meta_workbook(xlsx)
    assert parsed is not None
    assert parsed["workbook"] == {}
    assert parsed["columns"] == {}


def test_validate_outcomes_lists_offenders():
    meta = {"columns": {
        "Group": {"outcome_candidate": True},
        "Pathology": {"outcome_candidate": False},
    }}
    assert validate_outcomes(meta, ["Group"]) == []
    issues = validate_outcomes(meta, ["Group", "Pathology", "MissingOutcome"])
    assert len(issues) == 2
    text = "\n".join(issues)
    assert "Pathology" in text and "MissingOutcome" in text
    assert "Group" not in text
    # Legacy workbooks (no meta) are exempt.
    assert validate_outcomes(None, ["Group"]) == []


def test_load_data_without_meta_still_runs(tmp_path, monkeypatch, capsys):
    xlsx = tmp_path / "no_meta.xlsx"
    _write_cln(xlsx, _toy_clin_multiclass())
    _arm_load(monkeypatch, xlsx)
    _turn_off_binary_modeling(monkeypatch)
    monkeypatch.setenv("RAD_PROJECT", str(tmp_path))

    data = dio.load_data(file=str(xlsx), ratio=1.0, seed=1)
    assert len(data.all.clin) == 14
    out = capsys.readouterr().out
    assert "no v1 meta sheet" in out
    assert "outcome meta check skipped" in out


def test_load_data_with_legacy_meta_still_runs(tmp_path, monkeypatch, capsys):
    xlsx = tmp_path / "legacy_meta_load.xlsx"
    _write_cln(xlsx, _toy_clin_multiclass())
    with pd.ExcelWriter(xlsx, mode="a", engine="openpyxl") as w:
        pd.DataFrame({"key": ["run_date"], "value": ["2025-01-01"]}).to_excel(
            w, sheet_name="meta", index=False
        )
    _arm_load(monkeypatch, xlsx)
    _turn_off_binary_modeling(monkeypatch)
    monkeypatch.setenv("RAD_PROJECT", str(tmp_path))

    data = dio.load_data(file=str(xlsx), ratio=1.0, seed=1)
    assert len(data.all.clin) == 14
    assert "no v1 meta sheet" in capsys.readouterr().out


def test_load_data_outcome_gate_passes_when_marked(tmp_path, monkeypatch):
    xlsx = tmp_path / "meta_pass.xlsx"
    _write_cln(xlsx, _toy_clin_multiclass())
    _write_meta(xlsx, [
        {"scope": "column", "name": "Pathology", "outcome_candidate": "true"},
    ])
    _arm_load(monkeypatch, xlsx)
    _turn_off_binary_modeling(monkeypatch)
    monkeypatch.setenv("RAD_PROJECT", str(tmp_path))

    data = dio.load_data(file=str(xlsx), ratio=1.0, seed=1)
    assert len(data.all.clin) == 14


@pytest.mark.parametrize("marked", ["false", None])
def test_load_data_outcome_gate_fails_loud(tmp_path, monkeypatch, marked):
    xlsx = tmp_path / f"meta_fail_{marked}.xlsx"
    _write_cln(xlsx, _toy_clin_multiclass())
    rows = [{"scope": "column", "name": "Age", "outcome_candidate": "false"}]
    if marked is not None:
        rows.append({
            "scope": "column", "name": "Pathology", "outcome_candidate": marked,
        })
    _write_meta(xlsx, rows)
    _arm_load(monkeypatch, xlsx)
    _turn_off_binary_modeling(monkeypatch)
    monkeypatch.setenv("RAD_PROJECT", str(tmp_path))

    with pytest.raises(ValueError, match="Pathology"):
        dio.load_data(file=str(xlsx), ratio=1.0, seed=1)


def test_load_data_drops_sparse_column_from_cox_source(tmp_path, monkeypatch):
    """A SKIPped, Cox-requested column >50% missing must not return via cox_source."""
    labels = ["BCC", "CN", "SCC", "Other", "SK", "AK", "MM"]
    n = len(labels) * 2
    clin = pd.DataFrame({
        "Patient_ID": [f"P{i}" for i in range(n)],
        "Pathology": labels * 2,
        "Age": list(range(40, 40 + n)),
        "Split": ["train"] * len(labels) + ["test"] * len(labels),
        "Sparse": [None] * len(labels) + [1.0] * len(labels),
    })
    xlsx = tmp_path / "cox_source_drop.xlsx"
    _write_cln(xlsx, clin)
    _write_meta(xlsx, [
        {"scope": "column", "name": "Pathology", "outcome_candidate": "true"},
    ])
    _arm_load(monkeypatch, xlsx)
    _turn_off_binary_modeling(monkeypatch)
    monkeypatch.setattr(cfg, "SPLIT_COL", "Split", raising=False)
    monkeypatch.setattr(cfg, "SKIP_CLIN_FEATURES", ["Sparse"], raising=False)
    monkeypatch.setattr(
        cfg, "COX_MODELS", [{"terms": ["Sparse"], "ref": {}}], raising=False
    )
    monkeypatch.setenv("RAD_PROJECT", str(tmp_path))

    data = dio.load_data(file=str(xlsx), ratio=1.0, seed=1)
    assert "Sparse" not in data.all.clin.columns
    assert "Sparse" not in data.cox_clin.columns
    receipt = tmp_path / "ref" / "qc_missingness_drop.json"
    assert receipt.is_file()
    assert "Sparse" in receipt.read_text(encoding="utf-8")
