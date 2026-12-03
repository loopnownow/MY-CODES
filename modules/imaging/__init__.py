"""Imaging chain: configuration, metrics and inference for rs-fMRI.

The package is imported as ``modules.imaging`` with the repository root on
``PYTHONPATH``.  The chain runs in Python: ANTsPy for segmentation and
normalization, nibabel/scipy/statsmodels for preprocessing, metrics, inference
and reports.  The legacy MATLAB/CAT12 scripts were parked in {DEL} (t2651u) and are no longer in the checkout.
"""

from . import defaults
from .config import (
    AcquisitionConfig,
    AnalysisConfig,
    ConfigError,
    DenoiseConfig,
    GroupStatsConfig,
    ImagingConfig,
    MotionConfig,
    NormalizationConfig,
    Seed,
    SeedsConfig,
    SmoothingConfig,
    TableInferenceConfig,
    VoxelInferenceConfig,
    dump_config,
    load_config,
)

__all__ = [
    "AcquisitionConfig",
    "AnalysisConfig",
    "ConfigError",
    "DenoiseConfig",
    "GroupStatsConfig",
    "ImagingConfig",
    "MotionConfig",
    "NormalizationConfig",
    "Seed",
    "SeedsConfig",
    "SmoothingConfig",
    "TableInferenceConfig",
    "VoxelInferenceConfig",
    "defaults",
    "dump_config",
    "load_config",
]
