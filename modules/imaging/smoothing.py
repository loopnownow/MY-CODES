"""Spatial smoothing helpers.

The chain smooths only metric maps, once, after they are computed: 6 mm FWHM
for group analysis.  ROI matrices are not smoothed again.  SIGMA is derived
from FWHM per axis so anisotropic voxels stay honest.
"""

from __future__ import annotations

import math

import numpy as np
from scipy.ndimage import gaussian_filter

FWHM_PER_SIGMA = 2.0 * math.sqrt(2.0 * math.log(2.0))


def voxel_sizes(affine: np.ndarray) -> np.ndarray:
    """Voxel size in mm from the first three columns of a 4x4 affine."""
    matrix = np.asarray(affine, dtype=float)
    if matrix.shape != (4, 4):
        raise ValueError("affine must be 4x4")
    return np.linalg.norm(matrix[:3, :3], axis=0)


def fwhm_to_sigma_voxels(fwhm_mm: float | np.ndarray, voxel_size_mm: float | np.ndarray) -> np.ndarray:
    fwhm = np.asarray(fwhm_mm, dtype=float)
    voxel = np.asarray(voxel_size_mm, dtype=float)
    if np.any(voxel <= 0):
        raise ValueError("voxel sizes must be positive")
    sigma_mm = fwhm / FWHM_PER_SIGMA
    return sigma_mm / voxel


def smooth_volume(
    volume: np.ndarray,
    fwhm_mm: float | np.ndarray,
    voxel_size_mm: float | np.ndarray,
) -> np.ndarray:
    """Gaussian-smooth a 3D volume; FWHM 0 returns an untouched copy."""
    data = np.asarray(volume, dtype=float)
    if data.ndim != 3:
        raise ValueError("volume must be 3D")
    fwhm = np.asarray(fwhm_mm, dtype=float)
    if np.all(fwhm == 0):
        return data.copy()
    sigma = fwhm_to_sigma_voxels(fwhm, voxel_size_mm)
    if sigma.size == 1:
        sigma = np.repeat(sigma, 3)
    return gaussian_filter(data, sigma=tuple(float(v) for v in sigma), mode="nearest")


def smooth_maps(
    data: np.ndarray,
    fwhm_mm: float | np.ndarray,
    voxel_size_mm: float | np.ndarray,
) -> np.ndarray:
    """Smooth a 3D map or a stack of 3D maps whose last axis is not time."""
    array = np.asarray(data, dtype=float)
    if array.ndim == 3:
        return smooth_volume(array, fwhm_mm, voxel_size_mm)
    if array.ndim == 4:
        return np.stack([smooth_volume(array[..., i], fwhm_mm, voxel_size_mm) for i in range(array.shape[-1])], axis=-1)
    raise ValueError("data must be 3D or 4D")
