# -*- coding: utf-8 -*-
"""新默认 A（study workflow，t3377u）：Training 下竖排分析步骤 + Test -> 评估框 Validation 箭头。

覆盖 validation_arrow.route：默认 elbow 正交折线；straight 只在来源与目标对齐时合法。
分析层、分叉和合并全部走水平/垂直总线。
"""
from __future__ import annotations

import copy

import pytest

from modules.flowfigure import layout, spec as spec_mod

BASE = {
    "layout": "published-a",
    "screened": "Patients with ovarian epithelial cancer between January 2018 and December 2022 (n=300)",
    "inclusion": ["Histologically confirmed diagnosis", "Complete preoperative CT"],
    "exclusion": [{"reason": "Incomplete clinical data", "n": 30},
                  {"reason": "Poor image quality", "n": 15}],
    "analyzed": "255 patients enrolled (186 OEC vs 69 MCT)",
    "splits": [{"label": "Training Cohort", "n": 178, "pp": 130, "non_pp": 48},
               {"label": "Test Cohort", "n": 77, "pp": 56, "non_pp": 21}],
    "analysis_under_training": [
        "Univariate and multivariate analysis",
        {"label": "Nomogram", "children": ["Discrimination", "Calibration", "Usefulness"]},
    ],
    "validation_arrow": {"from": "Test Cohort", "to": "Nomogram", "label": "Validation"},
}


def _spec(**changes) -> dict:
    raw = copy.deepcopy(BASE)
    raw.update(changes)
    return raw


def _geometry(raw: dict) -> dict:
    canonical = spec_mod.normalize(raw)
    spec_mod.validate(canonical)
    return layout.build(canonical)


def _box(geometry: dict, box_id: str) -> dict:
    return next(box for box in geometry["boxes"] if box["id"] == box_id)


def _bottom(box: dict) -> float:
    return box["y"] + box["h"]


def _cx(box: dict) -> float:
    return box["x"] + box["w"] / 2


def _right(box: dict) -> float:
    return box["x"] + box["w"]


# -- spec ---------------------------------------------------------------------
def test_normalize_reads_analysis_steps_and_defaults_validation_arrow():
    out = spec_mod.normalize(BASE)
    assert out["layout"] == "published-a"
    steps = out["analysis_under_training"]
    assert [step["label"] for step in steps] == [
        "Univariate and multivariate analysis", "Nomogram",
    ]
    assert [child["label"] for child in steps[1]["children"]] == [
        "Discrimination", "Calibration", "Usefulness",
    ]
    assert out["validation_arrow"] == {
        "from": "Test Cohort", "to": "Nomogram", "label": "Validation", "route": "elbow",
    }
    assert spec_mod.normalize(out) == out  # 幂等


def test_normalize_keeps_explicit_elbow_route_and_default_label():
    out = spec_mod.normalize(_spec(validation_arrow={"to": "analysis-1", "route": "Elbow"}))
    assert out["validation_arrow"]["route"] == "elbow"
    assert out["validation_arrow"]["label"] == "Validation"
    assert out["validation_arrow"]["from"] == "test"


def test_old_specs_do_not_gain_new_keys():
    old = {key: value for key, value in BASE.items()
           if key not in ("analysis_under_training", "validation_arrow")}
    out = spec_mod.normalize(old)
    assert "analysis_under_training" not in out
    assert "validation_arrow" not in out


@pytest.mark.parametrize("changes, match", [
    ({"analysis_under_training": ["Univariate", "  "]}, "文字为空"),
    ({"analysis_under_training": [{"label": "Nomogram", "children": [""]}]}, "文字为空"),
    ({"validation_arrow": {"to": "Calibration curve"}}, "不在分析框里"),
    ({"validation_arrow": {"from": "test"}}, "必须指向一个分析框"),
    ({"validation_arrow": {"to": "Nomogram", "route": "curved"}}, "route="),
    ({"analysis_under_training": None}, "需要 analysis_under_training"),
])
def test_validate_rejects_bad_analysis_or_arrow(changes, match):
    canonical = spec_mod.normalize(_spec(**changes))
    with pytest.raises(ValueError, match=match):
        spec_mod.validate(canonical)


# -- layout: analysis column --------------------------------------------------
def test_analysis_boxes_stack_vertically_under_training_with_vertical_arrows():
    geometry = _geometry(BASE)
    train = _box(geometry, "cohort-0")
    first = _box(geometry, "analysis-0")
    nomogram = _box(geometry, "analysis-1")
    train_cx = train["x"] + train["w"] / 2
    for box in (first, nomogram):
        assert box["x"] + box["w"] / 2 == pytest.approx(train_cx)
    assert first["y"] > _bottom(train)
    assert nomogram["y"] > _bottom(first)
    arrows = [edge for edge in geometry["edges"] if edge["kind"] == "arrow"]
    assert any(
        edge["a"][0] == pytest.approx(train_cx) and edge["b"][0] == pytest.approx(train_cx)
        and edge["a"][1] == pytest.approx(_bottom(train)) and edge["b"][1] == pytest.approx(first["y"])
        for edge in arrows
    )
    assert layout.box_overlaps(geometry["boxes"]) == []


def test_nomogram_children_share_one_row_with_orthogonal_bus_links():
    geometry = _geometry(BASE)
    nomogram = _box(geometry, "analysis-1")
    children = [_box(geometry, f"analysis-1-child-{i}") for i in range(3)]
    assert len({round(child["y"], 6) for child in children}) == 1
    assert len({round(child["h"], 6) for child in children}) == 1
    assert children[0]["x"] < children[1]["x"] < children[2]["x"]
    assert children[0]["y"] > _bottom(nomogram)
    parent_cx = nomogram["x"] + nomogram["w"] / 2
    parent_bottom = _bottom(nomogram)
    child_top = children[0]["y"]
    bus_y = (parent_bottom + child_top) / 2
    assert any(
        edge["kind"] == "line"
        and edge["a"][1] == pytest.approx(bus_y)
        and edge["b"][1] == pytest.approx(bus_y)
        and min(edge["a"][0], edge["b"][0]) <= min(_cx(child) for child in children) + 1e-6
        and max(edge["a"][0], edge["b"][0]) >= max(_cx(child) for child in children) - 1e-6
        for edge in geometry["edges"]
    )
    assert any(
        edge["kind"] == "line"
        and edge["a"] == pytest.approx([parent_cx, parent_bottom])
        and edge["b"] == pytest.approx([parent_cx, bus_y])
        for edge in geometry["edges"]
    )
    for child in children:
        assert any(
            edge["kind"] == "arrow"
            and edge["a"][0] == pytest.approx(_cx(child))
            and edge["a"][1] == pytest.approx(bus_y)
            and edge["b"][0] == pytest.approx(_cx(child))
            and edge["b"][1] == pytest.approx(child["y"])
            for edge in geometry["edges"]
        )
    assert not any(
        edge["kind"] == "arrow" and edge["a"][1] == pytest.approx(parent_bottom)
        for edge in geometry["edges"]
    )


def test_page_height_includes_analysis_rows():
    with_analysis = _geometry(BASE)
    without = _geometry({key: value for key, value in BASE.items()
                         if key not in ("analysis_under_training", "validation_arrow")})
    child_bottom = max(_bottom(_box(with_analysis, f"analysis-1-child-{i}")) for i in range(3))
    assert with_analysis["page_in"][1] > without["page_in"][1]
    assert with_analysis["page_in"][1] >= child_bottom


# -- layout: Validation arrow routes ------------------------------------------
def test_default_validation_arrow_is_orthogonal_elbow_clear_of_boxes():
    geometry = _geometry(BASE)
    test = _box(geometry, "cohort-1")
    nomogram = _box(geometry, "analysis-1")
    test_cx = test["x"] + test["w"] / 2
    mid_y = nomogram["y"] + nomogram["h"] / 2
    down = geometry["edges"][-2]
    left = geometry["edges"][-1]
    assert down["kind"] == "line"
    assert down["a"] == pytest.approx([test_cx, _bottom(test)])
    assert down["b"] == pytest.approx([test_cx, mid_y])
    assert left["kind"] == "arrow"
    assert left["a"] == pytest.approx([test_cx, mid_y])
    assert left["b"] == pytest.approx([_right(nomogram), mid_y])
    for edge in geometry["edges"]:
        dx = abs(edge["b"][0] - edge["a"][0])
        dy = abs(edge["b"][1] - edge["a"][1])
        assert dx <= 1e-6 or dy <= 1e-6
    labels = [label for label in geometry["labels"] if label["id"] == "validation-arrow-label"]
    assert [label["text"] for label in labels] == ["Validation"]
    assert not any("穿过框" in warning for warning in geometry["warnings"])
    assert _right(nomogram) < labels[0]["x"] < test_cx


def test_straight_validation_arrow_rejects_misaligned_target():
    with pytest.raises(ValueError, match="未对齐"):
        _geometry(_spec(validation_arrow={"to": "Nomogram", "route": "straight"}))


def test_straight_validation_arrow_allowed_when_vertically_aligned():
    raw = {
        "screened": "Patients screened (n=100)",
        "cohorts": [{"id": "cohort-test", "label": "Test cohort", "n": 100}],
        "analysis_under_training": [{"id": "assessment", "label": "Assessment"}],
        "analysis_anchor": "all",
        "validation_arrow": {"from": "test", "to": "assessment", "route": "straight"},
    }
    geometry = _geometry(raw)
    cohort = _box(geometry, "cohort-test")
    target = _box(geometry, "assessment")
    arrow = geometry["edges"][-1]
    assert arrow["kind"] == "arrow"
    assert arrow["a"] == pytest.approx([_cx(cohort), _bottom(cohort)])
    assert arrow["b"] == pytest.approx([_cx(target), target["y"]])


def test_elbow_validation_arrow_goes_down_then_left_only_when_requested():
    geometry = _geometry(_spec(validation_arrow={"to": "Nomogram", "route": "elbow"}))
    test = _box(geometry, "cohort-1")
    nomogram = _box(geometry, "analysis-1")
    test_cx = test["x"] + test["w"] / 2
    mid_y = nomogram["y"] + nomogram["h"] / 2
    down = geometry["edges"][-2]
    left = geometry["edges"][-1]
    assert down["kind"] == "line"
    assert down["a"] == pytest.approx([test_cx, _bottom(test)])
    assert down["b"] == pytest.approx([test_cx, mid_y])
    assert left["kind"] == "arrow"
    assert left["a"] == pytest.approx([test_cx, mid_y])
    assert left["b"] == pytest.approx([_right(nomogram), mid_y])
    labels = [label for label in geometry["labels"] if label["id"] == "validation-arrow-label"]
    assert [label["text"] for label in labels] == ["Validation"]
    assert _right(nomogram) < labels[0]["x"] < test_cx
    assert layout.box_overlaps(geometry["boxes"]) == []


def test_custom_validation_label_is_used():
    geometry = _geometry(_spec(validation_arrow={"to": "Nomogram", "label": "Internal validation"}))
    labels = [label["text"] for label in geometry["labels"] if label["id"] == "validation-arrow-label"]
    assert labels == ["Internal validation"]


def test_no_validation_arrow_when_not_given():
    raw = {key: value for key, value in BASE.items() if key != "validation_arrow"}
    geometry = _geometry(raw)
    assert "analysis-1" in {box["id"] for box in geometry["boxes"]}
    assert not any(label["id"] == "validation-arrow-label" for label in geometry["labels"])


# -- 默认决定：分析步骤与 pipeline 横排同时给出时，只画竖排分析步骤 -----------------
def test_analysis_steps_suppress_horizontal_pipeline_row():
    raw = _spec(pipeline={"steps": [
        {"kind": "lasso_logistic", "enabled": True},
        {"kind": "roc", "enabled": True},
    ]})
    ids = {box["id"] for box in _geometry(raw)["boxes"]}
    assert {"analysis-0", "analysis-1"} <= ids
    assert not any(box_id.startswith("step-") for box_id in ids)


# -- 旧版式不受影响 -------------------------------------------------------------
def test_without_analysis_published_pipeline_and_expanded_are_unchanged():
    published = {
        "screened": "458 patients screened (January 2020 to December 2024)",
        "inclusion": ["Histologically confirmed carcinoma"],
        "exclusion": [{"reason": "Incomplete imaging", "n": 20}],
        "analyzed": "438 patients analyzed",
        "splits": [{"label": "Training Cohort", "n": 300}, {"label": "Validation Cohort", "n": 138}],
    }
    ids = [box["id"] for box in _geometry(published)["boxes"]]
    assert ids == ["screened", "inclusion", "exclusion", "cohort-0", "cohort-1"]


# -- outcome arms（无 train/test）也可以挂分析层 ------------------------------------
OUTCOME_ARMS = {
    "screened": "Patients assessed for eligibility (n = 590)",
    "inclusion": ["All consecutive patients"],
    "exclusion": [{"reason": "No patients excluded", "n": 0}],
    "included": {"text": "Patients included", "n": 590},
    "splits": [{"label": "Any STI", "n": 397}, {"label": "No STI", "n": 193}],
    "analysis_under_training": [
        {
            "label": "Univariable and multivariable logistic regression (n = 589)",
            "children": [
                "Firth penalized logistic regression (n = 589)",
                "Marital-status sensitivity analysis (n = 100)",
            ],
        }
    ],
    "analysis_anchor": "all",
}


def test_outcome_arms_anchor_analysis_and_draw_from_each_arm():
    out = spec_mod.normalize(OUTCOME_ARMS)
    assert out["analysis_anchor"] == "all"
    assert spec_mod.normalize(out) == out  # 幂等
    geometry = layout.build(out)
    arms = [_box(geometry, "cohort-0"), _box(geometry, "cohort-1")]
    main = _box(geometry, "analysis-0")
    children = [_box(geometry, "analysis-0-child-0"), _box(geometry, "analysis-0-child-1")]
    assert main["y"] > max(_bottom(arm) for arm in arms)
    arm_centers = [_cx(arm) for arm in arms]
    assert _cx(main) == pytest.approx(sum(arm_centers) / 2)
    bus_y = (max(_bottom(arm) for arm in arms) + main["y"]) / 2
    arrows = [edge for edge in geometry["edges"] if edge["kind"] == "arrow"]
    for arm in arms:
        assert any(
            edge["kind"] == "line"
            and edge["a"] == pytest.approx([_cx(arm), _bottom(arm)])
            and edge["b"] == pytest.approx([_cx(arm), bus_y])
            for edge in geometry["edges"]
        )
    assert any(
        edge["kind"] == "line"
        and edge["a"][1] == pytest.approx(bus_y)
        and edge["b"][1] == pytest.approx(bus_y)
        and min(edge["a"][0], edge["b"][0]) <= min(arm_centers) + 1e-6
        and max(edge["a"][0], edge["b"][0]) >= max(arm_centers) - 1e-6
        for edge in geometry["edges"]
    )
    assert any(
        edge["kind"] == "arrow"
        and edge["a"] == pytest.approx([_cx(main), bus_y])
        and edge["b"] == pytest.approx([_cx(main), main["y"]])
        for edge in arrows
    )
    assert not any(
        edge["kind"] == "arrow" and any(edge["a"][1] == pytest.approx(_bottom(arm)) for arm in arms)
        for edge in arrows
    )
    assert all(child["y"] > _bottom(main) for child in children)
    assert len({round(child["y"], 6) for child in children}) == 1
    assert layout.box_overlaps(geometry["boxes"]) == []


def test_explicit_training_anchor_matches_default_geometry():
    implicit = _geometry(BASE)
    explicit = _geometry(_spec(analysis_anchor="training"))
    assert implicit["page_in"] == explicit["page_in"]
    assert [box["id"] for box in implicit["boxes"]] == [box["id"] for box in explicit["boxes"]]
    assert [box["lines"] for box in implicit["boxes"]] == [box["lines"] for box in explicit["boxes"]]


def test_invalid_analysis_anchor_is_rejected():
    with pytest.raises(ValueError, match="analysis_anchor"):
        spec_mod.normalize(_spec(analysis_anchor="arms"))

    raw = _spec(analysis_anchor="all")
    raw.pop("analysis_under_training")
    with pytest.raises(ValueError, match="需要 analysis_under_training"):
        spec_mod.validate(spec_mod.normalize(raw))

    raw = _spec(analysis_anchor="all")
    raw.pop("splits")
    with pytest.raises(ValueError, match="cohorts/splits"):
        spec_mod.validate(spec_mod.normalize(raw))
