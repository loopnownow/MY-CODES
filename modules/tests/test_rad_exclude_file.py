"""RAD_FEATURE_EXCLUDE_FILE：逐行清单与配置项取并集，作用在组学特征排除上。"""
from __future__ import annotations

import pandas as pd

from modules.stats import data_io
from modules.stats.data_io import _prefix_exclude_list, drop_excluded_rad_columns


def test_list_file_unions_with_config(tmp_path, monkeypatch):
    p = tmp_path / "guard.txt"
    p.write_text("# 注释行\n\nh0_joint_variance_UR99\nsuffix:JA6D\n", encoding="utf-8")
    monkeypatch.setattr(data_io.cfg, "RAD_FEATURE_EXCLUDE_FILE", str(p), raising=False)
    monkeypatch.setattr(
        data_io.cfg, "RAD_FEATURE_PREFIX_EXCLUDE", ["suffix:R8DG"], raising=False
    )
    assert _prefix_exclude_list() == [
        "suffix:R8DG", "h0_joint_variance_UR99", "suffix:JA6D",
    ]


def test_missing_list_file_warns_and_keeps_config(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        data_io.cfg, "RAD_FEATURE_EXCLUDE_FILE", str(tmp_path / "nope.txt"), raising=False
    )
    monkeypatch.setattr(data_io.cfg, "RAD_FEATURE_PREFIX_EXCLUDE", [], raising=False)
    assert _prefix_exclude_list() == []
    assert "不存在" in capsys.readouterr().out


def test_drop_excluded_rad_columns_uses_the_list(tmp_path, monkeypatch):
    p = tmp_path / "guard.txt"
    p.write_text("h0_joint_variance_UR99\nsuffix:JA6D\n", encoding="utf-8")
    monkeypatch.setattr(data_io.cfg, "RAD_FEATURE_EXCLUDE_FILE", str(p), raising=False)
    monkeypatch.setattr(data_io.cfg, "RAD_FEATURE_PREFIX_EXCLUDE", [], raising=False)
    rad = pd.DataFrame({
        "Patient_ID": ["a", "b"],
        "h0_joint_variance_UR99": [0.0, 1.0],
        "h0_low_dependence_high_grey_level_emphasis_JA6D": [0.1, 0.2],
        "h0_mean_intensity_Q4LE": [1.0, 2.0],
    })
    out = drop_excluded_rad_columns(rad)
    assert list(out.columns) == ["Patient_ID", "h0_mean_intensity_Q4LE"]


def test_long_token_list_is_truncated_in_log(tmp_path, monkeypatch, capsys):
    marks = [f"h0_f{i}" for i in range(20)]
    monkeypatch.setattr(data_io.cfg, "RAD_FEATURE_EXCLUDE_FILE", "", raising=False)
    monkeypatch.setattr(data_io.cfg, "RAD_FEATURE_PREFIX_EXCLUDE", marks, raising=False)
    rad = pd.DataFrame({"Patient_ID": ["a"], **{m: [0.0] for m in marks}})
    drop_excluded_rad_columns(rad)
    out = capsys.readouterr().out
    assert "共 20 个标记" in out
    assert "h0_f19" not in out
