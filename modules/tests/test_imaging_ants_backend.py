"""ANTsPy wrapper wiring, tested with a fake ``ants`` module.

The real package is not installed in the development environment, so these
tests prove the adapter contract (class order, transform handoff, file names)
without pretending that the ANTs algorithms were executed.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from modules.imaging import ants_backend

nib = pytest.importorskip("nibabel")


class FakeImage:
    def __init__(self, array: np.ndarray) -> None:
        self.array = np.asarray(array, dtype=float)

    def numpy(self) -> np.ndarray:
        return self.array


def _write_fake(image, path: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("fake", encoding="utf-8")


def _read_fake(path: str) -> FakeImage:
    data = np.asanyarray(nib.load(str(path)).dataobj, dtype=float)
    return FakeImage(data)


def _mask(image) -> FakeImage:
    return FakeImage(np.ones(image.array.shape, dtype=bool))


def _registration(*, fixed, moving, type_of_transform):
    return {
        "warpedmovout": FakeImage(np.ones(fixed.array.shape)),
        "fwdtransforms": ["fwd_0.mat", "fwd_1.mat"],
        "type": type_of_transform,
    }


def _apply(*, fixed, moving, transformlist, interpolator):
    return FakeImage(np.ones(fixed.array.shape))


def _fake_ants(monkeypatch, *, t1: np.ndarray | None = None) -> SimpleNamespace:
    class FakeAnts(SimpleNamespace):
        pass

    ants = FakeAnts(
        image_read=_read_fake,
        image_write=_write_fake,
        get_mask=_mask,
        registration=_registration,
        apply_transforms=_apply,
    )

    def atropos(**kwargs):
        image = kwargs["a"]
        shape = image.array.shape
        csf = np.zeros(shape)
        gm = np.zeros(shape)
        wm = np.zeros(shape)
        csf[..., : shape[0] // 3] = 1.0
        gm[..., shape[0] // 3 : 2 * shape[0] // 3] = 1.0
        wm[..., 2 * shape[0] // 3 :] = 1.0
        return {"probabilityimages": [FakeImage(csf), FakeImage(gm), FakeImage(wm)]}

    ants.atropos = atropos
    monkeypatch.setitem(sys.modules, "ants", ants)
    return ants


def test_classify_probability_maps_orders_by_intensity() -> None:
    t1 = np.array([1.0, 2.0, 3.0])
    csf = np.array([1.0, 0.0, 0.0])
    gm = np.array([0.0, 1.0, 0.0])
    wm = np.array([0.0, 0.0, 1.0])
    classes = ants_backend.classify_probability_maps([wm, csf, gm], t1)
    assert classes == {"csf": 1, "gm": 2, "wm": 0}


def test_missing_antspy_raises_actionable_error(monkeypatch) -> None:
    monkeypatch.setitem(sys.modules, "ants", None)
    assert ants_backend.is_available() is False
    with pytest.raises(ants_backend.AntsUnavailable, match="antspyx"):
        ants_backend.segment_t1("missing.nii.gz", ".")


def test_segment_t1_writes_named_probability_maps(tmp_path, monkeypatch) -> None:
    t1_path = tmp_path / "t1.nii.gz"
    t1 = np.zeros((9, 9, 9), dtype=float)
    t1[:3] = 1.0
    t1[3:6] = 2.0
    t1[6:] = 3.0
    nib.save(nib.Nifti1Image(t1, np.eye(4)), t1_path)
    _fake_ants(monkeypatch)
    outputs = ants_backend.segment_t1(t1_path, tmp_path / "seg")
    assert set(outputs) == {"brain_mask", "csf", "gm", "wm"}
    for path in outputs.values():
        assert path.exists()
        assert path.name.startswith("t1_")


def test_register_bold_to_t1_keeps_forward_transforms(tmp_path, monkeypatch) -> None:
    t1_path = tmp_path / "t1.nii.gz"
    bold_path = tmp_path / "mean.nii.gz"
    nib.save(nib.Nifti1Image(np.ones((5, 5, 5)), np.eye(4)), t1_path)
    nib.save(nib.Nifti1Image(np.ones((5, 5, 5)), np.eye(4)), bold_path)
    _fake_ants(monkeypatch)
    result = ants_backend.register_bold_to_t1(bold_path, t1_path, tmp_path / "reg")
    assert result.warped_path.exists()
    assert result.transformlist == ("fwd_0.mat", "fwd_1.mat")


def test_normalize_t1_to_mni_keeps_transforms(tmp_path, monkeypatch) -> None:
    t1_path = tmp_path / "t1.nii.gz"
    template = tmp_path / "mni.nii.gz"
    nib.save(nib.Nifti1Image(np.ones((5, 5, 5)), np.eye(4)), t1_path)
    nib.save(nib.Nifti1Image(np.ones((5, 5, 5)), np.eye(4)), template)
    _fake_ants(monkeypatch)
    result = ants_backend.normalize_t1_to_mni(t1_path, template, tmp_path / "norm")
    assert result.warped_path.exists()
    assert len(result.transformlist) == 2


def test_apply_transforms_to_image_keeps_three_dimensions(monkeypatch, tmp_path) -> None:
    _fake_ants(monkeypatch)
    moving = tmp_path / "moving.nii.gz"
    fixed = tmp_path / "fixed.nii.gz"
    nib.save(nib.Nifti1Image(np.ones((5, 5, 5)), np.eye(4)), moving)
    nib.save(nib.Nifti1Image(np.zeros((7, 7, 7)), np.eye(4)), fixed)
    out = ants_backend.apply_transforms_to_image(moving, fixed, ["fwd.mat"], tmp_path / "out.nii.gz")
    loaded = nib.load(str(out))
    assert loaded.shape == (7, 7, 7)


def test_runner_stops_before_io_when_antspy_is_absent(monkeypatch, tmp_path) -> None:
    from modules.imaging.config import ImagingConfig
    from modules.imaging.runner import run_python_pipeline

    monkeypatch.setattr(ants_backend, "is_available", lambda: False)
    config = ImagingConfig.from_dict(
        {
            "study_name": "demo",
            "raw_root": "raw",
            "output_root": "out",
            "acquisition": {"tr": 2.0, "n_slices": 3},
        }
    )
    with pytest.raises(ants_backend.AntsUnavailable, match="not installed"):
        run_python_pipeline(
            config,
            bold_path=tmp_path / "bold.nii.gz",
            t1_path=tmp_path / "t1.nii.gz",
            mni_template_path=tmp_path / "mni.nii.gz",
            out_dir=tmp_path / "out",
        )
