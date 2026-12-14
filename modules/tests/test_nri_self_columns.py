"""NRI/IDI 自选列：被 SKIP 掉的对照列也要能进 ROC / NRI·IDI / DCA（2026-12-14）。

现场：yt_RDL_DD 把 Reader_without_nomo / Reader_with_nomo 写进 SKIP_CLIN_FEATURES
（不进模型），又在 FORCE_CLIN_FOR_ROC / DCA_CURVES / NRI_MODEL_* 里点名 → 运行时
`NRI_OLD: unknown feature/token 'Reader_without_nomo'`（列不在建模帧里）。

修法：load_data 把「建模帧丢掉的、配置点名的列」按行对齐挂到每层 `layer.pre_skip_clin`；
ROC 取向量、DCA 曲线、NRI/IDI 设计矩阵都从那里补。
"""
from __future__ import annotations

import inspect

import numpy as np
import pandas as pd
import pytest

from modules import pipeline_core as pc
from modules import pipeline_phases as pp
from modules.stats import data_io as dio
from modules.stats.data_io import DataLayer

N = 6
READER = [0.0, 0.0, 1.0, 1.0, 0.0, 1.0]


def _layer(pre: pd.DataFrame | None = None, n: int = N) -> DataLayer:
    return DataLayer(
        rad=pd.DataFrame({"Name": [f"p{i}" for i in range(n)]}),
        clin=pd.DataFrame({"Age": np.arange(n, dtype=float)}),
        group=pd.Series(["A"] * n),
        label=np.array([0, 1, 0, 1, 0, 1]),
        pre_skip_clin=pre,
    )


def _pre(reader=READER, n: int = N) -> pd.DataFrame:
    return pd.DataFrame({"Reader_x": np.asarray(reader, dtype=float)[:n]})


def test_collect_cox_frame_columns_keeps_self_chosen_columns(monkeypatch):
    for key, val in (
        ("FORCE_CLIN_FOR_ROC", ["Reader_with_nomo"]),
        ("DCA_CURVES", ["Reader_without_nomo", "Clinical"]),
        ("NRI_MODEL_OLD", ["Reader_without_nomo"]),
        ("NRI_MODEL_NEW", ["Reader_with_nomo"]),
        ("READER_COMPARE_COL", "Reader_1"),
        ("AGREEMENT_GOLD_COL", ""),
        ("AGREEMENT_CIRCLES", []),
    ):
        monkeypatch.setattr(dio.cfg, key, val, raising=False)
    cols = dio.collect_cox_frame_columns()
    for c in ("Reader_with_nomo", "Reader_without_nomo", "Clinical", "Reader_1"):
        assert c in cols


def test_pre_skip_extra_frame_keeps_only_the_dropped_columns():
    cox = pd.DataFrame({"Age": [1, 2], "Reader_x": [0, 1], "Gold": ["a", "b"]})
    model = pd.DataFrame({"Age": [1, 2]})
    extra = dio.pre_skip_extra_frame(cox, model)
    assert list(extra.columns) == ["Reader_x", "Gold"]
    assert len(extra) == len(model)
    assert dio.pre_skip_extra_frame(model, model).empty
    assert dio.pre_skip_extra_frame(None, model).empty


def test_analysis_extras_honour_the_manual_text_encode(monkeypatch):
    """被 SKIP 掉的自选列：主表编码走内置英文字典、TEXT_ENCODE 只作用于模态块，
    所以在 pre_skip 这一份上按手写映射补一次（只用手写码；缺编码的取值 → NaN，不猜）。"""
    frame = pd.DataFrame({
        "Reader_x": ["Well-differentiated", "Dedifferentiated", "dedifferentiated"],
        "Age": [50, 60, 70],
    })
    monkeypatch.setattr(
        dio.cfg, "TEXT_ENCODE",
        {"Reader_x": {"Well-differentiated": 0.0, "Dedifferentiated": 1.0}},
        raising=False,
    )

    out = dio.encode_analysis_extras(frame)

    assert list(out["Reader_x"])[:2] == [0.0, 1.0]
    assert pd.isna(out["Reader_x"].iloc[2])       # 'dedifferentiated' 没给编码 → NaN
    assert list(out["Age"]) == [50, 60, 70]       # 数值列不动


def test_analysis_extras_ignore_columns_outside_the_frame(monkeypatch):
    frame = pd.DataFrame({"Reader_x": ["D", "W"]})
    monkeypatch.setattr(
        dio.cfg, "TEXT_ENCODE", {"Gender": {"Female": 0.0, "Male": 1.0}}, raising=False,
    )
    out = dio.encode_analysis_extras(frame)
    assert list(out["Reader_x"]) == ["D", "W"]


def test_analysis_clin_merges_pre_skip_columns():
    merged = pp._analysis_clin(_layer(_pre()))
    assert {"Age", "Reader_x"} <= set(merged.columns)
    assert len(merged) == N
    # 建模帧已有同名列时以建模帧为准，不覆盖
    merged2 = pp._analysis_clin(_layer(pd.DataFrame({"Age": np.zeros(N)})))
    assert list(merged2["Age"]) == list(np.arange(N, dtype=float))
    # 没有 pre_skip_clin 时原样返回
    assert pp._analysis_clin(_layer(None)) is not None


def test_slice_layer_carries_pre_skip_columns():
    sub = dio.slice_layer(_layer(_pre()), [True, False, True, False, True, False])
    assert list(sub.pre_skip_clin["Reader_x"]) == [0.0, 1.0, 0.0]


def test_resolve_model_frame_accepts_self_chosen_numeric_column():
    design = pc.resolve_model_frame(
        ["Reader_x"], pp._analysis_clin(_layer(_pre())), ["Age"], None,
        side_name="NRI_OLD",
    )
    assert list(design.columns) == ["Reader_x"]
    assert list(design["Reader_x"]) == READER


def test_resolve_model_frame_shouts_on_a_text_column():
    frame = pd.DataFrame({"Reader_x": ["Dedifferentiated", "Well-differentiated"] * 3})
    with pytest.raises(ValueError, match="取不到数值"):
        pc.resolve_model_frame(["Reader_x"], frame, [], None, side_name="NRI_OLD")


def test_roc_vectors_fall_back_to_pre_skip_columns():
    got = pc._vectors_for_roc_names(_layer(_pre()), ["Reader_x", "Age"])
    assert set(got) == {"Reader_x", "Age"}
    assert list(got["Reader_x"]) == READER


def test_agreement_needed_columns_drops_the_id_column(monkeypatch):
    monkeypatch.setattr(pp.cfg, "AGREEMENT_GOLD_COL", "Reader_without_nomo", raising=False)
    monkeypatch.setattr(pp.cfg, "AGREEMENT_ID_COL", "files", raising=False)
    monkeypatch.setattr(
        pp.cfg, "AGREEMENT_CIRCLES",
        [{"name": "c1", "reader_cols": ["Reader_with_nomo"]}], raising=False,
    )
    assert pp._agreement_needed_columns() == {"Reader_without_nomo", "Reader_with_nomo"}


def test_nri_and_dca_read_from_the_analysis_frame():
    src = inspect.getsource(pp)
    assert "frame_clin = _analysis_clin(nri_layer if use_test else data.train)" in src
    assert "add_dca(ml_dca, _analysis_clin(sub))" in src
    assert "add_dca(ml_dca, _analysis_clin(layer))" in src
    assert "_add_reader_to_dca(ml_dca, _analysis_clin(layer))" in src
    assert "_add_reader_to_dca(ml_tr_dca, _analysis_clin(data.train))" in src
