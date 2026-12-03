"""Locked defaults of the rs-fMRI chain."""

from __future__ import annotations

from modules.imaging.config import ImagingConfig


def _config() -> ImagingConfig:
    return ImagingConfig.from_dict(
        {
            "study_name": "demo",
            "raw_root": "/data/raw",
            "output_root": "/data/out",
            "acquisition": {"tr": 2.0, "n_slices": 36},
        }
    )


def test_acquisition_defaults() -> None:
    config = _config()
    assert config.acquisition.tr_source == "dicom_then_ledger"
    assert config.acquisition.tr == 2.0
    assert config.acquisition.discard_vol == 10
    assert config.acquisition.slice_order == "interleaved_even_first"
    assert config.acquisition.slice_reference == "last"


def test_denoise_is_t_times_36_without_gsr() -> None:
    config = _config()
    assert config.denoise.regressor_count == 36
    assert config.denoise.friston24 is True
    assert config.denoise.wm_acompcor_components == 5
    assert config.denoise.csf_acompcor_components == 5
    assert config.denoise.constant is True
    assert config.denoise.linear_trend is True
    assert config.denoise.do_gsr is False
    assert config.denoise.bandpass_hz == (0.01, 0.08)


def test_smoothing_is_after_metrics_only() -> None:
    config = _config()
    assert config.smoothing.preprocess_fwhm_mm == 0.0
    assert config.smoothing.metric_fwhm_mm == 6.0
    assert config.smoothing.roi_matrix_fwhm_mm == 0.0
    assert config.analysis.seed_maps_smooth_mm == 6.0
    assert config.analysis.roi_fc_smooth_mm == 0.0


def test_motion_is_report_only_by_default() -> None:
    config = _config()
    assert config.motion.report_only is True
    assert config.motion.fd_threshold_mm == 0.25
    assert config.motion.fd_frame_fraction == 0.20
    assert config.motion.translation_limit_mm == 3.0
    assert config.motion.rotation_limit_deg == 3.0


def test_group_covariates_include_tiv() -> None:
    config = _config()
    assert config.group_stats.covariates == ("Age", "Sex", "EducationYears", "TIV")


def test_voxel_and_table_inference_defaults() -> None:
    config = _config()
    voxel = config.group_stats.voxel
    assert voxel.p_uncorrected == 0.001
    assert voxel.cluster_fwe_p == 0.05
    assert voxel.cluster_method == "permutation"
    assert voxel.permutation_count >= 1000
    assert "uncorrected" in voxel.label
    assert "cluster-level FWE" in voxel.label
    table = config.group_stats.table
    assert table.test == "two_sample_t"
    assert table.fdr == "benjamini_hochberg"
    assert table.fdr_scope == "per_table"
    assert table.q == 0.05
    assert table.cohen_d is True


def test_six_prespecified_seeds() -> None:
    config = _config()
    seeds = {seed.name: (seed.x, seed.y, seed.z, seed.radius_mm) for seed in config.seeds.seeds}
    assert config.seeds.seed_source == "prespecified"
    assert seeds == {
        "PCC": (0.0, -52.0, 26.0, 6.0),
        "mPFC": (0.0, 52.0, -6.0, 6.0),
        "L_DLPFC": (-46.0, 26.0, 28.0, 6.0),
        "R_DLPFC": (46.0, 26.0, 28.0, 6.0),
        "L_Amygdala": (-24.0, -4.0, -22.0, 6.0),
        "R_Amygdala": (24.0, -4.0, -22.0, 6.0),
    }


def test_analysis_switches_and_two_step_normalization() -> None:
    config = _config()
    assert config.analysis.alff_uses == "denoised_unfiltered"
    for name in ("reho_uses", "vmhc_uses", "dc_uses", "seed_fc_uses", "roi_fc_uses"):
        assert getattr(config.analysis, name) == "filtered"
    assert config.analysis.reho_neighbourhood == 27
    assert config.analysis.dynamic_fc is False
    assert config.analysis.graph_hub is False
    assert config.normalization.strategy == "two_step_t1_then_ants"
    assert config.normalization.fieldmap == "absent"
    assert config.normalization.distortion_correction == "none"
    assert config.normalization.mni_voxel_size_mm == 3.0
