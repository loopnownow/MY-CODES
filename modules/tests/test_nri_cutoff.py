"""R-05/06: NRI cutoffs and locked-probability path."""
from __future__ import annotations

import numpy as np

from modules.config.outcome import inherited_nri_old_is_explicit
from modules.config.outcome import inherited_nri_new_is_explicit
from modules.pipeline_core import nri_old_arms
from modules.pipeline_core import nri_new_label, nri_pair_new_specs
from modules.stats.nri_cir import (
    _bootstrap_two_sided_p,
    _normalize_nri_cutoff,
    idi_from_probs,
    nri_from_probs,
)


def test_three_class_cutoff():
    arr = _normalize_nri_cutoff((0.0, 0.3, 0.7, 1.0))
    assert arr.size == 4
    assert int(arr.size - 2) == 2


def test_two_bin_cutoff_still_runs_but_is_not_three_class():
    arr = _normalize_nri_cutoff((0.0, 0.5, 1.0))
    assert int(arr.size - 2) == 1


def test_nri_from_locked_probs():
    rng = np.random.RandomState(3)
    n = 80
    y = rng.binomial(1, 0.4, n)
    p_old = np.clip(0.2 + 0.3 * y + rng.normal(0, 0.05, n), 0.01, 0.99)
    p_new = np.clip(0.15 + 0.5 * y + rng.normal(0, 0.05, n), 0.01, 0.99)
    res = nri_from_probs(
        p_old, p_new, y, cutoff=(0.0, 0.3, 0.7, 1.0), n_boot=50, seed=1,
        apparent=False, layer="test",
    )
    assert res["n_risk_bins"] == 3
    assert res["layer"] == "test"
    assert res["apparent"] is False
    assert res["bootstrap"] == "locked_predictions"
    assert np.isfinite(res["NRI_total"])
    assert np.isfinite(res["NRI_total_P"])
    assert res["n_boot"] == 50


def test_bootstrap_two_sided_p_plus_one_and_cap():
    # All draws strictly positive: both tails get the plus-one correction.
    assert np.isclose(_bootstrap_two_sided_p([1.0] * 25), 2.0 / 26.0)
    # Both tails are large: two-sided doubling is capped at 1.
    assert _bootstrap_two_sided_p([-1.0] * 10 + [1.0] * 10) == 1.0
    assert np.isnan(_bootstrap_two_sided_p([np.nan] * 25))


def test_nri_and_idi_bootstrap_p_use_same_draws_as_ci():
    """A uniformly positive locked risk change yields the plus-one P floor."""
    n = 200
    y = np.asarray(([0, 1] * (n // 2)), dtype=int)
    p_old = np.full(n, 0.2)
    p_new = np.where(y == 1, 0.8, 0.2)
    b = 50
    nri_res = nri_from_probs(
        p_old, p_new, y, cutoff=(0.0, 0.3, 0.7, 1.0), n_boot=b, seed=3,
        apparent=False, layer="test",
    )
    idi_res = idi_from_probs(
        p_old, p_new, y, n_boot=b, seed=3, apparent=False, layer="test",
    )
    floor = 2.0 / (b + 1.0)
    assert np.isclose(nri_res["NRI_total"], 1.0)
    assert np.isclose(nri_res["NRI_total_P"], floor)
    assert np.isclose(idi_res["IDI"], 0.6)
    assert np.isclose(idi_res["IDI_P"], floor)
    assert nri_res["n_boot"] == b and idi_res["n_boot"] == b


def test_reader_pair_splits_and_clinical_columns_stay_one():
    assert nri_old_arms(
        ["Reader_1", "Reader_2"], readers=["Reader_1", "Reader_2"],
    ) == [["Reader_1"], ["Reader_2"]]
    assert nri_old_arms(
        ["lesion_volume_ml", "number_of_lesions"], readers=[],
    ) == [["lesion_volume_ml", "number_of_lesions"]]
    assert nri_old_arms(["clinical"], readers=[]) == [["clinical"]]


def test_nri_new_pairs_with_old_when_aligned():
    """阅片前后配对：old/new 一一对应 → 逐对；否则各侧共用一个新模型。"""
    arms = [["Reader1_without_nomo"], ["Reader2_without_nomo"]]
    paired, is_paired = nri_pair_new_specs(
        ["Reader1_with_nomo", "Reader2_with_nomo"], arms,
    )
    assert is_paired is True
    assert paired == [["Reader1_with_nomo"], ["Reader2_with_nomo"]]

    shared, is_paired2 = nri_pair_new_specs(["combined"], arms)
    assert is_paired2 is False
    assert shared == [["combined"], ["combined"]]
    # 只有一个旧模型侧时也不配对
    one, is_paired3 = nri_pair_new_specs(
        ["Reader1_with_nomo"], [["Reader1_without_nomo"]],
    )
    assert is_paired3 is False
    assert one == [["Reader1_with_nomo"]]


def test_nri_new_label_display():
    assert nri_new_label(["combined"]) == "Combined"
    assert nri_new_label(["Clinical"]) == "Clinical"
    assert nri_new_label(["Reader1_with_nomo"]) == "Reader1_with_nomo"
    assert nri_new_label("combined") == "Combined"


def test_explicit_public_nri_old_is_kept_when_outcome_uses_default():
    assert inherited_nri_old_is_explicit(["Reader_1", "Reader_2"]) is True
    assert inherited_nri_old_is_explicit(["clinical"]) is False
    assert inherited_nri_old_is_explicit([]) is False


def test_explicit_public_nri_new_is_kept_when_outcome_uses_default():
    """outcome 带 OUTCOME_READER_COMPARE 时不得覆盖显式写下的 NRI 新模型。"""
    assert inherited_nri_new_is_explicit(["Reader_with_nomo"]) is True
    assert inherited_nri_new_is_explicit(["radscore"]) is True
    assert inherited_nri_new_is_explicit(["combined"]) is False
    assert inherited_nri_new_is_explicit([]) is False


def test_reader2_section_follows_reader1(monkeypatch):
    from modules import config as cfg
    from modules.stats import report as report_mod

    # Patch the cfg object report actually closes over (survives module reloads).
    monkeypatch.setattr(report_mod, "cfg", cfg, raising=False)
    monkeypatch.setattr(cfg, "DO_NRI", True, raising=False)
    monkeypatch.setattr(cfg, "READER_COMPARE_COL", "Reader_1", raising=False)

    def block(label, total):
        return {
            "old_label": label,
            "chord_file": "",
            "idi_file": "",
            "nri": {
                "NRI_events": total,
                "NRI_nonevents": 0.1,
                "NRI_total": total,
                "NRI_events_CI_low": 0.0,
                "NRI_events_CI_high": 1.0,
                "NRI_nonevents_CI_low": 0.0,
                "NRI_nonevents_CI_high": 1.0,
                "NRI_total_CI_low": 0.0,
                "NRI_total_CI_high": 1.0,
                "layer": "test+refit",
                "apparent": True,
                "cutoff": [0, 0.3, 0.7, 1],
                "group_labels": {0: "Well-differentiated", 1: "Dedifferentiated"},
            },
            "idi": None,
        }

    html = report_mod._nri_idi_section_html(
        {
            "nri_blocks": [block("Reader_1", -0.04), block("Reader_2", 0.2)],
            "group_labels": {},
        },
        ".",
    )
    i1 = html.find("F. NRI / IDI (Reader_1 → Combined)")
    i2 = html.find("F. NRI / IDI (Reader_2 → Combined)")
    assert i1 >= 0 and i2 > i1


def test_roc_extra_names_fall_back_to_rad_sheet():
    from types import SimpleNamespace

    import pandas as pd

    from modules.pipeline_core import _vectors_for_roc_names

    layer = SimpleNamespace(
        clin=pd.DataFrame({"age": [1.0, 2.0, 3.0]}),
        rad=pd.DataFrame({"Left STG_Vgm": [0.1, 0.4, 0.2]}),
        label=np.array([0, 1, 0]),
    )
    got = _vectors_for_roc_names(layer, ["age", "Left STG_Vgm", "missing"])
    assert list(got) == ["age", "Left STG_Vgm"]
    assert got["Left STG_Vgm"].tolist() == [0.1, 0.4, 0.2]
    short = SimpleNamespace(
        clin=pd.DataFrame({"age": [1.0, 2.0, 3.0]}),
        rad=pd.DataFrame({"Left STG_Vgm": [0.1, 0.4]}),
        label=np.array([0, 1, 0]),
    )
    assert "Left STG_Vgm" not in _vectors_for_roc_names(short, ["Left STG_Vgm"])
def test_spec_to_prob_resolves_rad_score_display_name(monkeypatch):
    from modules.pipeline_core import _spec_to_prob
    from modules.stats import radiomics as rad

    monkeypatch.setattr(rad, "SCORE_DISPLAY", {"CTA": "Eccentricity_index"}, raising=False)
    n = 4
    p_clin = np.full(n, 0.11)
    p_rad = np.full(n, 0.22)
    p_comb = np.full(n, 0.33)
    score_probs = {"CTA": np.full(n, 0.44)}
    # 组学分数名与展示名都解析到该分数在评估层的概率
    assert _spec_to_prob(
        ["Eccentricity_index"], p_clin, p_rad, p_comb, score_probs=score_probs,
    ).tolist() == [0.44] * n
    assert _spec_to_prob(
        ["cta"], p_clin, p_rad, p_comb, score_probs=score_probs,
    ).tolist() == [0.44] * n
    # 令牌优先，且多个名字仍是合成模型（交给重拟合）
    assert _spec_to_prob(
        ["clinical"], p_clin, p_rad, p_comb, score_probs=score_probs,
    ) is p_clin
    assert _spec_to_prob(
        ["clinical", "Eccentricity_index"], p_clin, p_rad, p_comb,
        score_probs=score_probs,
    ) is None


def test_nri_old_arms_splits_rad_score_names(monkeypatch):
    from modules.pipeline_core import nri_old_arms
    from modules.stats import radiomics as rad

    monkeypatch.setattr(rad, "SCORE_DISPLAY", {"CTA": "Eccentricity_index"}, raising=False)
    # 旧模型 = Clinical 与 CTA 分数各一块
    assert nri_old_arms(
        ["clinical", "Eccentricity_index"], readers=[], score_names=["CTA"],
    ) == [["clinical"], ["Eccentricity_index"]]
    # 未登记的组学名不拆：仍是合成一个旧模型
    assert nri_old_arms(
        ["clinical", "Fibrous_ratio"], readers=[], score_names=["CTA"],
    ) == [["clinical", "Fibrous_ratio"]]


def test_resolve_model_frame_accepts_rad_score_name(monkeypatch):
    import pandas as pd

    from modules.pipeline_core import resolve_model_frame
    from modules.stats import radiomics as rad

    monkeypatch.setattr(rad, "SCORE_DISPLAY", {"CTA": "Eccentricity_index"}, raising=False)
    clin = pd.DataFrame({"LDL": [1.0, 2.0, 3.0]})
    payload = {"CTA": np.array([0.5, 0.2, 0.9])}
    frame = resolve_model_frame(
        ["Eccentricity_index"], clin, ["LDL"], None, side_name="NRI_OLD",
        score_payload=payload,
    )
    assert list(frame.columns) == ["CTA"]
    assert frame["CTA"].tolist() == [0.5, 0.2, 0.9]
