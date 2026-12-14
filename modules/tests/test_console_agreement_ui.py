"""读片一致性的界面：金标准列下拉 + 比较圈下拉（一个圈装多列）。

2026-12-14 口径：界面上「一致性比较圈」下拉勾的是读者列，勾中的列**合成一个圈**
（≥2 列时 paired 由 normalize_circles 自动开）；ini 里存
`[{"name": "circle_1", "reader_cols": [...]}]`。
多圈或带 label / gold_col / exclude_flag_col / subsets 等高级字段时界面退回 JSON 框，
原样回写，不静默拆圈。
"""
from __future__ import annotations

from pathlib import Path

from modules.console.console import build_schema
from modules.stats.reader_agreement import normalize_circles

ROOT = Path(__file__).resolve().parents[2]
UI = (ROOT / "modules" / "console" / "console_ui.js").read_text(encoding="utf-8")

CLIN = ["Patient_ID", "Dedifferentiated", "Reader_without_nomo", "Reader_with_nomo"]


def _by_key(settings, **kw):
    return {f["key"]: f for f in build_schema(settings, clin_cols=CLIN, **kw)}


def test_gold_col_is_a_select_over_clin_columns():
    field = _by_key({"AGREEMENT_GOLD_COL": "Dedifferentiated"})["AGREEMENT_GOLD_COL"]
    assert field["widget"] == "select"
    assert field["options"] == CLIN


def test_gold_col_keeps_stale_value_in_front():
    field = _by_key({"AGREEMENT_GOLD_COL": "OldGold"})["AGREEMENT_GOLD_COL"]
    assert field["widget"] == "select"
    assert field["options"][0] == "OldGold"


def test_circles_picker_shows_clin_pool():
    field = _by_key({"AGREEMENT_CIRCLES": []})["AGREEMENT_CIRCLES"]
    assert field["widget"] == "checklist"
    assert field["pool_from"] == "clin"
    assert field["option_pool"] == CLIN
    assert field["value"] == []


def test_circles_picker_edits_the_single_circle():
    picked = _by_key({
        "AGREEMENT_CIRCLES": [
            {"name": "circle_1", "reader_cols": ["Reader_without_nomo", "Reader_with_nomo"]}
        ],
    })["AGREEMENT_CIRCLES"]
    assert picked["widget"] == "checklist"
    assert picked["value"] == ["Reader_without_nomo", "Reader_with_nomo"]
    # 已勾的不再出现在「再加一列」的候选里
    assert "Reader_without_nomo" not in picked["add_options"]
    assert "Patient_ID" in picked["add_options"]


def test_rich_circles_fall_back_to_json_untouched():
    rich = [
        {"name": "A_D1", "reader_cols": ["D1_woAI", "D1_wAI"],
         "exclude_flag_col": "exclude_circle_A_D1", "paired": True},
        {"name": "C_VIT", "reader_cols": ["VIT_mapped"], "subsets": [{"name": "hist"}]},
    ]
    field = _by_key({"AGREEMENT_CIRCLES": rich})["AGREEMENT_CIRCLES"]
    assert field["widget"] == "json"
    assert field["value"] == rich          # 原样交给 JSON 框，不拆圈


def test_ui_packs_and_unpacks_around_the_picker():
    assert "function packAgreementCircles(v)" in UI
    assert "function unpackAgreementCircles(v)" in UI
    assert '[{name: "circle_1", reader_cols: readers}]' in UI
    # 写侧打包（ini 存圈对象）、读侧拆包（界面只认列名）
    assert 'if (key === "AGREEMENT_CIRCLES") val = packAgreementCircles(val);' in UI
    assert 'return key === "AGREEMENT_CIRCLES" ? unpackAgreementCircles(raw) : raw;' in UI


def test_packed_form_is_one_paired_circle():
    circles = normalize_circles([
        {"name": "circle_1", "reader_cols": ["Reader_without_nomo", "Reader_with_nomo"]}
    ])
    assert len(circles) == 1
    circle = circles[0]
    assert circle["name"] == "circle_1"
    assert circle["label"] == "circle_1"
    assert circle["reader_cols"] == ["Reader_without_nomo", "Reader_with_nomo"]
    assert circle["paired"] is True          # ≥2 列自动按配对一致性
    assert circle["gold_col"]                # 跟 AGREEMENT_GOLD_COL，不写死在圈里
