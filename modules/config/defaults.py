"""Safe defaults for every settings.ini key used by modules.

Import of `modules.config` must succeed without a project settings.ini.
Project ini values overlay these; missing keys keep the defaults below.
"""
from __future__ import annotations

from typing import Any

# Keys listed in ini_io.INI_SECTIONS plus runtime slots used at import/call time.
DEFAULT_SETTINGS: dict[str, Any] = {
    # repro
    "DO_REPRO": True,
    "DRY_RUN": False,
    "SEED": 66666,
    "TRAIN_RATIO": 0.7,
    "SPLIT_COL": "",
    # io
    "DO_IO": True,
    "INPUT": "data_merged.xlsx",
    "MODULES_DIR": "",
    "RAD_SHEET": "rad",
    "CLIN_SHEET": "cln",
    "QC_SHEET": "qc",
    "ICC_SHEET": "icc",
    "RAD_ID_COL": "Patient_ID",
    "CLIN_ID_COL": "Patient_ID",
    # 数据预览角色表的分数名 / ID 列；空串=按下面的默认口径（Clinical / 工作表名）显示。
    "CLIN_SCORE": "",
    "QC_ID_COL": "",
    "QC_SCORE": "",
    "ICC_ID_COL": "",
    "ICC_SCORE": "",
    "CLIN_PATH": "",
    "RAD_PATH": "",
    # LABEL_COL retired (standard v1): the configured ID column is the label column.
    "OUT_DIR": "",
    "PNG_DIR": "PNG",
    "OUTCOME_OUT_SUBDIR": True,
    "EXTERNAL_FILE": "",
    "EXTERNAL_CLIN_SHEET": "cln",
    "EXTERNAL_RAD_SHEET": "rad",
    "USE_INTERNAL_SPLIT_WHEN_EXTERNAL": True,
    "OUTCOME_COLS": [],
    "OUTCOME_OVERRIDES": {},
    "PAIRWISE_OVERRIDES": {},
    "SKIP_CLIN_FEATURES": [],
    "SUBPROJECT_BY_OUTCOME": {},
    "GROUP_COL_KEYWORD": "Group",
    "POSITIVE_GROUP_LABEL": "",
    "GROUP_DISPLAY_POS": "",
    # 缺键=开。只决定结果 HTML 是否写出这两节，不改队列、拆分和建模。
    "DO_BASELINE_ALL": True,
    "DO_BASELINE_TRAIN_TEST": True,
    # 缺键=关。开=把结果页里的每一张表另存为 {结果夹}/Tables{子项目}.xlsx（一表一 sheet）。
    "SAVE_TABLES": False,
    "GROUP_DISPLAY_NEG": "",
    "EXTERNAL_TESTS": [],
    "DO_EXCLUDE_SAMPLES": False,
    # 排除名单 xlsx。空=默认该结局结果夹 false_classification.xlsx。一个写成字符串，多个写成列表。
    "EXCLUDE_FILE": "",
    "EXCLUDE_SHEET": "",
    "EXCLUDE_COL": "",
    "EXCLUDE_ROW": "",
    "EXCLUDE_IDS": [],
    # 每个排除文件自己的 sheet / 列 / 内容：[{file, sheet, col, row}]。
    # 空 = 旧口径（EXCLUDE_SHEET / COL / ROW 一套套到 EXCLUDE_FILE 的全部文件）。
    "EXCLUDE_TESTS": [],
    "READER_VALUE_MAP": {},
    "OUTCOME_BINARIZE": {},
    "GROUP_KEEP": [],
    "PAIRWISE_GROUPS": [],
    "PAIRWISE_ALL": False,
    "GROUP_FROM_ID": False,
    "GROUP_FROM_ID_SEP": "_",
    "GROUP_LEVEL_DISPLAY": {},
    "SUBGROUP_COL": "",
    "VAL_MODE": "lock_threshold",
    "SUBGROUP_VAL_MODE": "",
    "EXTERNAL_VAL_MODE": "lock_threshold",
    "GROUP_SOURCE_COL": "",
    # clin
    "DO_CLIN": True,
    # 只关结果里的表。不改入模变量和筛选。缺键=开。
    "DO_UNI_LOGISTIC_TABLE": True,
    "DO_MV_LOGISTIC_TABLE": True,
    "TABLE1_P_THRESHOLD": 0.1,
    # auto = legacy (2-group Shapiro switch; >=3 mean+/-SD+ANOVA+LSD).
    # mean_sd / median_iqr force one contract for all group counts.
    "TABLE1_CONTINUOUS": "auto",
    # False = legacy sparse RxC Monte Carlo; True = Fisher exact (2x2 fisher_exact;
    # larger tables Freeman-Halton via gammaln when feasible, else MC fallback).
    "TABLE1_CAT_EXACT": False,
    # 水平数≤此值→计数；>此值→计量。CLIN_FORCE_CATEGORICAL 强制计数覆盖本阈值。
    "ORDINAL_MAX_LEVELS": 5,
    "CLIN_FORCE_CONTINUOUS": [],
    "CLIN_FORCE_CATEGORICAL": [],
    "FORCE_REMOVE_FEATURES": [],
    "FORCE_INTER_FEATURES": [],
    "FORCE_MODEL_FEATURES": [],
    "READER_COLS": [],
    "RAD_ID_COLS": ["Patient_ID"],
    "DO_FIRTH": False,
    # ancova / mlr / partial — switch off or empty outcomes means the module does not run
    "DO_ANCOVA": False,
    "ANCOVA_OUTCOMES": [],
    "ANCOVA_GROUP": "Group",
    "ANCOVA_COVARIATES": [],
    "DO_MLR": False,
    "MLR_OUTCOMES": [],
    "MLR_GROUP": "Group",
    "MLR_COVARIATES": [],
    "DO_PARTIAL": False,
    "PARTIAL_X": [],
    "PARTIAL_Y": [],
    "PARTIAL_CONTROLS": [],
    "PARTIAL_METHOD": "spearman",
    "PARTIAL_GROUP": "",
    # switch
    "DO_FALSE_CLASS": True,
    # 外验逐例错分块：给 false_classification.xlsx 追加 false_classification_ext 工作表
    # （锁定训练阈值口径，只读当次 ROC 概率，不在外验上重拟合）。默认关，避免动既有课题产物。
    "FALSE_CLASS_EXTERNAL": False,
    "DO_FDR": False,
    "DO_FWER": False,
    "BOOTSTRAP_N": 1000,
    "VIF_THRESHOLD_WARN": 5.0,
    "DO_DROP_DERIVED": False,
    "ENABLE_CORR_FILTER": True,
    "DO_FIGURE_PANELS": True,
    "QC_HTML": "ref/qc.html",
    "DO_ICC_FILTER": True,
    "LASSO_CACHE": True,
    "ICC_THRESHOLD": 0.75,
    "ICC_FEATURE_COL": "Pictologics_feature",
    "ICC_INTRA_COL": "intra_ICC",
    "ICC_INTER_COL": "inter_ICC",
    "ICC_REQUIRE_ROW": False,
    "DO_COMBINED_MODEL": True,
    "DO_NOMOGRAM": True,
    # 列线图自变量来源：post=线性拟合后分数（默认）；pre=线性拟合前入选特征；
    # both=分数 + 拟合前特征一起（共线，仅探索用）。
    "NOMOGRAM_SOURCE": "post",
    "DO_CALIBRATION": True,
    "ROC_MV_P_THRESHOLD": 0.05,
    "FORCE_CLIN_FOR_ROC": [],
    "ROC_PLOT_EXCLUDE": [],
    # ROC 图：画线性拟合前的入选特征（临床 + 组学各一条）；分数曲线另由下一条控制。默认不画。
    "ROC_PLOT_FEATURES": False,
    # ROC 图：画分数曲线（Clinical / RadScore / 各块分数）。默认画（正式 ROC 口径）。
    "ROC_PLOT_SCORE_CURVES": True,
    "DO_DCA": True,
    "DCA_CURVES": ["Clinical", "RadScore", "Combined"],
    "DO_NRI": False,
    # Landmark：同一套分数 × 各时间点状态列。与 IPCW 时间依赖性 ROC 分开。
    "DO_LANDMARK_ROC": False,
    # IPCW 累积/动态 AUC。字段用 TD_IPCW_*，与 Landmark 的 TD_ROC_* 分开。
    "DO_TIME_DEPENDENT_ROC": False,
    # Landmark 时间列名，与 TD_ROC_STATUS_COLS 逐行成对。空位=按状态列名取窗口月。
    "TD_ROC_TIMES": "",
    # Landmark 状态列名，一行一个时间点。不再是时间→列的字典。
    "TD_ROC_STATUS_COLS": "",
    "TD_IPCW_TIME_COL": "ipcw_time",
    "TD_IPCW_STATUS_COL": "ipcw_status",
    "TD_IPCW_HORIZONS": [3, 6, 12, 24],
    # two internal cuts → low / intermediate / high
    "NRI_CUTOFF": [0.0, 0.3, 0.7, 1.0],
    "NRI_MODEL_OLD": ["clinical"],
    "NRI_MODEL_NEW": ["combined"],
    "CORR_PREDICTORS": ["RadScore", "Clinical", "Combined"],
    "CORR_REFS": [],
    "CORR_E_REF": "Age",
    "CORR_F_REF": "Group",
    "OUTCOME_READER_COMPARE": {},
    "READER_COMPARE_COL": None,
    "READER_ALL_IN_ROC": False,
    # Multiclass reader/model vs pathology agreement (default OFF).
    "DO_READER_AGREEMENT": False,
    # Each circle: name, reader_cols, exclude_flag_col, optional subsets / notes.
    # Do not put comparison circles into OUTCOME_COLS.
    "AGREEMENT_CIRCLES": [],
    "AGREEMENT_GOLD_COL": "Pathology",
    "AGREEMENT_CATEGORY_ORDER": ["SCC", "BCC", "MM", "AK", "SK", "CN", "Other"],
    # null/unweighted | linear | quadratic
    "AGREEMENT_KAPPA_WEIGHTS": None,
    "AGREEMENT_DESCRIPTIVE_CLASSES": ["MM"],
    "AGREEMENT_DESCRIPTIVE_MAX_N": 4,
    "AGREEMENT_ID_COL": "files",
    "AGREEMENT_EXCLUDE_ROW": ["True"],
    "AGREEMENT_PENDING_NOTE": (
        "Pending-review items run under the current encoding and are noted here."
    ),
    "NRI_OLD_COL": "",
    "NRI_NEW_COL": "",
    # surv
    "DO_SURVIVAL": False,
    "SURVIVAL_TIME_COL": "",
    "SURVIVAL_TIME_UNIT": "months",
    "DO_SURVIVAL_BY_RISK": True,
    # Clinical-group KM (e.g. Geometry). Empty SURVIVAL_GROUP_COL -> Group series.
    "DO_SURVIVAL_BY_GROUP": False,
    "SURVIVAL_GROUP_COL": "",
    "DO_COX": False,
    # Ties for multivariable / piecewise Cox (PHReg). Legacy fit_cox_ph follows this too.
    "COX_TIES": "breslow",
    # Declarative multivariable Cox (default off = legacy risk-score Cox only).
    "DO_COX_MODELS": False,
    # [{id, label?, terms: [col or "C(col)"], ref?: {col: level}}]
    "COX_MODELS": [],
    "COX_FACTOR_REF": {},
    # Nested LR: [{id, full, reduced, df?}]; reduced "" = intercept-only.
    "COX_LR_TESTS": [],
    "DO_COX_PIECEWISE": False,
    "COX_PIECEWISE_CUT": 730.5,
    # [{id, exposure, covariates: [...]}]
    "COX_PIECEWISE": [],
    "DO_COX_STABILITY": False,
    "COX_BOOTSTRAP_N": 1000,
    "COX_STABILITY_MODEL": "",
    "COX_STABILITY_TERM": "",
    # advanced
    "DO_ADVANCED": True,
    "DO_DAG": False,
    "DO_SHAP": False,
    "DO_MEDIATION": False,
    "SHAP_MAX_SAMPLES": 200,
    # kept as alias fallback for old overlays / code; console field removed
    "MEDIATION_BOOTSTRAP": 1000,
    "DAG_NODES": [],
    "DAG_EDGES": [],
    "DAG_MEDIATION_HIGHLIGHT": [],
    "MEDIATION_PATHS": [],
    # rad
    "DO_LASSO": True,
    "DO_RAD_LOGISTIC": False,
    "RAD_LOGIT_UNI_P": 0.1,
    "RAD_LOGIT_MV_P": 0.05,
    "DO_RAD_FIRTH": False,
    "RAD_FEATURE_SOURCE": "both",
    "RAD_COR_CUTOFF": 0.95,
    # 组学预处理是否在插补后做 z-score 中心化/缩放；False 只用插补后的原始尺度。
    "RAD_NORMALIZE": True,
    "ALPHA": 1.0,
    "LASSO_NFOLDS": 10,
    "LASSO_N_LAMBDAS": 15,
    "LASSO_MAX_ITER": 500,
    "LASSO_N_JOBS": -1,
    "LASSO_C_MAX": 50.0,
    "LASSO_C_MIN": 1e-3,
    "LASSO_TOL": 1e-3,
    "LASSO_PREFILTER_TOPK": 25,
    "LASSO_PLOT_PATH": False,
    "RAD_FEATURE_DISPLAY_STRIP": [],
    "RAD_FEATURE_PREFIX_EXCLUDE": [],
    # 逐行一个特征排除标记（同 RAD_FEATURE_PREFIX_EXCLUDE 语法；# 注释）。
    # 用于「跨队列可比性守门」等按文件维护的排除清单。空＝不用清单。
    "RAD_FEATURE_EXCLUDE_FILE": "",
    # 重新识别标记时看哪一端。prefix | suffix | both。不改变已保存标记的匹配端。
    "RAD_MARKER_SIDE": "both",
    # 同一标记至少这么多列才进入识别列表。
    "RAD_MARKER_MIN_N": 5,
    # names: category order; assign: prefix -> category. Empty = one logistic.
    "RAD_FEATURE_PREFIX_GROUP": {"names": [], "assign": {}},
    # blocks：一块一张工作表。空 = 走旧的单块路径（RAD_SHEET + DO_LASSO/DO_RAD_LOGISTIC）。
    "MODALITY_BLOCKS": [],
    # 文本编码：{列: {原文: 编码}}；自动识别 ≤N 等级的文本列并编码，可手改。
    "TEXT_ENCODE": {},
    "TEXT_ENCODE_AUTO": True,
    "TEXT_ENCODE_MAX_LEVELS": 5,
    # 组学块里的文本列也走文本编码（开=参与建模；关=只吃数值列）。
    "ENCODE_BLOCK_TEXT": True,
    # 组学 Logistic 选出特征后再做一次原始尺度 OLS，RadScore 用 OLS 系数（站立口径，无开关）。
    # LASSO 本来就是 OLS，不受此键影响；旧 ini 写 false 会被强制改回 true。
    "RAD_SCORE_LINEAR": True,
    # 临床块入选变量后用原始尺度 OLS 拟合 Clinical 分数（站立口径，无开关）。
    "CLIN_SCORE_LINEAR": True,
    # Combined：空 = 全部块分数进联合模型；COMBINED_EXCLUDE 手动剔除（只影响联合）。
    "COMBINED_BLOCKS": [],
    "COMBINED_EXCLUDE": [],
    # 只从 Combined / 列线图剔除的临床变量（Clinical 模型不变）。
    "COMBINED_CLIN_EXCLUDE": [],
    # per_block（默认）= 临床 + 每块分别；joint = 临床 + 全部块分数一次 GLM。
    "COMBINED_MODE": "per_block",
    # 临床块固定走临床筛选，不进 LASSO。
    "CLIN_BLOCK_METHOD": "logistic",
    # fig
    "DO_PLOT": False,
    "DO_PLOT_TIFF": False,
    "DO_PLOT_PDF": False,
    "DO_ROC": True,
    "DO_CORR": True,
    # spearman = legacy; pearson; both = Pearson primary + spearman_* columns.
    "CORR_METHOD": "spearman",
    "CORR_GROUP": "",
    "DO_HEATMAP": True,
    "HEATMAP_COLS": [],
    "FIGURE_PANEL_DPI": 300,
    "FIGURE_PANEL_MEDIATION_NCOLS": 2,
    "FIGURE_PANEL_LABEL_POS": "lower_left",
    "FIGURE_PANEL_LABELS": None,
    # 图内标题默认关：队列与令牌（train / ext_Validation）交给图注，不写进图里。
    "FIGURE_PANEL_TITLES": False,
    "FIGURE_PANEL_GAP_PX": 8,
    # 图内软标签：{figure_id: {key: 文本}}；空=用 modules.config.fig_labels 的默认文本。
    "FIG_LABELS": {},
    "FIG_FONT_SIZE": 11.0,
    "FIG_FONT_FAMILY": "Arial",
    "FIG_PALETTE": "npg",
    "FIG_COLORS_MAIN": ["#D55E00", "#B2182B", "#2166AC", "#762A83", "#117733"],
    "FIG_COLORS_AUX": ["#44AA99", "#DDCC77", "#EE8866", "#AA4499", "#332288"],
}


def merged_settings(overlay: dict[str, Any] | None = None) -> dict[str, Any]:
    """DEFAULT_SETTINGS copied, then overlay (ini / console) applied."""
    out = dict(DEFAULT_SETTINGS)
    if overlay:
        out.update(overlay)
    out_dir = out.get("OUT_DIR") or ""
    out["PNG_DIR"] = (
        __import__("os").path.join(str(out_dir), "PNG") if out_dir else "PNG"
    )
    return out
