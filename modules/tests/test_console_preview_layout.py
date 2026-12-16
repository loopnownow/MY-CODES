"""数据预览页布局：cln 只预览 5 行、ID 列一行多列、三段文件卡同款、配置页不再有排除名单。"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd

from modules.console.preview import _PREVIEW_HEAD_ROWS, _info_from_frame

ROOT = Path(__file__).resolve().parents[2]
CONSOLE = ROOT / "modules" / "console"
UI = (CONSOLE / "console_ui.js").read_text(encoding="utf-8")
CSS = (CONSOLE / "console.css").read_text(encoding="utf-8")
HTML = (CONSOLE / "console.html").read_text(encoding="utf-8")
PREVIEW = (CONSOLE / "preview.py").read_text(encoding="utf-8")
CSS_TIGHT = re.sub(r"\s+", "", CSS)


def test_preview_head_rows_is_five():
    df = pd.DataFrame({f"c{i}": range(12) for i in range(3)})
    info = _info_from_frame(df, "cln")
    assert _PREVIEW_HEAD_ROWS == 5
    assert len(info["head"]) == 5
    assert info["n_rows"] == 12
    # cln（以及 qc / icc）都走默认行数，代码里不再写死 12。
    assert "_info_from_frame(cdf, ch)" in PREVIEW
    assert "max_rows=12" not in PREVIEW


def test_config_form_skips_exclude_section_but_preview_keeps_it():
    assert 'if (f.section === "exclude") continue;' in UI
    assert 'id="pvExclude"' in HTML
    assert "function excludeRowsHtml" in UI


def test_ids_panel_is_one_row_multi_column():
    # #pvIds 里没有 .grp-rest 包裹，规则必须直接落在 .field-group.ids 上。
    assert "#pvDataForm.field-group.ids{display:grid;grid-auto-flow:column" in CSS_TIGHT
    assert "grid-auto-columns:minmax(0,1fr)" in CSS_TIGHT


def test_clinical_prep_and_filter_are_one_row_multi_column():
    assert (
        '[data-sec="clinprep"].sec-body.clinprep-body{display:grid;grid-auto-flow:column'
        in CSS_TIGHT
    )
    assert (
        '[data-sec="clin"].sec-body.clin-body{display:grid;grid-auto-flow:column'
        in CSS_TIGHT
    )
    # 后写的两列/四列旧规则必须已经改掉，否则会盖掉一行多列
    assert "clinprep-body{grid-template-columns:repeat(4" not in CSS_TIGHT
    assert "clin-body{grid-template-columns:repeat(2" not in CSS_TIGHT


def test_save_and_restart_buttons_sit_in_header_after_tabs():
    assert HTML.index('id="tabBtnFlow"') < HTML.index('id="btnPvSave"')
    assert HTML.index('id="btnPvSave"') < HTML.index('id="btnPvRestart"')
    assert 'class="hdr-actions"' in HTML
    # 不再留在「操作」卡片里
    card = HTML[HTML.index('id="pvActionCard"'):HTML.index('id="pvActionCard"') + 2000]
    assert 'id="btnPvSave"' not in card and 'id="btnPvRestart"' not in card
    assert ".hdr-actions{" in CSS_TIGHT


def test_file_cards_share_one_head_layout():
    """主数据（console.html）/ 外验 / 排除名单（console_ui.js）都用 .pv-file-card，头行同一套排布。"""
    assert ".pv-file-head{display:flex" in CSS.replace(" ", "")
    assert UI.count('class="pv-file-head"') + HTML.count('class="pv-file-head"') >= 3
    # 4 列表格与主表前四列同宽，三段左缘对齐。
    assert ".pv-role.pv-role-4" in CSS
    assert (
        "grid-template-columns:minmax(6em,1.1fr) 5.5em minmax(7em,1fr) minmax(7em,1fr)"
    ) in CSS


def test_preview_never_reads_phi_and_classifies_non_stat_sheets(tmp_path, monkeypatch):
    """Standard v1: meta/phi/changelog are non-stat; phi is never read/offered."""
    from modules.console import preview as prev_mod

    monkeypatch.setattr(prev_mod, "under_root", lambda p: Path(p))
    book = tmp_path / "std.xlsx"
    cln = pd.DataFrame({
        "Patient_ID": ["P001", "P002"],
        "Age": [50, 60],
        "Group": ["A", "B"],
    })
    rad = pd.DataFrame({"Patient_ID": ["P001", "P002"], "f1": [1.0, 2.0]})
    meta = pd.DataFrame({"standard_name": ["Age"], "role": ["covariate"]})
    phi = pd.DataFrame({
        "Patient_ID": ["P001", "P002"],
        "Name": ["secret_name_a", "secret_name_b"],
        "Phone": ["secret_phone_a", "secret_phone_b"],
    })
    changelog = pd.DataFrame({"release_date": ["2026-12-16"]})
    with pd.ExcelWriter(book) as xw:
        cln.to_excel(xw, sheet_name="cln", index=False)
        rad.to_excel(xw, sheet_name="rad", index=False)
        meta.to_excel(xw, sheet_name="meta", index=False)
        phi.to_excel(xw, sheet_name="phi", index=False)
        changelog.to_excel(xw, sheet_name="changelog", index=False)
    settings = {
        "CLIN_SHEET": "cln", "RAD_SHEET": "rad",
        "CLIN_ID_COL": "Patient_ID", "RAD_ID_COL": "Patient_ID",
        "OUTCOME_COLS": ["Group"],
    }
    pv = prev_mod.preview_workbook(book, dict(settings))
    assert pv["sheets"] == ["cln", "rad"]
    assert set(pv["non_stat_sheets"]) == {"meta", "changelog"}
    assert pv["phi_sheet_present"] is True
    assert "phi" not in pv["sheet_info"]
    assert "meta" not in pv["sheet_info"]
    assert not any(r["sheet"] == "phi" for r in pv["role_sheets"])
    blob = json.dumps(pv, ensure_ascii=False, default=str)
    assert "secret_name" not in blob and "secret_phone" not in blob
    # A legacy config pointing a statistical role at phi must not resolve it.
    pv2 = prev_mod.preview_workbook(book, dict(settings, CLIN_SHEET="phi"))
    assert pv2["resolved_sheets"]["CLIN_SHEET"] == ""


def test_data_io_rejects_phi_sheet():
    """Standard v1: the analysis loader must never read the sensitive phi sheet."""
    from modules.stats import data_io

    try:
        data_io._read_xlsx("dummy.xlsx", "phi")
    except ValueError as exc:
        assert "phi" in str(exc)
    else:
        raise AssertionError("phi sheet must be rejected")
