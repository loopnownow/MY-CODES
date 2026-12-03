"""ANTsPy backend for T1 segmentation and two-step normalization.

The owner chose ANTsPy for the all-Python chain.  This module is the only place
that imports ``ants``.  ANTsPy is an optional dependency: importing this module
never fails, and every public function raises :class:`AntsUnavailable` with an
actionable message when the package is absent.

The wrapper deliberately keeps the transform list returned by ANTs so the
caller can apply the *same* transform to the 4D BOLD series.  Segmentation
class order is determined from the probability maps instead of assuming that
Atropos returns CSF, GM, WM in that order.
"""

from __future__ import annotations

import importlib
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

import numpy as np


class AntsUnavailable(RuntimeError):
    """ANTsPy is not installed in this environment."""


def ants_module() -> Any:
    try:
        return importlib.import_module("ants")
    except ImportError as exc:  # pragma: no cover - exercised via monkeypatch/absence
        raise AntsUnavailable(
            "ANTsPy is required for the all-Python segmentation/normalization chain; "
            "install antspyx in the imaging environment (the receipt lists this as an "
            "unverified, user-approved dependency, not a pinned pyproject dependency)"
        ) from exc


def is_available() -> bool:
    try:
        ants_module()
    except AntsUnavailable:
        return False
    return True


@dataclass(frozen=True)
class TransformResult:
    warped_path: Path
    transformlist: tuple[str, ...]
    registration: dict[str, Any]


def _write(image: Any, path: Path) -> Path:
    ants = ants_module()
    path.parent.mkdir(parents=True, exist_ok=True)
    ants.image_write(image, str(path))
    return path


def _probability_arrays(segmentation: dict[str, Any]) -> list[np.ndarray]:
    probabilities = segmentation.get("probabilityimages")
    if not probabilities:
        raise RuntimeError("Atropos returned no probabilityimages")
    arrays: list[np.ndarray] = []
    for image in probabilities:
        if hasattr(image, "numpy"):
            arrays.append(np.asarray(image.numpy(), dtype=float))
        elif hasattr(image, "get_fdata"):
            arrays.append(np.asarray(image.get_fdata(), dtype=float))
        else:  # pragma: no cover - defensive for older ANTsPy
            raise RuntimeError("cannot read an Atropos probability image")
    return arrays


def classify_probability_maps(probabilities: Sequence[np.ndarray], t1: np.ndarray) -> dict[str, int]:
    """Return CSF/GM/WM indices sorted by probability-weighted T1 intensity."""
    if len(probabilities) < 3:
        raise ValueError("Atropos must return at least three tissue classes")
    intensity = np.asarray(t1, dtype=float)
    means = []
    for probability in probabilities:
        p = np.asarray(probability, dtype=float)
        weight = float(p.sum())
        means.append(float((p * intensity).sum() / weight) if weight > 0 else float("inf"))
    order = np.argsort(means)
    return {"csf": int(order[0]), "gm": int(order[1]), "wm": int(order[2])}


def segment_t1(t1_path: str | Path, out_dir: str | Path) -> dict[str, Path]:
    """Brain-extract and segment a T1 image into CSF/GM/WM probability maps."""
    ants = ants_module()
    image = ants.image_read(str(t1_path))
    mask = ants.get_mask(image)
    try:
        segmentation = ants.atropos(
            a=image, x=mask, i="kmeans[3]", m="[0.2,1x1]", c="[2,0]"
        )
    except TypeError:  # older positional API
        segmentation = ants.atropos(image, mask, "kmeans[3]")
    probabilities = _probability_arrays(segmentation)
    classes = classify_probability_maps(probabilities, image.numpy())
    out = Path(out_dir)
    outputs = {
        "brain_mask": _write(mask, out / "t1_brain_mask.nii.gz"),
        "csf": _write(segmentation["probabilityimages"][classes["csf"]], out / "t1_seg_csf.nii.gz"),
        "gm": _write(segmentation["probabilityimages"][classes["gm"]], out / "t1_seg_gm.nii.gz"),
        "wm": _write(segmentation["probabilityimages"][classes["wm"]], out / "t1_seg_wm.nii.gz"),
    }
    return outputs


def register_bold_to_t1(
    bold_mean_path: str | Path, t1_path: str | Path, out_dir: str | Path
) -> TransformResult:
    """Rigidly coregister the mean BOLD image to the T1 image."""
    ants = ants_module()
    fixed = ants.image_read(str(t1_path))
    moving = ants.image_read(str(bold_mean_path))
    registration = ants.registration(fixed=fixed, moving=moving, type_of_transform="Rigid")
    warped = _write(registration["warpedmovout"], Path(out_dir) / "bold_mean_in_t1.nii.gz")
    return TransformResult(warped, tuple(str(t) for t in registration["fwdtransforms"]), registration)


def normalize_t1_to_mni(
    t1_path: str | Path, template_path: str | Path, out_dir: str | Path
) -> TransformResult:
    """Register T1 to the MNI template with SyN and keep the forward transforms."""
    ants = ants_module()
    fixed = ants.image_read(str(template_path))
    moving = ants.image_read(str(t1_path))
    registration = ants.registration(fixed=fixed, moving=moving, type_of_transform="SyNRA")
    warped = _write(registration["warpedmovout"], Path(out_dir) / "t1_in_mni.nii.gz")
    return TransformResult(warped, tuple(str(t) for t in registration["fwdtransforms"]), registration)


def apply_transforms_to_image(
    moving_path: str | Path,
    fixed_path: str | Path,
    transformlist: Sequence[str],
    out_path: str | Path,
    *,
    interpolator: str = "linear",
) -> Path:
    """Apply a transform list to a 3D image and keep the fixed geometry."""
    import nibabel as nib

    ants = ants_module()
    fixed = nib.load(str(fixed_path))
    moving = nib.load(str(moving_path))
    data = np.asanyarray(moving.dataobj)
    if data.ndim != 3:
        raise ValueError(f"expected a 3D image, got shape {data.shape}")
    transformed = ants.apply_transforms(
        fixed=ants.image_read(str(fixed_path)),
        moving=ants.image_read(str(moving_path)),
        transformlist=list(transformlist),
        interpolator=interpolator,
    )
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    header = fixed.header.copy()
    header.set_data_dtype(np.float32)
    nib.save(nib.Nifti1Image(np.asarray(transformed.numpy(), dtype=np.float32), fixed.affine, header), target)
    return target


def apply_transforms_to_bold(
    bold_path: str | Path,
    fixed_path: str | Path,
    transformlist: Sequence[str],
    out_path: str | Path,
    *,
    interpolator: str = "linear",
) -> Path:
    """Apply a transform list to every volume of a 4D BOLD series.

    ANTsPy's transform application is three-dimensional.  Looping over volumes
    avoids relying on an undocumented 4D code path and keeps the affine/header
    of the fixed image.
    """
    import nibabel as nib

    ants = ants_module()
    bold = nib.load(str(bold_path))
    fixed = nib.load(str(fixed_path))
    data = np.asanyarray(bold.dataobj)
    if data.ndim == 3:
        data = data[..., None]
    output = np.empty(fixed.shape + (data.shape[-1],), dtype=np.float32)
    with tempfile.TemporaryDirectory(prefix="ants_bold_") as tmp:
        temporary = Path(tmp)
        for index in range(data.shape[-1]):
            volume_path = temporary / f"vol_{index:04d}.nii.gz"
            nib.save(nib.Nifti1Image(data[..., index], bold.affine, bold.header), volume_path)
            moving = ants.image_read(str(volume_path))
            transformed = ants.apply_transforms(
                fixed=fixed, moving=moving, transformlist=list(transformlist), interpolator=interpolator
            )
            output[..., index] = np.asarray(transformed.numpy(), dtype=np.float32)
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    header = fixed.header.copy()
    header.set_data_dtype(np.float32)
    nib.save(nib.Nifti1Image(output, fixed.affine, header), target)
    return target
