# -*- coding: utf-8 -*-
"""Unit tests for multiclass reader/model agreement (t2759u)."""
from __future__ import annotations

import inspect

import pandas as pd
import pytest

from modules.config.defaults import DEFAULT_SETTINGS
from modules.config.ini_io import INI_SECTIONS
from modules.stats import reader_agreement as ra


def _toy_clin(n_a=20, n_b_hist=15, n_b_new=23, n_vit=12):
    """Synthetic multiclass frame + exclusion flags. No PHI."""
    labels = ["SCC", "BCC", "MM", "AK", "SK", "CN", "Other"]
    # Build enough rows for three circles with different eligibility.
    n = max(n_a, n_b_hist + n_b_new, n_vit) + 5
    rows = []
    for i in range(n):
        gold = labels[i % len(labels)]
        # Circle A readers
        d1wo = gold if i < n_a else (None if i % 5 == 0 else gold)
        d1w = gold if i < n_a else (None if i % 7 == 0 else labels[(i + 1) % len(labels)])
        # Circle B: historical then newly_added (pair equal)
        if i < n_b_hist:
            d2wo = gold if i % 3 else labels[(i + 2) % len(labels)]
            d2w = gold if i % 2 else labels[(i + 1) % len(labels)]
            hist = True
        elif i < n_b_hist + n_b_new:
            d2wo = gold
            d2w = gold  # newly added: pair equal
            hist = False
        else:
            d2wo = None
            d2w = None
            hist = False
        # VIT: 5-class only, no MM
        if i < n_vit and gold != "MM":
            vit = gold if i % 4 else "CN"
        else:
            vit = None
        med = gold if i % 6 else "Other"
        # literal zero on one D1_wAI row (must not become missing)
        if i == 1:
            d1w = 0
        rows.append(
            {
                "files": f"img_{i:04d}.jpg",
                "Pathology": gold,
                "D1_woAI": d1wo,
                "D1_wAI": d1w,
                "D2_woAI": d2wo,
                "D2_wAI": d2w,
                "VIT_mapped": vit,
                "MedGemma_mapped": med,
                "is_d2_historical": hist,
            }
        )
    clin = pd.DataFrame(rows)

    # Exclusion flags: True = exclude. Keep circles independent (no forced 1399 intersection).
    excl_rows = []
    for i, r in clin.iterrows():
        # Exclude some rows per circle differently
        excl_rows.append(
            {
                "files": r["files"],
                "exclude_circle_A_D1": bool(i >= n_a),
                "exclude_circle_B_D2": bool(i >= n_b_hist + n_b_new),
                "exclude_circle_C_VIT": bool(i >= n_vit or r["Pathology"] == "MM"),
                "exclude_circle_C_MedGemma": bool(i % 11 == 0),
            }
        )
    exclusion = pd.DataFrame(excl_rows)
    return clin, exclusion, {
        "n_a": n_a,
        "n_b_hist": n_b_hist,
        "n_b_new": n_b_new,
        "n_vit": n_vit,
    }


def _circles_cfg(n_b_hist=15, n_b_new=23):
    return [
        {
            "name": "A_D1",
            "label": "Junior ±AI",
            "reader_cols": ["D1_woAI", "D1_wAI"],
            "exclude_flag_col": "exclude_circle_A_D1",
            "paired": True,
        },
        {
            "name": "B_D2",
            "label": "Senior ±AI",
            "reader_cols": ["D2_woAI", "D2_wAI"],
            "exclude_flag_col": "exclude_circle_B_D2",
            "paired": True,
            "subsets": [
                {
                    "name": "historical",
                    "include_mask_col": "is_d2_historical",
                    "expected_n": n_b_hist,
                },
                {
                    "name": "newly_added",
                    "complement_of": "historical",
                    "pair_mode": "equal",
                    "expected_n": n_b_new,
                },
            ],
        },
        {
            "name": "C_VIT",
            "reader_cols": ["VIT_mapped"],
            "exclude_flag_col": "exclude_circle_C_VIT",
            "paired": False,
            "category_order": ["SCC", "BCC", "AK", "SK", "CN"],
            "drop_gold_outside_order": True,
            "notes": "VIT: 5-class, no MM, incomplete coverage",
        },
        {
            "name": "C_MedGemma",
            "reader_cols": ["MedGemma_mapped"],
            "exclude_flag_col": "exclude_circle_C_MedGemma",
            "paired": False,
            "notes": "MedGemma_mapped only",
        },
    ]


def test_defaults_off_and_ini_keys_registered():
    assert DEFAULT_SETTINGS["DO_READER_AGREEMENT"] is False
    assert DEFAULT_SETTINGS["AGREEMENT_CIRCLES"] == []
    sec = {k: sid for sid, _t, ks in INI_SECTIONS for k in ks}
    assert sec["DO_READER_AGREEMENT"] == "switch"
    assert sec["AGREEMENT_CIRCLES"] == "switch"
    assert sec["AGREEMENT_CATEGORY_ORDER"] == "switch"


def test_literal_zero_not_missing():
    assert ra.is_missing_label(0) is False
    assert ra.is_missing_label(0.0) is False
    assert ra.is_missing_label("0") is False
    assert ra.normalize_label(0) == "0"
    assert ra.is_missing_label("") is True
    assert ra.is_missing_label(None) is True
    assert ra.is_missing_label(float("nan")) is True
    assert ra.is_missing_label("Missing") is True
    assert ra.normalize_label("Missing") is None


def test_per_circle_n_and_no_shared_1399_intersection():
    clin, exclusion, meta = _toy_clin()
    info = ra.run_reader_agreement(
        clin,
        exclusion=exclusion,
        circles=_circles_cfg(),
        id_col="files",
        n_boot=50,
        seed=1,
        train_ratio=1.0,
        load_exclusion=False,
    )
    assert info["shared_cohort_intersection_used"] is False
    assert "A_D1" in info["circles"]
    assert "B_D2" in info["circles"]
    assert "C_VIT" in info["circles"]
    na = info["circles"]["A_D1"]["n_after_exclusion"]
    nb = info["circles"]["B_D2"]["n_after_exclusion"]
    nv = info["circles"]["C_VIT"]["n_after_exclusion"]
    # Circles keep different n; must not collapse to one shared intersection size.
    assert na == meta["n_a"]
    assert nb == meta["n_b_hist"] + meta["n_b_new"]
    assert nv != na or nv != nb
    ns = {c: info["circle_n"][c] for c in info["circle_n"]}
    assert len(set(ns.values())) >= 2


def test_circle_b_historical_and_newly_added_split():
    clin, exclusion, meta = _toy_clin(n_b_hist=15, n_b_new=23)
    info = ra.run_reader_agreement(
        clin,
        exclusion=exclusion,
        circles=_circles_cfg(15, 23),
        id_col="files",
        n_boot=20,
        seed=2,
        train_ratio=1.0,
        load_exclusion=False,
    )
    subs = info["circles"]["B_D2"]["subsets"]
    assert "historical" in subs
    assert "newly_added" in subs
    assert subs["historical"]["n_rows_in_subset"] == 15
    assert subs["newly_added"]["n_rows_in_subset"] == 23
    # Newly added are pair-equal by construction → paired accuracy diff ~ 0
    paired_new = subs["newly_added"]["paired"]
    assert paired_new is not None
    assert paired_new["acc_diff_b_minus_a"] == pytest.approx(0.0)


def test_train_ratio_1_uses_full_cohort(monkeypatch):
    clin, exclusion, meta = _toy_clin()
    # Even if someone passes a frame, train_ratio=1 must not shrink inside the module.
    info = ra.run_reader_agreement(
        clin,
        exclusion=exclusion,
        circles=_circles_cfg(),
        id_col="files",
        n_boot=10,
        seed=3,
        train_ratio=1.0,
        load_exclusion=False,
    )
    assert info["train_ratio"] == 1.0
    assert info["circles"]["A_D1"]["n_after_exclusion"] == meta["n_a"]
    # Full clin length is preserved as exclusion input
    assert info["circles"]["A_D1"]["exclusion"]["n_input"] == len(clin)


def test_does_not_call_reader_value_map(monkeypatch):
    clin, exclusion, _ = _toy_clin()
    called = {"n": 0}

    def _boom(*args, **kwargs):
        called["n"] += 1
        raise AssertionError("READER_VALUE_MAP path must not be used")

    # Patch the binary reader map helper if imported somehow.
    import modules.stats.data_io as data_io

    monkeypatch.setattr(data_io, "_apply_reader_value_map", _boom)
    src = inspect.getsource(ra)
    assert "READER_VALUE_MAP" not in src or "must not" in src
    assert "_apply_reader_value_map" not in src
    ra.run_reader_agreement(
        clin,
        exclusion=exclusion,
        circles=_circles_cfg(),
        id_col="files",
        n_boot=5,
        seed=4,
        train_ratio=1.0,
        load_exclusion=False,
    )
    assert called["n"] == 0


def test_metrics_include_kappa_weight_flag_and_confusion():
    y_true = ["SCC", "BCC", "CN", "Other", "SCC", "BCC"]
    y_pred = ["SCC", "BCC", "SK", "Other", "BCC", "BCC"]
    met = ra.compute_reader_metrics(
        y_true,
        y_pred,
        labels=["SCC", "BCC", "MM", "AK", "SK", "CN", "Other"],
        n_boot=30,
        seed=5,
        descriptive_classes=["MM"],
    )
    assert met["n"] == 6
    assert 0.0 <= met["accuracy"] <= 1.0
    assert met["kappa_weighted"] is False
    assert met["kappa_weights"] is None
    assert met["confusion_matrix"] is not None
    assert "SCC" in met["recall_by_class"]
    assert any("unweighted" in n.lower() for n in met["notes"])
    assert any("Other" in n for n in met["notes"])


def test_summary_tables_for_html():
    clin, exclusion, _ = _toy_clin()
    info = ra.run_reader_agreement(
        clin,
        exclusion=exclusion,
        circles=_circles_cfg(),
        id_col="files",
        n_boot=10,
        seed=6,
        train_ratio=1.0,
        load_exclusion=False,
    )
    tables = ra.agreement_summary_tables(info)
    assert not tables["summary"].empty
    assert {"circle", "reader", "n", "accuracy", "kappa"} <= set(tables["summary"].columns)
    assert not tables["recall"].empty


def test_empty_category_order_uses_only_observed_classes(monkeypatch):
    """类别顺序留空 = 只按数据里出现的类别摆矩阵。

    2026-12-14：以前留空会回退皮肤项目的七类（SCC/BCC/MM/AK/SK/CN/Other），
    别的项目报告里因此多出一整套空类别（还会连带出 "Abbreviations: SCC…"）。
    """
    monkeypatch.setattr(ra.cfg, "AGREEMENT_CATEGORY_ORDER", [], raising=False)
    assert ra.default_category_order() == []

    m = ra.compute_reader_metrics(
        ["Well-differentiated", "Dedifferentiated"],
        ["Well-differentiated", "Dedifferentiated"],
        labels=ra.default_category_order(),
        n_boot=0,
    )
    assert m["confusion_labels"] == ["Well-differentiated", "Dedifferentiated"]
    assert "SCC" not in m["confusion_labels"]
    assert "MM" not in m["confusion_labels"]


def test_empty_descriptive_classes_marks_nothing(monkeypatch):
    """显式空列表 = 一个「仅描述类」都不标；写进去才生效。"""
    monkeypatch.setattr(ra.cfg, "AGREEMENT_DESCRIPTIVE_CLASSES", [], raising=False)
    circles = ra.normalize_circles([{"name": "c1", "reader_cols": ["Reader_A"]}])
    assert circles[0]["descriptive_classes"] == []

    kwargs = {"n_boot": 0, "labels": ["MM", "Other"]}
    off = ra.compute_reader_metrics(
        ["MM", "Other"], ["MM", "Other"],
        descriptive_classes=circles[0]["descriptive_classes"], **kwargs,
    )
    assert off["descriptive_only"] == {}
    on = ra.compute_reader_metrics(
        ["MM", "Other"], ["MM", "Other"], descriptive_classes=["MM"], **kwargs,
    )
    assert "MM" in on["descriptive_only"]


def test_circle_level_empty_descriptive_list_wins(monkeypatch):
    """圈里写明空列表就不标；没写的圈才用全局设置。"""
    monkeypatch.setattr(ra.cfg, "AGREEMENT_DESCRIPTIVE_CLASSES", ["MM"], raising=False)
    circles = ra.normalize_circles([
        {"name": "c1", "reader_cols": ["Reader_A"], "descriptive_classes": []},
        {"name": "c2", "reader_cols": ["Reader_A"]},
    ])
    assert circles[0]["descriptive_classes"] == []
    assert circles[1]["descriptive_classes"] == ["MM"]


def test_gold_scope_label_reads_the_actual_gold():
    """κ 对着谁算：圈里拿读者列当金标准 → reader-vs-reader；否则 vs 列名。"""
    assert ra.gold_scope_label(
        [{"gold_col": "Reader_without_nomo", "reader_cols": ["Reader_with_nomo"]}]
    ) == "reader-vs-reader"
    assert ra.gold_scope_label(
        [{"gold_col": "Pathology", "reader_cols": ["Reader_A", "Reader_B"]}]
    ) == "vs Pathology"
    assert ra.gold_scope_label([]) == "vs pathology"


def test_kappa_ci_is_reported_and_deterministic():
    """κ 也有 95% CI（同 seed 可复现；n_boot=0 时给 NaN，不是 0）。"""
    yt = ["D", "W", "D", "W", "D", "W", "D", "W"]
    yp = ["D", "W", "W", "W", "D", "W", "D", "D"]
    first = ra.compute_reader_metrics(yt, yp, labels=["D", "W"], n_boot=200, seed=6)
    again = ra.compute_reader_metrics(yt, yp, labels=["D", "W"], n_boot=200, seed=6)

    assert first["kappa_ci_low"] == again["kappa_ci_low"]
    assert first["kappa_ci_high"] == again["kappa_ci_high"]
    assert first["kappa_ci_low"] < first["kappa_ci_high"]

    off = ra.compute_reader_metrics(yt, yp, labels=["D", "W"], n_boot=0)
    assert pd.isna(off["kappa_ci_low"]) and pd.isna(off["kappa_ci_high"])


def test_summary_tables_carry_kappa_ci_and_gold(monkeypatch):
    monkeypatch.setattr(ra.cfg, "AGREEMENT_CATEGORY_ORDER", ["D", "W"], raising=False)
    clin = pd.DataFrame({
        "Reader_A": ["D", "W", "D", "W"],
        "Reader_B": ["D", "W", "W", "W"],
        "Pathology": ["D", "W", "D", "W"],
    })
    info = ra.run_reader_agreement(
        clin,
        circles=[{"name": "c1", "gold_col": "Pathology", "reader_cols": ["Reader_A"]}],
        id_col="files",
        n_boot=50,
        seed=6,
        load_exclusion=False,
    )

    assert info["gold_scope"] == "vs Pathology"
    assert "vs Pathology" in info["methods_note"]
    summary = ra.agreement_summary_tables(info)["summary"]
    assert {"kappa_ci_low", "kappa_ci_high", "gold_col"} <= set(summary.columns)
    row = summary.iloc[0]
    assert row["gold_col"] == "Pathology"
    assert not pd.isna(row["kappa_ci_low"])
