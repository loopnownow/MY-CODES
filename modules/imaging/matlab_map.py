"""Function-level map from the parked MATLAB code to the imaging package.

Eighteen legacy `.m` files (16 T1-VBM plus 2 fMRI skeletons) were parked in
`{DEL}/_by-function/preprocess-imaging-matlab-cat12-t2651u` on 2026-12-03
(t2651u).  They are no longer in the checkout.  That `{DEL}/_by-function/...`
path is historical park evidence only — not a live dependency or default runtime
root.  This map stays as a historical index: entries say whether a function was
kept, wrapped, or superseded for the new chain, and `status` is `parked`.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class MatlabEntry:
    path: str
    functions: tuple[str, ...]
    role: str
    status: str
    python_targets: tuple[str, ...] = ()


_ENTRIES: tuple[MatlabEntry, ...] = (
    MatlabEntry(
        "fmri/run_preprocess.m",
        ("run_preprocess",),
        "legacy single-subject skeleton; hard-coded root, TR and slice count",
        "parked",
        ("modules.imaging.plan:build_plan", "modules.imaging.config:ImagingConfig", "modules.imaging.tr:resolve_tr"),
    ),
    MatlabEntry(
        "fmri/parallel_preprocess.m",
        ("parallel_preprocess",),
        "legacy parallel skeleton; same hard-coded root and parameters",
        "parked",
        ("modules.imaging.plan:build_plan", "modules.imaging.config:ImagingConfig"),
    ),
    MatlabEntry(
        "t1vbm/run_all.m",
        ("run_all", "loadState", "stateSet", "saveState", "ternary"),
        "T1-VBM orchestrator and state helpers",
        "parked",
    ),
    MatlabEntry(
        "t1vbm/t1vbm_calibrate.m",
        ("t1vbm_calibrate", "getpeakGB"),
        "CAT12 batch calibration and peak-memory estimate",
        "parked",
    ),
    MatlabEntry(
        "t1vbm/t1vbm_cat_worker.m",
        ("t1vbm_cat_worker", "writeStatus"),
        "hidden CAT12 worker",
        "parked",
    ),
    MatlabEntry(
        "t1vbm/t1vbm_config.m",
        ("t1vbm_config",),
        "T1-VBM defaults (8 mm smoothing, p<0.001 / FWE 0.05, k>=10)",
        "parked",
        ("modules.imaging.defaults", "modules.imaging.config:GroupStatsConfig"),
    ),
    MatlabEntry(
        "t1vbm/t1vbm_env.m",
        ("t1vbm_env", "mkdirs", "checkspm", "banner"),
        "environment and SPM path checks",
        "parked",
    ),
    MatlabEntry(
        "t1vbm/t1vbm_files.m",
        (
            "t1vbm_files",
            "namekey",
            "fkey",
            "samefile",
            "scanfiles",
            "sex2num",
            "readtiv",
            "tivFromMat",
            "tivFromXml",
        ),
        "file discovery and TIV extraction helpers",
        "parked",
    ),
    MatlabEntry("t1vbm/t1vbm_log.m", ("t1vbm_log",), "run log", "parked"),
    MatlabEntry(
        "t1vbm/t1vbm_manifest.m",
        ("t1vbm_manifest", "createManifest", "loadManifest", "ensureTivColumn", "updateManifest", "subjectPaths", "saveManifest"),
        "subject manifest and TIV column",
        "parked",
    ),
    MatlabEntry(
        "t1vbm/t1vbm_methods_summary.m",
        ("t1vbm_methods_summary", "ternary"),
        "methods paragraph for the T1-VBM chain",
        "parked",
    ),
    MatlabEntry(
        "t1vbm/t1vbm_qc_report.m",
        ("t1vbm_qc_report",),
        "sample-level QC report",
        "parked",
        ("modules.imaging.report:write_report",),
    ),
    MatlabEntry(
        "t1vbm/t1vbm_step1_unzip.m",
        ("t1vbm_step1_unzip", "gzisize"),
        "decompress source images",
        "parked",
    ),
    MatlabEntry(
        "t1vbm/t1vbm_step2_cat12.m",
        (
            "t1vbm_step2_cat12",
            "runbatch",
            "runbatchHidden",
            "launchHiddenWorker",
            "waitForHiddenWorkers",
            "escapePSSingle",
            "waitForSubjects",
            "catOutputQC",
            "pathsFromManifest",
            "markerPath",
            "writeMarker",
            "saveManifestLocal",
            "fillTiv",
        ),
        "CAT12 batch execution and output QC",
        "parked",
    ),
    MatlabEntry(
        "t1vbm/t1vbm_step3_stats.m",
        ("t1vbm_step3_stats", "designQC", "mkFD", "covariatesFromConfig", "centerIf", "rejectBadCov", "pickCov", "conJob"),
        "SPM second-level two-sample t test, design QC and contrasts",
        "parked",
        ("modules.imaging.inference:two_sample_table", "modules.imaging.inference:apply_fdr"),
    ),
    MatlabEntry(
        "t1vbm/t1vbm_step4_report.m",
        ("t1vbm_step4_report", "extractClusters", "writeClusterTable", "rowsToTable"),
        "cluster tables and report assembly",
        "parked",
        ("modules.imaging.report:render_table_report",),
    ),
    MatlabEntry(
        "t1vbm/t1vbm_table.m",
        ("t1vbm_table", "readtab", "makeTable1", "chi2test2x2", "fisherExact2x2"),
        "Table 1 and categorical tests",
        "parked",
    ),
    MatlabEntry("t1vbm/t1vbm_util.m", ("t1vbm_util",), "small utilities", "parked"),
)


def mapping() -> tuple[MatlabEntry, ...]:
    return _ENTRIES


def mapping_by_path() -> dict[str, MatlabEntry]:
    return {entry.path: entry for entry in _ENTRIES}


def matlab_files(tools_root: str | Path) -> set[str]:
    root = Path(tools_root)
    if not root.exists():
        return set()
    return {p.relative_to(root).as_posix() for p in root.rglob("*.m")}


def coverage(tools_root: str | Path) -> dict[str, list[str]]:
    """Return unmapped leftovers and mapped paths absent from a tools tree."""
    found = matlab_files(tools_root)
    mapped = set(mapping_by_path())
    return {"unmapped": sorted(found - mapped), "stale": sorted(mapped - found)}


def verify_targets(repo_root: str | Path | None = None) -> list[str]:
    """Check that every declared Python target resolves to a real attribute."""
    problems: list[str] = []
    for entry in _ENTRIES:
        for target in entry.python_targets:
            if ":" in target:
                module_name, attr = target.split(":", 1)
            else:
                module_name, attr = target, ""
            try:
                module = importlib.import_module(module_name)
            except Exception as exc:  # noqa: BLE001 - report, do not crash the audit
                problems.append(f"{entry.path}: cannot import {module_name}: {exc}")
                continue
            if attr and not hasattr(module, attr):
                problems.append(f"{entry.path}: {module_name} has no attribute {attr}")
    return problems
