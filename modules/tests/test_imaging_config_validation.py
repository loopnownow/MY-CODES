"""Configurations that would silently change the study definition are rejected."""

from __future__ import annotations

import copy

import pytest

from modules.imaging.config import ConfigError, ImagingConfig


def _base() -> dict:
    return {
        "study_name": "demo",
        "raw_root": "/data/raw",
        "output_root": "/data/out",
        "acquisition": {"tr": 2.0, "n_slices": 36},
    }


def _config() -> ImagingConfig:
    return ImagingConfig.from_dict(_base())


def test_unresolved_tr_is_refused() -> None:
    data = _base()
    data["acquisition"] = {"n_slices": 36}
    config = ImagingConfig.from_dict(data)
    with pytest.raises(ConfigError, match="no default TR"):
        config.validate_for_run()


def test_pre_smoothing_is_refused() -> None:
    data = _base()
    data["smoothing"] = {"preprocess_fwhm_mm": 4.0}
    config = ImagingConfig.from_dict(data)
    with pytest.raises(ConfigError, match="computed unsmoothed"):
        config.validate()


def test_metric_smoothing_must_be_six_mm() -> None:
    data = _base()
    data["smoothing"] = {"metric_fwhm_mm": 4.0}
    with pytest.raises(ConfigError, match="6 mm"):
        ImagingConfig.from_dict(data).validate()


def test_gsr_is_refused() -> None:
    data = _base()
    data["denoise"] = {"do_gsr": True}
    with pytest.raises(ConfigError, match="global signal"):
        ImagingConfig.from_dict(data).validate()


def test_bandpass_must_be_001_to_008() -> None:
    data = _base()
    data["denoise"] = {"bandpass_hz": [0.008, 0.1]}
    with pytest.raises(ConfigError, match="0.01-0.08"):
        ImagingConfig.from_dict(data).validate()


def test_data_driven_seeds_are_refused() -> None:
    data = _base()
    data["seeds"] = {"seed_source": "data_driven"}
    with pytest.raises(ConfigError, match="prespecified"):
        ImagingConfig.from_dict(data).validate()


def test_covariates_must_include_tiv() -> None:
    data = _base()
    data["group_stats"] = {"covariates": ["Age", "Sex", "EducationYears"]}
    with pytest.raises(ConfigError, match="TIV"):
        ImagingConfig.from_dict(data).validate()


def test_voxel_fwe_is_not_a_cluster_rule() -> None:
    data = _base()
    data["group_stats"] = {"voxel": {"cluster_method": "voxel_fwe"}}
    with pytest.raises(ConfigError, match="permutation or parametric_rft"):
        ImagingConfig.from_dict(data).validate()


def test_minimum_cluster_size_is_not_called_fwe() -> None:
    data = _base()
    data["group_stats"] = {"voxel": {"min_cluster_size": 10}}
    label = ImagingConfig.from_dict(data).group_stats.voxel.label
    assert "cluster-level FWE" in label
    assert "additional filter, not FWE" in label


def test_table_fdr_cannot_be_pooled_across_tables() -> None:
    data = _base()
    data["group_stats"] = {"table": {"fdr_scope": "global"}}
    with pytest.raises(ConfigError, match="per_table"):
        ImagingConfig.from_dict(data).validate()


def test_epi_template_normalization_is_refused() -> None:
    data = _base()
    data["normalization"] = {"strategy": "epi_template"}
    with pytest.raises(ConfigError, match="two_step_t1_then_ants"):
        ImagingConfig.from_dict(data).validate()


def test_unknown_keys_are_refused() -> None:
    data = _base()
    data["group_stats"] = {"voxel": {"fwe_voxel": 0.05}}
    with pytest.raises(ConfigError, match="unknown key"):
        ImagingConfig.from_dict(data)


def test_explicit_zero_discard_is_allowed() -> None:
    data = _base()
    data["acquisition"] = {"tr": 2.0, "n_slices": 36, "discard_vol": 0}
    config = ImagingConfig.from_dict(data)
    config.validate_for_run()
    assert config.acquisition.discard_vol == 0


def test_slice_reference_outside_series_is_refused() -> None:
    data = _base()
    data["acquisition"] = {"tr": 2.0, "n_slices": 36, "slice_reference": 99}
    with pytest.raises(ConfigError, match="slice_reference"):
        ImagingConfig.from_dict(data).validate()


def test_tr_must_be_positive() -> None:
    data = _base()
    data["acquisition"] = {"tr": 0.0, "n_slices": 36}
    with pytest.raises(ConfigError, match="between 0.01 and 20"):
        ImagingConfig.from_dict(data).validate()


def test_raw_and_output_roots_must_differ() -> None:
    data = _base()
    data["output_root"] = data["raw_root"]
    with pytest.raises(ConfigError, match="must differ"):
        ImagingConfig.from_dict(data).validate()


def test_named_exclusion_can_turn_report_only_off() -> None:
    data = copy.deepcopy(_base())
    data["motion"] = {"report_only": False}
    config = ImagingConfig.from_dict(data)
    config.validate()
    assert config.motion.report_only is False
