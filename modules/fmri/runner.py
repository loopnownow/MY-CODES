"""Execute the all-Python preprocessing chain.

Order: discard -> slice timing -> rigid realign -> ANTs BOLD-to-T1 -> ANTs
T1-to-MNI -> ANTs segmentation masks -> denoise (T x 36) -> band-pass.
The motion parameters are reported, never scrubbed automatically.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from . import ants_backend
from .config import ImagingConfig
from .motion import decision_from_config, motion_summary
from .preprocess import (
    PreprocessError,
    bandpass_filter,
    denoise_regression,
    discard_initial_volumes,
    realign_rigid,
    slice_timing_correct,
)
from .slice_timing import build_slice_timing


@dataclass(frozen=True)
class RunResult:
    out_dir: Path
    paths: dict[str, Path]
    motion: dict[str, Any]
    exclusion: dict[str, Any]
    qc: dict[str, Any]


def _load_bold(path: str | Path) -> tuple[Any, np.ndarray]:
    import nibabel as nib

    image = nib.load(str(path))
    data = np.asanyarray(image.dataobj, dtype=float)
    if data.ndim == 3:
        data = data[..., None]
    if data.ndim != 4:
        raise PreprocessError(f"BOLD image must be 4D, got shape {data.shape}")
    return image, data


def _save_like(reference: Any, data: np.ndarray, path: Path) -> Path:
    import nibabel as nib

    header = reference.header.copy()
    header.set_data_dtype(np.float32)
    path.parent.mkdir(parents=True, exist_ok=True)
    nib.save(nib.Nifti1Image(np.asarray(data, dtype=np.float32), reference.affine, header), path)
    return path


def _voxel_sizes(affine: np.ndarray) -> tuple[float, float, float]:
    sizes = np.sqrt((np.asarray(affine, dtype=float)[:3, :3] ** 2).sum(axis=0))
    return tuple(float(v) for v in sizes)  # type: ignore[return-value]


def _threshold_mask(path: str | Path, threshold: float = 0.5) -> np.ndarray:
    import nibabel as nib

    data = np.asanyarray(nib.load(str(path)).dataobj, dtype=float)
    if data.ndim == 4:
        data = data[..., 0]
    return data > threshold


def run_python_pipeline(
    config: ImagingConfig,
    *,
    bold_path: str | Path,
    t1_path: str | Path,
    mni_template_path: str | Path,
    out_dir: str | Path,
    reference_index: int = 0,
) -> RunResult:
    """Run the ANTsPy/nibabel/scipy chain and write its QC record."""
    config.validate_for_run()
    acquisition = config.acquisition
    if acquisition.tr is None or acquisition.n_slices is None:
        raise PreprocessError("acquisition.tr and acquisition.n_slices must be resolved")
    if not ants_backend.is_available():
        raise ants_backend.AntsUnavailable(
            "ANTsPy is not installed; the all-Python segmentation/normalization chain "
            "cannot run. Install antspyx in the imaging environment first."
        )

    output = Path(out_dir)
    output.mkdir(parents=True, exist_ok=True)
    image, data = _load_bold(bold_path)
    n_slices = int(acquisition.n_slices)
    if data.shape[2] != n_slices:
        raise PreprocessError(
            f"config n_slices={n_slices} but BOLD has {data.shape[2]} slices"
        )
    if data.shape[-1] <= acquisition.discard_vol:
        raise PreprocessError("discard_vol leaves no volumes")

    data = discard_initial_volumes(data, acquisition.discard_vol)
    timing = build_slice_timing(
        n_slices,
        order=acquisition.slice_order,
        reference=acquisition.slice_reference,
    )
    data = slice_timing_correct(
        data,
        tr=float(acquisition.tr),
        slice_order=np.asarray(timing.order, dtype=int),
        reference=int(timing.reference),
        slice_axis=2,
    )
    realigned = realign_rigid(
        data,
        voxel_sizes=_voxel_sizes(image.affine),
        reference_index=reference_index,
    )
    motion = motion_summary(
        realigned.motion.translations_mm,
        realigned.motion.rotations_deg,
        threshold_mm=config.motion.fd_threshold_mm,
    )
    exclusion = decision_from_config(motion, config.motion)
    paths: dict[str, Path] = {}
    paths["realigned"] = _save_like(image, realigned.data, output / "bold_realigned.nii.gz")

    mean_bold = Path(output / "bold_mean.nii.gz")
    _save_like(image, np.mean(realigned.data, axis=-1), mean_bold)

    coreg = ants_backend.register_bold_to_t1(mean_bold, t1_path, output)
    paths["bold_mean_in_t1"] = coreg.warped_path
    normalization = ants_backend.normalize_t1_to_mni(t1_path, mni_template_path, output)
    paths["t1_in_mni"] = normalization.warped_path

    bold_in_t1 = ants_backend.apply_transforms_to_bold(
        paths["realigned"], t1_path, coreg.transformlist, output / "bold_in_t1.nii.gz"
    )
    paths["bold_in_t1"] = bold_in_t1
    bold_mni = ants_backend.apply_transforms_to_bold(
        bold_in_t1, mni_template_path, normalization.transformlist, output / "bold_mni.nii.gz"
    )
    paths["bold_mni"] = bold_mni

    segmentation = ants_backend.segment_t1(t1_path, output / "segmentation")
    paths.update({f"t1_{name}": path for name, path in segmentation.items()})
    wm_mni = ants_backend.apply_transforms_to_image(
        segmentation["wm"], mni_template_path, normalization.transformlist, output / "wm_in_mni.nii.gz"
    )
    csf_mni = ants_backend.apply_transforms_to_image(
        segmentation["csf"], mni_template_path, normalization.transformlist, output / "csf_in_mni.nii.gz"
    )
    paths["wm_in_mni"] = wm_mni
    paths["csf_in_mni"] = csf_mni

    import nibabel as nib

    normalized = nib.load(str(bold_mni))
    normalized_data = np.asanyarray(normalized.dataobj, dtype=float)
    denoised = denoise_regression(
        normalized_data,
        translations_mm=realigned.motion.translations_mm,
        rotations_deg=realigned.motion.rotations_deg,
        wm_mask=_threshold_mask(wm_mni),
        csf_mask=_threshold_mask(csf_mni),
        wm_components=config.denoise.wm_acompcor_components,
        csf_components=config.denoise.csf_acompcor_components,
        constant=config.denoise.constant,
        linear_trend=config.denoise.linear_trend,
    )
    paths["denoised_unfiltered"] = _save_like(
        normalized, denoised.data, output / "bold_denoised_unfiltered.nii.gz"
    )
    filtered = bandpass_filter(
        denoised.data,
        tr=float(acquisition.tr),
        low_hz=config.denoise.bandpass_hz[0],
        high_hz=config.denoise.bandpass_hz[1],
    )
    paths["filtered"] = _save_like(normalized, filtered, output / "bold_filtered.nii.gz")

    qc = {
        "study_name": config.study_name,
        "bold": str(bold_path),
        "t1": str(t1_path),
        "mni_template": str(mni_template_path),
        "tr": float(acquisition.tr),
        "n_slices": n_slices,
        "discard_vol": int(acquisition.discard_vol),
        "slice_order": list(timing.order),
        "slice_reference": int(timing.reference),
        "slice_timing_method": "fourier_shift (not SPM sinc)",
        "realign": {
            "reference_index": int(reference_index),
            "method": "Powell rigid, normalized correlation",
            **realigned.motion.as_dict(),
            "summary": motion.as_dict(),
        },
        "exclusion": {"exclude": exclusion.exclude, "reasons": list(exclusion.reasons)},
        "denoise": {
            "regressor_count": int(denoised.regressors.shape[1]),
            "wm_components": int(denoised.wm_components),
            "csf_components": int(denoised.csf_components),
            "do_gsr": bool(config.denoise.do_gsr),
        },
        "bandpass_hz": list(config.denoise.bandpass_hz),
        "normalization": {
            "strategy": config.normalization.strategy,
            "mni_voxel_size_mm": config.normalization.mni_voxel_size_mm,
            "fieldmap": config.normalization.fieldmap,
            "implementation": "ANTsPy SyNRA / Rigid",
        },
        "ants_available": True,
    }
    (output / "preprocess_qc.json").write_text(json.dumps(qc, indent=2, ensure_ascii=False), encoding="utf-8")
    return RunResult(
        out_dir=output,
        paths=paths,
        motion=motion.as_dict(),
        exclusion={"exclude": exclusion.exclude, "reasons": list(exclusion.reasons)},
        qc=qc,
    )
