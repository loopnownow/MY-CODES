"""Pre-specified seeds and ROI functional connectivity.

Seeds are fixed in configuration before the group analysis.  A group-level
significant cluster must never be turned into a seed in the same dataset.
Seed-to-voxel maps are correlation maps converted to Fisher z; they are
smoothed only afterwards (6 mm FWHM for group analysis).
"""

from __future__ import annotations

import numpy as np

from .config import Seed
from . import defaults


def default_seeds() -> tuple[Seed, ...]:
    return tuple(Seed(name, x, y, z, r) for name, x, y, z, r in defaults.DEFAULT_SEEDS)


def _validate_affine(affine: np.ndarray) -> np.ndarray:
    matrix = np.asarray(affine, dtype=float)
    if matrix.shape != (4, 4):
        raise ValueError("affine must be 4x4")
    return matrix


def seed_indices(seed: Seed, affine: np.ndarray, shape: tuple[int, int, int]) -> np.ndarray:
    """Voxel indices (3, n) inside a spherical seed in MNI space."""
    matrix = _validate_affine(affine)
    center_world = np.array([seed.x, seed.y, seed.z, 1.0], dtype=float)
    center_vox = np.linalg.inv(matrix) @ center_world
    voxel_sizes = np.linalg.norm(matrix[:3, :3], axis=0)
    radius_vox = seed.radius_mm / voxel_sizes
    low = np.maximum(np.floor(center_vox[:3] - radius_vox).astype(int), 0)
    high = np.minimum(np.ceil(center_vox[:3] + radius_vox).astype(int), np.asarray(shape) - 1)
    if np.any(high < low):
        return np.empty((3, 0), dtype=int)
    grids = np.meshgrid(
        *[np.arange(low[i], high[i] + 1) for i in range(3)],
        indexing="ij",
    )
    coords = np.stack([grid.ravel() for grid in grids], axis=1)
    world = coords @ matrix[:3, :3].T + matrix[:3, 3]
    distance = np.linalg.norm(world - np.array([seed.x, seed.y, seed.z]), axis=1)
    keep = distance <= seed.radius_mm + 1e-6
    return coords[keep].T.astype(int)


def seed_timeseries(
    data: np.ndarray,
    affine: np.ndarray,
    seed: Seed,
    mask: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Mean time series of the seed sphere and the voxel indices used."""
    array = np.asarray(data, dtype=float)
    if array.ndim != 4:
        raise ValueError("data must be 4D (x, y, z, time)")
    indices = seed_indices(seed, affine, array.shape[:3])
    if mask is not None:
        inside = np.asarray(mask, dtype=bool)[indices[0], indices[1], indices[2]]
        indices = indices[:, inside]
    if indices.shape[1] == 0:
        raise ValueError(f"seed {seed.name} contains no voxels inside the mask")
    series = array[indices[0], indices[1], indices[2], :].mean(axis=0)
    return series, indices


def _fisher_z(r: np.ndarray) -> np.ndarray:
    return np.arctanh(np.clip(r, -0.999999, 0.999999))


def seed_to_voxel_fc(
    data: np.ndarray,
    affine: np.ndarray,
    seed: Seed,
    mask: np.ndarray | None = None,
) -> np.ndarray:
    """Seed-to-voxel correlation map in Fisher z, shaped like one volume."""
    array = np.asarray(data, dtype=float)
    if mask is None:
        mask = np.ones(array.shape[:3], dtype=bool)
    mask = np.asarray(mask, dtype=bool)
    series, _ = seed_timeseries(array, affine, seed, mask=mask)
    n_time = array.shape[-1]
    flat = array.reshape(-1, n_time)
    flat_mask = mask.ravel()
    seed_z = (series - series.mean()) / (series.std(ddof=0) or 1.0)
    z = np.full(flat.shape[0], np.nan)
    if np.allclose(seed_z, 0):
        return z.reshape(array.shape[:3])
    sub = flat[flat_mask]
    mean = sub.mean(axis=1, keepdims=True)
    std = sub.std(axis=1, keepdims=True)
    corr = np.zeros(sub.shape[0])
    valid = std[:, 0] > 0
    corr[valid] = ((sub[valid] - mean[valid]) / std[valid]) @ seed_z / n_time
    z[flat_mask] = _fisher_z(corr)
    return z.reshape(array.shape[:3])


def roi_timeseries(data: np.ndarray, labels: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Mean time series per non-zero integer label; returns (labels, series)."""
    array = np.asarray(data, dtype=float)
    label_array = np.asarray(labels)
    if array.shape[:3] != label_array.shape:
        raise ValueError("labels must match the spatial shape of data")
    present = np.unique(label_array)
    present = present[present != 0]
    series = []
    kept = []
    for label in present:
        voxels = label_array == label
        if not np.any(voxels):
            continue
        series.append(array[voxels].mean(axis=0))
        kept.append(int(label))
    return np.asarray(kept, dtype=int), np.asarray(series, dtype=float)


def roi_fc_matrix(data: np.ndarray, labels: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Fisher-z ROI-to-ROI matrix; the diagonal is set to 0 by convention."""
    kept, series = roi_timeseries(data, labels)
    if series.shape[0] < 2:
        raise ValueError("at least two non-empty ROI labels are required")
    mean = series.mean(axis=1, keepdims=True)
    std = series.std(axis=1, keepdims=True)
    z = np.zeros_like(series)
    valid = std[:, 0] > 0
    z[valid] = (series[valid] - mean[valid]) / std[valid]
    corr = z @ z.T / series.shape[1]
    matrix = _fisher_z(corr)
    np.fill_diagonal(matrix, 0.0)
    return kept, matrix
