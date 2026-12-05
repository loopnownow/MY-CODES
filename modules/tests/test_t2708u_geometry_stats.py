# -*- coding: utf-8 -*-
"""t2708u: cache fix, Table1 median_iqr, Fisher, CORR_METHOD, group KM, Cox models."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from modules import config as cfg


@pytest.fixture(autouse=True)
def _reset_cfg_keys():
    """Restore new keys to legacy defaults after each test."""
    skip_prev = list(getattr(cfg, "SKIP_CLIN_FEATURES", []) or [])
    gsrc_prev = str(getattr(cfg, "GROUP_SOURCE_COL", "") or "")
    cfg.TABLE1_CONTINUOUS = "auto"
    cfg.TABLE1_CAT_EXACT = False
    cfg.CORR_METHOD = "spearman"
    cfg.DO_SURVIVAL_BY_GROUP = False
    cfg.SURVIVAL_GROUP_COL = ""
    cfg.COX_TIES = "breslow"
    cfg.DO_COX_MODELS = False
    cfg.COX_MODELS = []
    cfg.COX_FACTOR_REF = {}
    cfg.COX_LR_TESTS = []
    cfg.DO_COX_PIECEWISE = False
    cfg.COX_PIECEWISE = []
    cfg.DO_COX_STABILITY = False
    yield
    cfg.SKIP_CLIN_FEATURES = skip_prev
    cfg.GROUP_SOURCE_COL = gsrc_prev
    cfg.SURVIVAL_GROUP_COL = ""
    cfg.COX_MODELS = []
    cfg.COX_FACTOR_REF = {}
    cfg.COX_PIECEWISE = []


def test_raw_table_cache_hit_sets_rad_raw(tmp_path, monkeypatch):
    from modules.stats import data_io as dio

    xlsx = tmp_path / "toy.xlsx"
    clin = pd.DataFrame({
        "Patient_ID": ["a", "b", "c", "d"],
        "Group": ["NG", "EH", "NG", "EH"],
        "Age": [50, 55, 60, 45],
        "Event": [0, 1, 0, 1],
        "Days": [100, 200, 150, 300],
    })
    with pd.ExcelWriter(xlsx) as w:
        clin.to_excel(w, sheet_name="cln", index=False)

    monkeypatch.setattr(cfg, "INPUT", str(xlsx), raising=False)
    monkeypatch.setattr(cfg, "CLIN_SHEET", "cln", raising=False)
    monkeypatch.setattr(cfg, "RAD_SHEET", "", raising=False)
    monkeypatch.setattr(cfg, "RAD_PATH", "", raising=False)
    monkeypatch.setattr(cfg, "CLIN_PATH", "", raising=False)
    monkeypatch.setattr(cfg, "DO_EXCLUDE_SAMPLES", False, raising=False)
    monkeypatch.setattr(cfg, "MODALITY_BLOCKS", [], raising=False)
    monkeypatch.setattr(cfg, "OUTCOME_COLS", ["Group"], raising=False)
    monkeypatch.setattr(cfg, "POSITIVE_GROUP_LABEL", "EH", raising=False)
    monkeypatch.setattr(cfg, "GROUP_COL_KEYWORD", "Group", raising=False)

    dio._RAW_TABLE_CACHE.clear()
    r1, b1, c1, dual1 = dio._load_raw_tables(str(xlsx))
    assert dual1 is False
    assert isinstance(r1, pd.DataFrame)
    # second call hits cache — must not UnboundLocalError
    r2, b2, c2, dual2 = dio._load_raw_tables(str(xlsx))
    assert len(c2) == 4
    assert isinstance(r2, pd.DataFrame)


def test_table1_median_iqr_kruskal_no_lsd():
    from modules.stats.clinical import build_table1_by_groups

    rng = np.random.RandomState(0)
    n = 90
    g = np.array(["NG"] * 30 + ["EH"] * 30 + ["CH"] * 30)
    # skewed continuous
    x = np.concatenate([
        rng.exponential(1.0, 30),
        rng.exponential(1.5, 30),
        rng.exponential(2.0, 30),
    ])
    # GLS-like missing in EH/CH
    gls = x.copy()
    gls[30:32] = np.nan
    gls[60:63] = np.nan
    clin = pd.DataFrame({"Age": x, "GLS": gls, "DM": (rng.rand(n) < 0.2).astype(int)})
    cfg.TABLE1_CONTINUOUS = "median_iqr"
    cfg.TABLE1_CAT_EXACT = False
    tbl = build_table1_by_groups(clin, pd.Series(g))
    age = tbl[tbl["Variable"] == "Age"].iloc[0]
    # cells are median [IQR], possibly with n=
    cell = str(age[[c for c in tbl.columns if c.startswith("NG") or "Normal" in c or c.endswith("=30")][0]])
    # find a group column
    gcols = [c for c in tbl.columns if "=" in str(c) and c not in ("P value",)]
    assert gcols, tbl.columns.tolist()
    assert "[" in str(age[gcols[0]]) and "]" in str(age[gcols[0]])
    # pairwise LSD columns empty under median_iqr
    vs = [c for c in tbl.columns if " vs " in str(c)]
    for c in vs:
        assert str(age[c]).strip() in ("", "nan", "None")
    # GLS shows n when missing
    gls_row = tbl[tbl["Variable"] == "GLS"].iloc[0]
    joined = " ".join(str(gls_row[c]) for c in gcols)
    assert "n=" in joined


def test_table1_cat_exact_fisher_rxc():
    from modules.stats.clinical import _categorical_p

    # DM-like 3x2
    t = np.array([[1, 29], [4, 31], [9, 27]])
    cfg.TABLE1_CAT_EXACT = False
    p_legacy = _categorical_p(t)
    cfg.TABLE1_CAT_EXACT = True
    p_exact = _categorical_p(t)
    assert 0 < p_exact < 1
    assert abs(p_exact - 0.039) < 0.01  # manuscript ~0.039


def test_corr_method_pearson_and_both():
    from modules.stats.correlation import check_correlation
    from types import SimpleNamespace

    rng = np.random.RandomState(1)
    n = 80
    x = rng.normal(size=n)
    y = 0.7 * x + rng.normal(scale=0.5, size=n)
    clin = pd.DataFrame({"GLS": x, "LVMI": y, "Group": ["A"] * n})
    layer = SimpleNamespace(clin=clin, rad=pd.DataFrame(), label=np.zeros(n))

    cfg.CORR_METHOD = "pearson"
    df = check_correlation(layer, ref_col="LVMI", targets=["GLS"], seed=1, nboot=50)
    assert "pearson_r" in df.columns
    assert abs(float(df.iloc[0]["pearson_r"])) > 0.5

    cfg.CORR_METHOD = "both"
    df2 = check_correlation(layer, ref_col="LVMI", targets=["GLS"], seed=1, nboot=50)
    assert "pearson_r" in df2.columns and "spearman_rho" in df2.columns

    cfg.CORR_METHOD = "spearman"
    df3 = check_correlation(layer, ref_col="LVMI", targets=["GLS"], seed=1, nboot=50)
    assert "spearman_rho" in df3.columns


def test_logrank_k_groups_and_median_col_unit():
    from modules.stats.curves_survival import logrank_k_groups, plot_km_by_group, SURVIVAL_METRICS, _median_col

    assert _median_col("days") == "Median_days"
    assert _median_col("months") == "Median_months"

    rng = np.random.RandomState(2)
    n = 120
    g = np.array(["NG"] * 40 + ["EH"] * 40 + ["CH"] * 40)
    # different hazards
    time = np.concatenate([
        rng.exponential(20, 40),
        rng.exponential(12, 40),
        rng.exponential(15, 40),
    ])
    event = rng.binomial(1, 0.7, n)
    chi2, p = logrank_k_groups(time, event, g)
    assert np.isfinite(chi2) and np.isfinite(p)

    SURVIVAL_METRICS.clear()
    # avoid writing PNG
    cfg.DO_FIGURE_PANELS = False
    fig = plot_km_by_group(time, event, g, group_name="Geometry", time_unit="days")
    assert fig is not None
    keys = list(SURVIVAL_METRICS.keys())
    assert keys
    df = SURVIVAL_METRICS[keys[0]]
    assert "Median_days" in df.columns
    assert "Median_months" not in df.columns


def test_multivariable_cox_efron_geometry_lr():
    from modules.stats import cox_models as cm

    rng = np.random.RandomState(3)
    n = 150
    geo = np.array(["NG"] * 50 + ["EH"] * 50 + ["CH"] * 50)
    age10 = rng.normal(5, 1, n)
    male = rng.binomial(1, 0.5, n)
    # hazard depends on EH
    lp = 0.6 * (geo == "EH").astype(float) + 0.2 * age10
    time = rng.exponential(np.exp(-lp))
    event = rng.binomial(1, 0.75, n)
    clin = pd.DataFrame({
        "Geometry": geo,
        "Age10": age10,
        "Male": male,
    })
    cfg.DO_COX_MODELS = True
    cfg.COX_TIES = "efron"
    cfg.COX_FACTOR_REF = {"Geometry": "NG"}
    cfg.COX_MODELS = [
        {"id": "M0", "terms": ["C(Geometry)"]},
        {"id": "M1", "terms": ["C(Geometry)", "Age10", "Male"]},
        {"id": "BASE", "terms": ["Age10", "Male"]},
    ]
    cfg.COX_LR_TESTS = [
        {"id": "geo_M0", "full": "M0", "reduced": "", "df": 2},
        {"id": "geo_M1", "full": "M1", "reduced": "BASE", "df": 2},
    ]
    cm.COX_MODEL_METRICS.clear()
    cm.COX_LR_METRICS.clear()
    out = cm.run_cox_models(clin, time, event, dataset_label="test")
    assert "coefs" in out and len(out["coefs"]) >= 2
    coef = cm.COX_MODEL_METRICS["test"]
    assert set(coef["ties"]) == {"efron"}
    assert any("Geometry" in str(t) for t in coef["term"])
    lr = cm.COX_LR_METRICS["test"]
    assert len(lr) == 2
    assert all(np.isfinite(lr["P"]))


def test_piecewise_cox_runs():
    from modules.stats import cox_models as cm

    rng = np.random.RandomState(4)
    n = 100
    x = rng.normal(size=n)
    age = rng.normal(50, 10, n)
    time = rng.exponential(800, n) + 50
    event = rng.binomial(1, 0.5, n)
    clin = pd.DataFrame({"LVMI20": x, "Age10": age / 10, "Male": rng.binomial(1, 0.5, n)})
    cfg.DO_COX_PIECEWISE = True
    cfg.COX_PIECEWISE_CUT = 730.5
    cfg.COX_TIES = "efron"
    cfg.COX_PIECEWISE = [{"id": "LVMI", "exposure": "LVMI20", "covariates": ["Age10", "Male"]}]
    cm.COX_PIECEWISE_METRICS.clear()
    df = cm.run_piecewise_cox(clin, time, event, dataset_label="pw")
    assert len(df) >= 3
    assert {"0-cut", ">cut", "time_interaction", "joint_2df"} <= set(df["episode"])


def test_cox_clin_keeps_skip_cols_out_of_table1():
    """SKIP_CLIN_FEATURES stay off Table1 frame but land on Cox input frame."""
    from modules.stats.data_io import (
        build_cox_clin_frame,
        collect_cox_frame_columns,
        _prepare_hc_features,
    )

    cfg.SKIP_CLIN_FEATURES = [
        "Age10", "Log2_Dialysis_Months", "LVMI20", "RWT005", "Geometry",
    ]
    cfg.COX_MODELS = [
        {
            "id": "M3",
            "terms": ["C(Geometry)", "Age10", "Male", "DM", "Log2_Dialysis_Months"],
        },
        {"id": "LVMI_age_sex", "terms": ["LVMI20", "Age10", "Male"]},
    ]
    cfg.COX_FACTOR_REF = {"Geometry": "NG"}
    cfg.COX_PIECEWISE = [
        {"id": "pw_lvm", "exposure": "LVMI20", "covariates": ["Age10", "Male", "DM"]},
        {"id": "pw_rwt", "exposure": "RWT005", "covariates": ["Age10", "Male"]},
    ]
    cfg.SURVIVAL_GROUP_COL = "Geometry"
    cfg.GROUP_SOURCE_COL = "Geometry"

    needed = collect_cox_frame_columns()
    for col in ("Geometry", "Age10", "Log2_Dialysis_Months", "LVMI20", "RWT005", "Male", "DM"):
        assert col in needed

    n = 12
    source = pd.DataFrame({
        "PatientID": [f"p{i}" for i in range(n)],
        "Group": ["NG", "CR", "EH"] * 4,
        "Geometry": ["NG", "CR", "EH"] * 4,
        "Age": np.linspace(40, 70, n),
        "Age10": np.linspace(4.0, 7.0, n),
        "Male": [0, 1] * 6,
        "DM": [0, 0, 1, 1] * 3,
        "Log2_Dialysis_Months": np.linspace(1.0, 4.0, n),
        "LVMI20": np.linspace(2.0, 6.0, n),
        "RWT005": np.linspace(0.5, 1.5, n),
        "GLS": np.linspace(-20, -10, n),
    })
    # Modeling frame after SKIP drop (Table1 / baseline path uses this column set)
    model_cols = ["Age", "Male", "DM", "GLS"]
    model_clin = source[model_cols].copy()
    # baseline-like: only modeling cols (what _prepare_hc_features keeps)
    baseline_like = _prepare_hc_features(source, model_cols)
    assert "Age10" not in baseline_like.columns
    assert "Geometry" not in baseline_like.columns
    assert "LVMI20" not in baseline_like.columns

    cox_clin = build_cox_clin_frame(model_clin, source)
    assert len(cox_clin) == n
    for col in ("Age10", "Log2_Dialysis_Months", "LVMI20", "RWT005", "Geometry"):
        assert col in cox_clin.columns, col
    assert list(cox_clin["Geometry"]) == list(source["Geometry"])
    # Table1 frame still lacks SKIP cols
    assert "Age10" not in baseline_like.columns
    assert "RWT005" not in baseline_like.columns
    # modeling cols retained
    assert "Male" in cox_clin.columns and "GLS" in cox_clin.columns

