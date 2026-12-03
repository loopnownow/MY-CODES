"""Inference rules: cluster-level FWE, per-table BH, Cohen's d."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from modules.imaging.config import TableInferenceConfig, VoxelInferenceConfig
from modules.imaging.inference import (
    apply_fdr,
    apply_fdr_per_table,
    bh_fdr,
    cohen_d_two_sample,
    describe_inference,
    significant_rows,
    table_inference_label,
    two_sample_table,
    voxel_inference_label,
)


def _frame(values: list[float], groups: list[str]) -> pd.DataFrame:
    return pd.DataFrame({"value": values, "group": groups})


def test_bh_fdr_matches_a_hand_example() -> None:
    q = bh_fdr([0.01, 0.02, 0.03])
    np.testing.assert_allclose(q, [0.03, 0.03, 0.03])


def test_bh_fdr_on_empty_input() -> None:
    assert list(bh_fdr([])) == []


def test_apply_fdr_adds_a_q_column_without_merging_families() -> None:
    table = pd.DataFrame({"metric": ["a", "b"], "p": [0.01, 0.04]})
    out = apply_fdr(table)
    assert list(out.columns) == ["metric", "p", "q"]
    np.testing.assert_allclose(out["q"], [0.02, 0.04])


def test_two_sample_table_reports_every_required_column() -> None:
    frame = _frame([1, 2, 3, 4, 2, 3, 4, 5], ["a"] * 4 + ["b"] * 4)
    table = two_sample_table(frame, "value", "group", "a", "b")
    row = table.iloc[0]
    assert {"metric", "mean_a", "mean_b", "t", "p", "cohen_d"} <= set(table.columns)
    assert row["mean_a"] == pytest.approx(2.5)
    assert row["cohen_d"] < 0.0
    assert 0.0 < row["p"] < 1.0


def test_cohen_d_is_zero_for_identical_groups() -> None:
    assert cohen_d_two_sample([1.0, 2.0, 3.0], [1.0, 2.0, 3.0]) == pytest.approx(0.0)


def test_constant_groups_yield_nan_t_and_d() -> None:
    frame = _frame([1.0, 1.0, 1.0, 1.0], ["a", "a", "b", "b"])
    row = two_sample_table(frame, "value", "group", "a", "b").iloc[0]
    assert math.isnan(row["t"])
    assert math.isnan(row["cohen_d"])


def test_per_table_fdr_does_not_merge_tables() -> None:
    seed = pd.DataFrame({"metric": ["x", "y"], "p": [0.04, 0.01]})
    network = pd.DataFrame({"metric": ["x"], "p": [0.001]})
    out = apply_fdr_per_table({"seeds": seed, "networks": network})
    assert out["seeds"].loc[out["seeds"]["metric"] == "y", "q"].iloc[0] == pytest.approx(0.02)
    assert out["networks"]["q"].iloc[0] == pytest.approx(0.001)


def test_pooling_tables_would_change_the_answer() -> None:
    pooled = bh_fdr([0.001, 0.01, 0.04])
    assert pooled[0] > 0.001


def test_significant_rows_filters_by_q() -> None:
    table = pd.DataFrame(
        {
            "metric": ["a", "b"],
            "p": [0.01, 0.9],
            "q": [0.02, 0.9],
        }
    )
    rows = significant_rows(table)
    assert list(rows["metric"]) == ["a"]


def test_voxel_label_never_calls_min_cluster_fwe() -> None:
    label = voxel_inference_label(VoxelInferenceConfig())
    assert "uncorrected" in label
    assert "cluster-level FWE" in label
    assert "minimum cluster" not in label


def test_voxel_threshold_is_locked() -> None:
    errors = VoxelInferenceConfig(p_uncorrected=0.01).validate()
    assert any("uncorrected threshold" in error for error in errors)
    with pytest.raises(ValueError, match="uncorrected threshold"):
        voxel_inference_label(VoxelInferenceConfig(p_uncorrected=0.01))


def test_table_label_states_bh_and_effect_size() -> None:
    label = table_inference_label(TableInferenceConfig())
    assert "Benjamini-Hochberg" in label
    assert "per table" in label
    assert "Cohen" in label


def test_description_covers_both_levels() -> None:
    description = describe_inference(VoxelInferenceConfig(), TableInferenceConfig())
    assert "cluster-level FWE" in description["voxel"]
    assert "Benjamini-Hochberg" in description["table"]
