"""Pipeline plan: ordering, smoothing after metrics, no dFC/Hub."""

from __future__ import annotations

from dataclasses import replace

import pytest

from modules.imaging.config import ConfigError, ImagingConfig
from modules.imaging.plan import build_plan, validate_plan


def _config(tr: float = 2.0) -> ImagingConfig:
    base = ImagingConfig.default()
    return replace(base, acquisition=replace(base.acquisition, tr=tr, n_slices=36))


def test_plan_has_the_locked_sequence_length() -> None:
    plan = build_plan(_config())
    assert len(plan.steps) == 20
    assert plan.steps[-1].name == "reports"


def test_plan_validates_itself() -> None:
    config = _config()
    assert validate_plan(build_plan(config), config) == []


def test_metric_maps_are_smoothed_after_being_computed() -> None:
    plan = build_plan(_config())
    smooth = next(step for step in plan.steps if step.name == "smooth_metric_maps")
    for name in ("alff_falff", "reho", "vmhc", "degree_centrality", "seed_to_voxel_fc"):
        assert plan.index(name) < plan.index(smooth.name)
    assert smooth.applies_to == ("alff", "falff", "reho", "vmhc", "dc", "seed_fc")


def test_roi_matrices_are_never_smoothed() -> None:
    plan = build_plan(_config())
    smooth = next(step for step in plan.steps if step.name == "smooth_metric_maps")
    assert "roi_fc" not in smooth.applies_to
    assert "seed_roi_fc" not in smooth.applies_to
    assert "network_fc" not in smooth.applies_to


def test_dfc_and_hub_are_absent() -> None:
    plan = build_plan(_config())
    assert not any("dynamic_fc" in name or "graph_hub" in name for name in plan.names())


def test_alff_uses_unfiltered_denoised_data() -> None:
    plan = build_plan(_config())
    alff = next(step for step in plan.steps if step.name == "alff_falff")
    assert alff.uses == "denoised_unfiltered"


def test_reordering_is_caught() -> None:
    config = _config()
    plan = build_plan(config)
    steps = list(plan.steps)
    smooth_index = next(i for i, step in enumerate(steps) if step.name == "smooth_metric_maps")
    moved = steps.pop(smooth_index)
    steps.insert(2, moved)
    errors = validate_plan(replace(plan, steps=tuple(steps)), config)
    assert any("must run before smoothing" in error for error in errors)


def test_missing_tr_is_rejected() -> None:
    base = _config()
    with pytest.raises(ConfigError, match="unresolved"):
        build_plan(replace(base, acquisition=replace(base.acquisition, tr=None)))
