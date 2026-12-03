"""Historical map of the parked MATLAB/CAT12 scripts."""

from __future__ import annotations

from pathlib import Path

from modules.imaging.matlab_map import coverage, mapping, verify_targets


def _tools_root() -> Path:
    return Path(__file__).resolve().parents[2] / "tools" / "preprocess-imaging"


def test_no_matlab_scripts_remain_in_preprocess_imaging() -> None:
    leftover = sorted(_tools_root().rglob("*.m"))
    assert leftover == []


def test_map_lists_eighteen_parked_entries() -> None:
    paths = {entry.path for entry in mapping()}
    assert len(mapping()) == 18
    assert all(entry.status == "parked" for entry in mapping())
    assert "fmri/run_preprocess.m" in paths
    assert "fmri/parallel_preprocess.m" in paths
    assert "t1vbm/run_all.m" in paths
    assert "t1vbm/t1vbm_step2_cat12.m" in paths


def test_functions_are_listed_per_file() -> None:
    by_path = {entry.path: entry for entry in mapping()}
    assert "run_preprocess" in by_path["fmri/run_preprocess.m"].functions
    assert "t1vbm_config" in by_path["t1vbm/t1vbm_config.m"].functions
    assert "t1vbm_step3_stats" in by_path["t1vbm/t1vbm_step3_stats.m"].functions


def test_every_python_target_exists() -> None:
    assert verify_targets() == []


def test_coverage_on_the_checkout_reports_all_mapped_paths_absent() -> None:
    report = coverage(_tools_root())
    assert report["unmapped"] == []
    assert len(report["stale"]) == 18


def test_coverage_on_an_empty_tree_reports_stale_targets() -> None:
    report = coverage(Path("definitely-not-a-tools-root"))
    assert len(report["stale"]) == 18
