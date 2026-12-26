# -*- coding: utf-8 -*-
"""W99: flowfigure 正交连线硬检查（斜线拒绝 / 总线不穿框 / elbow 路由）。"""
from __future__ import annotations

import pytest

from modules.flowfigure import layout, render_mpl, spec as spec_mod


def _build(raw: dict) -> dict:
    canonical = spec_mod.normalize(raw)
    spec_mod.validate(canonical)
    return layout.build(canonical)


def _box(geometry: dict, box_id: str) -> dict:
    return next(box for box in geometry["boxes"] if box["id"] == box_id)


def _cx(box: dict) -> float:
    return box["x"] + box["w"] / 2


def _bottom(box: dict) -> float:
    return box["y"] + box["h"]


def test_diagonal_edge_is_rejected_by_geometry_and_render(tmp_path):
    geometry = _build({
        "screened": "Patients screened (n=10)",
        "cohorts": [{"id": "cohort-0", "label": "Cohort", "n": 10}],
    })
    geometry["edges"].append({
        "id": "diagonal", "kind": "line",
        "a": [0.0, 0.0], "b": [1.0, 1.0],
    })
    with pytest.raises(layout.EdgeGeometryError, match="non-orthogonal"):
        layout.validate_geometry(geometry)
    out = tmp_path / "diagonal.png"
    with pytest.raises(layout.EdgeGeometryError, match="non-orthogonal"):
        render_mpl.render(geometry, out)
    assert not out.exists()


def test_analysis_bus_does_not_cross_boxes_and_has_arrows_at_target():
    raw = {
        "screened": "Patients assessed (n=100)",
        "included": {"text": "Patients included", "n": 100},
        "cohorts": [
            {"id": "cohort-high", "label": "High", "n": 40},
            {"id": "cohort-low", "label": "Low", "n": 60},
        ],
        "analysis_under_training": [{"id": "analysis-0", "label": "Models"}],
        "analysis_anchor": "all",
    }
    geometry = _build(raw)
    high = _box(geometry, "cohort-high")
    low = _box(geometry, "cohort-low")
    analysis = _box(geometry, "analysis-0")
    bus_y = (max(_bottom(high), _bottom(low)) + analysis["y"]) / 2
    assert any(
        edge["kind"] == "line"
        and edge["a"][1] == pytest.approx(bus_y)
        and edge["b"][1] == pytest.approx(bus_y)
        and min(edge["a"][0], edge["b"][0]) <= min(_cx(high), _cx(low)) + 1e-6
        and max(edge["a"][0], edge["b"][0]) >= max(_cx(high), _cx(low)) - 1e-6
        for edge in geometry["edges"]
    )
    assert any(
        edge["kind"] == "arrow"
        and edge["a"] == pytest.approx([_cx(analysis), bus_y])
        and edge["b"] == pytest.approx([_cx(analysis), analysis["y"]])
        for edge in geometry["edges"]
    )
    layout.validate_geometry(geometry)
    for edge in geometry["edges"]:
        dx = abs(edge["b"][0] - edge["a"][0])
        dy = abs(edge["b"][1] - edge["a"][1])
        assert dx <= 1e-6 or dy <= 1e-6


def test_validation_elbow_bus_is_orthogonal_and_clear_of_boxes():
    raw = {
        "screened": "Patients assessed (n=100)",
        "included": {"text": "Patients included", "n": 100},
        "splits": [
            {"label": "Training Cohort", "n": 70},
            {"label": "Test Cohort", "n": 30},
        ],
        "analysis_under_training": [
            {"id": "analysis-0", "label": "Model"},
        ],
        "validation_arrow": {
            "from": "test", "to": "analysis-0", "label": "Validation", "route": "elbow",
        },
    }
    geometry = _build(raw)
    layout.validate_geometry(geometry)
    for edge in geometry["edges"]:
        dx = abs(edge["b"][0] - edge["a"][0])
        dy = abs(edge["b"][1] - edge["a"][1])
        assert dx <= 1e-6 or dy <= 1e-6


def test_external_dashed_leader_is_orthogonal():
    raw = {
        "screened": "Screened (n = 10)",
        "cohorts": [{"id": "cohort-0", "label": "Training Cohort", "n": 10}],
        "external": [{"id": "external-0", "label": "External A", "n": 50}],
    }
    geometry = _build(raw)
    layout.validate_geometry(geometry)
    assert any(edge["kind"] == "dashed" for edge in geometry["edges"])
    for edge in geometry["edges"]:
        dx = abs(edge["b"][0] - edge["a"][0])
        dy = abs(edge["b"][1] - edge["a"][1])
        assert dx <= 1e-6 or dy <= 1e-6
