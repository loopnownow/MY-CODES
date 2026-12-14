"""FALSE_CLASS_EXTERNAL：外验逐例错分块（锁定训练阈值）+ false_classification_ext 工作表。

覆盖：
  1. 默认关（DEFAULT_SETTINGS）；
  2. 有 train 锁 → 逐例 TP/TN/FP/FN 与该层 ROC 表的 SEN/SPE 严格同源，Thr_Source=locked_train；
  3. 缺 train 锁 → 整列 NA + Thr_Source=NA_no_train_lock + Note 说明（不在外验上重拟合）；
  4. 追加工作表时只增不减：开发队列 false_classification 与排除名单 exc 原样保留、幂等。
"""
from __future__ import annotations

import numpy as np
import openpyxl
import pandas as pd
import pytest

from modules.config.defaults import DEFAULT_SETTINGS
from modules.stats import curves_roc as roc
from modules.stats.false_class import (
    EXT_SHEET_DEFAULT,
    append_external_false_class_sheet,
    build_external_false_class_block,
    save_false_classification_xlsx,
)


def _quiet_roc(monkeypatch) -> None:
    monkeypatch.setattr(roc.cfg, "DO_ROC", False, raising=False)
    monkeypatch.setattr(roc.cfg, "ROC_PLOT_EXCLUDE", [], raising=False)
    monkeypatch.setattr(roc.cfg, "BOOTSTRAP_N", 20, raising=False)


def _synth(seed: int = 0):
    rng = np.random.RandomState(seed)
    n_tr, n_ext = 90, 60

    def _one(n):
        x = rng.normal(size=n)
        y = (x + rng.normal(scale=0.5, size=n) > 0).astype(int)
        if y.min() == y.max():
            y[0] = 1 - int(y[0])
        r = (x + rng.normal(scale=0.8, size=n) > 0).astype(float)
        return x, y, r

    x_tr, y_tr, r_tr = _one(n_tr)
    x_ext, y_ext, r_ext = _one(n_ext)
    return (x_tr, y_tr, r_tr), (x_ext, y_ext, r_ext)


def _clear() -> None:
    roc.ROC_LOCK.clear()
    roc.ROC_METRICS.clear()
    roc.ROC_PROBS.clear()


def test_default_switch_is_off():
    assert DEFAULT_SETTINGS["FALSE_CLASS_EXTERNAL"] is False


def test_ext_block_matches_roc_sen_spe_at_locked_threshold(monkeypatch):
    _quiet_roc(monkeypatch)
    (x_tr, y_tr, r_tr), (x_ext, y_ext, r_ext) = _synth(1)
    _clear()
    models_tr = {"RadScore": x_tr, "Reader_1": r_tr}
    models_ext = {"RadScore": x_ext, "Reader_1": r_ext}
    roc.plot_roc(models_tr, y_tr, dataset_label="train", seed=0,
                 val_mode="lock_threshold")
    roc.plot_roc(models_ext, y_ext, dataset_label="ext_demo", seed=0,
                 val_mode="lock_threshold")

    ids = [f"E{i:03d}" for i in range(len(y_ext))]
    blk = build_external_false_class_block(
        "ext_demo", ids, y_ext,
        group_labels={1: "Dedifferentiated", 0: "Well-differentiated"},
        cohort="demo",
    )
    assert blk is not None
    assert len(blk) == len(y_ext)
    assert list(blk["ID"]) == ids
    assert set(blk["Split"]) == {"ext:demo"}
    assert set(blk["Thr_Source"]) == {"locked_train"}
    assert set(blk["Group"]) <= {"Dedifferentiated", "Well-differentiated"}
    assert blk["Note"].iloc[0] == ""

    metrics = roc.ROC_METRICS["roc_ext_demo"].set_index("Model")
    for col in ("RadScore", "Reader_1"):
        row = metrics.loc[col]
        codes = blk[col].astype(str)
        assert set(codes) <= {"TP", "TN", "FP", "FN"}
        tp = int((codes == "TP").sum())
        tn = int((codes == "TN").sum())
        fp = int((codes == "FP").sum())
        fn = int((codes == "FN").sum())
        assert tp + tn + fp + fn == len(y_ext)
        assert tp / (tp + fn) == pytest.approx(float(row["SEN"]), abs=1e-9)
        assert tn / (tn + fp) == pytest.approx(float(row["SPE"]), abs=1e-9)


def test_ext_block_is_na_without_train_lock(monkeypatch):
    _quiet_roc(monkeypatch)
    _, (x_ext, y_ext, _r_ext) = _synth(2)
    _clear()
    roc.plot_roc({"RadScore": x_ext}, y_ext, dataset_label="ext_demo",
                 seed=0, val_mode="lock_threshold", lock_from={})
    blk = build_external_false_class_block("ext_demo", None, y_ext)
    assert blk is not None
    assert set(blk["Thr_Source"]) == {"NA_no_train_lock"}
    assert set(blk["RadScore"].astype(str)) == {"NA"}
    assert "无 train 锁" in str(blk["Note"].iloc[0])
    # ID 缺省 = 1..N；Pattern 不会因 NA 误判成 all_FN / all_FP
    assert list(blk["ID"])[:2] == ["1", "2"]
    assert set(blk["Pattern"].astype(str)) <= {""}


def test_ext_block_skips_when_no_roc_registry(monkeypatch):
    _quiet_roc(monkeypatch)
    _clear()
    assert build_external_false_class_block("ext_missing", None, np.array([0, 1])) is None


def _block(ids=("E1", "E2")) -> pd.DataFrame:
    return pd.DataFrame({
        "ID": list(ids),
        "Split": ["ext:demo"] * len(ids),
        "Group": ["Dedifferentiated", "Well-differentiated"],
        "Pattern": ["", "all_FP"],
        "RadScore": ["TP", "FP"],
        "Thr_Source": ["locked_train", "locked_train"],
        "Note": ["", ""],
    })


def test_append_sheet_keeps_dev_and_exc_and_is_idempotent(tmp_path):
    path = tmp_path / "false_classification.xlsx"
    dev = pd.DataFrame({
        "ID": ["A", "B"], "Split": ["train", "test"],
        "Group": ["Positive", "Negative"], "Pattern": ["", ""],
        "RadScore": ["TP", "TN"],
    })
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        dev.to_excel(writer, sheet_name="false_classification", index=False)
        pd.DataFrame({"exc": ["ZZZ"]}).to_excel(writer, sheet_name="exc", index=False)

    n_colored = append_external_false_class_sheet(str(path), [_block()])
    assert n_colored > 0
    wb = openpyxl.load_workbook(path)
    assert wb.sheetnames == ["false_classification", "exc", EXT_SHEET_DEFAULT]
    assert wb["exc"]["A2"].value == "ZZZ"
    assert wb["false_classification"]["A2"].value == "A"
    back = pd.read_excel(path, sheet_name=EXT_SHEET_DEFAULT)
    assert list(back["ID"]) == ["E1", "E2"]
    assert list(back["Thr_Source"]) == ["locked_train", "locked_train"]

    # 重复追加：刷新，不叠加
    append_external_false_class_sheet(str(path), [_block()])
    assert len(pd.read_excel(path, sheet_name=EXT_SHEET_DEFAULT)) == 2
    assert list(pd.read_excel(path, sheet_name="false_classification")["ID"]) == ["A", "B"]


def test_append_sheet_creates_file_without_blank_exc(tmp_path):
    """报告表不再预建空 exc 工作单（CC 2026-12-14）。"""
    path = tmp_path / "out" / "false_classification.xlsx"
    append_external_false_class_sheet(str(path), [_block(("E9", "E10"))])
    wb = openpyxl.load_workbook(path)
    assert wb.sheetnames == [EXT_SHEET_DEFAULT]
    assert wb[EXT_SHEET_DEFAULT]["A2"].value == "E9"


def _detail() -> pd.DataFrame:
    return pd.DataFrame({
        "PatientID": ["A", "B"], "Label": [1, 0], "Score": [1.2, -0.4],
        "Prob": [0.9, 0.1], "Threshold": [0.5, 0.5], "Class": ["TP", "TN"],
        "Layer": ["all", "all"], "Model": ["RadScore", "RadScore"],
    })


def test_save_writes_no_blank_exc_sheet(tmp_path):
    path = tmp_path / "false_classification.xlsx"
    save_false_classification_xlsx({"RadScore": _detail()}, str(path))
    assert openpyxl.load_workbook(path).sheetnames == ["false_classification"]


def test_save_keeps_filled_exc_sheet(tmp_path):
    """已填排除 ID 的文件：原样保留，不丢名单。"""
    path = tmp_path / "false_classification.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        _detail().to_excel(writer, sheet_name="false_classification", index=False)
        pd.DataFrame({"exc": ["p1", "p2"]}).to_excel(
            writer, sheet_name="exc", index=False
        )
    save_false_classification_xlsx({"RadScore": _detail()}, str(path))
    wb = openpyxl.load_workbook(path)
    assert "exc" in wb.sheetnames
    assert [wb["exc"].cell(r, 1).value for r in (2, 3)] == ["p1", "p2"]


def test_save_drops_empty_exc_sheet(tmp_path):
    """全空 exc 表不再带进新文件。"""
    path = tmp_path / "false_classification.xlsx"
    with pd.ExcelWriter(path, engine="openpyxl") as writer:
        _detail().to_excel(writer, sheet_name="false_classification", index=False)
        pd.DataFrame({"exc": [None, None]}).to_excel(
            writer, sheet_name="exc", index=False
        )
    save_false_classification_xlsx({"RadScore": _detail()}, str(path))
    assert openpyxl.load_workbook(path).sheetnames == ["false_classification"]
