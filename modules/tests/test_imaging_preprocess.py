"""Pure-Python preprocessing primitives: discard, timing, realign, denoise, filter."""

from __future__ import annotations

import numpy as np
import pytest

from modules.imaging.motion import motion_summary
from modules.imaging.preprocess import (
    PreprocessError,
    bandpass_filter,
    build_regressors,
    denoise_regression,
    discard_initial_volumes,
    realign_rigid,
    slice_timing_correct,
)
from modules.imaging.slice_timing import scheme_order


def test_discard_initial_volumes_keeps_the_tail() -> None:
    data = np.arange(4 * 5 * 6 * 8, dtype=float).reshape(4, 5, 6, 8)
    out = discard_initial_volumes(data, 3)
    assert out.shape == (4, 5, 6, 5)
    np.testing.assert_array_equal(out, data[..., 3:])


def test_discard_rejects_empty_and_invalid() -> None:
    with pytest.raises(PreprocessError, match="4D"):
        discard_initial_volumes(np.zeros((3, 3, 3)), 1)
    with pytest.raises(PreprocessError, match="non-negative"):
        discard_initial_volumes(np.zeros((3, 3, 3, 4)), -1)
    with pytest.raises(PreprocessError, match="no data"):
        discard_initial_volumes(np.zeros((3, 3, 3, 4)), 4)


def test_slice_timing_preserves_a_constant_series() -> None:
    data = np.full((4, 4, 4, 9), 2.5)
    order = scheme_order(4, "interleaved_even_first")
    out = slice_timing_correct(data, tr=2.0, slice_order=order, reference=4)
    assert out.shape == data.shape
    np.testing.assert_allclose(out, 2.5)


def test_slice_timing_validates_order_and_reference() -> None:
    data = np.zeros((4, 4, 4, 6))
    with pytest.raises(PreprocessError, match="permutation"):
        slice_timing_correct(data, tr=2.0, slice_order=[1, 1, 2, 3], reference=1)
    with pytest.raises(PreprocessError, match="reference"):
        slice_timing_correct(data, tr=2.0, slice_order=[1, 2, 3, 4], reference=5)


def test_slice_timing_shifts_a_known_slice_by_half_a_volume() -> None:
    n_slices = 2
    n_time = 64
    t = np.arange(n_time)
    signal = np.sin(2.0 * np.pi * 0.0625 * t)
    data = np.zeros((1, 1, n_slices, n_time))
    data[0, 0, 0] = signal
    data[0, 0, 1] = signal
    # slice 1 is acquired first; reference is slice 2, so it moves by 0.5 sample
    out = slice_timing_correct(data, tr=2.0, slice_order=[1, 2], reference=2)
    expected = np.sin(2.0 * np.pi * 0.0625 * (t + 0.5))
    np.testing.assert_allclose(out[0, 0, 0], expected, atol=1e-6)
    np.testing.assert_allclose(out[0, 0, 1], signal, atol=1e-6)


def test_realign_recovers_a_translation_and_reports_motion() -> None:
    from scipy import ndimage

    reference = np.zeros((16, 16, 16), dtype=float)
    reference[7, 8, 8] = 1.0
    reference = ndimage.gaussian_filter(reference, 1.0)
    volumes = np.stack([np.roll(reference, shift, axis=0) for shift in (0, 1, 2, 0, 0)], axis=-1)
    result = realign_rigid(volumes, maxiter=40)
    assert result.data.shape == volumes.shape
    assert result.motion.translations_mm.shape == (5, 3)
    assert result.motion.rotations_deg.shape == (5, 3)
    before = np.corrcoef(reference.ravel(), volumes[..., 1].ravel())[0, 1]
    after = np.corrcoef(reference.ravel(), result.data[..., 1].ravel())[0, 1]
    assert after > before + 0.1
    assert abs(result.motion.translations_mm[1, 0]) > 0.2


def test_realign_rejects_bad_shape() -> None:
    with pytest.raises(PreprocessError, match="4D"):
        realign_rigid(np.zeros((4, 4, 4)))


def test_build_regressors_is_t_times_36_with_real_motion() -> None:
    n_time = 40
    rng = np.random.default_rng(3)
    motion = rng.normal(size=(n_time, 6))
    translations = motion[:, :3]
    rotations = motion[:, 3:]
    wm = rng.normal(size=(n_time, 5))
    csf = rng.normal(size=(n_time, 5))
    regressors = build_regressors(
        n_time,
        translations_mm=translations,
        rotations_deg=rotations,
        wm_timeseries=wm,
        csf_timeseries=csf,
    )
    assert regressors.shape == (n_time, 36)
    assert np.linalg.matrix_rank(regressors) >= 30


def test_denoise_regression_removes_variance_and_uses_masks() -> None:
    rng = np.random.default_rng(7)
    n_time = 20
    data = rng.normal(size=(6, 6, 6, n_time))
    motion = np.linspace(-1.0, 1.0, n_time)
    translations = np.column_stack([motion, motion**2, np.sin(motion)])
    rotations = np.column_stack([motion * 0.2, np.cos(motion), motion**3])
    wm = np.zeros((6, 6, 6), dtype=bool)
    wm[:3] = True
    csf = np.zeros((6, 6, 6), dtype=bool)
    csf[3:] = True
    result = denoise_regression(
        data,
        translations_mm=translations,
        rotations_deg=rotations,
        wm_mask=wm,
        csf_mask=csf,
    )
    assert result.data.shape == data.shape
    assert result.regressors.shape == (n_time, 36)
    assert result.wm_components == 5
    assert result.csf_components == 5
    assert np.var(result.data) < np.var(data)


def test_bandpass_keeps_in_band_and_removes_out_of_band() -> None:
    n_time = 400
    t = np.arange(n_time)
    in_band = np.sin(2.0 * np.pi * 0.05 * t)
    out_band = np.sin(2.0 * np.pi * 0.30 * t)
    data = np.zeros((2, 2, 2, n_time))
    data[0, 0, 0] = in_band
    data[1, 1, 1] = out_band
    filtered = bandpass_filter(data, tr=1.0, low_hz=0.01, high_hz=0.08)
    assert filtered.shape == data.shape
    assert np.corrcoef(filtered[0, 0, 0], in_band)[0, 1] > 0.99
    assert np.std(filtered[1, 1, 1]) < 0.01 * np.std(out_band)


def test_motion_summary_consumes_realign_output() -> None:
    reference = np.zeros((12, 12, 12), dtype=float)
    reference[6, 6, 6] = 1.0
    from scipy import ndimage

    reference = ndimage.gaussian_filter(reference, 1.0)
    volumes = np.stack([np.roll(reference, s, axis=0) for s in (0, 1, 0, 0)], axis=-1)
    result = realign_rigid(volumes, maxiter=30)
    summary = motion_summary(result.motion.translations_mm, result.motion.rotations_deg)
    assert summary.n_frames == 4
    assert summary.mean_fd >= 0.0
