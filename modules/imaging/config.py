"""Unified, checkable configuration for the rs-fMRI chain.

One JSON config feeds preprocessing, post-analysis, reports and the group GLM.
The numbers live in :mod:`modules.imaging.defaults`; this module only carries
them into typed containers and rejects configurations that would silently
switch the study definition.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from . import defaults


class ConfigError(ValueError):
    """Raised when a configuration is malformed or contradicts the chain."""


def _mapping(value: Any, where: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ConfigError(f"{where} must be a JSON object")
    return value


def _reject_unknown(data: Mapping[str, Any], allowed: set[str], where: str) -> None:
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ConfigError(f"{where}: unknown key(s) {', '.join(unknown)}")


def _bool(value: Any, where: str) -> bool:
    if isinstance(value, bool):
        return value
    raise ConfigError(f"{where} must be true or false")


def _int(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{where} must be an integer")
    return value


def _opt_int(value: Any, where: str) -> int | None:
    return None if value is None else _int(value, where)


def _float(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{where} must be a number")
    return float(value)


def _opt_float(value: Any, where: str) -> float | None:
    return None if value is None else _float(value, where)


def _str(value: Any, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{where} must be a non-empty string")
    return value


def _pair(value: Any, where: str) -> tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ConfigError(f"{where} must be a two-element list")
    return (_float(value[0], f"{where}[0]"), _float(value[1], f"{where}[1]"))


@dataclass(frozen=True)
class Seed:
    name: str
    x: float
    y: float
    z: float
    radius_mm: float = 6.0


def _default_seeds() -> tuple[Seed, ...]:
    return tuple(Seed(name, x, y, z, r) for name, x, y, z, r in defaults.DEFAULT_SEEDS)


@dataclass(frozen=True)
class AcquisitionConfig:
    tr_source: str = defaults.TR_SOURCE
    tr: float | None = None
    n_slices: int | None = None
    discard_vol: int = defaults.DISCARD_VOLUMES
    slice_order: str | Sequence[int] = defaults.SLICE_ORDER
    slice_reference: str | int = defaults.SLICE_REFERENCE

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], where: str = "acquisition") -> AcquisitionConfig:
        data = _mapping(data, where)
        _reject_unknown(
            data,
            {"tr_source", "tr", "n_slices", "discard_vol", "slice_order", "slice_reference"},
            where,
        )
        order: str | tuple[int, ...]
        raw_order = data.get("slice_order", defaults.SLICE_ORDER)
        if isinstance(raw_order, str):
            order = _str(raw_order, f"{where}.slice_order")
        elif isinstance(raw_order, (list, tuple)):
            order = tuple(_int(v, f"{where}.slice_order[{i}]") for i, v in enumerate(raw_order))
        else:
            raise ConfigError(f"{where}.slice_order must be a scheme name or an index list")
        ref = data.get("slice_reference", defaults.SLICE_REFERENCE)
        if not isinstance(ref, (str, int)) or isinstance(ref, bool):
            raise ConfigError(f"{where}.slice_reference must be a name or an integer")
        return cls(
            tr_source=_str(data.get("tr_source", defaults.TR_SOURCE), f"{where}.tr_source"),
            tr=_opt_float(data.get("tr"), f"{where}.tr"),
            n_slices=_opt_int(data.get("n_slices"), f"{where}.n_slices"),
            discard_vol=_int(data.get("discard_vol", defaults.DISCARD_VOLUMES), f"{where}.discard_vol"),
            slice_order=order,
            slice_reference=ref,
        )

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.tr_source not in {"dicom", "ledger", "dicom_then_ledger"}:
            errors.append("acquisition.tr_source must be dicom, ledger or dicom_then_ledger")
        if self.tr is not None and not 0.01 <= self.tr <= 20.0:
            errors.append("acquisition.tr must be between 0.01 and 20 seconds")
        if self.n_slices is not None and self.n_slices < 2:
            errors.append("acquisition.n_slices must be >= 2")
        if self.discard_vol < 0:
            errors.append("acquisition.discard_vol must be >= 0")
        if isinstance(self.slice_order, str):
            if self.slice_order not in {"interleaved_even_first", "interleaved_odd_first", "sequential"}:
                errors.append(
                    "acquisition.slice_order must be interleaved_even_first, "
                    "interleaved_odd_first, sequential or an explicit index list"
                )
        elif len(self.slice_order) != len(set(self.slice_order)):
            errors.append("acquisition.slice_order has duplicate indices")
        if isinstance(self.slice_reference, int) and self.n_slices is not None:
            if not 1 <= self.slice_reference <= self.n_slices:
                errors.append("acquisition.slice_reference is outside 1..n_slices")
        return errors


@dataclass(frozen=True)
class DenoiseConfig:
    friston24: bool = defaults.FRISTON_24
    wm_acompcor_components: int = defaults.WM_ACOMPCOR_COMPONENTS
    csf_acompcor_components: int = defaults.CSF_ACOMPCOR_COMPONENTS
    constant: bool = defaults.CONSTANT_REGRESSOR
    linear_trend: bool = defaults.LINEAR_TREND
    do_gsr: bool = defaults.DO_GSR
    bandpass_hz: tuple[float, float] = (defaults.BANDPASS_LOW_HZ, defaults.BANDPASS_HIGH_HZ)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], where: str = "denoise") -> DenoiseConfig:
        data = _mapping(data, where)
        _reject_unknown(
            data,
            {"friston24", "wm_acompcor_components", "csf_acompcor_components", "constant",
             "linear_trend", "do_gsr", "bandpass_hz"},
            where,
        )
        return cls(
            friston24=_bool(data.get("friston24", defaults.FRISTON_24), f"{where}.friston24"),
            wm_acompcor_components=_int(
                data.get("wm_acompcor_components", defaults.WM_ACOMPCOR_COMPONENTS),
                f"{where}.wm_acompcor_components",
            ),
            csf_acompcor_components=_int(
                data.get("csf_acompcor_components", defaults.CSF_ACOMPCOR_COMPONENTS),
                f"{where}.csf_acompcor_components",
            ),
            constant=_bool(data.get("constant", defaults.CONSTANT_REGRESSOR), f"{where}.constant"),
            linear_trend=_bool(data.get("linear_trend", defaults.LINEAR_TREND), f"{where}.linear_trend"),
            do_gsr=_bool(data.get("do_gsr", defaults.DO_GSR), f"{where}.do_gsr"),
            bandpass_hz=_pair(data.get("bandpass_hz", [defaults.BANDPASS_LOW_HZ, defaults.BANDPASS_HIGH_HZ]), f"{where}.bandpass_hz"),
        )

    @property
    def regressor_count(self) -> int:
        return (
            (24 if self.friston24 else 0)
            + self.wm_acompcor_components
            + self.csf_acompcor_components
            + (1 if self.constant else 0)
            + (1 if self.linear_trend else 0)
        )

    def validate(self) -> list[str]:
        errors: list[str] = []
        if not self.friston24:
            errors.append("denoise.friston24 must stay true (Friston-24 is the agreed model)")
        if self.wm_acompcor_components != 5 or self.csf_acompcor_components != 5:
            errors.append("denoise: WM and CSF aCompCor must each use 5 components")
        if not self.constant or not self.linear_trend:
            errors.append("denoise: constant and linear trend are required")
        if self.do_gsr:
            errors.append("denoise.do_gsr must be false; global signal regression is not part of this chain")
        low, high = self.bandpass_hz
        if not 0.0 < low < high:
            errors.append("denoise.bandpass_hz must satisfy 0 < low < high")
        if abs(low - 0.01) > 1e-9 or abs(high - 0.08) > 1e-9:
            errors.append("denoise.bandpass_hz must be 0.01-0.08 Hz for this chain")
        if self.regressor_count != defaults.REGRESSOR_COUNT:
            errors.append(f"denoise: T x {self.regressor_count} regressors, expected T x 36")
        return errors


@dataclass(frozen=True)
class SmoothingConfig:
    preprocess_fwhm_mm: float = defaults.PREPROCESS_FWHM_MM
    metric_fwhm_mm: float = defaults.METRIC_FWHM_MM
    roi_matrix_fwhm_mm: float = defaults.ROI_MATRIX_FWHM_MM

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], where: str = "smoothing") -> SmoothingConfig:
        data = _mapping(data, where)
        _reject_unknown(data, {"preprocess_fwhm_mm", "metric_fwhm_mm", "roi_matrix_fwhm_mm"}, where)
        return cls(
            preprocess_fwhm_mm=_float(
                data.get("preprocess_fwhm_mm", defaults.PREPROCESS_FWHM_MM), f"{where}.preprocess_fwhm_mm"
            ),
            metric_fwhm_mm=_float(data.get("metric_fwhm_mm", defaults.METRIC_FWHM_MM), f"{where}.metric_fwhm_mm"),
            roi_matrix_fwhm_mm=_float(
                data.get("roi_matrix_fwhm_mm", defaults.ROI_MATRIX_FWHM_MM), f"{where}.roi_matrix_fwhm_mm"
            ),
        )

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.preprocess_fwhm_mm != 0.0:
            errors.append(
                "smoothing.preprocess_fwhm_mm must be 0: ALFF/ReHo/VMHC/DC/seed FC are computed unsmoothed"
            )
        if self.metric_fwhm_mm != 6.0:
            errors.append("smoothing.metric_fwhm_mm must be 6 mm for group analysis")
        if self.roi_matrix_fwhm_mm != 0.0:
            errors.append("smoothing.roi_matrix_fwhm_mm must be 0: ROI matrices are already ROI averages")
        return errors


@dataclass(frozen=True)
class MotionConfig:
    report_only: bool = defaults.MOTION_REPORT_ONLY
    fd_threshold_mm: float = defaults.FD_THRESHOLD_MM
    fd_frame_fraction: float = defaults.FD_FRAME_FRACTION
    translation_limit_mm: float = defaults.TRANSLATION_LIMIT_MM
    rotation_limit_deg: float = defaults.ROTATION_LIMIT_DEG

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], where: str = "motion") -> MotionConfig:
        data = _mapping(data, where)
        _reject_unknown(
            data,
            {"report_only", "fd_threshold_mm", "fd_frame_fraction", "translation_limit_mm", "rotation_limit_deg"},
            where,
        )
        return cls(
            report_only=_bool(data.get("report_only", defaults.MOTION_REPORT_ONLY), f"{where}.report_only"),
            fd_threshold_mm=_float(data.get("fd_threshold_mm", defaults.FD_THRESHOLD_MM), f"{where}.fd_threshold_mm"),
            fd_frame_fraction=_float(
                data.get("fd_frame_fraction", defaults.FD_FRAME_FRACTION), f"{where}.fd_frame_fraction"
            ),
            translation_limit_mm=_float(
                data.get("translation_limit_mm", defaults.TRANSLATION_LIMIT_MM), f"{where}.translation_limit_mm"
            ),
            rotation_limit_deg=_float(
                data.get("rotation_limit_deg", defaults.ROTATION_LIMIT_DEG), f"{where}.rotation_limit_deg"
            ),
        )

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.fd_threshold_mm != defaults.FD_THRESHOLD_MM:
            errors.append("motion.fd_threshold_mm must be 0.25 mm (the QC reference line)")
        if not 0.0 <= self.fd_frame_fraction <= 1.0:
            errors.append("motion.fd_frame_fraction must be between 0 and 1")
        if self.translation_limit_mm <= 0.0 or self.rotation_limit_deg <= 0.0:
            errors.append("motion translation/rotation limits must be positive")
        return errors


@dataclass(frozen=True)
class VoxelInferenceConfig:
    p_uncorrected: float = defaults.VOXEL_P_UNCORRECTED
    cluster_fwe_p: float = defaults.CLUSTER_FWE_P
    cluster_method: str = defaults.CLUSTER_METHOD
    permutation_count: int = defaults.PERMUTATION_COUNT
    min_cluster_size: int | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], where: str = "group_stats.voxel") -> VoxelInferenceConfig:
        data = _mapping(data, where)
        _reject_unknown(
            data,
            {"p_uncorrected", "cluster_fwe_p", "cluster_method", "permutation_count", "min_cluster_size"},
            where,
        )
        return cls(
            p_uncorrected=_float(data.get("p_uncorrected", defaults.VOXEL_P_UNCORRECTED), f"{where}.p_uncorrected"),
            cluster_fwe_p=_float(data.get("cluster_fwe_p", defaults.CLUSTER_FWE_P), f"{where}.cluster_fwe_p"),
            cluster_method=_str(data.get("cluster_method", defaults.CLUSTER_METHOD), f"{where}.cluster_method"),
            permutation_count=_int(
                data.get("permutation_count", defaults.PERMUTATION_COUNT), f"{where}.permutation_count"
            ),
            min_cluster_size=_opt_int(data.get("min_cluster_size"), f"{where}.min_cluster_size"),
        )

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.p_uncorrected != defaults.VOXEL_P_UNCORRECTED:
            errors.append(
                f"voxel uncorrected threshold is locked at p={defaults.VOXEL_P_UNCORRECTED:g}"
            )
        if self.cluster_fwe_p != defaults.CLUSTER_FWE_P:
            errors.append(f"voxel cluster-level FWE is locked at p={defaults.CLUSTER_FWE_P:g}")
        if self.cluster_method not in {"permutation", "parametric_rft"}:
            errors.append("voxel.cluster_method must be permutation or parametric_rft")
        if self.cluster_method == "permutation" and self.permutation_count < 1000:
            errors.append("voxel.permutation_count must be >= 1000 when permutation is used")
        if self.min_cluster_size is not None and self.min_cluster_size < 1:
            errors.append("voxel.min_cluster_size must be >= 1 when set")
        return errors

    @property
    def label(self) -> str:
        base = (
            f"voxel-wise p<{self.p_uncorrected:g} uncorrected, cluster-level FWE p<{self.cluster_fwe_p:g} "
            f"({self.cluster_method})"
        )
        if self.min_cluster_size is not None:
            base += f"; extent >= {self.min_cluster_size} voxels reported as an additional filter, not FWE"
        return base


@dataclass(frozen=True)
class TableInferenceConfig:
    test: str = defaults.TABLE_TEST
    fdr: str = defaults.TABLE_FDR
    fdr_scope: str = defaults.TABLE_FDR_SCOPE
    q: float = defaults.TABLE_FDR_Q
    cohen_d: bool = defaults.COHEN_D

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], where: str = "group_stats.table") -> TableInferenceConfig:
        data = _mapping(data, where)
        _reject_unknown(data, {"test", "fdr", "fdr_scope", "q", "cohen_d"}, where)
        return cls(
            test=_str(data.get("test", defaults.TABLE_TEST), f"{where}.test"),
            fdr=_str(data.get("fdr", defaults.TABLE_FDR), f"{where}.fdr"),
            fdr_scope=_str(data.get("fdr_scope", defaults.TABLE_FDR_SCOPE), f"{where}.fdr_scope"),
            q=_float(data.get("q", defaults.TABLE_FDR_Q), f"{where}.q"),
            cohen_d=_bool(data.get("cohen_d", defaults.COHEN_D), f"{where}.cohen_d"),
        )

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.test != "two_sample_t":
            errors.append("table.test must be two_sample_t for independent two-group comparisons")
        if self.fdr != "benjamini_hochberg":
            errors.append("table.fdr must be benjamini_hochberg")
        if self.fdr_scope != "per_table":
            errors.append("table.fdr_scope must be per_table: seeds, networks and graph metrics are adjusted separately")
        if not 0.0 < self.q < 1.0:
            errors.append("table.q must be in (0, 1)")
        if not self.cohen_d:
            errors.append("table.cohen_d must stay true")
        return errors


@dataclass(frozen=True)
class SeedsConfig:
    seed_source: str = "prespecified"
    seeds: tuple[Seed, ...] = field(default_factory=_default_seeds)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], where: str = "seeds") -> SeedsConfig:
        data = _mapping(data, where)
        _reject_unknown(data, {"seed_source", "seeds"}, where)
        raw = data.get("seeds")
        if raw is None:
            seeds = _default_seeds()
        else:
            if not isinstance(raw, (list, tuple)) or not raw:
                raise ConfigError(f"{where}.seeds must be a non-empty list")
            built: list[Seed] = []
            for i, item in enumerate(raw):
                item = _mapping(item, f"{where}.seeds[{i}]")
                _reject_unknown(item, {"name", "x", "y", "z", "radius_mm"}, f"{where}.seeds[{i}]")
                built.append(
                    Seed(
                        name=_str(item.get("name"), f"{where}.seeds[{i}].name"),
                        x=_float(item.get("x"), f"{where}.seeds[{i}].x"),
                        y=_float(item.get("y"), f"{where}.seeds[{i}].y"),
                        z=_float(item.get("z"), f"{where}.seeds[{i}].z"),
                        radius_mm=_float(item.get("radius_mm", 6.0), f"{where}.seeds[{i}].radius_mm"),
                    )
                )
            seeds = tuple(built)
        return cls(
            seed_source=_str(data.get("seed_source", "prespecified"), f"{where}.seed_source"),
            seeds=seeds,
        )

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.seed_source != "prespecified":
            errors.append("seeds.seed_source must be prespecified; group-significant clusters cannot become seeds")
        names = [s.name for s in self.seeds]
        if len(names) != len(set(names)):
            errors.append("seeds.seeds has duplicate names")
        for seed in self.seeds:
            if seed.radius_mm <= 0:
                errors.append(f"seeds.{seed.name}.radius_mm must be positive")
        return errors


@dataclass(frozen=True)
class NormalizationConfig:
    strategy: str = defaults.NORMALIZATION_STRATEGY
    mni_voxel_size_mm: float = defaults.MNI_VOXEL_SIZE_MM
    fieldmap: str = defaults.FIELDMAP

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], where: str = "normalization") -> NormalizationConfig:
        data = _mapping(data, where)
        _reject_unknown(data, {"strategy", "mni_voxel_size_mm", "fieldmap"}, where)
        return cls(
            strategy=_str(data.get("strategy", defaults.NORMALIZATION_STRATEGY), f"{where}.strategy"),
            mni_voxel_size_mm=_float(
                data.get("mni_voxel_size_mm", defaults.MNI_VOXEL_SIZE_MM), f"{where}.mni_voxel_size_mm"
            ),
            fieldmap=_str(data.get("fieldmap", defaults.FIELDMAP), f"{where}.fieldmap"),
        )

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.strategy != "two_step_t1_then_ants":
            errors.append("normalization.strategy must be two_step_t1_then_ants")
        if self.fieldmap not in {"absent", "present"}:
            errors.append("normalization.fieldmap must be absent or present")
        if not 1.0 <= self.mni_voxel_size_mm <= 6.0:
            errors.append("normalization.mni_voxel_size_mm must be between 1 and 6 mm")
        return errors

    @property
    def distortion_correction(self) -> str:
        return "none" if self.fieldmap == "absent" else "fieldmap"


@dataclass(frozen=True)
class AnalysisConfig:
    alff_uses: str = "denoised_unfiltered"
    reho_uses: str = "filtered"
    vmhc_uses: str = "filtered"
    dc_uses: str = "filtered"
    seed_fc_uses: str = "filtered"
    roi_fc_uses: str = "filtered"
    reho_neighbourhood: int = defaults.REHO_NEIGHBOURHOOD
    dynamic_fc: bool = defaults.DYNAMIC_FC
    graph_hub: bool = defaults.GRAPH_HUB
    seed_maps_smooth_mm: float = 6.0
    roi_fc_smooth_mm: float = 0.0
    dc_correlation_threshold: float = 0.25

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], where: str = "analysis") -> AnalysisConfig:
        data = _mapping(data, where)
        _reject_unknown(
            data,
            {"alff_uses", "reho_uses", "vmhc_uses", "dc_uses", "seed_fc_uses", "roi_fc_uses",
             "reho_neighbourhood", "dynamic_fc", "graph_hub", "seed_maps_smooth_mm",
             "roi_fc_smooth_mm", "dc_correlation_threshold"},
            where,
        )
        return cls(
            alff_uses=_str(data.get("alff_uses", "denoised_unfiltered"), f"{where}.alff_uses"),
            reho_uses=_str(data.get("reho_uses", "filtered"), f"{where}.reho_uses"),
            vmhc_uses=_str(data.get("vmhc_uses", "filtered"), f"{where}.vmhc_uses"),
            dc_uses=_str(data.get("dc_uses", "filtered"), f"{where}.dc_uses"),
            seed_fc_uses=_str(data.get("seed_fc_uses", "filtered"), f"{where}.seed_fc_uses"),
            roi_fc_uses=_str(data.get("roi_fc_uses", "filtered"), f"{where}.roi_fc_uses"),
            reho_neighbourhood=_int(
                data.get("reho_neighbourhood", defaults.REHO_NEIGHBOURHOOD), f"{where}.reho_neighbourhood"
            ),
            dynamic_fc=_bool(data.get("dynamic_fc", defaults.DYNAMIC_FC), f"{where}.dynamic_fc"),
            graph_hub=_bool(data.get("graph_hub", defaults.GRAPH_HUB), f"{where}.graph_hub"),
            seed_maps_smooth_mm=_float(data.get("seed_maps_smooth_mm", 6.0), f"{where}.seed_maps_smooth_mm"),
            roi_fc_smooth_mm=_float(data.get("roi_fc_smooth_mm", 0.0), f"{where}.roi_fc_smooth_mm"),
            dc_correlation_threshold=_float(
                data.get("dc_correlation_threshold", 0.25), f"{where}.dc_correlation_threshold"
            ),
        )

    def validate(self) -> list[str]:
        errors: list[str] = []
        expected = {
            "alff_uses": "denoised_unfiltered",
            "reho_uses": "filtered",
            "vmhc_uses": "filtered",
            "dc_uses": "filtered",
            "seed_fc_uses": "filtered",
            "roi_fc_uses": "filtered",
        }
        for key, want in expected.items():
            if getattr(self, key) != want:
                errors.append(f"analysis.{key} must be {want}")
        if self.reho_neighbourhood != 27:
            errors.append("analysis.reho_neighbourhood must be 27 (3x3x3 including centre)")
        if self.dynamic_fc or self.graph_hub:
            errors.append("analysis: dynamic FC and graph hub pages are off by default")
        if self.seed_maps_smooth_mm != 6.0:
            errors.append("analysis.seed_maps_smooth_mm must be 6 mm")
        if self.roi_fc_smooth_mm != 0.0:
            errors.append("analysis.roi_fc_smooth_mm must be 0 (ROI averages are not spatially smoothed again)")
        if not 0.0 < self.dc_correlation_threshold < 1.0:
            errors.append("analysis.dc_correlation_threshold must be in (0, 1)")
        return errors


@dataclass(frozen=True)
class GroupStatsConfig:
    covariates: tuple[str, ...] = defaults.GROUP_COVARIATES
    voxel: VoxelInferenceConfig = field(default_factory=VoxelInferenceConfig)
    table: TableInferenceConfig = field(default_factory=TableInferenceConfig)
    mask_threshold: float = 0.2

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], where: str = "group_stats") -> GroupStatsConfig:
        data = _mapping(data, where)
        _reject_unknown(data, {"covariates", "voxel", "table", "mask_threshold"}, where)
        raw_cov = data.get("covariates", list(defaults.GROUP_COVARIATES))
        if not isinstance(raw_cov, (list, tuple)):
            raise ConfigError(f"{where}.covariates must be a list")
        return cls(
            covariates=tuple(_str(v, f"{where}.covariates[{i}]") for i, v in enumerate(raw_cov)),
            voxel=VoxelInferenceConfig.from_dict(data.get("voxel", {}), f"{where}.voxel"),
            table=TableInferenceConfig.from_dict(data.get("table", {}), f"{where}.table"),
            mask_threshold=_float(data.get("mask_threshold", 0.2), f"{where}.mask_threshold"),
        )

    def validate(self) -> list[str]:
        errors: list[str] = []
        missing = [c for c in defaults.GROUP_COVARIATES if c not in self.covariates]
        if missing:
            errors.append(
                "group_stats.covariates must include Age, Sex, EducationYears and TIV; "
                f"missing {', '.join(missing)}"
            )
        if not 0.0 < self.mask_threshold < 1.0:
            errors.append("group_stats.mask_threshold must be in (0, 1)")
        errors.extend(self.voxel.validate())
        errors.extend(self.table.validate())
        return errors


@dataclass(frozen=True)
class ImagingConfig:
    study_name: str
    raw_root: str
    output_root: str
    acquisition: AcquisitionConfig = field(default_factory=AcquisitionConfig)
    denoise: DenoiseConfig = field(default_factory=DenoiseConfig)
    smoothing: SmoothingConfig = field(default_factory=SmoothingConfig)
    motion: MotionConfig = field(default_factory=MotionConfig)
    analysis: AnalysisConfig = field(default_factory=AnalysisConfig)
    group_stats: GroupStatsConfig = field(default_factory=GroupStatsConfig)
    seeds: SeedsConfig = field(default_factory=SeedsConfig)
    normalization: NormalizationConfig = field(default_factory=NormalizationConfig)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], where: str = "config") -> ImagingConfig:
        data = _mapping(data, where)
        _reject_unknown(
            data,
            {"study_name", "raw_root", "output_root", "acquisition", "denoise", "smoothing",
             "motion", "analysis", "group_stats", "seeds", "normalization"},
            where,
        )
        return cls(
            study_name=_str(data.get("study_name"), f"{where}.study_name"),
            raw_root=_str(data.get("raw_root"), f"{where}.raw_root"),
            output_root=_str(data.get("output_root"), f"{where}.output_root"),
            acquisition=AcquisitionConfig.from_dict(data.get("acquisition", {}), f"{where}.acquisition"),
            denoise=DenoiseConfig.from_dict(data.get("denoise", {}), f"{where}.denoise"),
            smoothing=SmoothingConfig.from_dict(data.get("smoothing", {}), f"{where}.smoothing"),
            motion=MotionConfig.from_dict(data.get("motion", {}), f"{where}.motion"),
            analysis=AnalysisConfig.from_dict(data.get("analysis", {}), f"{where}.analysis"),
            group_stats=GroupStatsConfig.from_dict(data.get("group_stats", {}), f"{where}.group_stats"),
            seeds=SeedsConfig.from_dict(data.get("seeds", {}), f"{where}.seeds"),
            normalization=NormalizationConfig.from_dict(data.get("normalization", {}), f"{where}.normalization"),
        )

    @property
    def raw_path(self) -> Path:
        return Path(self.raw_root).expanduser()

    @classmethod
    def default(cls) -> ImagingConfig:
        """A valid config for planning; TR and slice count must still be resolved."""
        return cls(study_name="untitled", raw_root="raw", output_root="output")

    @property
    def output_path(self) -> Path:
        return Path(self.output_root).expanduser()

    def validate(self) -> None:
        errors: list[str] = []
        for section in (
            self.acquisition,
            self.denoise,
            self.smoothing,
            self.motion,
            self.analysis,
            self.group_stats,
            self.seeds,
            self.normalization,
        ):
            errors.extend(section.validate())
        if not self.study_name.strip():
            errors.append("study_name must not be blank")
        if not self.raw_root.strip() or not self.output_root.strip():
            errors.append("raw_root and output_root must not be blank")
        if self.raw_path == self.output_path:
            errors.append("raw_root and output_root must differ")
        if errors:
            raise ConfigError("; ".join(errors))

    def validate_for_run(self) -> None:
        self.validate()
        errors: list[str] = []
        if self.acquisition.tr is None:
            errors.append(
                "acquisition.tr is unresolved: read it from DICOM (then the series ledger); "
                "no default TR is allowed"
            )
        if self.acquisition.n_slices is None:
            errors.append("acquisition.n_slices is required for slice-timing order construction")
        if errors:
            raise ConfigError("; ".join(errors))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_config(path: str | Path) -> ImagingConfig:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return ImagingConfig.from_dict(raw)


def dump_config(config: ImagingConfig, path: str | Path) -> None:
    Path(path).write_text(json.dumps(config.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
