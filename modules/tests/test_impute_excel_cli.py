"""tools/clean-data CLI: the impute wrapper stays faithful to the library.

`--group` reaches `z_impute` as an explicitly named column, and an explicit name
always stratifies. These tests pin that the CLI does not lose the strata on the
way in - the 2026-10-27 QC found it did, because the library used to pool any
column whose name looked outcome-like.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CLI = REPO_ROOT / "tools" / "clean-data" / "impute_excel.py"


def _load_cli():
    spec = importlib.util.spec_from_file_location("impute_excel_under_test", CLI)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def workbook(tmp_path):
    rng = np.random.default_rng(0)
    rows = []
    for group in ("A", "B"):
        for i in range(20):
            rows.append(
                {
                    "PatientID": f"{group}{i:02d}",
                    "Group": group,
                    "BMI": rng.normal(24, 3),
                    "LDH": rng.normal(200, 40),
                }
            )
    frame = pd.DataFrame(rows)
    frame.loc[frame.sample(4, random_state=1).index, "BMI"] = np.nan
    frame.loc[frame.sample(4, random_state=2).index, "LDH"] = np.nan
    path = tmp_path / "data.xlsx"
    frame.to_excel(path, index=False)
    return path, frame


def test_cli_keeps_explicit_group_strata(workbook):
    path, original = workbook
    cli = _load_cli()
    assert cli.main(["--input", str(path), "--group", "Group", "--method", "median", "--quiet"]) == 0

    result = pd.read_excel(path)
    assert result.shape == original.shape
    assert int(result.isna().sum().sum()) == 0
    # Group is an explicit stratum, not an outcome to strip: both levels survive.
    assert sorted(result["Group"].unique()) == ["A", "B"]


def test_cli_writes_qc_sheet_and_backup(workbook):
    path, original = workbook
    cli = _load_cli()
    assert cli.main(["--input", str(path), "--group", "Group", "--method", "median", "--quiet"]) == 0

    assert (path.parent / "data_pre_impute.xlsx").is_file()
    qc = pd.read_excel(path, sheet_name="impute_qc")
    assert list(qc.columns) == [
        "column",
        "n_miss_before",
        "n_miss_after",
        "n_filled",
        "ndigits_mean_obs",
    ]
    assert set(qc["column"]) == {"BMI", "LDH"}
    assert int(qc["n_miss_after"].sum()) == 0
    assert int(qc["n_filled"].sum()) == int(original.isna().sum().sum())


def test_cli_reports_missing_input(tmp_path, capsys):
    cli = _load_cli()
    assert cli.main(["--input", str(tmp_path / "absent.xlsx"), "--quiet"]) == 1
    assert "ERROR" in capsys.readouterr().err


def test_cli_accepts_every_documented_method(workbook):
    """The skill documents iterative / median / mean / missForest, mice as the alias."""
    cli = _load_cli()
    for method in ("iterative", "mice", "median", "mean"):
        path, _ = workbook
        assert cli.main(
            ["--input", str(path), "--group", "Group", "--method", method, "--quiet", "--no-backup"]
        ) == 0, method


def _knn_frame() -> pd.DataFrame:
    """Two groups far apart, one observed outlier, missing cells inside each group."""
    rng = np.random.default_rng(11)
    frame = pd.DataFrame({
        "PatientID": [f"p{i:02d}" for i in range(48)],
        "Group": ["low"] * 24 + ["high"] * 24,
        "x": np.r_[rng.normal(10, 1, 24), rng.normal(40, 1, 24)],
        "y": np.r_[rng.normal(2, 0.4, 24), rng.normal(6, 0.4, 24)],
    })
    frame.loc[0, "x"] = 80.0
    frame.loc[[2, 26], "x"] = np.nan
    frame.loc[[5, 30], "y"] = np.nan
    return frame


@pytest.fixture()
def knn_workbook(tmp_path):
    frame = _knn_frame()
    path = tmp_path / "knn.xlsx"
    frame.to_excel(path, index=False)
    return path, frame


def test_cli_help_lists_knn(capsys):
    cli = _load_cli()
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0
    assert "knn" in capsys.readouterr().out


def test_cli_rejects_unknown_method(knn_workbook):
    path, _ = knn_workbook
    cli = _load_cli()
    with pytest.raises(SystemExit) as exc:
        cli.main(["--input", str(path), "--method", "not-a-method", "--quiet"])
    assert exc.value.code == 2


def test_cli_knn_calls_library_knn(knn_workbook, monkeypatch):
    path, _ = knn_workbook
    cli = _load_cli()
    seen = {}
    real = cli.z_impute

    def spy(*args, **kwargs):
        seen.update(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(cli, "z_impute", spy)
    assert cli.main(
        ["--input", str(path), "--group", "Group", "--method", "knn", "--quiet", "--no-backup"]
    ) == 0
    assert seen["method"] == "knn"
    assert seen["group_col"] == "Group"
    # Not passed by the CLI, so the library default applies: knn omits group outliers from the fit.
    assert "omit_fit_outliers" not in seen


def test_cli_knn_matches_library_and_keeps_strata_and_observed(knn_workbook, tmp_path):
    from modules.utils.u_impute import normalize_missing_literal, z_impute

    path, original = knn_workbook
    cli = _load_cli()
    out = tmp_path / "knn_out.xlsx"
    assert cli.main(
        ["--input", str(path), "--output", str(out), "--group", "Group", "--method", "knn", "--quiet"]
    ) == 0

    result = pd.read_excel(out, sheet_name="Sheet1")
    direct = z_impute(
        normalize_missing_literal(original.copy()),
        group_col="Group",
        method="knn",
        seed=66,
        max_iter=10,
        mf_n_trees=30,
        n_nearest_features=32,
        align_decimals=True,
        include_categorical=False,
        verbose=False,
    )
    for column in ("x", "y"):
        np.testing.assert_allclose(result[column].to_numpy(), direct[column].to_numpy())

    # Filled inside the named group, not pooled across groups.
    assert result.loc[[2, 26, 5, 30], ["x", "y"]].notna().all().all()
    assert float(result.loc[2, "x"]) < 20
    assert float(result.loc[26, "x"]) > 30

    # Observed outlier and every other observed cell are unchanged.
    # Compare with the input as Excel stores it; the xlsx round trip moves floats by ~1e-15.
    stored = pd.read_excel(path)
    assert float(result.loc[0, "x"]) == 80.0
    for column in ("x", "y"):
        observed = stored[column].notna()
        np.testing.assert_allclose(
            result.loc[observed, column].to_numpy(),
            stored.loc[observed, column].to_numpy(),
            rtol=0,
            atol=1e-12,
        )
    assert (path.parent / "knn_pre_impute.xlsx").is_file()
    qc = pd.read_excel(out, sheet_name="impute_qc")
    assert int(qc["n_miss_after"].sum()) == 0


def test_cli_default_method_stays_iterative(workbook, monkeypatch):
    path, _ = workbook
    cli = _load_cli()
    seen = {}
    real = cli.z_impute

    def spy(*args, **kwargs):
        seen.update(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(cli, "z_impute", spy)
    assert cli.main(["--input", str(path), "--group", "Group", "--quiet", "--no-backup"]) == 0
    assert seen["method"] == "iterative"
