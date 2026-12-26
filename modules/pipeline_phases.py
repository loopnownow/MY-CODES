"""流程步骤层：从 run_pipeline 抽出的独立步骤。

内容
----
- ``PipelineContext``：一次 ``run_pipeline``（单个 outcome / pair）的可变上下文。
- ``phase_*``：一个统计步骤一个函数，按 run_pipeline 的调用顺序排列。
- 覆盖：装载 / RadScore / 误分类 / 联合模型（列线图、验证循环、NRI·IDI）/ 相关 /
  生存 / advanced / 拼板 / 汇总 / 读者一致性 / 关联 / HTML 收尾。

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
from functools import partial
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
import statsmodels.api as sm

from modules import config as cfg
from modules.config.blocks import combined_block_names, combined_mode
from modules.pipeline_core import (
    RunStatus,
    _external_val_mode,
    _nri_slug,
    _score_payload,
    _spec_to_prob,
    _subgroup_eval_mode,
    _subgroup_val_mode,
    _validation_radscore,
    nri_old_arms,
    nri_new_label,
    nri_pair_new_specs,
    resolve_model_frame,
    _maybe_td_rocs,
    _parse_pairwise,
    _apply_train_radscore,
    _resolve_external_specs,
    _vectors_for_roc_names,
    group_label_map,
    run_analysis,
)
from modules.stats import data_io
from modules.stats.models import build_nomogram
from modules.stats.nri_cir import (
    chord_sector_labels,
    cir_plot,
    idi_from_probs,
    nri,
    nri_from_probs,
    plot_idi,
)
from modules.stats import radiomics
from modules.stats.false_class import (
    append_external_false_class_sheet,
    build_external_false_class_block,
    compute_false_class,
    print_false_classification,
    save_false_classification_xlsx,
)
from modules.stats import advanced as advanced_stats
from modules.stats.curves_calibration import plot_calibration
from modules.stats.curves_dca import plot_dca
from modules.stats.curves_roc import plot_roc
from modules.stats.curves_survival import plot_survival_bundle
from modules.stats.correlation import (
    check_correlation,
    clear_selected_heatmap,
    expand_corr_predictors,
    expand_heatmap_columns,
    group_row_mask,
    heatmap_wanted,
    run_correlation,
    select_heatmap_frames,
    take_group_rows,
    take_group_values,
)
from modules.stats.report import generate_results_html
from modules.stats.val_mode import (
    refit_clinical_prob,
    refit_combined_prob,
    val_mode_label,
)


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
    radscore_all: Any = None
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


def phase_false_classification_external(ctx: PipelineContext) -> None:
    """外验逐例错分（FALSE_CLASS_EXTERNAL）：给当次 false_classification.xlsx 追加一块。

    输入: ctx.external_results（_eval_external_layers 存下的 rec["false_class_ext"]）
    开关: cfg.DO_FALSE_CLASS 且 cfg.FALSE_CLASS_EXTERNAL
    落盘: data_io.false_classification_xlsx_path() 的 false_classification_ext 工作表
          （只增不减：开发队列 false_classification 与排除名单 exc 原样保留）
    账本: guard "false_classification_ext"
    输出: 无（不写回 ctx）
    """
    if not bool(getattr(cfg, "DO_FALSE_CLASS", True)):
        return
    if not bool(getattr(cfg, "FALSE_CLASS_EXTERNAL", False)):
        return
    blocks = []
    for row in list(ctx.external_results or []):
        rec = (row.get("splits") or {}).get("ext") or {}
        blk = rec.get("false_class_ext")
        if blk is not None and len(blk):
            blocks.append(blk)
    if not blocks:
        print("  false_classification_ext: 无外验块 — skip")
        return
    with ctx.run_status.guard("false_classification_ext"):
        append_external_false_class_sheet(
            data_io.false_classification_xlsx_path(), blocks,
        )


def phase_figure_panels(ctx: PipelineContext) -> None:
    """结局面板拼图（DO_FIGURE_PANELS）：在 HTML 之前生成 panel_*.png。

    输入: ctx.external_results / ctx.run_status（失败只记账）
    开关: cfg.DO_FIGURE_PANELS、cfg.OUT_DIR
    落盘: modules.stats.figure_panels.build_outcome_panels(cfg.OUT_DIR)
          （有外验时其 ROC / DCA / calibration 合图走 figure_panels_ext）
    账本: warn "figure_panels"
    输出: 无
    """
    run_status = ctx.run_status
    if bool(getattr(cfg, "DO_FIGURE_PANELS", True)):
        try:
            from modules.stats.figure_panels import build_outcome_panels
            build_outcome_panels(cfg.OUT_DIR, external_results=ctx.external_results)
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
        external_layers=ctx.external_layers,
        advanced_info=advanced_info,
        subgroup_results=subgroup_results,
        run_status=run_status.as_dict(),
        assoc_info=assoc_info,
        agreement_info=agreement_info,
    )

def phase_apply_radscore_all(ctx: PipelineContext) -> None:
    """ALL 层用 TRAIN 公式打 RadScore，并出 table2_all。

    输入: ctx.data / ctx.res_all / ctx.res_train / ctx.run_status
    开关: 无（RAD 公式来自 train 结果）
    落盘: run_analysis 内部负责
    账本: guard "table2_all"
    输出: 原地写 ctx.res_all["rad"]
    """
    data = ctx.data
    res_all = ctx.res_all
    res_train = ctx.res_train
    run_status = ctx.run_status
    rad_all_applied = _apply_train_radscore(data.all, res_train)
    res_all["rad"] = rad_all_applied
    if data.all.rad is not None and not data.all.rad.empty:
        with run_status.guard("table2_all"):
            rad_tr = res_train["rad"]
            method = str(getattr(rad_tr, "method", "") or "lasso")
            if list(getattr(rad_tr, "groups", None) or []):
                res_all["rad"].table2 = radiomics.grouped_table2(
                    rad_tr,
                    data.all.rad.drop(columns=["Name"], errors="ignore"),
                    data.all.label, group=data.all.group,
                )
                t2_all = res_all["rad"].table2
                print(f"  All Table2 (rad, category): {0 if t2_all is None else len(t2_all)} rows")
                keep = []
            elif method == "logistic":
                keep = list((getattr(rad_tr, "preprocess", None) or {}).get("keep_cols") or [])
                pre = getattr(rad_tr, "preprocess", None)
            else:
                # LASSO: Table 2 on selected features (locked from train)
                keep = list(rad_tr.features or [])
                pre = None
            if keep:
                t2_all = radiomics.build_rad_table2(
                    data.all.rad.drop(columns=["Name"], errors="ignore"),
                    data.all.label, group=data.all.group,
                    keep_cols=keep,
                    preprocess=pre,
                )
                res_all["rad"].table2 = t2_all
                tag = "LASSO-selected" if method != "logistic" else "pool"
                print(f"  All Table2 (rad, {tag}): {0 if t2_all is None else len(t2_all)} rows")
    ctx.res_all = res_all


def phase_load_test(ctx: PipelineContext) -> Optional[dict]:
    """内部 hold-out TEST 层装载与打分（可能为空：外验接管时）。

    输入: ctx.data / ctx.res_train / ctx.train_clin_feat / ctx.val_mode / ctx.run_status
    开关: 无
    落盘: run_analysis 内部负责
    账本: guard "table2_test"
    输出: 返回 res_test 并写回 ctx.res_test
    """
    data = ctx.data
    res_train = ctx.res_train
    train_clin_feat = ctx.train_clin_feat
    val_mode = ctx.val_mode
    run_status = ctx.run_status
    res_test = None
    if data.test is not None and len(getattr(data.test, "label", [])) > 0:
        print("\n" + "━" * 70)
        print(f"LAYER: TEST (internal) — features locked to TRAIN  [{val_mode}]")
        print("━" * 70)
        rad_test_formula = _apply_train_radscore(data.test, res_train)
        if radiomics.score_map(rad_test_formula):
            nfeat = len(radiomics.selected_feature_names(rad_test_formula))
            print(f"  Test RadScore from {nfeat} train features")
        res_test = run_analysis(
            data.test, "test",
            rad_override=rad_test_formula,
            fixed_clin_features=train_clin_feat,
            skip_roc=True,
        )
        res_test["rad"] = rad_test_formula
        if data.test is not None and data.test.rad is not None and not data.test.rad.empty:
            with run_status.guard("table2_test"):
                rad_tr = res_train["rad"]
                method = str(getattr(rad_tr, "method", "") or "lasso")
                if list(getattr(rad_tr, "groups", None) or []):
                    t2_te = radiomics.grouped_table2(
                        rad_tr,
                        data.test.rad.drop(columns=["Name"], errors="ignore"),
                        data.test.label, group=data.test.group,
                    )
                    rad_test_formula.table2 = t2_te
                    res_test["rad"].table2 = t2_te
                    print(f"  Test Table2 (rad, category): {0 if t2_te is None else len(t2_te)} rows")
                    keep = []
                elif method == "logistic":
                    keep = list((getattr(rad_tr, "preprocess", None) or {}).get("keep_cols") or [])
                    pre = getattr(rad_tr, "preprocess", None)
                else:
                    keep = list(rad_tr.features or [])
                    pre = None
                if keep:
                    t2_te = radiomics.build_rad_table2(
                        data.test.rad.drop(columns=["Name"], errors="ignore"),
                        data.test.label, group=data.test.group,
                        keep_cols=keep,
                        preprocess=pre,
                    )
                    rad_test_formula.table2 = t2_te
                    res_test["rad"].table2 = t2_te
                    tag = "LASSO-selected" if method != "logistic" else "pool"
                    print(f"  Test Table2 (rad, {tag}): {0 if t2_te is None else len(t2_te)} rows")
    else:
        print("\n  (no internal test split)")
    ctx.res_test = res_test
    return res_test


def phase_load_external(ctx: PipelineContext) -> list:
    """EXTERNAL 层装载（可有多份）。

    输入: ctx.input_file / ctx.run_status
    开关: cfg.EXTERNAL_TESTS 等（经 _resolve_external_specs）
    落盘: 无
    账本: guard "external_load"
    输出: 返回 external_layers 并写回 ctx.external_layers
    """
    input_file = ctx.input_file
    run_status = ctx.run_status
    external_layers = []
    input_file = input_file or cfg.INPUT
    for spec in _resolve_external_specs(input_file):
        name = str(spec.get("name", "ext"))
        cs = spec.get("clin_sheet")
        rs = spec.get("rad_sheet")
        ext_file = spec.get("file") or input_file
        if not cs or not rs:
            run_status.warn(
                "external_load",
                f"EXTERNAL_TESTS[{name}] missing clin_sheet/rad_sheet",
                critical=True,
            )
            continue
        with run_status.guard("external_load"):
            print(f"  load external [{name}]  file={ext_file}  clin={cs}  rad={rs}")
            ext_layer = data_io.load_external_layer(
                ext_file, clin_sheet=cs, rad_sheet=rs, name=name,
                rad_id_col=str(spec.get("rad_id_col") or "").strip(),
                block_sheets=(spec.get("sheets") or None),
            )
            external_layers.append({"name": name, "data": ext_layer})
    ctx.external_layers = external_layers
    return external_layers

def phase_correlation(ctx: PipelineContext) -> Any:
    """COMBINED CORRELATION：热图 + corr predictors/refs 表。

    输入: ctx.data / ctx.res_all / ctx.res_train / ctx.train_clin_feat / ctx.combined_info
    开关: cfg.DO_CORR / DO_HEATMAP / CORR_GROUP / HEATMAP_COLS / CORR_PREDICTORS / CORR_REFS
    落盘: run_correlation 等内部负责
    账本: 无
    输出: 返回 radscore_all；写回 ctx.radscore_all 与 ctx.corr_* 三件
    """
    data = ctx.data
    res_all = ctx.res_all
    res_train = ctx.res_train
    train_clin_feat = ctx.train_clin_feat
    combined_info = ctx.combined_info
    print("\n" + "━" * 70)
    print("LAYER: COMBINED CORRELATION")
    print("━" * 70)

    do_corr = bool(getattr(cfg, "DO_CORR", True))
    do_heatmap = bool(getattr(cfg, "DO_HEATMAP", True))
    if not do_corr:
        print("  DO_CORR=False — skip correlation tables.")
    corr_group = str(getattr(cfg, "CORR_GROUP", "") or "").strip()
    corr_mask = None
    try:
        corr_mask = group_row_mask(data.all.group, corr_group, len(data.all.clin))
    except ValueError as exc:
        print(f"  ⚠ {exc} — 相关分析改用全部样本")
        corr_group = ""
        corr_mask = None
    if corr_group and corr_mask is not None:
        print(f"  Corr group: {corr_group} (N={int(corr_mask.sum())})")
    else:
        print("  Corr group: 全部")
    clin_hm = take_group_rows(data.all.clin, corr_mask)
    rad_hm = take_group_rows(data.all.rad, corr_mask)
    label_hm = data.all.label if corr_mask is None else np.asarray(data.all.label)[corr_mask]

    # Score extras (RadScore / Clinical / Combined) shared by heatmap + corr tables.
    score_names = list(radiomics.score_map(res_train["rad"]))
    rad_selected_names = radiomics.selected_feature_names(res_train["rad"])
    extra_pred = {}
    for _sname, _svec in radiomics.score_map(res_all["rad"]).items():
        got = take_group_values(_svec, corr_mask)
        if corr_mask is not None and got is None:
            print(f"  ⚠ {_sname} 行数与组别筛选不一致，相关表未按组别截断这一列")
            got = _svec
        if got is not None:
            extra_pred[str(_sname)] = got
    radscore_all = extra_pred.get("RadScore")
    if combined_info is not None:
        if combined_info.get("clin_score_all") is not None:
            clin_score = take_group_values(combined_info["clin_score_all"], corr_mask)
            if clin_score is None and corr_mask is not None:
                print("  ⚠ Clinical 分数行数与组别筛选不一致，相关表未按组别截断这一列")
                clin_score = combined_info["clin_score_all"]
            extra_pred["Clinical"] = clin_score
        if combined_info.get("comb_score_all") is not None:
            comb_score = take_group_values(combined_info["comb_score_all"], corr_mask)
            if comb_score is None and corr_mask is not None:
                print("  ⚠ Combined 分数行数与组别筛选不一致，相关表未按组别截断这一列")
                comb_score = combined_info["comb_score_all"]
            extra_pred["Combined"] = comb_score

    # Inject score columns into heatmap clinical frame so HEATMAP_COLS tokens resolve.
    if extra_pred and clin_hm is not None:
        clin_hm = clin_hm.copy()
        n_hm = len(clin_hm)
        for _ek, _ev in extra_pred.items():
            if _ev is None:
                continue
            _arr = np.asarray(_ev)
            if len(_arr) == n_hm:
                clin_hm[_ek] = _arr

    # 热图只读 HEATMAP_COLS。Clinical / RadScore = 评分 + 入选成分。空名单不画。
    drew_heatmap = False
    if do_heatmap:
        heatmap_raw = heatmap_wanted(getattr(cfg, "HEATMAP_COLS", None))
        clin_have = set() if clin_hm is None else set(clin_hm.columns)
        rad_have = set() if rad_hm is None else set(rad_hm.columns)
        clin_screened = [c for c in train_clin_feat if c in clin_have]
        rad_screened = [c for c in rad_selected_names if c in rad_have]
        heatmap_names, heatmap_empty = expand_heatmap_columns(
            heatmap_raw, clin_screened, rad_screened, score_names=score_names,
            keep_score=False,
        )
        for name in heatmap_empty:
            print(f"  ⚠ HEATMAP_COLS {name!r} 没有筛选后的列，已跳过")
        if not heatmap_names:
            if heatmap_raw:
                print("  HEATMAP_COLS 展开后没有可画的列 — skip heatmap.")
            else:
                print("  HEATMAP_COLS 为空 — skip heatmap.")
        else:
            rad_sel, clin_sel, heatmap_missing = select_heatmap_frames(
                heatmap_names, clin_hm, rad_hm, label_hm,
            )
            for name in heatmap_missing:
                print(f"  ⚠ HEATMAP_COLS {name!r} 不在临床列或组学列里，已跳过")
            print(
                "  Heatmap columns: "
                f"clin={list(clin_sel.columns)} rad={list(rad_sel.columns)}"
            )
            if clin_sel.shape[1] + rad_sel.shape[1] == 0:
                print("  Heatmap has no columns — skip.")
            else:
                run_correlation(rad_df=rad_sel, clin_df=clin_sel, dataset_label="selected")
                drew_heatmap = True
    else:
        print("  DO_HEATMAP=False — skip heatmap.")
    if not drew_heatmap:
        clear_selected_heatmap()

    # 相关表：CORR_REFS × CORR_PREDICTORS（只出表，不出图）。空名单 = 不出参考表。
    corr_predictors = list(getattr(cfg, "CORR_PREDICTORS",
                                    ["RadScore", "Clinical", "Combined"]))
    corr_predictors = expand_corr_predictors(
        corr_predictors,
        rad_selected=rad_selected_names,
        clin_selected=list(train_clin_feat or []),
        score_names=score_names,
    )
    corr_refs = [str(x).strip() for x in (getattr(cfg, "CORR_REFS", None) or []) if str(x).strip()]
    corr_refs = expand_corr_predictors(
        corr_refs,
        rad_selected=rad_selected_names,
        clin_selected=list(train_clin_feat or []),
        score_names=score_names,
    )
    if not do_corr:
        corr_refs = []

    print(f"  Corr predictors: {corr_predictors}")
    if not corr_refs:
        print("  Corr refs: （空）— skip Correlation with reference variables")
    else:
        print(f"  Corr refs (tables only): {corr_refs}")
    corr_ref_tables: dict[str, pd.DataFrame] = {}
    from dataclasses import replace
    corr_layer = data.all if corr_mask is None else replace(
        data.all,
        clin=clin_hm,
        rad=rad_hm if rad_hm is not None else data.all.rad,
        label=label_hm,
    )
    for ref in corr_refs:
        # 列名对齐只在 check_correlation。这里不再单独把 Age 改成 Age/age。
        corr_ref_tables[ref] = check_correlation(
            corr_layer, radscore=radscore_all, ref_col=ref,
            targets=corr_predictors, extra_predictors=extra_pred, seed=cfg.SEED,
        )
    # One-version deprecated aliases (positional: first / second table).
    _corr_values = list(corr_ref_tables.values())
    corr_egfr_df = _corr_values[0] if _corr_values else None
    corr_group_df = _corr_values[1] if len(_corr_values) > 1 else None
    ctx.corr_ref_tables = corr_ref_tables
    ctx.corr_egfr_df = corr_egfr_df
    ctx.corr_group_df = corr_group_df
    ctx.radscore_all = radscore_all
    return radscore_all

def phase_survival(ctx: PipelineContext) -> None:
    """生存分析（DO_SURVIVAL）：KM / Cox / 切点，落盘与账本由下层负责。

    输入: ctx.data / ctx.combined_info / ctx.radscore_all / ctx.res_train /
          ctx.train_clin_feat / ctx.run_status
    开关: cfg.DO_SURVIVAL(+BY_RISK/BY_GROUP) / DO_COX(+MODELS/PIECEWISE/STABILITY) /
          SURVIVAL_* / GROUP_SOURCE_COL
    落盘: plot_survival_bundle 等内部负责
    账本: guard survival_km / km_combined_lp_cut / km_clinical_lp_cut / cox_models
    输出: 无
    """
    data = ctx.data
    combined_info = ctx.combined_info
    radscore_all = ctx.radscore_all
    res_train = ctx.res_train
    train_clin_feat = ctx.train_clin_feat
    run_status = ctx.run_status
    if bool(getattr(cfg, "DO_SURVIVAL", False)):
        with run_status.guard("survival_km"):
            t_all = getattr(data.all, "time", None)
            if t_all is None:
                print("\n  ⚠ Survival skipped: no time vector (check SURVIVAL_TIME_COL)")
            else:
                risk_all = None
                risk_name = "Combined"
                risk_tr = None
                nomo_obj = None if combined_info is None else combined_info.get("nomo")
                if combined_info is not None:
                    if combined_info.get("comb_score_all") is not None:
                        risk_all = np.asarray(combined_info["comb_score_all"], dtype=float)
                        risk_name = "Combined"
                        if nomo_obj is not None and nomo_obj.model is not None:
                            with run_status.guard("km_combined_lp_cut"):
                                Xc = data.train.clin.copy()
                                smap_tr = radiomics.score_map(res_train["rad"])
                                for f in list(nomo_obj.features):
                                    if f in smap_tr:
                                        Xc[f] = np.asarray(smap_tr[f], dtype=float)
                                use = [f for f in nomo_obj.features if f in Xc.columns]
                                Xm = sm.add_constant(
                                    Xc[use].apply(pd.to_numeric, errors="coerce")
                                )
                                cols = [
                                    c for c in nomo_obj.model.params.index if c in Xm.columns
                                ]
                                risk_tr = nomo_obj.model.predict(
                                    Xm[cols], which="linear"
                                ).to_numpy()
                    elif combined_info.get("clin_score_all") is not None:
                        risk_all = np.asarray(combined_info["clin_score_all"], dtype=float)
                        risk_name = "Clinical"
                        if res_train["clin"].model is not None and len(train_clin_feat) > 0:
                            with run_status.guard("km_clinical_lp_cut"):
                                Xtr = sm.add_constant(
                                    data.train.clin[train_clin_feat].apply(
                                        pd.to_numeric, errors="coerce"
                                    )
                                )
                                cols = [
                                    c for c in res_train["clin"].model.params.index
                                    if c in Xtr.columns
                                ]
                                risk_tr = res_train["clin"].model.predict(
                                    Xtr[cols], which="linear"
                                ).to_numpy()
                if risk_all is None and radscore_all is not None:
                    risk_all = np.asarray(radscore_all, dtype=float)
                    risk_name = "RadScore"
                    risk_tr = (
                        np.asarray(res_train["rad"].radscore, dtype=float)
                        if res_train["rad"].radscore is not None else None
                    )
                cut = None
                if risk_tr is not None and np.isfinite(risk_tr).sum() >= 5:
                    cut = float(np.nanmedian(risk_tr))
                do_risk = bool(getattr(cfg, "DO_SURVIVAL_BY_RISK", True))
                time_unit = str(getattr(cfg, "SURVIVAL_TIME_UNIT", "months") or "months")
                event = getattr(data.all, "event", None)
                if event is None:
                    event = data.all.label
                do_group = bool(getattr(cfg, "DO_SURVIVAL_BY_GROUP", False))
                gcol = str(getattr(cfg, "SURVIVAL_GROUP_COL", "") or "").strip()
                group_vec = None
                group_name = gcol or "Group"
                if do_group:
                    if gcol and gcol in getattr(data.all, "clin").columns:
                        group_vec = data.all.clin[gcol]
                    else:
                        base_g = getattr(data, "baseline_group", None)
                        if base_g is not None and len(base_g) == len(np.asarray(t_all)):
                            group_vec = base_g
                            if gcol:
                                group_name = gcol
                        else:
                            group_vec = data.all.group
                    if group_vec is None:
                        print("  ⚠ DO_SURVIVAL_BY_GROUP set but no group vector — skip group KM")
                        do_group = False
                plot_survival_bundle(
                    t_all,
                    event,
                    risk_score=risk_all if do_risk else None,
                    risk_name=risk_name,
                    dataset_label="all",
                    time_unit=time_unit,
                    median_cut=cut,
                    do_cox=bool(getattr(cfg, "DO_COX", False)),
                    group=group_vec,
                    group_name=group_name,
                    do_group=do_group,
                )
                # Declarative multivariable / piecewise / stability Cox (default off)
                if bool(getattr(cfg, "DO_COX_MODELS", False)) or bool(
                    getattr(cfg, "DO_COX_PIECEWISE", False)
                ) or bool(getattr(cfg, "DO_COX_STABILITY", False)):
                    from modules.stats import cox_models as _coxm
                    # Prefer cox_clin (model frame + SKIP cols named by Cox config)
                    clin_cox = getattr(data, "cox_clin", None)
                    if clin_cox is None or len(clin_cox) != len(np.asarray(t_all)):
                        clin_cox = getattr(data, "baseline_clin", None)
                    if clin_cox is None or len(clin_cox) != len(np.asarray(t_all)):
                        clin_cox = data.all.clin
                    clin_cox = clin_cox.copy()
                    # Fallback: attach group labels only if still missing
                    gsrc = str(getattr(cfg, "GROUP_SOURCE_COL", "") or "").strip()
                    if gsrc and gsrc not in clin_cox.columns:
                        base_g = getattr(data, "baseline_group", None)
                        if base_g is not None and len(base_g) == len(clin_cox):
                            clin_cox[gsrc] = pd.Series(base_g).astype(str).to_numpy()
                    if gcol and gcol not in clin_cox.columns:
                        base_g = getattr(data, "baseline_group", None)
                        if base_g is not None and len(base_g) == len(clin_cox):
                            clin_cox[gcol] = pd.Series(base_g).astype(str).to_numpy()
                    with run_status.guard("cox_models"):
                        if bool(getattr(cfg, "DO_COX_MODELS", False)):
                            _coxm.run_cox_models(
                                clin_cox, t_all, event, dataset_label="all",
                            )
                        if bool(getattr(cfg, "DO_COX_PIECEWISE", False)):
                            _coxm.run_piecewise_cox(
                                clin_cox, t_all, event, dataset_label="all",
                            )
                        if bool(getattr(cfg, "DO_COX_STABILITY", False)):
                            _coxm.run_cox_stability(
                                clin_cox, t_all, event, dataset_label="all",
                            )

def phase_advanced(ctx: PipelineContext) -> Optional[Dict[str, Any]]:
    """VIF / DAG / SHAP / 中介（train）。

    输入: ctx.data / ctx.res_train / ctx.train_clin_feat / ctx.run_status
    开关: cfg.DO_ADVANCED（False 时跳过并打印）、cfg.SKIP_CLIN_FEATURES
    落盘: advanced_stats 内部负责
    账本: warn "advanced"
    输出: 返回 advanced_info 并写回 ctx.advanced_info
    """
    data = ctx.data
    res_train = ctx.res_train
    train_clin_feat = ctx.train_clin_feat
    run_status = ctx.run_status
    advanced_info = None
    _do_advanced = bool(getattr(cfg, "DO_ADVANCED", True))
    _do_shap = bool(getattr(cfg, "DO_SHAP", False))
    if not (_do_advanced or _do_shap):
        print("  DO_ADVANCED=False & DO_SHAP=False — skip DAG / SHAP / mediation.")
    else:
        if not _do_advanced:
            print("  DO_ADVANCED=False — DAG / mediation skipped; SHAP follows DO_SHAP.")
        try:
            # ClinicalScore：用 train 最终临床模型在全 train 上预测（对齐长度）
            clin_score_tr_full = None
            if res_train["clin"].model is not None and len(train_clin_feat) > 0:
                try:
                    Xtr = sm.add_constant(
                        data.train.clin[train_clin_feat].apply(pd.to_numeric, errors="coerce")
                    )
                    cols = [c for c in res_train["clin"].model.params.index if c in Xtr.columns]
                    clin_score_tr_full = (
                        res_train["clin"].model.predict(Xtr[cols], which="linear").to_numpy()
                    )
                except Exception as e:
                    print(f"  ⚠ ClinicalScore for advanced stats: {e}")

            _adv_scores = radiomics.score_map(res_train["rad"])
            _adv_rs = _adv_scores.get("RadScore") if set(_adv_scores) == {"RadScore"} else None
            frame_tr = advanced_stats.build_analysis_frame(
                data.train.clin,
                data.train.label,
                radscore=_adv_rs,
                clin_score=clin_score_tr_full,
            )
            cand_feats = list(getattr(res_train["clin"], "candidates", None) or [])
            if not cand_feats:
                # 回退：Table1 候选 ≈ 非 skip 临床列
                skip = set(getattr(cfg, "SKIP_CLIN_FEATURES", []))
                cand_feats = [c for c in data.train.clin.columns if c not in skip]

            # SHAP 仅组学：train 上入选特征。分类时各类用自己的训练集标准化。
            rad_feat_df = None
            rad_use_cols: List[str] = []
            _shap_groups = list(getattr(res_train["rad"], "groups", None) or [])
            if _shap_groups:
                frames = []
                for g in _shap_groups:
                    cols = [c for c in (g.features or []) if c in data.train.rad.columns]
                    if not cols:
                        continue
                    params = getattr(g, "preprocess", None)
                    if params:
                        scaled = radiomics.apply_preprocess(
                            data.train.rad.drop(columns=["Name"], errors="ignore"),
                            params,
                        )
                        frames.append(scaled.reindex(columns=cols).reset_index(drop=True))
                    else:
                        frames.append(data.train.rad[cols].reset_index(drop=True))
                if frames:
                    rad_feat_df = pd.concat(frames, axis=1)
                    rad_feat_df = rad_feat_df.loc[:, ~rad_feat_df.columns.duplicated()]
                    rad_use_cols = list(rad_feat_df.columns)
            else:
                rad_feats = list(res_train["rad"].features or [])
                if rad_feats:
                    rad_use_cols = [c for c in rad_feats if c in data.train.rad.columns]
                    if rad_use_cols:
                        params = getattr(res_train["rad"], "preprocess", None)
                        if params:
                            scaled = radiomics.apply_preprocess(
                                data.train.rad.drop(columns=["Name"], errors="ignore"),
                                params,
                            )
                            rad_feat_df = scaled.reindex(columns=rad_use_cols).reset_index(drop=True)
                        else:
                            rad_feat_df = data.train.rad[rad_use_cols].reset_index(drop=True)

            advanced_info = advanced_stats.run_advanced_stats(
                frame_tr,
                candidate_features=cand_feats,
                selected_features=train_clin_feat,
                radscore=_adv_rs,
                clin_score=clin_score_tr_full,
                label=data.train.label,
                rad_feature_df=rad_feat_df,
                rad_feature_names=rad_use_cols or None,
            )
        except Exception as e:
            run_status.warn("advanced", e)
            advanced_info = None
    ctx.advanced_info = advanced_info
    return advanced_info

def _agreement_needed_columns() -> set:
    """读者一致性要用的列：金标准 + 各圈的读者列。

    不含 AGREEMENT_ID_COL：那只是排除名单 / 子集的行标识，run_reader_agreement
    自己会回退到 CLIN_ID_COL；列进 needed 反而会让整套还原因「表里没这列」失败。
    """
    from modules.stats.reader_agreement import normalize_circles

    needed = {str(getattr(cfg, "AGREEMENT_GOLD_COL", "Pathology") or "Pathology").strip()}
    for circle in normalize_circles():
        gold = str(circle.get("gold_col") or "").strip()
        if gold:
            needed.add(gold)
        for reader in circle.get("reader_cols") or []:
            reader = str(reader).strip()
            if reader:
                needed.add(reader)
    return {col for col in needed if col}


def _restore_agreement_frame(clin, cox, needed):
    """建模帧缺列（SKIP 掉 / ID 被丢）时回退到 cox_clin。

    返回 ``(frame, 已还原列, 仍缺列)``；仍缺列由调用方报错，不静默降级。
    """
    if clin is None:
        return clin, [], sorted(col for col in needed if col)
    missing = [col for col in sorted(needed) if col and col not in clin.columns]
    if not missing:
        return clin, [], []
    if cox is not None and all(col in cox.columns for col in missing):
        return cox, missing, []
    return clin, [], missing


def _agreement_reverse_maps(cols) -> Dict[str, Dict[float, str]]:
    """阅片一致性用列的「数值码 → 标签」反查表（OUTCOME_BINARIZE / TEXT_ENCODE / CLIN_LEVEL_MAPS）。"""
    from modules.stats import data_io as _dio
    from modules.stats import text_encode as _te

    binz = getattr(cfg, "OUTCOME_BINARIZE", None)
    binz = binz if isinstance(binz, dict) else {}
    try:
        manual = _te.normalize_spec()
    except Exception:
        manual = {}
    levels = getattr(_dio, "CLIN_LEVEL_MAPS", None) or {}
    out: Dict[str, Dict[float, str]] = {}
    for col in (cols or []):
        rev: Dict[float, str] = {}
        for src in (binz.get(col), manual.get(col), levels.get(col)):
            if not isinstance(src, dict):
                continue
            for k, v in src.items():
                try:
                    rev[float(v)] = str(k)
                except (TypeError, ValueError):
                    continue
        if rev:
            out[str(col)] = rev
    return out


def _decode_agreement_columns(frame, cols) -> Any:
    """把阅片一致性要用的数值列反查回标签，与原文阅片列同尺度。

    cox_clin 保留原文，而金标准（结局列）在建模表里已是 0/1；阅片列仍是原文。
    两种尺度混在一张表里，readers-vs-gold 的准确率与 kappa 会恒为 0。
    """
    if frame is None or not len(getattr(frame, "columns", [])):
        return frame
    revs = _agreement_reverse_maps([c for c in (cols or []) if c in frame.columns])
    if not revs:
        return frame
    out = frame
    changed: List[str] = []
    for col, rev in revs.items():
        if not pd.api.types.is_numeric_dtype(out[col]):
            continue
        s = pd.to_numeric(out[col], errors="coerce")
        if int(s.notna().sum()) == 0:
            continue
        if out is frame:
            out = frame.copy()
        out[col] = [rev.get(float(v), v) if pd.notna(v) else v for v in s]
        changed.append(col)
    if changed:
        print(
            "  reader_agreement: 数值列反查为标签（与阅片列同尺度）: "
            + ", ".join(changed)
        )
    return out


def phase_reader_agreement(ctx: PipelineContext) -> Any:
    """读者一致性（DO_READER_AGREEMENT）。

    输入: ctx.data / ctx.run_status
    开关: cfg.DO_READER_AGREEMENT / AGREEMENT_GOLD_COL / AGREEMENT_ID_COL / AGREEMENT_CIRCLES /
          TRAIN_RATIO
    落盘: run_reader_agreement 内部负责
    账本: warn "reader"
    输出: 返回 agreement_info 并写回 ctx.agreement_info
    """
    data = ctx.data
    run_status = ctx.run_status
    agreement_info = None
    if bool(getattr(cfg, "DO_READER_AGREEMENT", False)):
        try:
            from modules.stats.reader_agreement import run_reader_agreement

            # OUTCOME_COLS 隐式 SKIP，金标准 / id 列 / 读者列都可能因此掉出建模帧。
            # cox_clin 保留 SKIP 前的原值，三类列统一从那里还原（不只金标准）。
            _needed = _agreement_needed_columns()
            _agree_clin, _restored, _unresolved = _restore_agreement_frame(
                data.all.clin, getattr(data, "cox_clin", None), _needed
            )
            if _restored:
                print(
                    "  reader_agreement: "
                    + ",".join(_restored)
                    + " restored from cox_clin (SKIP-dropped on modeling frame)"
                )
            _agree_clin = _decode_agreement_columns(_agree_clin, _needed)
            if _unresolved:
                raise RuntimeError(
                    "reader agreement columns missing from both modeling frame and "
                    "cox_clin: " + ", ".join(_unresolved)
                    + "（金标准 / 读者列走 AGREEMENT_CIRCLES，行标识走 AGREEMENT_ID_COL；"
                    "标识不能用 CLIN_ID_COL 本身，它必被建模帧丢掉）"
                )

            agreement_info = run_reader_agreement(
                _agree_clin,
                train_ratio=float(getattr(cfg, "TRAIN_RATIO", 1.0) or 1.0),
            )
            for _cname, _n in (agreement_info.get("circle_n") or {}).items():
                print(f"  reader_agreement[{_cname}]: n={_n}")
            if agreement_info.get("warnings"):
                for msg in agreement_info["warnings"]:
                    print(f"  ⚠ reader_agreement: {msg}")
        except Exception as e:
            run_status.warn("reader_agreement", e)
    ctx.agreement_info = agreement_info
    return agreement_info

def phase_assoc(ctx: PipelineContext) -> Any:
    """关联分析（run_assoc）。

    输入: ctx.data / ctx.res_all / ctx.res_train / ctx.train_clin_feat /
          ctx.combined_info / ctx.run_status
    开关: 无（参数由 run_assoc 内部按 settings 取）
    落盘: run_assoc 内部负责
    账本: warn "assoc"
    输出: 返回 assoc_info 并写回 ctx.assoc_info
    """
    data = ctx.data
    res_all = ctx.res_all
    res_train = ctx.res_train
    train_clin_feat = ctx.train_clin_feat
    combined_info = ctx.combined_info
    run_status = ctx.run_status
    assoc_info = None
    try:
        from modules.stats.assoc import run_assoc
        assoc_extras: Dict[str, object] = {}
        for _sname, _svec in radiomics.score_map(res_all.get("rad")).items():
            assoc_extras[str(_sname)] = np.asarray(_svec, dtype=float)
        if combined_info is not None:
            if combined_info.get("clin_score_all") is not None:
                assoc_extras["Clinical"] = np.asarray(
                    combined_info["clin_score_all"], dtype=float
                )
            if combined_info.get("comb_score_all") is not None:
                assoc_extras["Combined"] = np.asarray(
                    combined_info["comb_score_all"], dtype=float
                )
        assoc_info = run_assoc(
            data.all,
            extras=assoc_extras or None,
            rad_selected=radiomics.selected_feature_names(res_train["rad"]),
            clin_selected=list(train_clin_feat or []),
            score_names=list(radiomics.score_map(res_train["rad"])),
        )
        if assoc_info and assoc_info.get("warnings"):
            for msg in assoc_info["warnings"]:
                print(f"  ⚠ assoc: {msg}")
        elif assoc_info and assoc_info.get("partial"):
            print(f"  Partial pairs: {len(assoc_info['partial'])}")
    except Exception as e:
        text = str(e)
        # 列名对不上必须停。不要写成警告后再出带 NA 的结果页。
        if text.startswith("找不到列") or text.startswith("缺少列") or "对上不止一列" in text:
            raise
        run_status.warn("assoc", e)
    ctx.assoc_info = assoc_info
    return assoc_info

def _wanted_subgroup_levels(series: pd.Series) -> list[str]:
    skip = {"", "nan", "none", "nat", "<na>"}
    present: list[str] = []
    seen: set[str] = set()
    for x in series.astype(str):
        s = str(x).strip()
        if not s or s.lower() in skip or s in seen:
            continue
        seen.add(s)
        present.append(s)
    keep = [str(x).strip() for x in (getattr(cfg, "GROUP_KEEP", None) or []) if str(x).strip()]
    if keep:
        return [k for k in keep if k in seen]
    pairs = _parse_pairwise(getattr(cfg, "PAIRWISE_GROUPS", None))
    if pairs:
        out: list[str] = []
        for a, b in pairs:
            if a in seen and a not in out:
                out.append(a)
            if b in seen and b not in out:
                out.append(b)
        return out
    return present


def _run_subgroup_eval(
    *,
    data,
    res_test,
    apply_radscore,
    score_layer,
    merged_roc,
    add_dca=None,
    val_mode: str = "apply_formula",
    refit_layer=None,
) -> list:
    """用锁死的主模型（列线图 / RadScore / Clinical）评估各亚组。"""
    from modules.config.outcome import level_display_name, safe_dir_token
    from modules.stats.curves_roc import ROC_METRICS

    sg = getattr(data.all, "subgroup", None)
    if sg is None or len(sg) == 0:
        return []
    levels = _wanted_subgroup_levels(sg)
    if not levels:
        print("  ⚠ 亚组列无可用水平 — skip subgroup eval")
        return []
    col = str(getattr(cfg, "SUBGROUP_COL", "") or "").strip()
    print("\n" + "━" * 70)
    print(f"LAYER: SUBGROUP EVAL — locked nomogram on {col!r}  [{val_mode}]")
    print("━" * 70)
    out: list = []
    jobs: list = []
    if getattr(data, "train", None) is not None and len(getattr(data.train, "label", [])) > 0:
        jobs.append(("train", data.train))
    if res_test is not None and data.test is not None and len(getattr(data.test, "label", [])) > 0:
        jobs.append(("test", data.test))
    if not jobs:
        print("  ⚠ 亚组无 train/test 层 — skip subgroup eval")
        return []
    for level in levels:
        disp = level_display_name(level)
        token = safe_dir_token(disp or level)
        row: dict = {
            "level": level, "display": disp or level, "token": token,
            "col": col, "val_mode": val_mode, "splits": {},
        }
        for split, layer in jobs:
            series = getattr(layer, "subgroup", None)
            if series is None or len(series) != len(layer.label):
                print(f"  ⚠ {level} [{split}]: no subgroup labels — skip")
                continue
            mask = series.astype(str).str.strip() == str(level)
            n = int(mask.sum())
            y = np.asarray(layer.label)[mask.to_numpy()]
            n1 = int((y == 1).sum()) if n else 0
            n0 = int((y == 0).sum()) if n else 0
            rec = {"n": n, "n1": n1, "n0": n0, "auc": None, "panel": None}
            if n < 10 or n1 < 3 or n0 < 3:
                print(f"  {disp} [{split}]: n={n} (y1={n1}, y0={n0}) — too small, skip")
                row["splits"][split] = rec
                continue
            sub = data_io.slice_layer(layer, mask.to_numpy())
            rad_sub = apply_radscore(sub)
            rs = None if rad_sub is None else rad_sub.radscore
            if rad_sub is not None and list(getattr(rad_sub, "groups", None) or []):
                rs = radiomics.score_map(rad_sub) or None
            if val_mode == "refit" and refit_layer is not None:
                p_c, p_r, p_comb, rs = refit_layer(sub, rad_sub)
            else:
                p_c, p_r, p_comb = score_layer(sub, rad_sub)
            ds = f"sg_{token}_{split}"
            ml = merged_roc(sub, rs, p_clin=p_c, p_comb=p_comb, rad_res=rad_sub)
            if ml:
                plot_roc(ml, sub.label, dataset_label=ds, val_mode=val_mode)
                mdf = ROC_METRICS.get(f"roc_{ds}")
                if mdf is not None and len(mdf):
                    hit = mdf[mdf["Model"].astype(str).str.lower().eq("combined")]
                    if hit.empty:
                        hit = mdf
                    rec["auc"] = float(hit.iloc[0]["AUC"]) if len(hit) else None
                    rec["metrics"] = mdf
                rec["panel"] = f"roc_{ds}.png"
            if add_dca is not None:
                ml_dca = {}
                if p_c is not None:
                    ml_dca["Clinical"] = p_c
                pmap = getattr(rad_sub, "score_probs", None) or {}
                if pmap:
                    ml_dca.update(pmap)
                elif p_r is not None:
                    ml_dca["RadScore"] = p_r
                if p_comb is not None:
                    ml_dca["Combined"] = p_comb
                ml_dca = add_dca(ml_dca, _analysis_clin(sub))
                if getattr(cfg, "DO_CALIBRATION", False) and p_comb is not None:
                    plot_calibration(
                        p_comb, sub.label,
                        model_name="Combined", dataset_label=ds,
                        recalibrate=(val_mode == "apply_formula"),
                    )
                    rec["cal"] = f"calibration_{ds}.png"
                if getattr(cfg, "DO_DCA", False) and ml_dca:
                    ok = np.ones(len(sub.label), dtype=bool)
                    for v in ml_dca.values():
                        ok &= np.isfinite(np.asarray(v, dtype=float))
                    if ok.sum() >= 10:
                        plot_dca(
                            {k: np.asarray(v)[ok] for k, v in ml_dca.items()},
                            sub.label[ok], dataset_label=ds,
                        )
                        rec["dca"] = f"dca_{ds}.png"
            if rec.get("auc") is not None:
                print(f"  {disp} [{split}]: n={n} (y1={n1})  AUC={rec['auc']:.3f}")
            else:
                print(f"  {disp} [{split}]: n={n} (y1={n1})")
            row["splits"][split] = rec
        row["panels"] = {
            "roc": f"panel_roc_sg_{token}.png",
            "cal": f"panel_cal_sg_{token}.png",
            "dca": f"panel_dca_sg_{token}.png",
        }
        out.append(row)
    try:
        from modules.stats.figure_panels import stitch_subgroup_train_test
        stitch_subgroup_train_test(cfg.OUT_DIR)
    except Exception as e:
        print(f"  ⚠ subgroup train|test panels failed: {e}")
    return out


def _run_external_eval(
    *,
    layers: list,
    apply_radscore,
    score_layer,
    merged_roc,
    add_dca=None,
    val_mode: str = "apply_formula",
    refit_layer=None,
) -> list:
    """主模型锁死后评估外验整队列（不重筛、不按亚组再拆）。多条横拼，一条不拼。"""
    from modules.config.outcome import safe_dir_token
    from modules.stats.curves_roc import ROC_METRICS

    if not layers:
        return []
    print("\n" + "━" * 70)
    print(f"LAYER: EXTERNAL EVAL — locked nomogram  [{val_mode}]  n={len(layers)}")
    print("━" * 70)
    out: list = []
    tokens: list[str] = []
    used_tok: set[str] = set()
    for spec in layers:
        name = str(spec.get("name") or "ext")
        layer = spec.get("data")
        token = safe_dir_token(name) or "ext"
        base = token
        n = 2
        while token in used_tok:
            token = f"{base}{n}"
            n += 1
        used_tok.add(token)
        tokens.append(token)
        row: dict = {
            "level": name, "display": name, "token": token,
            "col": "external", "val_mode": val_mode, "splits": {},
        }
        rec = {"n": 0, "n1": 0, "n0": 0, "auc": None, "panel": None}
        if layer is None or len(getattr(layer, "label", [])) == 0:
            print(f"  ⚠ {name}: empty — skip")
            row["splits"]["ext"] = rec
            out.append(row)
            continue
        y = np.asarray(layer.label)
        n = int(len(y))
        n1 = int((y == 1).sum())
        n0 = int((y == 0).sum())
        rec.update({"n": n, "n1": n1, "n0": n0})
        if cfg.ipcw_roc_on() and not getattr(layer, "ipcw", None):
            rec["ipcw_note"] = (
                "Time-dependent ROC (IPCW) was not run on this external set: "
                "the sheet has no ipcw_time or ipcw_status."
            )
        if n < 10 or n1 < 3 or n0 < 3:
            rec["skip_reason"] = (
                f"too small for ROC/DCA (n={n}, events={n1}, non-events={n0}; "
                "need n≥10 and both classes ≥3)"
            )
            print(f"  {name}: n={n} (y1={n1}, y0={n0}) — too small, skip")
            row["splits"]["ext"] = rec
            out.append(row)
            continue
        rad_sub = apply_radscore(layer)
        rs = None if rad_sub is None else rad_sub.radscore
        if rad_sub is not None and list(getattr(rad_sub, "groups", None) or []):
            rs = radiomics.score_map(rad_sub) or None
        if val_mode == "refit" and refit_layer is not None:
            p_c, p_r, p_comb, rs = refit_layer(layer, rad_sub)
        else:
            p_c, p_r, p_comb = score_layer(layer, rad_sub)
        ds = f"ext_{token}"
        ml = merged_roc(layer, rs, p_clin=p_c, p_comb=p_comb, rad_res=rad_sub)
        if ml:
            plot_roc(ml, layer.label, dataset_label=ds, val_mode=val_mode)
            _maybe_td_rocs(ds, ml, layer, ipcw_required=False)
            mdf = ROC_METRICS.get(f"roc_{ds}")
            if mdf is not None and len(mdf):
                hit = mdf[mdf["Model"].astype(str).str.lower().eq("combined")]
                if hit.empty:
                    hit = mdf
                rec["auc"] = float(hit.iloc[0]["AUC"]) if len(hit) else None
                rec["metrics"] = mdf
            rec["panel"] = f"roc_{ds}.png"
            if bool(getattr(cfg, "FALSE_CLASS_EXTERNAL", False)):
                blk = build_external_false_class_block(
                    ds,
                    getattr(layer, "sample_labels", None),
                    layer.label,
                    group_labels=group_label_map(layer),
                    cohort=name,
                )
                if blk is not None:
                    rec["false_class_ext"] = blk
        if add_dca is not None:
            ml_dca = {}
            if p_c is not None:
                ml_dca["Clinical"] = p_c
            pmap = getattr(rad_sub, "score_probs", None) or {}
            if pmap:
                ml_dca.update(pmap)
            elif p_r is not None:
                ml_dca["RadScore"] = p_r
            if p_comb is not None:
                ml_dca["Combined"] = p_comb
            ml_dca = add_dca(ml_dca, _analysis_clin(layer))
            if getattr(cfg, "DO_CALIBRATION", False) and p_comb is not None:
                plot_calibration(
                    p_comb, layer.label,
                    model_name="Combined", dataset_label=ds,
                    recalibrate=(val_mode == "apply_formula"),
                )
                rec["cal"] = f"calibration_{ds}.png"
            if getattr(cfg, "DO_DCA", False) and ml_dca:
                ok = np.ones(len(layer.label), dtype=bool)
                for v in ml_dca.values():
                    ok &= np.isfinite(np.asarray(v, dtype=float))
                if ok.sum() >= 10:
                    plot_dca(
                        {k: np.asarray(v)[ok] for k, v in ml_dca.items()},
                        layer.label[ok], dataset_label=ds,
                    )
                    rec["dca"] = f"dca_{ds}.png"
        if rec.get("auc") is not None:
            print(f"  {name}: n={n} (y1={n1})  AUC={rec['auc']:.3f}")
        else:
            print(f"  {name}: n={n} (y1={n1})")
        row["splits"]["ext"] = rec
        row["panels"] = {
            "roc": "panel_roc_ext.png" if len(layers) >= 2 else rec.get("panel"),
            "cal": "panel_cal_ext.png" if len(layers) >= 2 else rec.get("cal"),
            "dca": "panel_dca_ext.png" if len(layers) >= 2 else rec.get("dca"),
        }
        out.append(row)
    if len(tokens) >= 2:
        try:
            from modules.stats.figure_panels import stitch_external_panels
            stitch_external_panels(cfg.OUT_DIR, tokens)
        except Exception as e:
            print(f"  ⚠ external panels failed: {e}")
    return out


@dataclass
class CombinedCtx:
    """联合模型主路径的跨步骤状态（每次 run_pipeline 新建一个）。"""

    data: Any = None
    res_all: Any = None
    res_train: Any = None
    res_test: Any = None
    external_layers: list = None
    val_mode: str = ""
    run_status: Any = None
    train_clin_feat: list = None
    merged_roc: Any = None
    apply_train_rad: Any = None
    has_rs: bool = False
    do_nomo: bool = False
    tr_scores: Dict[str, Any] = None
    clin_feat_combined: list = None
    comb_specs: Dict[str, Dict[str, Any]] = None
    primary_comb: str = ""
    clin_ols: Any = None
    clin_score_tr: Any = None
    nomo: Any = None
    nomo_pre: bool = False
    nomo_post: bool = True
    nomo_rad_feats: list = None
    _te_scores: Dict[str, Any] = None
    _te_clin: Any = None
    _te_y: Any = None
    p_comb_map: Dict[str, Any] = None
    p_nomo_tr: Any = None
    p_comb_tr: Any = None
    p_clin_tr: Any = None
    p_rad_map: Dict[str, Any] = None
    p_rad_tr: Any = None
    val_probs: Dict[str, Any] = None
    subgroup_results: list = None
    external_results: list = None
    combined_info: Any = None
    nri_blocks: list = None


def _combined_extra(cc, layer, scores_map) -> Dict[str, np.ndarray]:
    """验证层其余 Combined_* 组的概率（锁定临床变量与该组分数，重估系数）。"""
    """验证层：其余 Combined_* 组的概率（锁定临床变量与该组分数，重估系数）。"""
    comb_specs = cc.comb_specs
    _primary_comb = cc.primary_comb
    clin_feat_combined = cc.clin_feat_combined
    out: Dict[str, np.ndarray] = {}
    scores_map = scores_map or {}
    for _cname, _cmap in comb_specs.items():
        if _cname == _primary_comb:
            continue
        part = {k: scores_map[k] for k in _cmap if scores_map.get(k) is not None}
        if not part:
            continue
        _p = refit_combined_prob(layer.clin, layer.label, clin_feat_combined, part)
        if _p is not None:
            out[_cname] = _p
    return out


def _nomo_frame(cc, src) -> Optional[pd.DataFrame]:
    """列线图自变量表：临床变量 +（pre/both）组学入选特征原值。

    src 可以是数据层（有 .clin/.rad），也可以直接是临床表。
    """
    _nomo_pre = cc.nomo_pre
    _nomo_rad_feats = cc.nomo_rad_feats
    if src is None:
        return None
    if hasattr(src, "clin"):
        df = src.clin.copy()
        rad = getattr(src, "rad", None)
    else:
        df = src.copy()
        rad = None
    if _nomo_pre and _nomo_rad_feats and rad is not None:
        for f in _nomo_rad_feats:
            if f in rad.columns:
                df[f] = pd.to_numeric(
                    rad[f].reset_index(drop=True), errors="coerce"
                ).to_numpy()
    return df


def _score_to_prob(score_tr, y_tr, score_te=None):
    if score_tr is None:
        return None, None
    score_tr = np.asarray(score_tr, dtype=float)
    y_tr = np.asarray(y_tr)
    ok = np.isfinite(score_tr)
    if ok.sum() < 5:
        return None, None
    X = sm.add_constant(score_tr[ok])
    fit = sm.GLM(y_tr[ok], X, family=sm.families.Binomial()).fit()
    p_tr = np.full(len(score_tr), np.nan)
    p_tr[ok] = fit.predict(X)
    p_te = None
    if score_te is not None:
        score_te = np.asarray(score_te, dtype=float)
        ok2 = np.isfinite(score_te)
        if ok2.sum() >= 1:
            X2 = sm.add_constant(score_te[ok2])
            p_te = np.full(len(score_te), np.nan)
            p_te[ok2] = fit.predict(X2)
    return p_tr, p_te


def _apply_clin_model(cc, clin_df):
    res_train = cc.res_train
    train_clin_feat = cc.train_clin_feat
    _clin_ols = cc.clin_ols
    if res_train["clin"].model is None or len(train_clin_feat) == 0:
        return None
    if _clin_ols is not None:
        feats = [c for c in _clin_ols.params.index if c != "const"]
        Xo = clin_df.reindex(columns=feats).apply(pd.to_numeric, errors="coerce")
        return _clin_ols.predict(
            sm.add_constant(Xo, has_constant="add")
        ).to_numpy()
    X = sm.add_constant(
        clin_df[train_clin_feat].apply(pd.to_numeric, errors="coerce")
    )
    for c in res_train["clin"].model.params.index:
        if c not in X.columns and c != "const":
            X[c] = np.nan
    cols = [c for c in res_train["clin"].model.params.index if c in X.columns]
    return res_train["clin"].model.predict(X[cols], which="linear").to_numpy()


def _expand_to_full(prob_short, df_ref, n_full):
    if prob_short is None or df_ref is None:
        return None
    out = np.full(n_full, np.nan)
    idx = df_ref.index.to_numpy()
    out[idx] = np.asarray(prob_short, dtype=float)
    return out


def _apply_nomo(cc, layer, rs):
    nomo = cc.nomo
    _nomo_post = cc.nomo_post
    if nomo is None or nomo.model is None:
        return None
    try:
        df_v = _nomo_frame(cc, layer)
        if _nomo_post:
            if isinstance(rs, dict):
                for name, arr in rs.items():
                    if arr is None:
                        continue
                    df_v[str(name)] = np.asarray(arr, dtype=float)
            elif rs is not None:
                df_v["RadScore"] = np.asarray(rs, dtype=float)
        missing = [f for f in (nomo.features or []) if f not in df_v.columns]
        if missing:
            return None
        use = list(nomo.features or [])
        Xm = sm.add_constant(df_v[use].apply(pd.to_numeric, errors="coerce"))
        cols = [c for c in nomo.model.params.index if c in Xm.columns]
        return nomo.model.predict(Xm[cols]).to_numpy()
    except Exception as e:
        print(f"  ⚠ Nomogram apply failed: {e}")
        return None


def _val_scores(cc, layer, rad_res_layer):
    """验证层 Clinical / RadScore / Combined 概率（train 拟合）。"""
    run_status = cc.run_status
    clin_score_tr = cc.clin_score_tr
    data = cc.data
    _tr_scores = cc.tr_scores
    has_rs = cc.has_rs
    cs = None
    with run_status.guard("val_clinical_score"):
        cs = _apply_clin_model(cc, layer.clin)
    payload = _score_payload(rad_res_layer)
    _, p_c_val = _score_to_prob(clin_score_tr, data.train.label, cs)
    te_map = radiomics.score_map(rad_res_layer) if rad_res_layer is not None else {}
    p_map = {}
    for name, tr_vec in _tr_scores.items():
        _, p_te = _score_to_prob(tr_vec, data.train.label, te_map.get(name))
        if p_te is not None:
            p_map[str(name)] = p_te
    if rad_res_layer is not None and p_map:
        rad_res_layer.score_probs = p_map
    _pm = (
        payload if isinstance(payload, dict)
        else ({"RadScore": payload} if payload is not None else {})
    )
    p_map.update(_combined_extra(cc, layer, _pm))
    if rad_res_layer is not None and p_map:
        rad_res_layer.score_probs = p_map
    p_r_val = p_map.get("RadScore")
    p_nomo_val = _apply_nomo(cc, layer, payload)
    p_comb_val = p_nomo_val if has_rs else None
    if not has_rs and p_nomo_val is not None:
        p_c_val = p_nomo_val
    return p_c_val, p_r_val, p_comb_val


def _refit_val_scores(cc, layer, rad_res_layer):
    """验证层：锁定 Train 特征，重估 CLN / RadScore / Combined（不重筛）。"""
    res_train = cc.res_train
    train_clin_feat = cc.train_clin_feat
    run_status = cc.run_status
    clin_score_tr = cc.clin_score_tr
    data = cc.data
    has_rs = cc.has_rs
    clin_feat_combined = cc.clin_feat_combined
    nomo = cc.nomo
    if list(getattr(res_train["rad"], "groups", None) or []):
        refit_res = radiomics.refit_locked_result(
            res_train["rad"], layer.rad, layer.label,
        )
        scores = radiomics.score_map(refit_res)
        p_c = None
        if train_clin_feat:
            p_c = refit_clinical_prob(layer.clin, layer.label, train_clin_feat)
            if p_c is None:
                print("  ⚠ Clinical refit failed — keep train formula")
                cs = None
                with run_status.guard("val_clinical_score"):
                    cs = _apply_clin_model(cc, layer.clin)
                _, p_c = _score_to_prob(clin_score_tr, data.train.label, cs)
        p_comb = None
        if has_rs and scores:
            p_comb = refit_combined_prob(
                layer.clin, layer.label, clin_feat_combined, scores,
            )
            if p_comb is None:
                print("  ⚠ Combined refit failed — keep train formula")
                p_comb = _apply_nomo(cc, layer, scores)
        elif not has_rs and nomo is not None:
            p_nomo_v = _apply_nomo(cc, layer, None)
            if p_nomo_v is not None:
                p_c = p_nomo_v
        p_map = {}
        y_ref = np.asarray(layer.label)
        for name, arr in scores.items():
            arr = np.asarray(arr, dtype=float)
            ok_r = np.isfinite(arr)
            if ok_r.sum() >= 5 and len(np.unique(y_ref[ok_r])) >= 2:
                Xr = sm.add_constant(arr[ok_r])
                fit_r = sm.GLM(
                    y_ref[ok_r], Xr, family=sm.families.Binomial()
                ).fit()
                p_one = np.full(len(arr), np.nan)
                p_one[ok_r] = fit_r.predict(Xr)
                p_map[str(name)] = p_one
        if rad_res_layer is not None and p_map:
            rad_res_layer.score_probs = p_map
        p_map.update(_combined_extra(cc, layer, scores or {}))
        if rad_res_layer is not None and p_map:
            rad_res_layer.score_probs = p_map
        return p_c, p_map.get("RadScore"), p_comb, scores or None
    rs = _validation_radscore(layer, rad_res_layer, res_train)
    p_c = None
    if train_clin_feat:
        p_c = refit_clinical_prob(layer.clin, layer.label, train_clin_feat)
        if p_c is None:
            print("  ⚠ Clinical refit failed — keep train formula")
            cs = None
            with run_status.guard("val_clinical_score"):
                cs = _apply_clin_model(cc, layer.clin)
            _, p_c = _score_to_prob(clin_score_tr, data.train.label, cs)
    p_comb = None
    if has_rs and rs is not None:
        p_comb = refit_combined_prob(
            layer.clin, layer.label, clin_feat_combined, rs,
        )
        if p_comb is None:
            print("  ⚠ Combined refit failed — keep train formula")
            p_comb = _apply_nomo(cc, layer, rs)
    elif not has_rs and nomo is not None:
        p_nomo_v = _apply_nomo(cc, layer, None)
        if p_nomo_v is not None:
            p_c = p_nomo_v
    p_r = None
    if rs is not None:
        rs_arr = np.asarray(rs, dtype=float)
        ok_r = np.isfinite(rs_arr)
        if ok_r.sum() >= 5 and len(np.unique(layer.label[ok_r])) >= 2:
            Xr = sm.add_constant(rs_arr[ok_r])
            fit_r = sm.GLM(
                layer.label[ok_r], Xr, family=sm.families.Binomial()
            ).fit()
            p_r = np.full(len(rs_arr), np.nan)
            p_r[ok_r] = fit_r.predict(Xr)
    extra = _combined_extra(cc, layer, {"RadScore": rs} if rs is not None else {})
    if rad_res_layer is not None and extra:
        merged = dict(getattr(rad_res_layer, "score_probs", None) or {})
        merged.update(extra)
        rad_res_layer.score_probs = merged
    return p_c, p_r, p_comb, rs


def _analysis_clin(layer) -> Any:
    """本层建模帧 + 被 SKIP 掉、但配置点名的对照列（ROC / NRI·IDI / DCA 自选列）。

    阅片 / 病理这类列常在 SKIP_CLIN_FEATURES 里（不进模型），但分析要按列名取；
    它们由 load_data 存在 layer.pre_skip_clin（行对齐）。列名重叠时以建模帧为准。
    """
    clin = getattr(layer, "clin", None)
    if clin is None:
        return clin
    extra = getattr(layer, "pre_skip_clin", None)
    if extra is None or not len(getattr(extra, "columns", [])):
        return clin
    add = [c for c in extra.columns if c not in clin.columns]
    if not add:
        return clin
    return pd.concat(
        [clin.reset_index(drop=True), extra[add].reset_index(drop=True)], axis=1
    )


def _add_reader_to_dca(ml_dca: Dict, clin_df: pd.DataFrame) -> Dict:
    """按 DCA_CURVES 收曲线；未列出的临床列也可从 clin 补。"""
    wanted = [str(x).strip() for x in (getattr(cfg, "DCA_CURVES", None) or []) if str(x).strip()]
    if not wanted:
        wanted = ["Clinical", "RadScore", "Combined"]
    extras = []
    reader = getattr(cfg, "READER_COMPARE_COL", None)
    if reader:
        extras.append(reader)
    for c in list(getattr(cfg, "FORCE_CLIN_FOR_ROC", []) or []):
        if c and c not in extras:
            extras.append(c)
    for c in extras:
        if c in clin_df.columns and c not in ml_dca:
            ml_dca[c] = pd.to_numeric(clin_df[c], errors="coerce").to_numpy()
    lut = {str(k).strip().lower(): k for k in ml_dca}
    clin_lut = {str(c).strip().lower(): c for c in clin_df.columns}
    picked: Dict = {}
    for w in wanted:
        wk = w.lower()
        if wk in lut:
            picked[lut[wk]] = ml_dca[lut[wk]]
            continue
        if wk in clin_lut:
            col = clin_lut[wk]
            picked[col] = pd.to_numeric(clin_df[col], errors="coerce").to_numpy()
    want_rad = any(
        str(w).strip().lower().replace(" ", "").replace("_", "") == "radscore"
        for w in wanted
    )
    if want_rad:
        skip = {"RadScore", "Clinical", "Combined"}
        for k, v in list(ml_dca.items()):
            ks = str(k)
            if ks in skip or ks.startswith(("RadScore_", "Clinical_", "Combined_")):
                continue
            picked.setdefault(k, v)
    return picked


def _score_nc(layer, rad_res):
    return None, None, None


def _refit_nc(cc, layer, rad_res):
    res_train = cc.res_train
    return None, None, None, _validation_radscore(layer, rad_res, res_train)


def _combined_features(cc):
    """入选临床特征、comb_specs 与训练集 Combined 概率（p_comb_map）。"""
    data = cc.data
    res_test = cc.res_test
    train_clin_feat = cc.train_clin_feat

    print("\n" + "━" * 70)
    if cc.has_rs and list(cc.tr_scores) == ["RadScore"]:
        print("LAYER: COMBINED MODEL (Clin + RadScore)")
    elif cc.has_rs:
        print("LAYER: COMBINED MODEL (Clin + " + ", ".join(cc.tr_scores) + ")")
    else:
        print("LAYER: CLINICAL MODEL / NOMOGRAM (no radiomics)")
    print("━" * 70)

    # Combined / nomogram = FORCE_MODEL_FEATURES（空则用 Selected = 多因素 p 默认）+ RadScore。
    # FORCE_CLIN_FOR_ROC 只额外进 ROC/NRI/DCA，不得把已入选/强制入模的列从列线图里剔除。
    nomo_exclude = set(
        getattr(cfg, "READER_COLS", None)
        or getattr(cfg, "_READER_COLS", None)
        or []
    )
    reader_col = getattr(cfg, "READER_COMPARE_COL", None)
    if reader_col:
        nomo_exclude.add(reader_col)

    cc.clin_feat_combined = []
    seen = set()
    force_nomo_raw = [c for c in list(getattr(cfg, "FORCE_MODEL_FEATURES", []) or []) if c]
    _rs_names = {"radscore", "rad_score"}
    force_nomo_has_rs = any(str(c).strip().lower() in _rs_names for c in force_nomo_raw)
    force_nomo = [
        c for c in force_nomo_raw
        if str(c).strip().lower() not in _rs_names
    ]
    combined_clin_exclude = {
        str(c).strip()
        for c in (getattr(cfg, "COMBINED_CLIN_EXCLUDE", None) or [])
        if str(c).strip()
    }
    src_feat = force_nomo or train_clin_feat
    for f in src_feat:
        if f in nomo_exclude:
            continue
        if f in combined_clin_exclude:
            continue
        if f in data.train.clin.columns and f not in seen:
            cc.clin_feat_combined.append(f)
            seen.add(f)
    if force_nomo_has_rs and not cc.has_rs:
        print("  ⚠ FORCE_MODEL_FEATURES 含 RadScore，但当前无可用 RadScore（检查 rad sheet / 组学）")
    extra_roc = [
        c for c in list(getattr(cfg, "FORCE_CLIN_FOR_ROC", []) or [])
        if c and c not in seen and str(c).strip().lower() not in _rs_names
    ]
    if extra_roc:
        print(f"  Extra ROC/NRI/DCA cols (not required in nomogram): {', '.join(extra_roc)}")
        _missing_extra = [
            c for c in extra_roc if c not in data.train.clin.columns
        ]
        if _missing_extra:
            print("  ⚠ Extra ROC/NRI/DCA cols not in clinical sheet (ignored): "
                  f"{', '.join(_missing_extra)}")
    elif reader_col:
        print(f"  Reader comparator (ROC/NRI only, not in nomogram): {reader_col}")
    if reader_col and reader_col not in data.train.clin.columns:
        print(f"  ⚠ READER_COMPARE_COL not in clinical sheet (ignored): {reader_col}")
    if not cc.has_rs:
        _score_label = ""
    elif list(cc.tr_scores) == ["RadScore"]:
        _score_label = " + RadScore"
    else:
        _score_label = " + " + ", ".join(cc.tr_scores)
    print(f"  Nomogram clinical features ({len(cc.clin_feat_combined)}): "
          f"{', '.join(cc.clin_feat_combined) or '（无）'}"
          + _score_label)
    _dropped_combined = [
        f for f in src_feat if f in combined_clin_exclude and f not in nomo_exclude
    ]
    if _dropped_combined:
        print("  COMBINED_CLIN_EXCLUDE — dropped from Combined/nomogram only: "
              + ", ".join(_dropped_combined))

    _te_scores = (
        radiomics.score_map(res_test["rad"])
        if (res_test and res_test.get("rad")) else {}
    )
    _te_clin = data.test.clin if (data.test is not None and len(getattr(data.test, "label", [])) > 0) else None
    _te_y = data.test.label if _te_clin is not None else None

    # ── Combined：每块分别（临床 + 该块分数）+ 联合（临床 + 全部纳入块分数） ──
    _cmode = combined_mode()
    _joint_names = combined_block_names(list(cc.tr_scores)) if cc.tr_scores else []
    cc.comb_specs = {}
    if _joint_names:
        if len(_joint_names) > 1:
            for _n in _joint_names:
                _blk = _n[len("RadScore_"):] if _n.startswith("RadScore_") else _n
                cc.comb_specs[f"Combined_{_blk}"] = {_n: cc.tr_scores[_n]}
            cc.comb_specs["Combined"] = {n: cc.tr_scores[n] for n in _joint_names}
        else:
            cc.comb_specs["Combined"] = {_joint_names[0]: cc.tr_scores[_joint_names[0]]}
    cc.primary_comb = (
        "Combined"
        if (_cmode == "joint" or len(cc.comb_specs) <= 1)
        else next(iter(cc.comb_specs))
    )
    if cc.comb_specs:
        print(
            f"  Combined 口径: {_cmode} → 主模型 {cc.primary_comb}"
            + (f"；同时输出: {', '.join(k for k in cc.comb_specs if k != cc.primary_comb)}"
               if len(cc.comb_specs) > 1 else "")
        )
    p_comb_map: Dict[str, np.ndarray] = {}
    for _cname, _cmap in cc.comb_specs.items():
        _p = refit_combined_prob(data.train.clin, data.train.label, cc.clin_feat_combined, _cmap)
        if _p is None:
            print(f"  ⚠ {_cname} 训练集拟合失败 — 跳过该组")
            continue
        p_comb_map[_cname] = _p

    cc._te_clin = _te_clin
    cc._te_scores = _te_scores
    cc._te_y = _te_y
    cc.p_comb_map = p_comb_map


def _combined_nomogram(cc):
    """建列线图：按 NOMOGRAM_SOURCE 用分数或拟合前入选特征。"""
    _te_clin = cc._te_clin
    _te_scores = cc._te_scores
    _te_y = cc._te_y
    data = cc.data
    do_nomo = cc.do_nomo
    res_train = cc.res_train



    cc.nomo = None
    _nomo_src = str(getattr(cfg, "NOMOGRAM_SOURCE", "post") or "post").strip().lower()
    cc.nomo_pre = _nomo_src in ("pre", "both")
    cc.nomo_post = _nomo_src in ("post", "both")
    cc.nomo_rad_feats = radiomics.selected_feature_names(res_train["rad"])
    if cc.nomo_pre and not cc.nomo_rad_feats and not cc.clin_feat_combined:
        print("  ⚠ NOMOGRAM_SOURCE 要拟合前特征，但组学无入选特征 — 退回分数口径")
        cc.nomo_pre, cc.nomo_post = False, True


    _tr_rad_cols = set(getattr(getattr(data.train, "rad", None), "columns", []))
    _nomo_clin_feat = list(cc.clin_feat_combined) + (
        [f for f in cc.nomo_rad_feats if f in _tr_rad_cols] if cc.nomo_pre else []
    )
    if do_nomo and (cc.has_rs or _nomo_clin_feat):
        print(
            f"  Nomogram source: {_nomo_src}"
            f"（{'分数' if cc.nomo_post else ''}"
            f"{'+' if cc.nomo_post and cc.nomo_pre else ''}"
            f"{'拟合前入选特征' if cc.nomo_pre else ''}）",
            flush=True,
        )
        cc.nomo = build_nomogram(
            train_label=data.train.label,
            radscore_train=None,
            train_clin=_nomo_frame(cc, data.train),
            clin_feat=_nomo_clin_feat,
            radscore_test=None,
            test_clin=_nomo_frame(cc,
                data.test if (_te_clin is not None and data.test is not None) else _te_clin
            ),
            test_label=_te_y,
            score_train=(
                (cc.comb_specs.get(cc.primary_comb) or (cc.tr_scores or None))
                if cc.nomo_post else None
            ),
            score_test=(_te_scores or None) if cc.nomo_post else None,
        )


def _combined_train_probs(cc):
    """train 的 Clinical OLS 与 Clinical/RadScore/Combined 概率。"""
    data = cc.data
    p_comb_map = cc.p_comb_map
    res_train = cc.res_train
    run_status = cc.run_status
    train_clin_feat = cc.train_clin_feat



    # 临床分数口径：入选变量一律原始尺度 OLS（开关已取消）。
    cc.clin_ols = None
    if res_train["clin"].model is not None and len(train_clin_feat):
        with run_status.guard("clinical_ols"):
            _Xo = data.train.clin[train_clin_feat].apply(pd.to_numeric, errors="coerce")
            _yo = np.asarray(data.train.label, dtype=float)
            _oko = _Xo.notna().all(axis=1) & np.isfinite(_yo)
            if int(_oko.sum()) >= len(train_clin_feat) + 2:
                cc.clin_ols = sm.OLS(
                    _yo[_oko], sm.add_constant(_Xo.loc[_oko], has_constant="add")
                ).fit()
                print(
                    f"  Clinical score: linear regression (OLS) on "
                    f"{len(train_clin_feat)} features, raw scale — R²="
                    f"{float(cc.clin_ols.rsquared):.3f}",
                    flush=True,
                )
            else:
                print(
                    f"  ⚠ Clinical OLS skipped: {int(_oko.sum())} rows / "
                    f"{len(train_clin_feat)} features",
                    flush=True,
                )


    cc.clin_score_tr = None
    with run_status.guard("clinical_score_train"):
        cc.clin_score_tr = _apply_clin_model(cc, data.train.clin)


    p_nomo_tr = None
    if cc.nomo is not None:
        p_nomo_tr = _expand_to_full(cc.nomo.train_prob, cc.nomo.df_train, len(data.train.label))
    p_comb_tr = None
    if cc.has_rs and p_nomo_tr is not None:
        p_comb_tr = p_nomo_tr
    if p_comb_tr is None:
        p_comb_tr = p_comb_map.get(cc.primary_comb)
    p_clin_tr, _ = _score_to_prob(cc.clin_score_tr, data.train.label, None)
    if not cc.has_rs and p_nomo_tr is not None:
        p_clin_tr = p_nomo_tr
    p_rad_map = {}
    for _sname, _svec in cc.tr_scores.items():
        _p_one, _ = _score_to_prob(_svec, data.train.label, None)
        if _p_one is not None:
            p_rad_map[str(_sname)] = _p_one
    p_rad_tr = p_rad_map.get("RadScore")
    if p_rad_tr is None and len(p_rad_map) == 1:
        # 单块分数名自定义（如 US）时，RadScore 令牌指向那一份。
        p_rad_tr = next(iter(p_rad_map.values()))

    cc.p_clin_tr = p_clin_tr
    cc.p_comb_tr = p_comb_tr
    cc.p_rad_map = p_rad_map
    cc.p_rad_tr = p_rad_tr


def _combined_train_eval(cc):
    """train 合并 ROC / 校准 / DCA（含 Reader 对照曲线）。"""
    data = cc.data
    merged_roc = cc.merged_roc
    p_clin_tr = cc.p_clin_tr
    p_comb_map = cc.p_comb_map
    p_comb_tr = cc.p_comb_tr
    p_rad_map = cc.p_rad_map
    res_train = cc.res_train
    val_mode = cc.val_mode





    # train：合并 ROC（入选特征 + 可选分数曲线 + Combined）/ 校准 / DCA
    ml_tr = merged_roc(
        data.train, _score_payload(res_train["rad"]), p_clin=p_clin_tr, p_comb=p_comb_tr,
        rad_res=res_train["rad"],
    )
    for _cname, _p in p_comb_map.items():
        if _cname != cc.primary_comb and _p is not None:
            ml_tr[_cname] = np.asarray(_p, dtype=float)
    if ml_tr:
        plot_roc(ml_tr, data.train.label, dataset_label="train", val_mode=val_mode)
        _maybe_td_rocs("train", ml_tr, data.train)

    # DCA：模型级概率 + Reader 对照（若有）
    ml_tr_dca = {}
    if p_clin_tr is not None:
        ml_tr_dca["Clinical"] = p_clin_tr
    for _sname, _p in p_rad_map.items():
        ml_tr_dca[_sname] = _p
    for _cname, _p in p_comb_map.items():
        if _p is not None:
            ml_tr_dca[_cname] = _p
    if p_comb_tr is not None:
        ml_tr_dca[cc.primary_comb] = p_comb_tr
    ml_tr_dca = _add_reader_to_dca(ml_tr_dca, _analysis_clin(data.train))
    cal_prob = p_comb_tr if cc.has_rs else p_clin_tr
    cal_name = "Combined" if cc.has_rs and p_comb_tr is not None else "Clinical"
    if getattr(cfg, "DO_CALIBRATION", False) and cal_prob is not None:
        plot_calibration(cal_prob, data.train.label,
                         model_name=cal_name, dataset_label="train",
                         recalibrate=False)
    if getattr(cfg, "DO_DCA", False) and ml_tr_dca:
        ok = np.ones(len(data.train.label), dtype=bool)
        for v in ml_tr_dca.values():
            ok &= np.isfinite(np.asarray(v, dtype=float))
        if ok.sum() >= 10:
            plot_dca({k: np.asarray(v)[ok] for k, v in ml_tr_dca.items()},
                     data.train.label[ok], dataset_label="train")


def _combined_validate(cc):
    """内部 test 循环 + 亚组/外验（锁死主模型；异常进 run_status.warn）。"""
    apply_train_rad = cc.apply_train_rad
    data = cc.data
    external_layers = cc.external_layers
    external_results = cc.external_results
    merged_roc = cc.merged_roc
    res_test = cc.res_test
    run_status = cc.run_status
    subgroup_results = cc.subgroup_results
    val_mode = cc.val_mode
    val_probs = cc.val_probs

    val_jobs = []
    val_probs: Dict[str, tuple] = {}
    if res_test is not None and len(data.test.label) > 0:
        val_jobs.append(("test", data.test, res_test["rad"]))

    for ds_label, layer, rad_layer in val_jobs:
        print(f"  Validation [{ds_label}]  VAL_MODE={val_mode}")
        if val_mode == "refit":
            p_c, p_r, p_comb, rs = _refit_val_scores(cc, layer, rad_layer)
        else:
            p_c, p_r, p_comb = _val_scores(cc, layer, rad_layer)
            rs = _score_payload(rad_layer)
        val_probs[ds_label] = (p_c, p_r, p_comb, layer)
        ml = merged_roc(layer, rs, p_clin=p_c, p_comb=p_comb, rad_res=rad_layer)
        if ml:
            plot_roc(ml, layer.label, dataset_label=ds_label, val_mode=val_mode)
            _maybe_td_rocs(ds_label, ml, layer)
        ml_dca = {}
        if p_c is not None:
            ml_dca["Clinical"] = p_c
        pmap = getattr(rad_layer, "score_probs", None) or {}
        if pmap:
            ml_dca.update(pmap)
        elif p_r is not None:
            ml_dca["RadScore"] = p_r
        if p_comb is not None:
            ml_dca["Combined"] = p_comb
        ml_dca = _add_reader_to_dca(ml_dca, _analysis_clin(layer))
        if getattr(cfg, "DO_CALIBRATION", False) and p_comb is not None:
            plot_calibration(
                p_comb, layer.label,
                model_name="Combined", dataset_label=ds_label,
                recalibrate=(val_mode == "apply_formula"),
            )
        if getattr(cfg, "DO_DCA", False) and ml_dca:
            ok = np.ones(len(layer.label), dtype=bool)
            for v in ml_dca.values():
                ok &= np.isfinite(np.asarray(v, dtype=float))
            if ok.sum() >= 10:
                plot_dca({k: np.asarray(v)[ok] for k, v in ml_dca.items()},
                         layer.label[ok], dataset_label=ds_label)

    if _subgroup_eval_mode():
        try:
            subgroup_results = _run_subgroup_eval(
                data=data,
                res_test=res_test,
                apply_radscore=apply_train_rad,
                score_layer=partial(_val_scores, cc),
                merged_roc=merged_roc,
                add_dca=_add_reader_to_dca,
                val_mode=_subgroup_val_mode(),
                refit_layer=partial(_refit_val_scores, cc),
            )
        except Exception as e:
            run_status.warn("subgroup", e)
    if external_layers:
        try:
            external_results = _run_external_eval(
                layers=external_layers,
                apply_radscore=apply_train_rad,
                score_layer=partial(_val_scores, cc),
                merged_roc=merged_roc,
                add_dca=_add_reader_to_dca,
                val_mode=_external_val_mode(),
                refit_layer=partial(_refit_val_scores, cc),
            )
        except Exception as e:
            run_status.warn("external", e)

    cc.external_results = external_results
    cc.subgroup_results = subgroup_results
    cc.val_probs = val_probs


def _combined_nri(cc):
    """NRI/IDI 各臂计算与 combined_info 组装。"""
    combined_info = cc.combined_info
    data = cc.data
    p_clin_tr = cc.p_clin_tr
    p_comb_tr = cc.p_comb_tr
    p_rad_map = cc.p_rad_map
    p_rad_tr = cc.p_rad_tr
    res_test = cc.res_test
    res_train = cc.res_train
    run_status = cc.run_status
    train_clin_feat = cc.train_clin_feat
    val_mode = cc.val_mode
    val_probs = cc.val_probs

    nri_blocks: List[dict] = []
    if getattr(cfg, "DO_NRI", False):
        gmap = group_label_map(data.train)
        old_spec = getattr(cfg, "NRI_MODEL_OLD", ["clinical"])
        new_spec = getattr(cfg, "NRI_MODEL_NEW", ["combined"])
        cutoff = getattr(cfg, "NRI_CUTOFF", [0.0, 0.3, 0.7, 1.0])
        arms = nri_old_arms(old_spec, score_names=list(cc.tr_scores))
        try:
            test_pack = val_probs.get("test")
            use_test = (
                test_pack is not None
                and test_pack[3] is not None
                and len(test_pack[3].label) >= 10
            )
            if use_test:
                p_c_n, p_r_n, p_comb_n, nri_layer = test_pack
                y_nri = nri_layer.label
                layer_name = "test"
                apparent = False
                gmap = group_label_map(nri_layer)
            else:
                p_c_n, p_r_n, p_comb_n = p_clin_tr, p_rad_tr, p_comb_tr
                y_nri = data.train.label
                layer_name = "train"
                apparent = True
                gmap = group_label_map(data.train)
        except Exception as e:
            run_status.warn("NRI", e)
            use_test = False
            arms = []
        reader = getattr(cfg, "READER_COMPARE_COL", None)
        # 组学分数在评估层的概率与分数向量：NRI/IDI 旧模型可写成分数名或其展示名。
        score_probs = (
            dict(getattr(res_test["rad"], "score_probs", None) or {})
            if use_test else dict(p_rad_map)
        )
        _score_vecs = _score_payload(res_test["rad"] if use_test else res_train["rad"])
        score_vecs = (
            _score_vecs if isinstance(_score_vecs, dict)
            else ({"RadScore": _score_vecs} if _score_vecs is not None else {})
        )
        # 阅片配对：NRI_MODEL_OLD / NRI_MODEL_NEW 一一对应时逐对比较
        # （Reader1_without → Reader1_with、Reader2_without → Reader2_with），
        # 不再把两个新模型合成一个模型对上每一侧。
        _new_per_arm, _paired = nri_pair_new_specs(new_spec, arms)
        if _paired:
            print(f"  NRI/IDI pairing: old/new 一一对应（{len(arms)} 对）")
        for i, arm in enumerate(arms):
            new_arm = _new_per_arm[i]
            new_label = nri_new_label(new_arm)
            label = arm[0] if len(arm) == 1 else ", ".join(arm)
            slug = _nri_slug(label)
            try:
                print(
                    f"  NRI/IDI layer={layer_name} apparent={apparent}  "
                    f"old={arm} new={new_arm}"
                    + (f"  reader={reader}" if reader else "")
                )
                p_old = _spec_to_prob(
                    arm, p_c_n, p_r_n, p_comb_n, score_probs=score_probs,
                )
                p_new = _spec_to_prob(
                    new_arm, p_c_n, p_r_n, p_comb_n, score_probs=score_probs,
                )
                if p_old is not None and p_new is not None:
                    nri_one = nri_from_probs(
                        p_old, p_new, y_nri, cutoff=cutoff, seed=cfg.SEED,
                        apparent=apparent, layer=layer_name,
                    )
                else:
                    # 自选列（如阅片列）可能在 SKIP_CLIN_FEATURES 里：建模帧没有，从本层的
                    # pre_skip_clin 补回来，NRI/IDI 才认这些列名。
                    frame_clin = _analysis_clin(nri_layer if use_test else data.train)
                    frame_rad = (
                        res_test["rad"].radscore if use_test else res_train["rad"].radscore
                    )
                    x1 = resolve_model_frame(
                        arm, frame_clin, train_clin_feat,
                        frame_rad, side_name="NRI_OLD",
                        score_payload=score_vecs,
                    )
                    x2 = resolve_model_frame(
                        new_arm, frame_clin, train_clin_feat,
                        frame_rad, side_name="NRI_NEW",
                        score_payload=score_vecs,
                    )
                    nri_one = nri(
                        x1, x2, y_nri, cutoff=cutoff, seed=cfg.SEED,
                        apparent=True, layer=layer_name + "+refit",
                    )
                print(
                    f"  NRI [{label}] total = {nri_one['NRI_total']:.4f}  "
                    f"(n={nri_one.get('n_used')}  bins={nri_one.get('n_risk_bins')}  "
                    f"cutoff={nri_one.get('cutoff')})"
                )
                chord_label = layer_name if i == 0 else f"{layer_name}_{slug}"
                counts = nri_one.get("chord_counts")
                n0, n1 = gmap.get(0, "Negative"), gmap.get(1, "Positive")
                chord_file = ""
                if counts and sum(counts) > 0:
                    chord_a, chord_b, chord_c, chord_d = chord_sector_labels(n0, n1)
                    cir_plot(
                        counts,
                        a=chord_a,
                        b=chord_b,
                        c=chord_c,
                        d=chord_d,
                        title_0=f"Reclassification ({n0})",
                        title_1=f"Reclassification ({n1})",
                        dataset_label=chord_label,
                    )
                    chord_file = f"chord_{chord_label}.png"
                nri_one["group_labels"] = gmap
                idi_one = None
                idi_file = ""
                try:
                    if nri_one.get("p_old") is None:
                        raise RuntimeError("IDI skipped: no locked NRI probabilities")
                    idi_one = idi_from_probs(
                        nri_one["p_old"], nri_one["p_new"], nri_one["y"],
                        seed=cfg.SEED,
                        apparent=bool(nri_one.get("apparent")),
                        layer=str(nri_one.get("layer") or ""),
                    )
                    print(
                        f"  IDI [{label}] ({idi_one.get('layer')} N={idi_one.get('n_used')}) "
                        f"= {idi_one['IDI']:.4f}  "
                        f"(95% CI {idi_one['IDI_CI_low']:.4f}–{idi_one['IDI_CI_high']:.4f})"
                    )
                    idi_one["group_labels"] = gmap
                    idi_stem = "idi" if i == 0 else f"idi_{slug}"
                    plot_idi(
                        idi_one,
                        dataset_label=str(nri_one.get("layer") or layer_name),
                        group_labels=gmap,
                        file_stem=idi_stem,
                    )
                    idi_file = f"{idi_stem}.png"
                except Exception as e:
                    run_status.warn(f"IDI {label}", e)
                nri_blocks.append({
                    "nri": nri_one,
                    "idi": idi_one,
                    "old_label": label,
                    "new_label": new_label,
                    "chord_file": chord_file,
                    "idi_file": idi_file,
                })
            except Exception as e:
                run_status.warn(f"NRI {label}", e)

    nri_result = nri_blocks[0]["nri"] if nri_blocks else None
    idi_result = nri_blocks[0]["idi"] if nri_blocks else None
    combined_info = {
        "nomo": cc.nomo,
        "nri": nri_result,
        "idi": idi_result,
        "nri_blocks": nri_blocks,
        "group_labels": group_label_map(data.train),
        "clin_feat_combined": cc.clin_feat_combined,
        "p_clin_tr": p_clin_tr,
        "p_rad_tr": p_rad_tr,
        "clin_score_all": None,
        "comb_score_all": None,
        "val_mode": val_mode,
    }

    cc.combined_info = combined_info


def _combined_all_scores(cc):
    """全队列 Clinical/Combined 分数，供 E/F correlation 复用。"""
    combined_info = cc.combined_info
    data = cc.data
    res_all = cc.res_all
    res_train = cc.res_train
    run_status = cc.run_status
    train_clin_feat = cc.train_clin_feat

    with run_status.guard("clinical_score_all"):
        if res_train["clin"].model is not None and len(train_clin_feat) > 0:
            Xa = sm.add_constant(
                data.all.clin[train_clin_feat].apply(pd.to_numeric, errors="coerce")
            )
            cols = [c for c in res_train["clin"].model.params.index if c in Xa.columns]
            combined_info["clin_score_all"] = (
                res_train["clin"].model.predict(Xa[cols], which="linear").to_numpy()
            )
    with run_status.guard("combined_score_all"):
        if cc.nomo is not None and cc.nomo.model is not None:
            feats = list(cc.nomo.features)
            Xc = _nomo_frame(cc, data.all)
            smap_all = radiomics.score_map(res_all["rad"])
            for f in feats:
                if f in smap_all:
                    Xc[f] = np.asarray(smap_all[f], dtype=float)
            use = [f for f in feats if f in Xc.columns]
            Xm = sm.add_constant(Xc[use].apply(pd.to_numeric, errors="coerce"))
            cols = [c for c in cc.nomo.model.params.index if c in Xm.columns]
            combined_info["comb_score_all"] = (
                cc.nomo.model.predict(Xm[cols], which="linear").to_numpy()
            )


def _fallback_dca_layer(layer, dataset_label: str) -> None:
    """无联合模型回退的 DCA：用阅片列原始 0/1 值走主路径 DCA 例程。

    DCA_CURVES 里的列可以来自建模帧，也可以是被 SKIP_CLIN_FEATURES 丢掉、
    由 ``_analysis_clin`` 从 pre_skip_clin 补回的阅片/病理对照列。
    """
    if not bool(getattr(cfg, "DO_DCA", False)):
        return
    ml_dca = _add_reader_to_dca({}, _analysis_clin(layer))
    if not ml_dca:
        return
    ok = np.ones(len(layer.label), dtype=bool)
    for value in ml_dca.values():
        ok &= np.isfinite(np.asarray(value, dtype=float))
    if int(ok.sum()) < 10:
        print(
            f"  ⚠ DCA [{dataset_label}] fallback: 有效 n={int(ok.sum())} < 10 — skip",
            flush=True,
        )
        return
    plot_dca(
        {k: np.asarray(v)[ok] for k, v in ml_dca.items()},
        layer.label[ok],
        dataset_label=dataset_label,
    )


def _fallback_nri_blocks(cc) -> list:
    """无联合模型回退的 NRI/IDI：阅片列原始 0/1 值作为锁定风险。

    逐层（test 优先，其次 train）输出；每个 NRI_MODEL_OLD 与对应的
    NRI_MODEL_NEW 一一配对各算一份。test 是锁死模型的评估层
    （apparent=False），train 是 development 层（apparent=True）。
    """
    data = cc.data
    res_test = cc.res_test
    run_status = cc.run_status

    old_spec = getattr(cfg, "NRI_MODEL_OLD", ["clinical"])
    new_spec = getattr(cfg, "NRI_MODEL_NEW", ["combined"])
    cutoff = getattr(cfg, "NRI_CUTOFF", [0.0, 0.3, 0.7, 1.0])

    reader_pool: list = []
    for key in ("READER_COLS", "FORCE_CLIN_FOR_ROC", "DCA_CURVES"):
        for name in list(getattr(cfg, key, None) or []):
            text = str(name).strip()
            if text and text not in reader_pool:
                reader_pool.append(text)
    arms = nri_old_arms(old_spec, readers=reader_pool, score_names=list(cc.tr_scores))
    new_per_arm, paired = nri_pair_new_specs(new_spec, arms)
    if paired:
        print(f"  NRI/IDI pairing: old/new 一一对应（{len(arms)} 对）", flush=True)

    jobs: list = []
    if res_test is not None and getattr(data, "test", None) is not None \
            and len(data.test.label) >= 10:
        jobs.append(("test", data.test, False))
    if getattr(data, "train", None) is not None and len(data.train.label) >= 10:
        jobs.append(("train", data.train, True))

    blocks: list = []
    for layer_name, layer, apparent in jobs:
        frame = _analysis_clin(layer)
        y_layer = np.asarray(layer.label)
        gmap = group_label_map(layer)
        for i, arm in enumerate(arms):
            new_arm = new_per_arm[i]
            new_label = nri_new_label(new_arm)
            label = arm[0] if len(arm) == 1 else ", ".join(arm)
            slug = _nri_slug(label)
            try:
                print(
                    f"  NRI/IDI fallback layer={layer_name} apparent={apparent}  "
                    f"old={arm} new={new_arm}",
                    flush=True,
                )
                x1 = resolve_model_frame(
                    arm, frame, [], None,
                    side_name="NRI_OLD", score_payload=None,
                )
                x2 = resolve_model_frame(
                    new_arm, frame, [], None,
                    side_name="NRI_NEW", score_payload=None,
                )
                if x1.shape[1] != 1 or x2.shape[1] != 1:
                    raise ValueError(
                        "fallback NRI/IDI 需要一侧一列阅片列；"
                        f"old={list(x1.columns)} new={list(x2.columns)}"
                    )
                p_old = pd.to_numeric(
                    x1.iloc[:, 0], errors="coerce"
                ).to_numpy(dtype=float)
                p_new = pd.to_numeric(
                    x2.iloc[:, 0], errors="coerce"
                ).to_numpy(dtype=float)
                nri_one = nri_from_probs(
                    p_old, p_new, y_layer, cutoff=cutoff, seed=cfg.SEED,
                    apparent=apparent, layer=layer_name,
                )
                print(
                    f"  NRI [{label}] total = {nri_one['NRI_total']:.4f}  "
                    f"(layer={layer_name} apparent={apparent} "
                    f"n={nri_one.get('n_used')} bins={nri_one.get('n_risk_bins')} "
                    f"cutoff={nri_one.get('cutoff')})",
                    flush=True,
                )
                chord_label = layer_name if i == 0 else f"{layer_name}_{slug}"
                counts = nri_one.get("chord_counts")
                chord_file = ""
                if counts and sum(counts) > 0:
                    n0, n1 = gmap.get(0, "Negative"), gmap.get(1, "Positive")
                    chord_a, chord_b, chord_c, chord_d = chord_sector_labels(n0, n1)
                    cir_plot(
                        counts,
                        a=chord_a,
                        b=chord_b,
                        c=chord_c,
                        d=chord_d,
                        title_0=f"Reclassification ({n0})",
                        title_1=f"Reclassification ({n1})",
                        dataset_label=chord_label,
                    )
                    chord_file = f"chord_{chord_label}.png"
                nri_one["group_labels"] = gmap
                idi_one = None
                idi_file = ""
                try:
                    idi_one = idi_from_probs(
                        nri_one["p_old"], nri_one["p_new"], nri_one["y"],
                        seed=cfg.SEED, apparent=apparent, layer=layer_name,
                    )
                    print(
                        f"  IDI [{label}] ({layer_name} N={idi_one.get('n_used')}) "
                        f"= {idi_one['IDI']:.4f}  "
                        f"(95% CI {idi_one['IDI_CI_low']:.4f}–{idi_one['IDI_CI_high']:.4f})",
                        flush=True,
                    )
                    idi_one["group_labels"] = gmap
                    if layer_name == "test":
                        idi_stem = "idi" if i == 0 else f"idi_{slug}"
                    else:
                        idi_stem = (
                            f"idi_{layer_name}" if i == 0
                            else f"idi_{layer_name}_{slug}"
                        )
                    plot_idi(
                        idi_one,
                        dataset_label=layer_name,
                        group_labels=gmap,
                        file_stem=idi_stem,
                    )
                    idi_file = f"{idi_stem}.png"
                except Exception as exc:
                    run_status.warn(
                        f"IDI {layer_name} {label}", exc,
                    )
                blocks.append({
                    "nri": nri_one,
                    "idi": idi_one,
                    "old_label": label,
                    "new_label": new_label,
                    "chord_file": chord_file,
                    "idi_file": idi_file,
                })
            except Exception as exc:
                run_status.warn(f"NRI {layer_name} {label}", exc)
    return blocks


def _combined_fallback(cc):
    """无联合模型回退：入选特征/ROC + 阅片列 DCA 与 NRI/IDI。

    没有 Clinical / RadScore / Combined 概率时，DCA 与 NRI/IDI 仍从
    ``_analysis_clin`` 取 FORCE_CLIN_FOR_ROC / DCA_CURVES 的阅片列（0/1）
    直接跑主路径的 plot_dca、nri_from_probs、idi_from_probs 例程；不会在
    配置里强造任何 Clinical 模型。
    """
    apply_train_rad = cc.apply_train_rad
    data = cc.data
    external_layers = cc.external_layers
    external_results = cc.external_results
    merged_roc = cc.merged_roc
    res_test = cc.res_test
    res_train = cc.res_train
    run_status = cc.run_status
    subgroup_results = cc.subgroup_results
    val_mode = cc.val_mode

    ml_tr = merged_roc(data.train, _score_payload(res_train["rad"]),
                               rad_res=res_train["rad"])
    if ml_tr:
        plot_roc(ml_tr, data.train.label, dataset_label="train", val_mode=val_mode)
        _maybe_td_rocs("train", ml_tr, data.train)
    val_jobs_nc = []
    if res_test is not None and len(data.test.label) > 0:
        val_jobs_nc.append(("test", data.test, res_test["rad"]))
    for ds_label, layer, rad_layer in val_jobs_nc:
        rs = _score_payload(rad_layer)
        if val_mode == "refit":
            rs = _validation_radscore(layer, rad_layer, res_train)
        ml_e = merged_roc(layer, rs, rad_res=rad_layer)
        if ml_e:
            plot_roc(ml_e, layer.label, dataset_label=ds_label, val_mode=val_mode)
            _maybe_td_rocs(ds_label, ml_e, layer)

    # 无联合模型时，阅片列/对照列仍走主路径 DCA 与 NRI/IDI。
    _fallback_dca_layer(data.train, "train")
    if res_test is not None and len(data.test.label) > 0:
        _fallback_dca_layer(data.test, "test")

    nri_blocks: list = []
    if getattr(cfg, "DO_NRI", False):
        nri_blocks = _fallback_nri_blocks(cc)
        nri_result = nri_blocks[0]["nri"] if nri_blocks else None
        idi_result = nri_blocks[0]["idi"] if nri_blocks else None
        cc.combined_info = {
            "nomo": cc.nomo,
            "nri": nri_result,
            "idi": idi_result,
            "nri_blocks": nri_blocks,
            "group_labels": group_label_map(data.train),
            "clin_feat_combined": cc.clin_feat_combined,
            "p_clin_tr": None,
            "p_rad_tr": None,
            "clin_score_all": None,
            "comb_score_all": None,
            "val_mode": cc.val_mode,
        }



    if _subgroup_eval_mode():
        with run_status.guard("subgroup"):
            subgroup_results = _run_subgroup_eval(
                data=data,
                res_test=res_test,
                apply_radscore=apply_train_rad,
                score_layer=_score_nc,
                merged_roc=merged_roc,
                add_dca=None,
                val_mode=_subgroup_val_mode(),
                refit_layer=partial(_refit_nc, cc),
            )
    if external_layers:
        with run_status.guard("external"):
            external_results = _run_external_eval(
                layers=external_layers,
                apply_radscore=apply_train_rad,
                score_layer=_score_nc,
                merged_roc=merged_roc,
                add_dca=None,
                val_mode=_external_val_mode(),
                refit_layer=partial(_refit_nc, cc),
            )

    cc.external_results = external_results
    cc.subgroup_results = subgroup_results


def phase_combined_models(ctx: PipelineContext, merged_roc, apply_train_rad) -> None:
    """联合模型主路径（Clin + RadScore / 列线图）与无联合模型回退。

    覆盖：入选特征、comb_specs、nomogram、训练概率、train ROC/DCA/Calibration、
    test/subgroup/external 验证循环、NRI/IDI、combined_info 组装与全队列分数。

    编排（正序；无联合模型时走最后一步兜底）：
      _combined_features    入选特征 / comb_specs / p_comb_map
      _combined_nomogram    列线图（分数或拟合前入选特征，按 NOMOGRAM_SOURCE）
      _combined_train_probs 临床 OLS 与 train 的 Clinical/RadScore/Combined 概率
      _combined_train_eval  train 合并 ROC / 校准 / DCA（含 Reader 对照）
      _combined_validate    内部 test 循环 + 亚组 / 外验（锁死主模型）
      _combined_nri         NRI/IDI 各臂 + combined_info 组装
      _combined_all_scores  全队列 Clinical/Combined 分数（correlation 用）
      _combined_fallback    无联合模型回退（do_nomo=False 且无 RadScore 且无临床入选）

    11 个闭包已提到模块级（首参 ``cc`` 为 CombinedCtx）；本函数只做编排与状态写入。

    输入: ctx.data / ctx.res_all / ctx.res_train / ctx.res_test / ctx.external_layers /
          ctx.val_mode / ctx.run_status / ctx.train_clin_feat
    额外: merged_roc（partial 的 ROC 装配）/ apply_train_rad（partial 的 train 公式）
    开关: DO_NOMOGRAM / NOMOGRAM_SOURCE / DO_NRI / DO_CALIBRATION / DO_DCA / NRI_*
    落盘: 下层函数负责（ROC/DCA/校准/NRI 图与表）
    账本: clinical_ols / clinical_score_train / clinical_score_all / combined_score_all /
          val_clinical_score ×3 / subgroup / external
    输出: 写回 ctx.combined_info / ctx.subgroup_results / ctx.external_results
    """
    data = ctx.data
    res_all = ctx.res_all
    res_train = ctx.res_train
    res_test = ctx.res_test
    external_layers = ctx.external_layers
    val_mode = ctx.val_mode
    run_status = ctx.run_status
    train_clin_feat = ctx.train_clin_feat
    cc = CombinedCtx(
        data=data,
        res_all=res_all,
        res_train=res_train,
        res_test=res_test,
        external_layers=external_layers,
        val_mode=val_mode,
        run_status=run_status,
        train_clin_feat=train_clin_feat,
        merged_roc=merged_roc,
        apply_train_rad=apply_train_rad,
        subgroup_results=ctx.subgroup_results,
        external_results=ctx.external_results,
    )
    cc.tr_scores = radiomics.score_map(res_train["rad"])
    radiomics.register_score_display(res_train["rad"])
    # 临床分数名（数据预览角色表里设）：只改图例/表头显示，内部键仍是 Clinical。
    _clin_disp = str(getattr(cfg, "CLIN_SCORE", "") or "").strip()
    if _clin_disp and _clin_disp != "Clinical":
        radiomics.SCORE_DISPLAY["Clinical"] = _clin_disp
        print(f"  Clinical score display name: {_clin_disp}", flush=True)
    cc.has_rs = bool(cc.tr_scores)
    cc.do_nomo = bool(getattr(cfg, "DO_NOMOGRAM", True))
    if cc.do_nomo or cc.has_rs or train_clin_feat:
        _combined_features(cc)
        _combined_nomogram(cc)
        _combined_train_probs(cc)
        _combined_train_eval(cc)
        _combined_validate(cc)
        _combined_nri(cc)
        _combined_all_scores(cc)
    else:
        _combined_fallback(cc)
    ctx.combined_info = cc.combined_info
    ctx.subgroup_results = cc.subgroup_results
    ctx.external_results = cc.external_results
