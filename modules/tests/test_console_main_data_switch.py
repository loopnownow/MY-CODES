"""换主数据：选了新 Excel 后必须同步隐藏的 #data 并重建 schema（2026-12-14）。

主数据框 #ioData 是只读展示；payload() / fetchXlsxMeta() / 保存配置都读隐藏的 #data，
而只有 collectIoModule() 会把 #ioData 写进 #data。原来 pickMainDataFile() 只写 #ioData
就 refreshDataPane()，于是「运行按新文件跑、统计配置列名还是旧文件的」同时成立
（yt_RDL_DD 实测：run 用 zjl_RDL_CT_GW.xlsx，配置仍写着旧文件的 Reader_1/Reader_2）。
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
UI = (ROOT / "modules" / "console" / "console_ui.js").read_text(encoding="utf-8")


def _body(name: str) -> str:
    """取一个顶层 function 的正文（到下一个顶格声明为止）。"""
    m = re.search(rf"\n(?:async )?function {re.escape(name)}\(", UI)
    assert m, f"console_ui.js 里找不到 {name}()"
    rest = UI[m.end():]
    nxt = re.search(r"\n(?:async )?function |\nlet |\nconst ", rest)
    return rest[: nxt.start()] if nxt else rest


def test_main_data_pick_syncs_hidden_data_field():
    body = _body("pickMainDataFile")
    # loadDataModule() 第一步就是 collectIoModule()：把 #ioData 写进隐藏的 #data
    assert "collectIoModule()" in body or "loadDataModule()" in body


def test_main_data_pick_reloads_not_just_repaints():
    body = _body("pickMainDataFile")
    # 只 renderDataPane()（不发起请求）不会重建 schema：配置页列名还是旧文件那一套
    assert any(k in body for k in ("loadDataModule()", "refreshDataPane()", "reloadPreview()"))


def test_main_data_pick_follows_url_data_param():
    body = _body("pickMainDataFile")
    # 刷新后 applyUrlLock() 以 URL 的 data 为准；URL 不跟着改，F5 会把主数据拉回旧文件
    assert 'searchParams.set("data"' in body
    assert "history.replaceState" in body


def test_collect_io_module_is_the_hidden_data_writer():
    body = _body("collectIoModule")
    assert 'if ($("data") && data) $("data").value = resolveLockedData(' in body
    assert "ioDataName()" in body
