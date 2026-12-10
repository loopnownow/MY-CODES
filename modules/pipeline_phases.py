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
import pandas as pd
import statsmodels.api as sm

from modules import config as cfg
from modules.pipeline_core import (
    RunStatus,
    _maybe_td_rocs,
    _parse_pairwise,
    _apply_train_radscore,
    _resolve_external_specs,
    _vectors_for_roc_names,
    group_label_map,
    run_analysis,
)
from modules.stats import data_io
from modules.stats import radiomics
from modules.stats.false_class import (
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
    if not bool(getattr(cfg, "DO_ADVANCED", True)):
        print("  DO_ADVANCED=False — skip DAG / SHAP / mediation.")
    else:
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

def phase_reader_agreement(ctx: PipelineContext) -> Any:
    """读者一致性（DO_READER_AGREEMENT）。

    输入: ctx.data / ctx.run_status
    开关: cfg.DO_READER_AGREEMENT / AGREEMENT_GOLD_COL / TRAIN_RATIO
    落盘: run_reader_agreement 内部负责
    账本: warn "reader"
    输出: 返回 agreement_info 并写回 ctx.agreement_info
    """
    data = ctx.data
    run_status = ctx.run_status
    agreement_info = None
    if bool(getattr(cfg, "DO_READER_AGREEMENT", False)):
        try:
            from modules.stats.reader_agreement import (
                normalize_circles,
                run_reader_agreement,
            )

            # OUTCOME_COLS are implicit-SKIP'd and dropped from data.all.clin.
            # cox_clin restores GROUP_SOURCE_COL / AGREEMENT_GOLD_COL as original
            # strings from the pre-encode source (t2777u).
            _agree_clin = data.all.clin
            _cox = getattr(data, "cox_clin", None)
            _golds = {
                str(getattr(cfg, "AGREEMENT_GOLD_COL", "Pathology") or "Pathology").strip()
            }
            for _circ in normalize_circles():
                _g = str(_circ.get("gold_col") or "").strip()
                if _g:
                    _golds.add(_g)
            _missing = [
                g for g in sorted(_golds)
                if g and _agree_clin is not None and g not in _agree_clin.columns
            ]
            if (
                _missing
                and _cox is not None
                and all(g in _cox.columns for g in _missing)
            ):
                _agree_clin = _cox
                print(
                    "  reader_agreement: gold "
                    + ",".join(_missing)
                    + " restored from cox_clin (SKIP-dropped on modeling frame)"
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
                ml_dca = add_dca(ml_dca, sub.clin)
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
            ml_dca = add_dca(ml_dca, layer.clin)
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
