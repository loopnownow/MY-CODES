"""t3424u: imputation by variable type, inside the named group."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from modules.utils.u_impute import z_impute, z_impute_longitudinal
from modules.utils.u_mi import z_impute_mi


def _two_group_frame() -> pd.DataFrame:
    rng = np.random.default_rng(11)
    frame = pd.DataFrame({
        "Group": ["low"] * 24 + ["high"] * 24,
        "x": np.r_[rng.normal(10, 1, 24), rng.normal(40, 1, 24)],
        "y": np.r_[rng.normal(2, 0.4, 24), rng.normal(6, 0.4, 24)],
        "sex": (["F"] * 16 + ["M"] * 8) + (["M"] * 16 + ["F"] * 8),
        "grade": (["a"] * 10 + ["b"] * 8 + ["c"] * 6) + (["c"] * 10 + ["b"] * 8 + ["a"] * 6),
    })
    frame.loc[0, "x"] = 80.0
    frame.loc[[2, 26], "x"] = np.nan
    frame.loc[[3, 27], "sex"] = np.nan
    frame.loc[[4, 28], "grade"] = np.nan
    return frame


def test_knn_stratifies_on_the_named_group():
    frame = _two_group_frame()
    out = z_impute(frame, group_col="Group", method="knn", verbose=False)
    assert float(out.loc[2, "x"]) < 20
    assert float(out.loc[26, "x"]) > 30


def test_knn_keeps_observed_outliers_and_other_observed_cells():
    frame = _two_group_frame()
    out = z_impute(frame, group_col="Group", method="knn", verbose=False)
    assert float(out.loc[0, "x"]) == 80.0
    observed = frame["x"].notna()
    assert (out.loc[observed, "x"].to_numpy() == frame.loc[observed, "x"].to_numpy()).all()


def test_missforest_omit_outliers_restores_observed_cells():
    frame = _two_group_frame()
    out = z_impute(
        frame,
        group_col="Group",
        method="missForest",
        omit_fit_outliers=True,
        verbose=False,
    )
    assert float(out.loc[0, "x"]) == 80.0
    observed = frame["x"].notna()
    assert (out.loc[observed, "x"].to_numpy() == frame.loc[observed, "x"].to_numpy()).all()
    assert out.loc[[2, 26], "x"].notna().all()


def test_categorical_logistic_writes_original_labels():
    frame = _two_group_frame()
    out = z_impute(
        frame,
        group_col="Group",
        method="knn",
        include_categorical=True,
        verbose=False,
    )
    filled = out.loc[[3, 27], "sex"].tolist()
    assert set(filled) <= {"F", "M"}
    grades = out.loc[[4, 28], "grade"].tolist()
    assert set(grades) <= {"a", "b", "c"}
    observed_sex = frame["sex"].notna()
    assert (out.loc[observed_sex, "sex"].to_numpy() == frame.loc[observed_sex, "sex"].to_numpy()).all()


def test_longitudinal_interpolates_only_between_observed_visits():
    long = pd.DataFrame({
        "Patient_ID": ["p1", "p1", "p1", "p1", "p2", "p2", "p2"],
        "visit": [1, 2, 3, 4, 1, 2, 3],
        "arm": ["A", "A", "A", "A", "B", "B", "B"],
        "lab": [10.0, np.nan, 14.0, np.nan, 1.0, np.nan, 5.0],
    })
    out = z_impute_longitudinal(long, "Patient_ID", "visit", "arm", columns=["lab"])
    assert float(out.loc[1, "lab"]) == pytest.approx(12.0)
    assert pd.isna(out.loc[3, "lab"])
    assert float(out.loc[5, "lab"]) == pytest.approx(3.0)
    assert float(out.loc[0, "lab"]) == 10.0
    assert float(out.loc[2, "lab"]) == 14.0


def test_longitudinal_does_not_cross_patients():
    long = pd.DataFrame({
        "Patient_ID": ["p1", "p1", "p2", "p2"],
        "visit": [1, 2, 1, 2],
        "arm": ["A", "A", "A", "A"],
        "lab": [10.0, np.nan, np.nan, 100.0],
    })
    out = z_impute_longitudinal(long, "Patient_ID", "visit", "arm", columns=["lab"])
    # p1 has no later observed visit, p2 has no earlier observed visit.
    assert pd.isna(out.loc[1, "lab"])
    assert pd.isna(out.loc[2, "lab"])


def test_longitudinal_asks_when_patient_or_visit_missing():
    long = pd.DataFrame({"arm": ["A"], "lab": [1.0]})
    with pytest.raises(ValueError, match="ask the owner"):
        z_impute_longitudinal(long, None, "visit", "arm", columns=["lab"])
    with pytest.raises(ValueError, match="ask the owner"):
        z_impute_longitudinal(long, "Patient_ID", None, "arm", columns=["lab"])


def test_multiple_imputation_keeps_category_labels():
    frame = _two_group_frame()
    draws = z_impute_mi(
        frame,
        m=3,
        group_col="Group",
        method="iterative",
        include_categorical=True,
        verbose=False,
    )
    assert len(draws) == 3
    for draw in draws:
        assert set(draw.loc[[3, 27], "sex"].dropna()) <= {"F", "M"}
        assert set(draw.loc[[4, 28], "grade"].dropna()) <= {"a", "b", "c"}
        observed = frame["x"].notna()
        assert (draw.loc[observed, "x"].to_numpy() == frame.loc[observed, "x"].to_numpy()).all()
