"""Locked defaults for the rs-fMRI preprocessing / analysis chain.

This module is the single place where the study-definition numbers live.
Entry points and tests import these values; do not repeat the numbers in a
second script.  Every value mirrors the agreed chain:

ANTsPy + nibabel/scipy/statsmodels (BCT only where graph metrics are requested).

Changing a default here changes the study definition.  Per-study changes go
through a JSON config, not by editing this file.
"""

from __future__ import annotations

# --- acquisition ---------------------------------------------------------
# DICOM first, then the series ledger of the folder holding the image.
TR_SOURCE = "dicom_then_ledger"
# Ten initial volumes are discarded by default.  A study may set 0 explicitly,
# but 10 is the default and 0 is never silently substituted.
DISCARD_VOLUMES = 10
SLICE_ORDER = "interleaved_even_first"
SLICE_REFERENCE = "last"

# --- denoising -----------------------------------------------------------
FRISTON_24 = True
WM_ACOMPCOR_COMPONENTS = 5
CSF_ACOMPCOR_COMPONENTS = 5
CONSTANT_REGRESSOR = True
LINEAR_TREND = True
DO_GSR = False
BANDPASS_LOW_HZ = 0.01
BANDPASS_HIGH_HZ = 0.08
# Friston-24 (6 + squares + first derivatives + squared derivatives)
# + WM aCompCor 5 + CSF aCompCor 5 + constant + linear trend.
REGRESSOR_COUNT = 36

# --- smoothing -----------------------------------------------------------
# No spatial smoothing before ALFF / ReHo / VMHC / DC / seed FC.  Maps are
# smoothed once, after they are computed, with 6 mm FWHM for group analysis.
PREPROCESS_FWHM_MM = 0.0
METRIC_FWHM_MM = 6.0
ROI_MATRIX_FWHM_MM = 0.0

# --- motion --------------------------------------------------------------
MOTION_REPORT_ONLY = True
FD_THRESHOLD_MM = 0.25
FD_FRAME_FRACTION = 0.20
TRANSLATION_LIMIT_MM = 3.0
ROTATION_LIMIT_DEG = 3.0
STRICTER_FD_THRESHOLD_MM = 0.20
STRICTER_FRAME_FRACTION = 0.10

# --- group covariates ----------------------------------------------------
GROUP_COVARIATES = ("Age", "Sex", "EducationYears", "TIV")

# --- voxel inference -----------------------------------------------------
VOXEL_P_UNCORRECTED = 0.001
CLUSTER_FWE_P = 0.05
CLUSTER_METHOD = "permutation"
PERMUTATION_COUNT = 5000

# --- table inference -----------------------------------------------------
TABLE_TEST = "two_sample_t"
TABLE_FDR = "benjamini_hochberg"
TABLE_FDR_SCOPE = "per_table"
TABLE_FDR_Q = 0.05
COHEN_D = True

# --- normalization / distortion -----------------------------------------
NORMALIZATION_STRATEGY = "two_step_t1_then_ants"
MNI_VOXEL_SIZE_MM = 3.0
FIELDMAP = "absent"  # recorded, never faked

# --- analysis switches ---------------------------------------------------
REHO_NEIGHBOURHOOD = 27
DYNAMIC_FC = False
GRAPH_HUB = False

# The six pre-specified seeds (MNI, 6 mm spheres).  Group-significant
# clusters must never be fed back as seeds.
DEFAULT_SEEDS = (
    ("PCC", 0.0, -52.0, 26.0, 6.0),
    ("mPFC", 0.0, 52.0, -6.0, 6.0),
    ("L_DLPFC", -46.0, 26.0, 28.0, 6.0),
    ("R_DLPFC", 46.0, 26.0, 28.0, 6.0),
    ("L_Amygdala", -24.0, -4.0, -22.0, 6.0),
    ("R_Amygdala", 24.0, -4.0, -22.0, 6.0),
)
