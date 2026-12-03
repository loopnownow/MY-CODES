"""Function-level map of the existing MATLAB/CAT12 scripts."""

from __future__ import annotations

from pathlib import Path

from modules.imaging.matlab_map import coverage, mapping, verify_targets


def _tools_root() -> Path:
    return Path(__file__).resolve().parents[2] / "tools" / "preprocess-imaging"


def test_every_entry_exists_on_disk() -> None:
    root = _tools_root()
    for entry in mapping():
        assert (root / entry.path).is_file(), entry.path


def test_map_covers_both_existing_pipelines() -> None:
    paths = {entry.path for entry in mapping()}
    assert len(mapping()) == 18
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


def test_coverage_on_the_real_tree_is_complete() -> None:
    report = coverage(_tools_root())
    assert report["unmapped"] == []
    assert report["stale"] == []


def test_coverage_on_an_empty_tree_reports_stale_targets() -> None:
    report = coverage(Path("definitely-not-a-tools-root"))
    assert len(report["stale"]) == 18
