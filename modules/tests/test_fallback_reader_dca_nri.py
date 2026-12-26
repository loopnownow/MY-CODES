"""W95: 无联合模型时，阅片列仍走 DCA 与 NRI/IDI（不造 Clinical/RadScore/Combined）。"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd

from modules import pipeline_phases as pp


READERS = [
    "VIT",
    "Doctor1 without AI",
    "Doctor1 with AI",
    "Doctor2 without AI",
    "Doctor2 with AI",
]


def _reader_frame(n: int, seed: int) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    y = np.asarray(([0, 1] * ((n + 1) // 2))[:n], dtype=int)
    # 旧/新阅片列在 0/1 上有差异，且都有事件/非事件，保证 NRI/IDI 可计算。
    old1 = y.copy()
    new1 = y.copy()
    old2 = y.copy()
    new2 = y.copy()
    flip = rng.random(n) < 0.18
    new1[flip] = 1 - new1[flip]
    flip2 = rng.random(n) < 0.18
    new2[flip2] = 1 - new2[flip2]
    return pd.DataFrame({
        "VIT": y.copy(),
        "Doctor1 without AI": old1,
        "Doctor1 with AI": new1,
        "Doctor2 without AI": old2,
        "Doctor2 with AI": new2,
    })


def _layer(n: int, seed: int):
    readers = _reader_frame(n, seed)
    y = np.asarray(readers["VIT"], dtype=int)
    return SimpleNamespace(
        clin=pd.DataFrame({"Age": np.arange(n, dtype=float)}),
        pre_skip_clin=readers,
        label=y,
        group=pd.Series(["BCC" if v == 0 else "SCC" for v in y]),
    )


def _configure(monkeypatch, *, n_boot: int = 30):
    monkeypatch.setattr(pp.cfg, "DO_DCA", True, raising=False)
    monkeypatch.setattr(pp.cfg, "DO_NRI", True, raising=False)
    monkeypatch.setattr(pp.cfg, "DCA_CURVES", list(READERS), raising=False)
    monkeypatch.setattr(pp.cfg, "FORCE_CLIN_FOR_ROC", list(READERS), raising=False)
    monkeypatch.setattr(pp.cfg, "READER_COLS", [], raising=False)
    monkeypatch.setattr(pp.cfg, "READER_COMPARE_COL", None, raising=False)
    monkeypatch.setattr(
        pp.cfg, "NRI_MODEL_OLD",
        ["Doctor1 without AI", "Doctor2 without AI"], raising=False,
    )
    monkeypatch.setattr(
        pp.cfg, "NRI_MODEL_NEW",
        ["Doctor1 with AI", "Doctor2 with AI"], raising=False,
    )
    monkeypatch.setattr(pp.cfg, "NRI_CUTOFF", [0, 0.3, 0.7, 1], raising=False)
    monkeypatch.setattr(pp.cfg, "BOOTSTRAP_N", n_boot, raising=False)
    monkeypatch.setattr(pp.cfg, "SEED", 66666, raising=False)


def test_fallback_dca_uses_reader_curves_without_joint_models(monkeypatch):
    _configure(monkeypatch)
    calls = []
    monkeypatch.setattr(
        pp, "plot_dca",
        lambda model_list, y, dataset_label="all": calls.append(
            (dataset_label, list(model_list), np.asarray(y).copy())
        ),
    )
    layer = _layer(20, 11)
    pp._fallback_dca_layer(layer, "test")
    assert len(calls) == 1
    dataset, names, y = calls[0]
    assert dataset == "test"
    assert names == READERS
    assert len(y) == 20


def test_fallback_nri_idi_pairs_both_doctors_on_test_and_train(monkeypatch):
    _configure(monkeypatch)
    monkeypatch.setattr(pp, "plot_idi", lambda *a, **k: None)
    monkeypatch.setattr(pp, "cir_plot", lambda *a, **k: None)
    cc = pp.CombinedCtx(
        data=SimpleNamespace(train=_layer(20, 7), test=_layer(16, 8)),
        res_test=object(),
        run_status=pp.RunStatus(),
        tr_scores={},
    )

    blocks = pp._fallback_nri_blocks(cc)

    assert not cc.run_status.failures
    assert len(blocks) == 4
    assert [b["nri"]["layer"] for b in blocks] == ["test", "test", "train", "train"]
    assert [b["nri"]["apparent"] for b in blocks] == [False, False, True, True]
    assert [b["old_label"] for b in blocks] == [
        "Doctor1 without AI", "Doctor2 without AI",
        "Doctor1 without AI", "Doctor2 without AI",
    ]
    assert [b["new_label"] for b in blocks] == [
        "Doctor1 with AI", "Doctor2 with AI",
        "Doctor1 with AI", "Doctor2 with AI",
    ]
    assert all(b["idi"] is not None for b in blocks)
    assert all(b["nri"]["cutoff"] == [0.0, 0.3, 0.7, 1.0] for b in blocks)
    assert blocks[0]["nri"]["n_used"] == 16
    assert blocks[2]["nri"]["n_used"] == 20
    assert all(np.isfinite(float(b["nri"]["NRI_total"])) for b in blocks)
    # 0/1 阅片列按锁定风险直接用，不重新拟合 logistic。
    assert set(np.unique(blocks[0]["nri"]["p_old"])).issubset({0.0, 1.0})
    assert set(np.unique(blocks[0]["nri"]["p_new"])).issubset({0.0, 1.0})


def test_combined_fallback_wires_reader_dca_and_nri_without_model_probs(monkeypatch):
    _configure(monkeypatch)
    train = _layer(20, 31)
    test = _layer(16, 32)
    dca_calls = []
    blocks = [{
        "nri": {"layer": "test"}, "idi": None, "old_label": "Doctor1 without AI",
        "new_label": "Doctor1 with AI", "chord_file": "", "idi_file": "",
    }]
    monkeypatch.setattr(
        pp, "_fallback_dca_layer",
        lambda layer, dataset_label: dca_calls.append(dataset_label),
    )
    monkeypatch.setattr(pp, "_fallback_nri_blocks", lambda cc: blocks)
    monkeypatch.setattr(pp, "_score_payload", lambda rad: None)
    monkeypatch.setattr(pp, "_subgroup_eval_mode", lambda: False)
    cc = pp.CombinedCtx(
        data=SimpleNamespace(train=train, test=test, all=None),
        res_train={"rad": object()},
        res_test={"rad": object()},
        external_layers=[],
        val_mode="lock_threshold",
        run_status=pp.RunStatus(),
        train_clin_feat=[],
        merged_roc=lambda *a, **k: {},
        apply_train_rad=None,
        subgroup_results=[],
        external_results=[],
    )

    pp._combined_fallback(cc)

    assert dca_calls == ["train", "test"]
    assert cc.combined_info is not None
    assert cc.combined_info["nri_blocks"] == blocks


def test_nri_report_note_shows_layer_and_n_without_escaping_emphasis(monkeypatch):
    from modules.stats import report as report_mod

    monkeypatch.setattr(report_mod.cfg, "DO_NRI", True, raising=False)
    block = {
        "old_label": "Doctor1 without AI",
        "new_label": "Doctor1 with AI",
        "chord_file": "",
        "idi_file": "",
        "nri": {
            "NRI_events": 0.1, "NRI_nonevents": 0.02, "NRI_total": 0.12,
            "NRI_events_CI_low": 0.0, "NRI_events_CI_high": 0.2,
            "NRI_nonevents_CI_low": 0.0, "NRI_nonevents_CI_high": 0.1,
            "NRI_total_CI_low": 0.01, "NRI_total_CI_high": 0.25,
            "NRI_total_P": 0.012,
            "n_boot": 500,
            "layer": "test", "apparent": False,
            "cutoff": [0.0, 0.3, 0.7, 1.0], "n_used": 139,
            "group_labels": {0: "BCC", 1: "SCC"},
        },
        "idi": None,
    }
    html = report_mod._nri_idi_section_html(
        {"nri_blocks": [block], "group_labels": {}}, ".",
    )
    assert "on the <b>test</b> layer" in html
    assert "N = 139." in html
    assert "P value" in html and "0.012" in html
    assert "B = 500" in html
    assert "&lt;b&gt;test" not in html


def test_nri_report_includes_idi_bootstrap_p(monkeypatch):
    from modules.stats import report as report_mod

    monkeypatch.setattr(report_mod.cfg, "DO_NRI", True, raising=False)
    block = {
        "old_label": "Doctor1 without AI",
        "new_label": "Doctor1 with AI",
        "chord_file": "",
        "idi_file": "",
        "nri": {
            "NRI_events": 0.1, "NRI_nonevents": 0.02, "NRI_total": 0.12,
            "NRI_events_P": 0.02, "NRI_nonevents_P": 0.4, "NRI_total_P": 0.02,
            "NRI_events_CI_low": 0.0, "NRI_events_CI_high": 0.2,
            "NRI_nonevents_CI_low": 0.0, "NRI_nonevents_CI_high": 0.1,
            "NRI_total_CI_low": 0.01, "NRI_total_CI_high": 0.25,
            "n_boot": 500, "layer": "test", "apparent": False,
            "cutoff": [0.0, 0.3, 0.7, 1.0], "n_used": 139,
            "group_labels": {0: "BCC", 1: "SCC"},
        },
        "idi": {
            "IDI": 0.12, "IDI_CI_low": 0.01, "IDI_CI_high": 0.25,
            "IDI_P": 0.004, "IS_events": 0.1, "IP_nonevents": 0.02,
            "n_boot": 500, "layer": "test", "apparent": False,
        },
    }
    html = report_mod._nri_idi_section_html(
        {"nri_blocks": [block], "group_labels": {}}, ".",
    )
    assert "P value" in html
    assert "0.004" in html
