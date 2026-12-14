"""模块卡片折叠 + SHAP 开关归位（2026-12-14）。

- `.sec-block.off .sec-body{display:none}` 会被各 section 自己的 display（surv 的 flex、
  rad / fig 的 grid）顶掉 → 生存曲线等点了标题也不收起；文末补一条带权重的硬规则。
- 未开启的模块默认折叠（`.off`）；点过标题的用户选择记在 `S.secFoldOpen`，重绘不弹回。
- 生存曲线没有模块开关，模块开没开看标题行的 DO_SURVIVAL。
- DO_SHAP 从「高级分析」标题行移到「组学 / LASSO」标题行（画 LASSO 路径之后）。
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONSOLE = ROOT / "modules" / "console"
UI = (CONSOLE / "console_ui.js").read_text(encoding="utf-8")
CSS_TIGHT = re.sub(r"\s+", "", (CONSOLE / "console.css").read_text(encoding="utf-8"))


def _body(name: str) -> str:
    """取一个顶层 function 的正文（到下一个顶格声明为止）。"""
    m = re.search(rf"\n(?:async )?function {re.escape(name)}\(", UI)
    assert m, f"console_ui.js 里找不到 {name}()"
    rest = UI[m.end():]
    nxt = re.search(r"\n(?:async )?function |\nlet |\nconst ", rest)
    return rest[: nxt.start()] if nxt else rest


def test_collapse_rule_beats_section_own_display():
    rule = ".sec-block.off>.sec-body{display:none!important}"
    assert rule in CSS_TIGHT
    # 必须在各 section 的 display 覆盖之后（文末），否则 surv 的 flex 又把它顶掉
    assert CSS_TIGHT.rindex(rule) > CSS_TIGHT.rindex("surv-body")


def test_unopened_modules_default_to_collapsed():
    body = _body("sectionHead")
    assert "const stateKey = sectionStateKey(id);" in body
    assert "const collapsed = fold === null ? !!stateKey && !on : !fold;" in body
    # 置灰只跟标题栏左侧的模块开关：开关在标题行里的卡片（ROC / 生存曲线）不置灰
    assert 'const cls = (key && !switchOn(key) ? " mod-off" : "") + (collapsed ? " off" : "");' in body
    # 标题行里带模块开关的卡片：ROC 的 DO_ROC、生存曲线的 DO_SURVIVAL
    assert 'const inTitle = { roc: "DO_ROC", surv: "DO_SURVIVAL" };' in UI
    # 读片一致性补上模块开关，否则 off 时无法置灰（置灰会冻住 body 里的开关）
    assert 'reader_agreement: "DO_READER_AGREEMENT"' in UI


def test_header_click_toggles_and_remembers():
    assert 'onclick="toggleSection(this)"' in UI
    assert "this.parentNode.classList.toggle('off')" not in UI
    body = _body("toggleSection")
    assert 'block.classList.toggle("off")' in body
    assert 'S.secFoldOpen[id] = !block.classList.contains("off");' in body


def test_switch_syncs_dim_and_fold():
    body = _body("bindField")
    assert 'const isModSw = !!el.closest(".mod-sw");' in body
    assert "isModSw || (sec && key === sectionStateKey(sec))" in body
    # 标题行开关（DO_SURVIVAL 等）只折叠不置灰：IPCW / Landmark 与 KM 独立，置灰会冻住要填的列
    assert 'if (isModSw) block.classList.toggle("mod-off", !el.checked);' in body
    assert 'block.classList.toggle("off", !el.checked);' in body
    assert "S.secFoldOpen[sec] = !!el.checked;" in body


def test_shap_switch_sits_in_lasso_title_after_path():
    assert 'titleKeys = ["LASSO_PLOT_PATH", "DO_SHAP"]' in UI
    assert 'titleKeys = ["DO_DAG", "DO_MEDIATION"]' in UI
    assert 'boolOrder = ["DO_DAG", "DO_MEDIATION"]' in UI
    # 高级分析里不再重复画这个开关，也不再有旧的三开关标题行
    assert '!isHiddenField(f) && f.key !== "DO_SHAP"' in UI
    assert 'titleKeys = ["DO_DAG", "DO_SHAP"' not in UI
