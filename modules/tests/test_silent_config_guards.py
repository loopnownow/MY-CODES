"""静默配置守卫：亚组列只在 OUTCOME_OVERRIDES 生效，读者一致性列可回退 cox_clin。"""
from __future__ import annotations

import pandas as pd
import pytest

from modules import config as cfg
from modules.pipeline_phases import _agreement_needed_columns, _restore_agreement_frame
from modules.stats import data_io as dio
from modules.stats import reader_agreement as ra


def _reset_outcome_base(monkeypatch) -> None:
    from modules.config import settings as S

    monkeypatch.setattr(S, "_OUTCOME_BASE", {}, raising=False)
    monkeypatch.setattr(cfg, "_OUTCOME_BASE", {}, raising=False)


def test_set_outcome_warns_when_top_level_subgroup_is_dropped(tmp_path, monkeypatch, capsys):
    from modules.config import outcome as oc
    from modules.config import settings as S

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cfg, "SUBGROUP_COL", "Subgroup", raising=False)
    monkeypatch.setattr(S, "SUBGROUP_COL", "Subgroup", raising=False)
    monkeypatch.setattr(cfg, "OUTCOME_OVERRIDES", {}, raising=False)
    monkeypatch.setattr(S, "OUTCOME_OVERRIDES", {}, raising=False)
    _reset_outcome_base(monkeypatch)

    oc.set_outcome("Group")

    out = capsys.readouterr().out
    assert "SUBGROUP_COL='Subgroup'" in out
    assert "OUTCOME_OVERRIDES" in out
    assert str(getattr(cfg, "SUBGROUP_COL", "")).strip() == ""


def test_set_outcome_keeps_declared_subgroup_override(tmp_path, monkeypatch, capsys):
    from modules.config import outcome as oc
    from modules.config import settings as S

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cfg, "SUBGROUP_COL", "Subgroup", raising=False)
    monkeypatch.setattr(S, "SUBGROUP_COL", "Subgroup", raising=False)
    overrides = {"Group": {"SUBGROUP_COL": "Subgroup"}}
    monkeypatch.setattr(cfg, "OUTCOME_OVERRIDES", overrides, raising=False)
    monkeypatch.setattr(S, "OUTCOME_OVERRIDES", overrides, raising=False)
    _reset_outcome_base(monkeypatch)

    oc.set_outcome("Group")

    assert str(getattr(cfg, "SUBGROUP_COL", "")).strip() == "Subgroup"
    assert "SUBGROUP_COL" not in capsys.readouterr().out


def test_set_outcome_quiet_when_no_subgroup_configured(tmp_path, monkeypatch, capsys):
    from modules.config import outcome as oc
    from modules.config import settings as S

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cfg, "SUBGROUP_COL", "", raising=False)
    monkeypatch.setattr(S, "SUBGROUP_COL", "", raising=False)
    monkeypatch.setattr(cfg, "OUTCOME_OVERRIDES", {}, raising=False)
    monkeypatch.setattr(S, "OUTCOME_OVERRIDES", {}, raising=False)
    _reset_outcome_base(monkeypatch)

    oc.set_outcome("Group")
    assert "SUBGROUP_COL" not in capsys.readouterr().out


def test_agreement_needed_columns_covers_gold_and_readers(monkeypatch):
    """金标准 + 读者列要能从 cox_clin 还原；id 列不进 needed。

    2026-12-14：原来 id 列也进 needed，而 collect_cox_frame_columns 从不收它 ——
    只要表里没有这列（如皮肤项目留下的 "files"），整套还原就整体失败，一致性分析
    整块跑不起来（yt_RDL_DD 实测）。run_reader_agreement 自己会回退 CLIN_ID_COL。
    """
    circles = [{"name": "A_vs_gold", "reader_cols": ["Reader_A", "Reader_B"]}]
    monkeypatch.setattr(cfg, "AGREEMENT_GOLD_COL", "Pathology", raising=False)
    monkeypatch.setattr(cfg, "AGREEMENT_ID_COL", "CaseID", raising=False)
    monkeypatch.setattr(cfg, "AGREEMENT_CIRCLES", circles, raising=False)

    needed = _agreement_needed_columns()

    assert {"Pathology", "Reader_A", "Reader_B"} <= needed
    assert "CaseID" not in needed


def test_restore_agreement_frame_falls_back_to_cox_clin():
    clin = pd.DataFrame({"Age": [50, 60]})
    cox = pd.DataFrame({"Age": [50, 60], "Pathology": ["SCC", "BCC"], "CaseID": ["T1", "T2"]})

    frame, restored, unresolved = _restore_agreement_frame(
        clin, cox, {"Pathology", "CaseID", "Age"}
    )

    assert frame is cox
    assert restored == ["CaseID", "Pathology"]
    assert unresolved == []


def test_restore_agreement_frame_keeps_frame_when_nothing_missing():
    clin = pd.DataFrame({"Age": [50], "Pathology": ["SCC"]})
    cox = pd.DataFrame({"Age": [50], "Pathology": ["SCC"]})

    frame, restored, unresolved = _restore_agreement_frame(clin, cox, {"Age"})

    assert frame is clin
    assert restored == []
    assert unresolved == []


def test_restore_agreement_frame_is_all_or_nothing():
    """cox_clin 只补得上一部分时整体不切换，缺列全量上报。"""
    clin = pd.DataFrame({"Age": [50]})
    cox = pd.DataFrame({"Age": [50], "Pathology": ["SCC"]})

    frame, restored, unresolved = _restore_agreement_frame(clin, cox, {"Pathology", "Reader_X"})

    assert frame is clin
    assert restored == []
    assert unresolved == ["Pathology", "Reader_X"]


def test_cox_frame_carries_the_row_identity(monkeypatch):
    """缺列还原会整体切到 cox_clin；一致性模块还要一个 id 列，所以 id 也要跟着上帧。

    2026-12-14：yt_RDL_DD 原先报 `id column 'files' not in clin (...)` ——
    还原后的帧里既没有 "files"，也没有退路 CLIN_ID_COL。
    """
    monkeypatch.setattr(cfg, "AGREEMENT_ID_COL", "files", raising=False)
    monkeypatch.setattr(cfg, "CLIN_ID_COL", "Patient_ID", raising=False)

    cols = dio.collect_cox_frame_columns()

    assert "files" in cols          # 表里有就用它
    assert "Patient_ID" in cols     # 没它就回退这个


def _agree_clin():
    return pd.DataFrame({
        "Reader_A": ["D", "W", "D", "W"],
        "Reader_B": ["D", "W", "W", "W"],
        "Pathology": ["D", "W", "D", "W"],
    })


def test_agreement_runs_without_an_id_column_when_circles_need_none(monkeypatch, capsys):
    """圈既没有排除旗标也没有子集：帧里没有 id 列也能跑，用位置号对齐。"""
    monkeypatch.setattr(ra.cfg, "AGREEMENT_ID_COL", "files", raising=False)
    monkeypatch.setattr(ra.cfg, "CLIN_ID_COL", "Patient_ID", raising=False)
    monkeypatch.setattr(ra.cfg, "AGREEMENT_CATEGORY_ORDER", ["D", "W"], raising=False)

    info = ra.run_reader_agreement(
        _agree_clin(),
        circles=[{"name": "c1", "gold_col": "Pathology", "reader_cols": ["Reader_A"]}],
        n_boot=0,
        load_exclusion=False,
    )

    assert info["id_col"] == "_row_id"
    assert info["circles"]["c1"]["readers"]["Reader_A"]["n"] == 4
    assert "位置号对齐" in capsys.readouterr().out


def test_agreement_still_shouts_when_row_identity_is_needed(monkeypatch):
    """有排除旗标 / 子集时行标识是真身份：缺了必须报错，不许拿位置号顶替。"""
    monkeypatch.setattr(ra.cfg, "AGREEMENT_ID_COL", "files", raising=False)
    monkeypatch.setattr(ra.cfg, "CLIN_ID_COL", "Patient_ID", raising=False)
    monkeypatch.setattr(ra.cfg, "AGREEMENT_CATEGORY_ORDER", ["D", "W"], raising=False)

    with pytest.raises(ValueError, match="id column"):
        ra.run_reader_agreement(
            _agree_clin(),
            circles=[{
                "name": "c1", "gold_col": "Pathology", "reader_cols": ["Reader_A"],
                "exclude_flag_col": "exclude_c1",
            }],
            n_boot=0,
            load_exclusion=False,
        )
