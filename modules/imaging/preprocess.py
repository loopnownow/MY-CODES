"""Pure-Python preprocessing primitives for the rs-fMRI chain.

The orchestration no longer treats MATLAB as the execution engine.  These
functions implement the steps that have a faithful, testable Python
implementation with nibabel/numpy/scipy; ANTsPy handles T1 segmentation,
BOLD-to-T1 coregistration and T1-to-MNI normalization in
:mod:`modules.imaging.ants_backend`.

The functions here are deliberately small and side-effect free.  They take
arrays and return arrays so the entry point can decide what to write and the
tests can exercise the math without a scanner or a MATLAB licence.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import ndimage, optimize


class PreprocessError(ValueError):
    """Raised when an array or parameter cannot be used safely."""


# ---------------------------------------------------------------------------
# volume handling
# ---------------------------------------------------------------------------


def discard_initial_volumes(data: np.ndarray, n_volumes: int) -> np.ndarray:
    """Drop the first ``n_volumes`` time points (default 10 in the config)."""
    array = np.asarray(data)
    if array.ndim != 4:
        raise PreprocessError("data must be 4D (x, y, z, time)")
    if not isinstance(n_volumes, (int, np.integer)) or n_volumes < 0:
        raise PreprocessError("n_volumes must be a non-negative integer")
    if n_volumes >= array.shape[-1]:
        raise PreprocessError(
            f"cannot discard {n_volumes} of {array.shape[-1]} volumes: no data would remain"
        )
    return np.ascontiguousarray(array[..., int(n_volumes) :])


# ---------------------------------------------------------------------------
# slice timing
# ---------------------------------------------------------------------------


def _validate_slice_order(order: np.ndarray, n_slices: int) -> None:
    if order.shape != (n_slices,):
        raise PreprocessError(f"slice_order must have one entry per slice ({n_slices})")
    if sorted(order.tolist()) != list(range(1, n_slices + 1)):
        raise PreprocessError("slice_order must be a permutation of 1..n_slices")


def slice_timing_correct(
    data: np.ndarray,
    *,
    tr: float,
    slice_order: np.ndarray,
    reference: int,
    slice_axis: int = 2,
) -> np.ndarray:
    """Shift every slice to the reference slice with a Fourier time shift.

    This is an ideal (periodic) shift, not SPM's finite sinc kernel.  It is
    exact for band-limited data and is the reason the receipt records the
    implementation change rather than claiming numerical identity with SPM.
    ``slice_order`` is 1-based acquisition order; ``reference`` is 1-based.
    """
    array = np.asarray(data, dtype=float)
    if array.ndim != 4:
        raise PreprocessError("data must be 4D (x, y, z, time)")
    if not np.isfinite(tr) or tr <= 0:
        raise PreprocessError("tr must be a positive number of seconds")
    n_slices = array.shape[slice_axis]
    order = np.asarray(slice_order, dtype=int)
    _validate_slice_order(order, n_slices)
    if not 1 <= int(reference) <= n_slices:
        raise PreprocessError(f"reference must be in 1..{n_slices}")
    n_time = array.shape[-1]
    if n_time < 2:
        return array.copy()

    positions = np.empty(n_slices, dtype=float)
    positions[order - 1] = np.arange(n_slices, dtype=float)
    ref_position = positions[int(reference) - 1]

    frequencies = np.fft.rfftfreq(n_time)
    corrected = array.copy()
    for index in range(n_slices):
        delta = (ref_position - positions[index]) / n_slices
        if abs(delta) < 1e-12:
            continue
        series = np.take(array, index, axis=slice_axis)
        spectrum = np.fft.rfft(series, axis=-1)
        spectrum *= np.exp(2j * np.pi * frequencies * delta)
        selector = [slice(None)] * array.ndim
        selector[slice_axis] = index
        corrected[tuple(selector)] = np.fft.irfft(spectrum, n=n_time, axis=-1)
    return corrected


# ---------------------------------------------------------------------------
# rigid realignment
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MotionParameters:
    """Rigid parameters per volume, relative to the reference volume."""

    translations_mm: np.ndarray  # (n_volumes, 3)
    rotations_deg: np.ndarray  # (n_volumes, 3)
    reference_index: int
    cost: np.ndarray

    def as_dict(self) -> dict[str, object]:
        return {
            "translations_mm": self.translations_mm.tolist(),
            "rotations_deg": self.rotations_deg.tolist(),
            "reference_index": self.reference_index,
            "cost": self.cost.tolist(),
        }


@dataclass(frozen=True)
class RealignResult:
    data: np.ndarray
    motion: MotionParameters


def _rotation_matrix(rx: float, ry: float, rz: float) -> np.ndarray:
    cx, sx = np.cos(rx), np.sin(rx)
    cy, sy = np.cos(ry), np.sin(ry)
    cz, sz = np.cos(rz), np.sin(rz)
    return np.array(
        [
            [cy * cz, -cy * sz, sy],
            [cx * sz + sx * sy * cz, cx * cz - sx * sy * sz, -sx * cy],
            [sx * sz - cx * sy * cz, sx * cz + cx * sy * sz, cx * cy],
        ],
        dtype=float,
    )


def _rigid_affine(
    params: np.ndarray, center: np.ndarray, voxel_sizes: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Return the 3x3 matrix and offset used by ``ndimage.affine_transform``."""
    translation_vox = np.asarray(params[:3], dtype=float) / voxel_sizes
    rotation = _rotation_matrix(*np.radians(params[3:]))
    matrix = rotation
    offset = center - matrix @ center + translation_vox
    return matrix, offset


def _normalized_cost(reference: np.ndarray, moving: np.ndarray, mask: np.ndarray) -> float:
    a = reference[mask]
    b = moving[mask]
    a = a - a.mean()
    b = b - b.mean()
    denominator = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denominator <= 0.0:
        return 1.0
    return -float(np.dot(a, b) / denominator)


def realign_rigid(
    data: np.ndarray,
    *,
    voxel_sizes: tuple[float, float, float] = (1.0, 1.0, 1.0),
    reference_index: int = 0,
    maxiter: int = 80,
) -> RealignResult:
    """Estimate and apply a 6-parameter rigid transform to every volume.

    Powell minimization with normalized correlation is slower than SPM's
    Gauss-Newton but has no hidden MATLAB dependency.  It is intended for the
    documented Python chain, not as a numerical clone of ``spm_realign``.
    """
    array = np.asarray(data, dtype=float)
    if array.ndim != 4:
        raise PreprocessError("data must be 4D (x, y, z, time)")
    n_time = array.shape[-1]
    if not 0 <= int(reference_index) < n_time:
        raise PreprocessError(f"reference_index must be in 0..{n_time - 1}")
    center = (np.asarray(array.shape[:3], dtype=float) - 1.0) / 2.0
    sizes = np.asarray(voxel_sizes, dtype=float)
    if sizes.shape != (3,) or np.any(sizes <= 0):
        raise PreprocessError("voxel_sizes must be three positive numbers")
    reference = array[..., int(reference_index)]
    threshold = float(np.percentile(reference, 35.0))
    mask = reference > threshold
    if mask.sum() < 100:
        mask = np.ones(reference.shape, dtype=bool)

    translations = np.zeros((n_time, 3), dtype=float)
    rotations = np.zeros((n_time, 3), dtype=float)
    costs = np.zeros(n_time, dtype=float)
    corrected = np.empty_like(array)

    for index in range(n_time):
        moving = array[..., index]
        if index == int(reference_index):
            corrected[..., index] = moving
            costs[index] = _normalized_cost(reference, moving, mask)
            continue

        def objective(params: np.ndarray) -> float:
            matrix, offset = _rigid_affine(params, center, sizes)
            transformed = ndimage.affine_transform(
                moving, matrix, offset=offset, order=1, mode="constant", cval=0.0
            )
            return _normalized_cost(reference, transformed, mask)

        result = optimize.minimize(
            objective,
            np.zeros(6, dtype=float),
            method="Powell",
            options={"maxiter": int(maxiter), "xtol": 1e-4, "ftol": 1e-6},
        )
        translations[index] = result.x[:3]
        rotations[index] = result.x[3:]
        costs[index] = float(result.fun)
        matrix, offset = _rigid_affine(result.x, center, sizes)
        corrected[..., index] = ndimage.affine_transform(
            moving, matrix, offset=offset, order=1, mode="constant", cval=0.0
        )

    return RealignResult(
        data=corrected,
        motion=MotionParameters(
            translations_mm=translations,
            rotations_deg=rotations,
            reference_index=int(reference_index),
            cost=costs,
        ),
    )


# ---------------------------------------------------------------------------
# denoising
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DenoiseResult:
    data: np.ndarray
    regressors: np.ndarray
    wm_components: int
    csf_components: int


def _acompcor_components(
    data: np.ndarray, mask: np.ndarray, n_components: int
) -> np.ndarray:
    if mask.shape != data.shape[:3]:
        raise PreprocessError(
            f"mask shape {mask.shape} does not match data grid {data.shape[:3]}"
        )
    selected = data[mask.astype(bool)]
    if selected.shape[0] < n_components:
        raise PreprocessError(
            f"mask has {selected.shape[0]} voxels, fewer than {n_components} components"
        )
    selected = selected - selected.mean(axis=0, keepdims=True)
    u, s, _ = np.linalg.svd(selected.T, full_matrices=False)
    return u[:, :n_components] * s[:n_components]


def build_regressors(
    n_time: int,
    *,
    translations_mm: np.ndarray,
    rotations_deg: np.ndarray,
    wm_timeseries: np.ndarray | None = None,
    csf_timeseries: np.ndarray | None = None,
    wm_components: int = 5,
    csf_components: int = 5,
    constant: bool = True,
    linear_trend: bool = True,
) -> np.ndarray:
    """Friston-24 + WM aCompCor + CSF aCompCor + constant + trend = 36."""
    motion = np.column_stack([translations_mm, rotations_deg]).astype(float)
    if motion.shape != (n_time, 6):
        raise PreprocessError("motion parameters must have shape (n_time, 6)")
    derivatives = np.vstack([np.zeros((1, 6)), np.diff(motion, axis=0)])
    columns = [motion, motion**2, derivatives, derivatives**2]
    if wm_timeseries is not None:
        columns.append(np.asarray(wm_timeseries, dtype=float))
    if csf_timeseries is not None:
        columns.append(np.asarray(csf_timeseries, dtype=float))
    if constant:
        columns.append(np.ones((n_time, 1), dtype=float))
    if linear_trend:
        columns.append(np.linspace(-1.0, 1.0, n_time)[:, None])
    regressors = np.column_stack(columns)
    if wm_timeseries is not None and wm_timeseries.shape != (n_time, wm_components):
        raise PreprocessError("wm_timeseries must have wm_components columns")
    if csf_timeseries is not None and csf_timeseries.shape != (n_time, csf_components):
        raise PreprocessError("csf_timeseries must have csf_components columns")
    return regressors


def regress_out(data: np.ndarray, regressors: np.ndarray) -> np.ndarray:
    """Remove ``regressors`` from every voxel time series by least squares."""
    array = np.asarray(data, dtype=float)
    if array.ndim != 4:
        raise PreprocessError("data must be 4D (x, y, z, time)")
    design = np.asarray(regressors, dtype=float)
    if design.ndim != 2 or design.shape[0] != array.shape[-1]:
        raise PreprocessError("regressors must have shape (n_time, k)")
    n_voxels = int(np.prod(array.shape[:3]))
    observed = array.reshape(n_voxels, array.shape[-1])
    coefficients, *_ = np.linalg.lstsq(design, observed.T, rcond=None)
    residual = observed.T - design @ coefficients
    return np.ascontiguousarray(residual.T.reshape(array.shape))


def denoise_regression(
    data: np.ndarray,
    *,
    translations_mm: np.ndarray,
    rotations_deg: np.ndarray,
    wm_mask: np.ndarray | None = None,
    csf_mask: np.ndarray | None = None,
    wm_components: int = 5,
    csf_components: int = 5,
    constant: bool = True,
    linear_trend: bool = True,
) -> DenoiseResult:
    """Build the 36-column design and regress it out of 4D BOLD data."""
    array = np.asarray(data, dtype=float)
    n_time = array.shape[-1]
    wm_ts = None if wm_mask is None else _acompcor_components(array, wm_mask, wm_components)
    csf_ts = None if csf_mask is None else _acompcor_components(array, csf_mask, csf_components)
    regressors = build_regressors(
        n_time,
        translations_mm=translations_mm,
        rotations_deg=rotations_deg,
        wm_timeseries=wm_ts,
        csf_timeseries=csf_ts,
        wm_components=wm_components,
        csf_components=csf_components,
        constant=constant,
        linear_trend=linear_trend,
    )
    if regressors.shape[1] != 36:
        raise PreprocessError(
            f"expected 36 regressors (Friston-24 + 5 WM + 5 CSF + constant + trend), got {regressors.shape[1]}"
        )
    return DenoiseResult(
        data=regress_out(array, regressors),
        regressors=regressors,
        wm_components=wm_components if wm_mask is not None else 0,
        csf_components=csf_components if csf_mask is not None else 0,
    )


# ---------------------------------------------------------------------------
# filtering
# ---------------------------------------------------------------------------


def bandpass_filter(
    data: np.ndarray, *, tr: float, low_hz: float = 0.01, high_hz: float = 0.08
) -> np.ndarray:
    """Ideal FFT band-pass along the time axis; DC is removed."""
    array = np.asarray(data, dtype=float)
    if array.ndim != 4:
        raise PreprocessError("data must be 4D (x, y, z, time)")
    if not np.isfinite(tr) or tr <= 0:
        raise PreprocessError("tr must be positive")
    if not 0 <= low_hz < high_hz:
        raise PreprocessError("require 0 <= low_hz < high_hz")
    n_time = array.shape[-1]
    frequencies = np.fft.rfftfreq(n_time, d=tr)
    spectrum = np.fft.rfft(array, axis=-1)
    keep = (frequencies >= low_hz) & (frequencies <= high_hz)
    spectrum[..., ~keep] = 0.0
    return np.fft.irfft(spectrum, n=n_time, axis=-1)
