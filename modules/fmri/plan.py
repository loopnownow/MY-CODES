"""Executable order of the preprocessing / analysis chain.

The plan is data, not prose: each step states which series it consumes and
whether it smooths.  ``validate_plan`` enforces the locked order (no smoothing
before ALFF/ReHo/VMHC/DC/seed FC, ROI matrices never smoothed, dynamic FC and
graph hubs off).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import ImagingConfig

RAW = "raw"
DENOISED_UNFILTERED = "denoised_unfiltered"
FILTERED = "filtered"


@dataclass(frozen=True)
class PlanStep:
    name: str
    stage: str
    uses: str
    applies_to: tuple[str, ...] = ()
    smoothing_mm: float = 0.0
    note: str = ""


@dataclass(frozen=True)
class PipelinePlan:
    steps: tuple[PlanStep, ...]
    metric_maps: tuple[str, ...]
    matrix_outputs: tuple[str, ...] = field(default_factory=lambda: ("roi_fc",))

    def names(self) -> tuple[str, ...]:
        return tuple(step.name for step in self.steps)

    def index(self, name: str) -> int:
        return self.names().index(name)


def build_plan(config: ImagingConfig) -> PipelinePlan:
    config.validate_for_run()
    acq = config.acquisition
    metric_maps = ("alff", "falff", "reho", "vmhc", "dc", "seed_fc")
    steps = (
        PlanStep("discover_series", "input", RAW, note="DICOM series and T1 discovery"),
        PlanStep("resolve_tr", "input", RAW, note=f"source={acq.tr_source}; no default TR"),
        PlanStep("dicom_to_nifti", "input", RAW),
        PlanStep(
            "discard_initial_volumes",
            "preprocess",
            RAW,
            note=f"discard_vol={acq.discard_vol}",
        ),
        PlanStep("slice_timing", "preprocess", RAW, note=f"order={acq.slice_order}; reference={acq.slice_reference}"),
        PlanStep("realign_estimate", "preprocess", RAW, note="estimate only; report motion, do not scrub"),
        PlanStep("coregister_bold_to_t1", "preprocess", RAW),
        PlanStep("ants_segment_t1", "preprocess", RAW, note="ANTsPy Atropos; replaces CAT12 tissue segmentation"),
        PlanStep("normalize_two_step", "preprocess", RAW, note="BOLD to T1 (ANTs Rigid), then ANTs SyN to MNI"),
        PlanStep(
            "denoise_regression",
            "preprocess",
            DENOISED_UNFILTERED,
            note=f"T x {config.denoise.regressor_count}: Friston-24 + WM aCompCor 5 + CSF aCompCor 5 + constant + trend",
        ),
        PlanStep(
            "bandpass_filter",
            "preprocess",
            FILTERED,
            note=f"{config.denoise.bandpass_hz[0]:g}-{config.denoise.bandpass_hz[1]:g} Hz",
        ),
        PlanStep("alff_falff", "metric", DENOISED_UNFILTERED, note="denoised, unfiltered"),
        PlanStep("reho", "metric", FILTERED),
        PlanStep("vmhc", "metric", FILTERED),
        PlanStep("degree_centrality", "metric", FILTERED),
        PlanStep("seed_to_voxel_fc", "metric", FILTERED, note="six pre-specified seeds; no data-driven seeds"),
        PlanStep("roi_fc_matrix", "metric", FILTERED, note="ROI averages; never spatially smoothed again"),
        PlanStep(
            "smooth_metric_maps",
            "metric_smoothing",
            FILTERED,
            applies_to=("alff", "falff", "reho", "vmhc", "dc", "seed_fc"),
            smoothing_mm=config.smoothing.metric_fwhm_mm,
            note="one pass, after maps are computed",
        ),
        PlanStep("group_stats", "stats", FILTERED, note="voxel cluster-FWE; table BH FDR; covariates in GLM"),
        PlanStep("reports", "report", FILTERED, note="QC, post-analysis and group reports"),
    )
    plan = PipelinePlan(steps, metric_maps)
    issues = validate_plan(plan, config)
    if issues:
        raise RuntimeError("invalid pipeline plan: " + "; ".join(issues))
    return plan


def validate_plan(plan: PipelinePlan, config: ImagingConfig) -> list[str]:
    issues: list[str] = []
    names = plan.names()
    if "smooth_metric_maps" in names:
        smooth_at = plan.index("smooth_metric_maps")
        for metric in ("alff_falff", "reho", "vmhc", "degree_centrality", "seed_to_voxel_fc"):
            if metric not in names:
                issues.append(f"missing metric step {metric}")
            elif plan.index(metric) > smooth_at:
                issues.append(f"{metric} must run before smoothing")
        expected = set(plan.metric_maps)
        applied = set(plan.steps[smooth_at].applies_to)
        if expected != applied:
            issues.append("smoothing must apply to every metric map and nothing else")
        if "roi_fc_matrix" in applied:
            issues.append("ROI FC matrices must not be spatially smoothed")
    else:
        issues.append("missing smooth_metric_maps step")
    if "denoise_regression" in names and "bandpass_filter" in names:
        if plan.index("denoise_regression") > plan.index("bandpass_filter"):
            issues.append("denoising must precede band-pass filtering")
    if "discard_initial_volumes" in names and "slice_timing" in names:
        if plan.index("discard_initial_volumes") > plan.index("slice_timing"):
            issues.append("discarding initial volumes must precede slice timing")
    if any("dynamic_fc" in name or "graph_hub" in name for name in names):
        issues.append("dynamic FC and graph hub are off by default")
    if config.smoothing.preprocess_fwhm_mm != 0.0:
        issues.append("preprocess smoothing must be 0")
    uses = {step.name: step.uses for step in plan.steps}
    if uses.get("alff_falff") != DENOISED_UNFILTERED:
        issues.append("ALFF/fALFF must use denoised, unfiltered data")
    for name in ("reho", "vmhc", "degree_centrality", "seed_to_voxel_fc", "roi_fc_matrix"):
        if uses.get(name) != FILTERED:
            issues.append(f"{name} must use filtered data")
    return issues
