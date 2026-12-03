"""Metric math: ALFF/fALFF, ReHo, VMHC, DC and smoothing."""

from __future__ import annotations

import numpy as np
import pytest

from modules.imaging import metrics, smoothing


def test_alff_and_falff_are_positive_and_bounded() -> None:
    rng = np.random.default_rng(7)
    data = rng.normal(size=(5, 5, 5, 40))
    alff, falff = metrics.alff_falff(data, tr=2.0, band=(0.01, 0.08))
    assert alff.shape == (5, 5, 5)
    assert np.all(alff >= 0)
    assert np.all(falff >= 0)
    assert np.all(falff <= 1.0)


def test_constant_series_has_zero_alff_and_nan_falff() -> None:
    data = np.ones((3, 3, 3, 20))
    alff, falff = metrics.alff_falff(data, tr=2.0)
    np.testing.assert_allclose(alff, 0.0)
    assert np.all(np.isnan(falff))


def test_band_without_fft_bin_is_an_error() -> None:
    data = np.ones((3, 3, 3, 4))
    with pytest.raises(ValueError, match="no FFT bin"):
        metrics.alff(data, tr=1.0)


def test_reho_is_one_for_identical_series() -> None:
    rng = np.random.default_rng(11)
    series = rng.normal(size=20)
    data = np.broadcast_to(series, (5, 5, 5, 20)).copy()
    w = metrics.reho(data)
    assert w[2, 2, 2] == pytest.approx(1.0, abs=1e-9)


def test_reho_respects_the_mask() -> None:
    rng = np.random.default_rng(12)
    data = rng.normal(size=(5, 5, 5, 20))
    mask = np.ones((5, 5, 5), dtype=bool)
    mask[0, :, :] = False
    w = metrics.reho(data, mask=mask)
    assert np.all(np.isnan(w[0]))
    assert np.isfinite(w[2, 2, 2])


def test_reho_rejects_other_neighbourhoods() -> None:
    with pytest.raises(ValueError, match="27 voxels"):
        metrics.reho(np.ones((3, 3, 3, 10)), neighbourhood=7)


def test_vmhc_is_high_for_mirror_symmetric_data() -> None:
    rng = np.random.default_rng(13)
    left = rng.normal(size=(3, 5, 5, 20))
    data = np.concatenate([left, left[::-1]], axis=0)
    z = metrics.vmhc(data)
    assert np.nanmedian(z) > 1.0


def test_degree_centrality_excludes_self() -> None:
    rng = np.random.default_rng(14)
    series = rng.normal(size=16)
    data = np.broadcast_to(series, (4, 4, 4, 16)).copy()
    dc = metrics.degree_centrality(data, r_threshold=0.25)
    np.testing.assert_allclose(dc, 63.0)


def test_degree_centrality_respects_mask() -> None:
    rng = np.random.default_rng(15)
    data = rng.normal(size=(4, 4, 4, 20))
    mask = np.zeros((4, 4, 4), dtype=bool)
    mask[1:3, 1:3, 1:3] = True
    dc = metrics.degree_centrality(data, mask=mask, r_threshold=0.1)
    assert np.all(np.isnan(dc[~mask]))
    assert np.all(np.isfinite(dc[mask]))


def test_fwhm_to_sigma_uses_voxel_size() -> None:
    sigma = smoothing.fwhm_to_sigma_voxels(6.0, 2.0)
    assert float(sigma) == pytest.approx(6.0 / 2.354820045 / 2.0)


def test_smoothing_preserves_a_constant_volume() -> None:
    volume = np.ones((7, 7, 7))
    out = smoothing.smooth_volume(volume, 6.0, 2.0)
    np.testing.assert_allclose(out, 1.0)


def test_smoothing_a_map_stack() -> None:
    stack = np.zeros((5, 5, 5, 2))
    stack[2, 2, 2, 0] = 1.0
    out = smoothing.smooth_maps(stack, 6.0, 1.0)
    assert out.shape == stack.shape
    assert out[2, 2, 2, 0] < 1.0
    assert np.all(out[..., 1] == 0.0)
