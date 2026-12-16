"""文本编码：自动识别、等级数 < 上限自动编码、手改优先、超限列不静默。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from modules import config as cfg
from modules.config.blocks import normalize_blocks
from modules.stats import data_io, text_encode


@pytest.fixture(autouse=True)
def _defaults(monkeypatch):
    monkeypatch.setattr(cfg, "TEXT_ENCODE", {}, raising=False)
    monkeypatch.setattr(cfg, "TEXT_ENCODE_AUTO", True, raising=False)
    monkeypatch.setattr(cfg, "TEXT_ENCODE_MAX_LEVELS", 5, raising=False)
    monkeypatch.setattr(cfg, "RAD_FEATURE_PREFIX_EXCLUDE", [], raising=False)
    monkeypatch.setattr(cfg, "RAD_ID_COL", "Patient_ID", raising=False)


def _frame():
    return pd.DataFrame({
        "Patient_ID": ["P1", "P2", "P3", "P4"],
        "echo": ["Mixed", "Isoechoic", "Hyperechoic", "Mixed"],
        "num": [1.0, 2.0, 3.0, 4.0],
        "many": ["a", "b", "c", "d"],
    })


def test_detect_and_auto_codes():
    det = text_encode.detect_text_columns({"US": _frame()}, limit=4)
    cols = {d["column"]: d for d in det}
    assert "num" not in cols and "Patient_ID" not in cols
    assert cols["echo"]["n_levels"] == 3 and not cols["echo"]["over_cap"]  # 3 < 4
    assert cols["echo"]["levels"] == ["Hyperechoic", "Isoechoic", "Mixed"]
    assert cols["many"]["over_cap"] is True  # 4 ≥ 4
    assert text_encode.default_codes(["10", "2"]) == {"10": 10.0, "2": 2.0}
    assert text_encode.default_codes(["Negative", "Positive"]) == {"Negative": 0.0, "Positive": 1.0}
    assert text_encode.default_codes(["Yes", "No"]) == {"Yes": 1.0, "No": 0.0}
    assert text_encode.default_codes(["B", "A"]) == {"B": 0.0, "A": 1.0}
    assert text_encode.default_codes(["Hyperechoic", "Hypoechoic", "Isoechoic", "Mixed"]) == {
        "Hyperechoic": 1.0, "Hypoechoic": 2.0, "Isoechoic": 3.0, "Mixed": 4.0,
    }


def test_cap_is_exclusive_four_levels_encoded_five_dropped():
    four = (["a", "b", "c", "d"] * 6)[:24]
    five = (["a", "b", "c", "d", "e"] * 5)[:24]
    df = pd.DataFrame({"four": four, "five": five})
    det = {d["column"]: d for d in text_encode.detect_text_columns({"US": df}, limit=5)}
    assert det["four"]["over_cap"] is False
    assert det["five"]["over_cap"] is True
    out = text_encode.prepare_frame(df, frame_label="US", limit=5)
    assert list(out.columns) == ["four"]
    assert list(out["four"].head(4)) == [1.0, 2.0, 3.0, 4.0]


def test_two_levels_always_encoded_even_at_cap_two(monkeypatch):
    monkeypatch.setattr(cfg, "TEXT_ENCODE_MAX_LEVELS", 2, raising=False)
    df = pd.DataFrame({"bin": (["Yes", "No"] * 6)[:12], "three": (["a", "b", "c"] * 4)[:12]})
    out = text_encode.prepare_frame(df, frame_label="US")
    assert list(out.columns) == ["bin"]
    assert set(out["bin"].tolist()) == {0.0, 1.0}


def test_normalize_spec_rejects_non_numeric():
    assert text_encode.normalize_spec(None) == {}
    with pytest.raises(ValueError, match="编码必须是数字"):
        text_encode.normalize_spec({"echo": {"Mixed": "x"}})


def test_prepare_frame_auto_encodes_and_keeps_manual():
    df = _frame()
    cfg.TEXT_ENCODE = {"echo": {"Mixed": 9.0}}
    out = text_encode.prepare_frame(df, frame_label="US")
    assert list(out["echo"]) == [9.0, 2.0, 1.0, 9.0]  # 手写 Mixed=9；其余自动（字典序）
    assert pd.api.types.is_numeric_dtype(out["num"])


def test_prepare_frame_drops_over_cap_column():
    cfg.TEXT_ENCODE_MAX_LEVELS = 2
    out = text_encode.prepare_frame(_frame(), frame_label="US")
    assert "many" not in out.columns
    assert "echo" not in out.columns  # 3 等级 ≥ 上限 2，也不自动编码


def test_unmapped_level_becomes_nan():
    df = _frame()
    fixed, rep = text_encode.apply(df, {"echo": {"Mixed": 1.0}}, frame_label="US")
    assert rep["unmapped"]["echo"] == ["Hyperechoic", "Isoechoic"]
    assert np.isnan(fixed["echo"].iloc[1])


def test_block_kind_default_and_validation():
    specs = normalize_blocks([{"name": "US", "method": "logistic"}])
    assert specs[0].kind == "rad"
    specs = normalize_blocks([{"name": "US", "method": "logistic", "kind": "clin"}])
    assert specs[0].kind == "clin"
    with pytest.raises(ValueError, match="kind"):
        normalize_blocks([{"name": "US", "kind": "image"}])


def test_prepare_blocks_encodes_clin_kind():
    raw = _frame().rename(columns={"Patient_ID": "Patient_ID"})
    specs = {
        "US": normalize_blocks(
            [{"name": "US", "method": "logistic", "kind": "clin"}]
        )[0]
    }
    ids = ["P1", "P2", "P3", "P4"]
    blocks = data_io._prepare_blocks({"US": raw}, ids, specs)
    us = blocks["US"]
    assert pd.api.types.is_numeric_dtype(us["echo"])
    assert "many" in us.columns and pd.api.types.is_numeric_dtype(us["many"])  # 4 等级 <5 → 自动编码


def test_prepare_blocks_encodes_rad_kind_too():
    """kind=rad 的组学块也要把文本列编码后入模（不再直接排除）。"""
    raw = _frame()
    specs = {"CTA": normalize_blocks([{"name": "CTA", "method": "logistic"}])[0]}
    ids = ["P1", "P2", "P3", "P4"]
    blocks = data_io._prepare_blocks({"CTA": raw}, ids, specs)
    cta = blocks["CTA"]
    assert pd.api.types.is_numeric_dtype(cta["echo"])
    assert list(cta["echo"]) == [3.0, 2.0, 1.0, 3.0]  # 字典序：Hyperechoic 1、Isoechoic 2、Mixed 3


def test_prepare_blocks_leaves_text_when_switch_off(monkeypatch):
    monkeypatch.setattr(cfg, "ENCODE_BLOCK_TEXT", False, raising=False)
    raw = _frame()
    specs = {"CTA": normalize_blocks([{"name": "CTA", "method": "logistic"}])[0]}
    blocks = data_io._prepare_blocks({"CTA": raw}, ["P1", "P2", "P3", "P4"], specs)
    assert not pd.api.types.is_numeric_dtype(blocks["CTA"]["echo"])


def test_prepare_blocks_drops_all_empty_columns():
    """整列空值列先去掉（不是文本、也不能建模）；有值的数值列不受影响。"""
    raw = _frame()
    raw["blank"] = [None, None, None, None]
    specs = {"CTA": normalize_blocks([{"name": "CTA", "method": "logistic"}])[0]}
    blocks = data_io._prepare_blocks({"CTA": raw}, ["P1", "P2", "P3", "P4"], specs)
    cta = blocks["CTA"]
    assert "blank" not in cta.columns
    assert "num" in cta.columns and pd.api.types.is_numeric_dtype(cta["num"])


def test_encoded_block_levels_keep_original_labels():
    """编码后 Table 1/2 与列线图要显示原始文字（Hyperechoic…），不是 0/1/2。"""
    data_io.CLIN_LEVEL_MAPS = {}
    data_io.CLIN_VAR_TYPES = {}
    specs = {"CTA": normalize_blocks([{"name": "CTA", "method": "logistic"}])[0]}
    data_io._prepare_blocks({"CTA": _frame()}, ["P1", "P2", "P3", "P4"], specs)
    rev = data_io.CLIN_LEVEL_MAPS.get("echo") or {}
    assert rev.get(1.0) == "Hyperechoic"
    assert rev.get(3.0) == "Mixed"
    assert data_io.CLIN_VAR_TYPES.get("echo") == "categorical"


def test_missing_literal_is_na_not_a_category():
    """Literal Missing is NA for detection, encoding and binary (no 3rd class)."""
    df = pd.DataFrame({
        "bin": ["Positive", "Negative", "Missing", "Positive", "Missing", "Negative"],
        "num": [1.0, "Missing", 3.0, 4.0, 5.0, 6.0],
    })
    det = {d["column"]: d for d in text_encode.detect_text_columns({"X": df}, limit=5)}
    assert det["bin"]["levels"] == ["Negative", "Positive"]
    assert det["bin"]["n_levels"] == 2
    out, rep = text_encode.apply(df, {"bin": {"Negative": 0.0, "Positive": 1.0}}, "X")
    assert out["bin"].tolist()[0] == 1.0
    assert out["bin"].tolist()[1] == 0.0
    assert np.isnan(out["bin"].tolist()[2])
    assert "Missing" not in (rep["unmapped"].get("bin") or [])
    assert "Missing" not in text_encode.detect_text_columns({"X": df}, limit=5)[0]["levels"]


def test_impute_normalizes_missing_literal_before_imputation():
    from modules.utils.u_impute import normalize_missing_literal, z_impute

    df = pd.DataFrame({
        "Group": ["A"] * 6,
        "num": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
        "cat": ["a", "Missing", "a", "b", "Missing", "b"],
    })
    norm = normalize_missing_literal(df)
    assert norm["cat"].isna().sum() == 2
    out = z_impute(
        df, method="median", include_categorical=True,
        categorical_cols=["cat"], align_decimals=False, verbose=False,
    )
    assert out is not None
    assert "Missing" not in set(out["cat"].dropna().astype(str))
    assert out["cat"].isna().sum() == 0


def test_analysis_missingness_drop_strictly_over_half_on_train(monkeypatch, tmp_path):
    monkeypatch.setattr(cfg, "OUTCOME_COLS", ["out"], raising=False)
    monkeypatch.setattr(cfg, "SPLIT_COL", "Split", raising=False)
    monkeypatch.setattr(cfg, "SURVIVAL_TIME_COL", "", raising=False)
    monkeypatch.setattr(cfg, "TD_IPCW_TIME_COL", "", raising=False)
    monkeypatch.setattr(cfg, "GROUP_SOURCE_COL", "", raising=False)
    monkeypatch.setattr(cfg, "SUBGROUP_COL", "", raising=False)
    monkeypatch.setattr(cfg, "CLIN_ID_COL", "Patient_ID", raising=False)
    monkeypatch.setattr(cfg, "RAD_ID_COL", "Patient_ID", raising=False)
    monkeypatch.setenv("RAD_PROJECT", str(tmp_path))

    df = pd.DataFrame({
        "Patient_ID": ["P1", "P2", "P3", "P4"],
        "Split": ["train", "train", "test", "test"],
        "Group": ["A", "B", "A", "B"],
        "half": [1.0, None, 3.0, None],        # train 50% -> keep
        "over": [None, None, 1.0, 2.0],        # train 100% -> drop
        "out": [None, None, None, None],       # outcome -> never drop
    })
    dropped = data_io._analysis_missingness_drop(
        {"clin": df}, np.array([0, 1]), "train"
    )
    assert "over" in dropped and dropped["over"] == 1.0
    assert "half" not in dropped
    assert "Patient_ID" in df.columns and "Split" in df.columns
    assert "Group" in df.columns and "out" in df.columns
    assert "over" not in df.columns
    receipt = tmp_path / "ref" / "qc_missingness_drop.json"
    assert receipt.is_file()
    assert "over" in receipt.read_text(encoding="utf-8")
