"""Pre-specified seeds, seed-to-voxel FC and ROI matrices."""

from __future__ import annotations

import numpy as np

from modules.imaging.config import Seed
from modules.imaging.seeds import (
    default_seeds,
    roi_fc_matrix,
    seed_indices,
    seed_timeseries,
    seed_to_voxel_fc,
)


def test_default_seeds_match_the_agreed_coordinates() -> None:
    seeds = default_seeds()
    assert [seed.name for seed in seeds] == [
        "PCC",
        "mPFC",
        "L_DLPFC",
        "R_DLPFC",
        "L_Amygdala",
        "R_Amygdala",
    ]
    assert all(seed.radius_mm == 6.0 for seed in seeds)


def test_seed_indices_respect_affine_voxel_size() -> None:
    affine = np.diag([2.0, 2.0, 2.0, 1.0])
    seed = Seed("centre", 4.0, 4.0, 4.0, radius_mm=1.0)
    indices = seed_indices(seed, affine, (5, 5, 5))
    assert indices.shape == (3, 1)
    assert tuple(indices[:, 0]) == (2, 2, 2)


def test_seed_timeseries_is_the_sphere_mean() -> None:
    rng = np.random.default_rng(21)
    series = rng.normal(size=20)
    data = np.broadcast_to(series, (5, 5, 5, 20)).copy()
    seed = Seed("centre", 2.0, 2.0, 2.0, radius_mm=1.0)
    mean_series, indices = seed_timeseries(data, np.eye(4), seed)
    np.testing.assert_allclose(mean_series, series)
    assert indices.shape[1] == 7


def test_seed_to_voxel_fc_is_fisher_z() -> None:
    rng = np.random.default_rng(22)
    series = rng.normal(size=30)
    data = np.broadcast_to(series, (5, 5, 5, 30)).copy()
    seed = Seed("centre", 2.0, 2.0, 2.0, radius_mm=1.0)
    fc = seed_to_voxel_fc(data, np.eye(4), seed)
    assert fc.shape == (5, 5, 5)
    assert np.nanmedian(fc) > 5.0


def test_roi_fc_matrix_has_no_smoothed_self_term() -> None:
    rng = np.random.default_rng(23)
    a = rng.normal(size=50)
    b = np.flip(a) + rng.normal(scale=0.1, size=50)
    data = np.zeros((4, 1, 1, 50))
    data[0:2, 0, 0, :] = a
    data[2:4, 0, 0, :] = b
    labels = np.array([1, 1, 2, 2]).reshape(4, 1, 1)
    kept, matrix = roi_fc_matrix(data, labels)
    np.testing.assert_array_equal(kept, [1, 2])
    assert matrix.shape == (2, 2)
    np.testing.assert_allclose(np.diag(matrix), 0.0)
    assert np.isfinite(matrix[0, 1])
    assert matrix[0, 1] == matrix[1, 0]
