"""流程步骤层（20261210b 拆分批 1：从 run_pipeline 抽出的独立步骤）。

内容
----
- ``PipelineContext``：一次 ``run_pipeline``（单个 outcome / pair）的可变上下文。
- ``phase_*``：一个统计步骤一个函数，按 run_pipeline 的调用顺序排列。
- 本批抽出：误分类（G）、结局面板（M）、控制台汇总（N）、HTML 收尾（Q）。

约定
----
- 单向依赖：``modules.pipeline`` → ``modules.pipeline_phases`` → ``modules.pipeline_core``。
- 读 ``cfg`` 一律在函数调用时发生；不在 import 时读。
- ``print`` 顺序与 ``run_status.guard`` 的 key 名是对外行为的一部分，勿改。
- phase 只写 ``ctx`` 与 ``cfg.OUT_DIR``；不返回结果、不解析 CLI。
运行: 由 modules.pipeline 导入，不单独执行。
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import numpy as np

from modules import config as cfg
from modules.pipeline_core import (
    RunStatus,
    _vectors_for_roc_names,
    group_label_map,
)
from modules.stats import data_io
from modules.stats import radiomics
from modules.stats.false_class import (
    compute_false_class,
    print_false_classification,
    save_false_classification_xlsx,
)
from modules.stats.report import generate_results_html
from modules.stats.val_mode import val_mode_label


@dataclass
class PipelineContext:
    """一次 run_pipeline（单个 outcome / pair）的可变上下文。

    由编排器建立；phase 只读入参与写回字段，不持有跨次的模块级状态。
    """

    input_file: str
    data: Any
    res_all: Dict[str, Any]
    res_train: Dict[str, Any]
    res_test: Optional[Dict[str, Any]]
    external_layers: List[Any]
    external_results: List[dict]
    subgroup_results: List[Any]
    val_mode: str
    run_status: RunStatus
    train_clin_feat: List[str]
    roc_clin_feats: List[str]
    combined_info: Optional[Dict[str, Any]] = None
    corr_ref_tables: Optional[Dict[str, Any]] = None
    corr_egfr_df: Any = None
    corr_group_df: Any = None
    advanced_info: Optional[Dict[str, Any]] = None
    agreement_info: Any = None
    assoc_info: Any = None


def phase_false_classification(ctx: PipelineContext) -> None:
    """误分类分析（DO_FALSE_CLASS）：控制台打印 + false_classification.xlsx。

    输入: ctx.data / ctx.res_all / ctx.train_clin_feat / ctx.run_status
    开关: cfg.DO_FALSE_CLASS、cfg.FORCE_CLIN_FOR_ROC
    落盘: data_io.false_classification_xlsx_path()
    账本: guard "false_classification"
    输出: 无（不写回 ctx）
    """
    data = ctx.data
    res_all = ctx.res_all
    run_status = ctx.run_status
    train_clin_feat = ctx.train_clin_feat
    if getattr(cfg, "DO_FALSE_CLASS", True):
        with run_status.guard("false_classification"):
            fc_details: Dict = {}
            fc_predictors: Dict[str, np.ndarray] = {}
            for _sname, _svec in radiomics.score_map(res_all["rad"]).items():
                fc_predictors[str(_sname)] = np.asarray(_svec, dtype=float)
            roc_names = list(train_clin_feat) + list(
                getattr(cfg, "FORCE_CLIN_FOR_ROC", []) or []
            )
            for nm, vec in _vectors_for_roc_names(data.all, roc_names).items():
                if nm not in fc_predictors:
                    fc_predictors[nm] = vec
            for nm, val in fc_predictors.items():
                keep = np.isfinite(val)
                if keep.sum() < 2 or len(np.unique(data.all.label[keep])) < 2:
                    continue
                model_name = str(nm).replace(" ", "")
                sample_labels = (
                    [data.all.sample_labels[i] for i in np.where(keep)[0]]
                    if data.all.sample_labels is not None else None
                )
                detail, _summary = compute_false_class(
                    val[keep], data.all.label[keep], labels=sample_labels,
                    dataset_label="all", model_name=model_name,
                )
                fc_details[model_name] = detail
            train_ids = set(str(x) for x in (data.train.sample_labels or []))
            test_ids = (
                set(str(x) for x in (data.test.sample_labels or []))
                if data.test else set()
            )
            split_by_id = {}
            for sid in (data.all.sample_labels or []):
                s = str(sid)
                if s in train_ids:
                    split_by_id[s] = "train"
                elif s in test_ids:
                    split_by_id[s] = "test"
                else:
                    split_by_id[s] = ""
            # 控制台打印 + 写入本次结果夹的 xlsx（单 sheet，无其他表）
            gmap = group_label_map(data.all)
            print_false_classification(
                fc_details, split_by_id=split_by_id, group_labels=gmap,
            )
            save_false_classification_xlsx(
                fc_details,
                data_io.false_classification_xlsx_path(),
                split_by_id=split_by_id, group_labels=gmap,
            )


def phase_figure_panels(ctx: PipelineContext) -> None:
    """结局面板拼图（DO_FIGURE_PANELS）：在 HTML 之前生成 panel_*.png。

    输入: ctx.run_status（失败只记账）
    开关: cfg.DO_FIGURE_PANELS、cfg.OUT_DIR
    落盘: modules.stats.figure_panels.build_outcome_panels(cfg.OUT_DIR)
    账本: warn "figure_panels"
    输出: 无
    """
    run_status = ctx.run_status
    if bool(getattr(cfg, "DO_FIGURE_PANELS", True)):
        try:
            from modules.stats.figure_panels import build_outcome_panels
            build_outcome_panels(cfg.OUT_DIR)
        except Exception as e:
            run_status.warn("figure_panels", e)


def phase_summary(ctx: PipelineContext) -> None:
    """控制台汇总横幅：N / 特征数 / VAL_MODE / 输出目录。

    输入: ctx.data / ctx.res_all / ctx.res_train / ctx.res_test /
          ctx.external_results / ctx.roc_clin_feats / ctx.val_mode / ctx.run_status
    开关: cfg.ROC_MV_P_THRESHOLD、cfg.OUT_DIR
    落盘: 无
    账本: 无
    输出: 无
    """
    data = ctx.data
    res_all = ctx.res_all
    res_train = ctx.res_train
    res_test = ctx.res_test
    external_results = ctx.external_results
    roc_clin_feats = ctx.roc_clin_feats
    val_mode = ctx.val_mode
    run_status = ctx.run_status
    print("\n" + "=" * 70)
    print(f"PIPELINE {run_status.status}")
    gmap = group_label_map(data.all)
    n1 = int((data.all.label == 1).sum())
    n0 = int((data.all.label == 0).sum())
    print(f"  All:  N={len(data.all.label)} ({gmap.get(1,'1')}={n1}, {gmap.get(0,'0')}={n0})")
    print(f"  Train: N={len(data.train.label)}")
    if res_test is not None and len(data.test.label) > 0:
        print(f"  Internal test: N={len(data.test.label)}")
    if external_results:
        print(f"  External tests: {', '.join(str(e.get('display') or e.get('level') or e.get('name') or 'ext') for e in external_results)}")
    print(f"  All: Table1 only (RadScore on all via train formula: "
          f"{'yes' if radiomics.score_map(res_all['rad']) else 'no'})")
    print(f"  Rad features — Train: {len(radiomics.selected_feature_names(res_train['rad']))}")
    print(f"  Clinical features — Train: {len(res_train['clin'].features)} "
          f"(ROC clin mv p<{getattr(cfg, 'ROC_MV_P_THRESHOLD', 0.05)}: {roc_clin_feats})")
    print(f"  VAL_MODE={val_mode}  ({val_mode_label(val_mode)})")
    print(f"  Output: {os.path.abspath(cfg.OUT_DIR)}/")
    print("=" * 70 + "\n")


def phase_emit_results(ctx: PipelineContext) -> None:
    """收尾：写 Results<outcome>.html。

    输入: 全部 ctx 字段（data / res_* / external / corr / combined / advanced /
          agreement / assoc / run_status）
    开关: cfg.SEED、cfg.TRAIN_RATIO、cfg.OUT_DIR
    落盘: modules.stats.report.generate_results_html 负责
    账本: 用 ctx.run_status.as_dict() 渲染 banner
    输出: 无
    """
    data = ctx.data
    res_all = ctx.res_all
    res_train = ctx.res_train
    res_test = ctx.res_test
    corr_egfr_df = ctx.corr_egfr_df
    corr_group_df = ctx.corr_group_df
    corr_ref_tables = ctx.corr_ref_tables
    combined_info = ctx.combined_info
    external_results = ctx.external_results
    advanced_info = ctx.advanced_info
    subgroup_results = ctx.subgroup_results
    run_status = ctx.run_status
    assoc_info = ctx.assoc_info
    agreement_info = ctx.agreement_info
    generate_results_html(
        data, res_all=res_all, res_train=res_train, res_test=res_test,
        corr_egfr_df=corr_egfr_df, corr_group_df=corr_group_df,
        corr_ref_tables=corr_ref_tables,
        seed=cfg.SEED, train_ratio=cfg.TRAIN_RATIO, out_dir=cfg.OUT_DIR,
        combined_info=combined_info, external_results=external_results,
        advanced_info=advanced_info,
        subgroup_results=subgroup_results,
        run_status=run_status.as_dict(),
        assoc_info=assoc_info,
        agreement_info=agreement_info,
    )
