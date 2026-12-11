"""Resting-state metrics computed on 4D arrays.

Contract with the chain:

* ALFF / fALFF use the denoised, **unfiltered** series.
* ReHo, VMHC, degree centrality and functional connectivity use the
  **filtered** series (0.01-0.08 Hz).
* Nothing here smooths.  Spatial smoothing is a separate, later step.

The functions take plain NumPy arrays so they can be tested without NIfTI or
MATLAB; entry points handle file I/O.
"""

from __future__ import annotations

import numpy as np
from scipy.ndimage import convolve
from scipy.stats import rankdata

DEFAULT_BAND_HZ = (0.01, 0.08)


def _as_4d(data: np.ndarray) -> np.ndarray:
    array = np.asarray(data, dtype=float)
    if array.ndim != 4:
        raise ValueError("data must be 4D (x, y, z, time)")
    if array.shape[-1] < 4:
        raise ValueError("at least four time points are required")
    return array


def _spectrum(data: np.ndarray, tr: float) -> tuple[np.ndarray, np.ndarray]:
    if tr <= 0:
        raise ValueError("TR must be positive")
    n_time = data.shape[-1]
    freqs = np.fft.rfftfreq(n_time, d=tr)
    amplitude = np.abs(np.fft.rfft(data, axis=-1)) / n_time
    return freqs, amplitude


def _band_mask(freqs: np.ndarray, band: tuple[float, float]) -> np.ndarray:
    low, high = band
    if not 0.0 <= low < high:
        raise ValueError("band must satisfy 0 <= low < high")
    return (freqs >= low) & (freqs <= high)


def alff(data: np.ndarray, tr: float, band: tuple[float, float] = DEFAULT_BAND_HZ) -> np.ndarray:
    """Sum of FFT amplitudes in the band; arbitrary but consistent units."""
    array = _as_4d(data)
    freqs, amplitude = _spectrum(array, tr)
    mask = _band_mask(freqs, band)
    if not np.any(mask):
        raise ValueError("the frequency band contains no FFT bin; check TR and series length")
    return amplitude[..., mask].sum(axis=-1)


def falff(data: np.ndarray, tr: float, band: tuple[float, float] = DEFAULT_BAND_HZ) -> np.ndarray:
    """ALFF divided by the total amplitude above DC."""
    array = _as_4d(data)
    freqs, amplitude = _spectrum(array, tr)
    band_mask = _band_mask(freqs, band)
    total_mask = freqs > 0
    numerator = amplitude[..., band_mask].sum(axis=-1)
    denominator = amplitude[..., total_mask].sum(axis=-1)
    out = np.full(numerator.shape, np.nan)
    np.divide(numerator, denominator, out=out, where=denominator > 0)
    return out


def alff_falff(
    data: np.ndarray,
    tr: float,
    band: tuple[float, float] = DEFAULT_BAND_HZ,
) -> tuple[np.ndarray, np.ndarray]:
    array = _as_4d(data)
    freqs, amplitude = _spectrum(array, tr)
    band_mask = _band_mask(freqs, band)
    total_mask = freqs > 0
    if not np.any(band_mask):
        raise ValueError("the frequency band contains no FFT bin; check TR and series length")
    numerator = amplitude[..., band_mask].sum(axis=-1)
    denominator = amplitude[..., total_mask].sum(axis=-1)
    ratio = np.full(numerator.shape, np.nan)
    np.divide(numerator, denominator, out=ratio, where=denominator > 0)
    return numerator, ratio


def reho(data: np.ndarray, mask: np.ndarray | None = None, neighbourhood: int = 27) -> np.ndarray:
    """Kendall's W over a 3x3x3 neighbourhood (27 voxels, centre included)."""
    if neighbourhood != 27:
        raise ValueError("this chain fixes the ReHo neighbourhood at 27 voxels")
    array = _as_4d(data)
    if mask is None:
        valid = np.ones(array.shape[:3], dtype=bool)
    else:
        valid = np.asarray(mask, dtype=bool)
        if valid.shape != array.shape[:3]:
            raise ValueError("mask must match the spatial shape of data")
    ranks = rankdata(array, axis=-1).astype(float)
    kernel = np.ones((3, 3, 3), dtype=float)
    sums = convolve(ranks * valid[..., None], kernel[..., None], mode="constant", cval=0.0)
    counts = convolve(valid.astype(float), kernel, mode="constant", cval=0.0)
    n_time = array.shape[-1]
    mean = sums.mean(axis=-1, keepdims=True)
    s = ((sums - mean) ** 2).sum(axis=-1)
    denominator = (counts**2) * (n_time**3 - n_time)
    w = np.zeros(s.shape, dtype=float)
    np.divide(12.0 * s, denominator, out=w, where=denominator > 0)
    w[counts < 2] = np.nan
    w[~valid] = np.nan
    return w


def vmhc(data: np.ndarray, mask: np.ndarray | None = None) -> np.ndarray:
    """Voxel-mirrored homotopic connectivity (Fisher z of left-right correlation)."""
    array = _as_4d(data)
    left = array
    right = array[::-1, :, :, :]
    left_mean = left.mean(axis=-1, keepdims=True)
    right_mean = right.mean(axis=-1, keepdims=True)
    left_centered = left - left_mean
    right_centered = right - right_mean
    numerator = (left_centered * right_centered).sum(axis=-1)
    denominator = np.sqrt(
        (left_centered**2).sum(axis=-1) * (right_centered**2).sum(axis=-1)
    )
    r = np.zeros(numerator.shape, dtype=float)
    np.divide(numerator, denominator, out=r, where=denominator > 0)
    z = np.arctanh(np.clip(r, -0.999999, 0.999999))
    if mask is not None:
        valid = np.asarray(mask, dtype=bool)
        if valid.shape != array.shape[:3]:
            raise ValueError("mask must match the spatial shape of data")
        z = np.where(valid, z, np.nan)
    return z


def degree_centrality(
    data: np.ndarray,
    mask: np.ndarray | None = None,
    *,
    r_threshold: float = 0.25,
    chunk_size: int = 512,
) -> np.ndarray:
    """Thresholded degree: number of in-mask voxels with r above the threshold."""
    array = _as_4d(data)
    if not 0.0 < r_threshold < 1.0:
        raise ValueError("r_threshold must be in (0, 1)")
    if mask is None:
        valid = np.ones(array.shape[:3], dtype=bool)
    else:
        valid = np.asarray(mask, dtype=bool)
        if valid.shape != array.shape[:3]:
            raise ValueError("mask must match the spatial shape of data")
    n_time = array.shape[-1]
    flat = array.reshape(-1, n_time)
    flat_mask = valid.ravel()
    sub = flat[flat_mask]
    if sub.shape[0] == 0:
        raise ValueError("mask is empty")
    mean = sub.mean(axis=1, keepdims=True)
    std = sub.std(axis=1, keepdims=True)
    z = np.zeros_like(sub)
    nonzero = std[:, 0] > 0
    z[nonzero] = (sub[nonzero] - mean[nonzero]) / std[nonzero]
    counts = np.zeros(sub.shape[0], dtype=float)
    for start in range(0, sub.shape[0], chunk_size):
        stop = min(start + chunk_size, sub.shape[0])
        corr = z[start:stop] @ z.T / n_time
        counts[start:stop] = np.sum(corr > r_threshold, axis=1)
    counts -= 1.0  # exclude the self-correlation
    out = np.full(flat.shape[0], np.nan, dtype=float)
    out[flat_mask] = np.maximum(counts, 0.0)
    return out.reshape(array.shape[:3])
