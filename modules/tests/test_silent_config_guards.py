"""静默配置守卫：亚组列只在 OUTCOME_OVERRIDES 生效，读者一致性列可回退 cox_clin。"""
from __future__ import annotations

import pandas as pd

from modules import config as cfg
from modules.pipeline_phases import _agreement_needed_columns, _restore_agreement_frame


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


def test_agreement_needed_columns_includes_gold_id_and_readers(monkeypatch):
    circles = [{"name": "A_vs_gold", "reader_cols": ["Reader_A", "Reader_B"]}]
    monkeypatch.setattr(cfg, "AGREEMENT_GOLD_COL", "Pathology", raising=False)
    monkeypatch.setattr(cfg, "AGREEMENT_ID_COL", "CaseID", raising=False)
    monkeypatch.setattr(cfg, "AGREEMENT_CIRCLES", circles, raising=False)

    needed = _agreement_needed_columns()

    assert {"Pathology", "CaseID", "Reader_A", "Reader_B"} <= needed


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
