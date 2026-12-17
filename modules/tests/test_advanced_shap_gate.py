"""DO_SHAP 脱离 DO_ADVANCED 的门控（2026-12-17 修）。

控制台把 SHAP 开关移到「组学 / LASSO」标题行后，DO_ADVANCED=False 不得再连坐 SHAP：
勾了 SHAP 就该出图；DAG / 中介仍只认 DO_ADVANCED。
"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd


def _ctx(monkeypatch):
    from modules import pipeline_phases as pp

    calls = {}

    def _build(clin, label, radscore=None, clin_score=None):
        return pd.DataFrame({"Group": np.asarray(label, dtype=float)})

    def _run(*a, **k):
        calls["run"] = k
        return {"shap": {"method": "stub"}}

    monkeypatch.setattr(
        pp, "advanced_stats",
        SimpleNamespace(build_analysis_frame=_build, run_advanced_stats=_run),
        raising=False,
    )
    monkeypatch.setattr(
        pp, "radiomics",
        SimpleNamespace(score_map=lambda res: {"RadScore": np.array([0.1, 0.2])}),
        raising=False,
    )

    data = SimpleNamespace(train=SimpleNamespace(
        clin=pd.DataFrame({"Age": [1.0, 2.0]}),
        rad=pd.DataFrame({"h0_a_AAAA": [0.1, 0.2]}),
        label=np.array([0.0, 1.0]),
    ))
    res_train = {
        "clin": SimpleNamespace(model=None, candidates=[]),
        "rad": SimpleNamespace(groups=[], features=None),
    }
    ctx = SimpleNamespace(
        data=data, res_train=res_train, train_clin_feat=[],
        run_status=SimpleNamespace(warn=lambda *a, **k: None),
        advanced_info=None,
    )
    return pp, ctx, calls


def test_shap_runs_when_do_advanced_off(monkeypatch):
    from modules import config as cfg

    monkeypatch.setattr(cfg, "DO_ADVANCED", False, raising=False)
    monkeypatch.setattr(cfg, "DO_SHAP", True, raising=False)
    pp, ctx, calls = _ctx(monkeypatch)
    info = pp.phase_advanced(ctx)
    assert "run" in calls
    assert info == {"shap": {"method": "stub"}}


def test_phase_skips_when_both_off(monkeypatch):
    from modules import config as cfg

    monkeypatch.setattr(cfg, "DO_ADVANCED", False, raising=False)
    monkeypatch.setattr(cfg, "DO_SHAP", False, raising=False)
    pp, ctx, calls = _ctx(monkeypatch)
    assert pp.phase_advanced(ctx) is None
    assert "run" not in calls

