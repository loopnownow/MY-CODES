"""阅片 / 对照列不进临床模型（2026-12-17 修）。

多列阅片（Reader1/Reader2 各 before/after nomogram）互相共线时，VIF 阈值只剔掉
其中几列，残留的一列会进 Clinical 模型；阅片列是模型的评价对象，不是预测因子。
"""
from __future__ import annotations


def test_reader_cols_come_from_reader_config(monkeypatch):
    from modules import config as cfg
    from modules.stats.clinical import _reader_comparator_cols

    monkeypatch.setattr(
        cfg, "READER_COLS",
        ["Reader1_without_nomo", "Reader1_with_nomo"], raising=False,
    )
    monkeypatch.setattr(cfg, "READER_COMPARE_COL", "Reader1_without_nomo", raising=False)
    got = _reader_comparator_cols()
    assert "Reader1_without_nomo" in got
    assert "Reader1_with_nomo" in got


def test_drop_reader_candidates_keeps_clinical():
    from modules.stats.clinical import _drop_reader_candidates

    keep, drop = _drop_reader_candidates(
        ["Reader1_with_nomo", "Tumor margin", "Satellite nodules"],
        {"Reader1_with_nomo", "Reader2_with_nomo"},
    )
    assert keep == ["Tumor margin", "Satellite nodules"]
    assert drop == ["Reader1_with_nomo"]
    assert _drop_reader_candidates([], set()) == ([], [])
    assert _drop_reader_candidates(["age"], set()) == (["age"], [])

