"""引擎原语层（20261210b 拆分批 0a：从 modules/pipeline.py 逐字搬出，零行为变更）。

内容
----
- ``RunStatus`` / ``CRITICAL_STEPS`` / ``_overlay_unknown_keys``：运行账本；guard key 名是
  对外日志与 HTML 的一部分，勿改名。
- 分数与模型原语：``_token`` / ``group_label_map`` / ``resolve_model_frame`` /
  ``_vectors_for_roc_names`` / ``_prefit_feature_vectors`` / ``_roc_model_name_is_score`` /
  ``build_models`` / ``empty_radiomics_result``。
- 分析入口：``run_analysis``（ALL / TRAIN / TEST / EXTERNAL 共用）。
- RadScore 应用：``_score_payload`` / ``_apply_train_radscore`` / ``_validation_radscore``
- ROC 模型装配：``_merged_roc_models``（``roc_clin_feats`` 显式传参）
  （``res_train`` 显式传参，不靠闭包捕获）。
- 时间依赖 ROC：``_maybe_td_rocs`` / ``_maybe_ipcw_roc`` / ``_maybe_landmark_roc``
  （绘图函数在函数体内 import，便于测试 monkeypatch）。
- NRI 规格解析：``_nri_spec_items`` / ``_nri_slug`` / ``_is_nri_reader_name`` /
  ``_is_nri_model_name`` / ``nri_old_arms`` / ``_spec_to_prob``。
- 配置解析：``_resolve_external_specs`` / ``_subgroup_eval_mode`` / ``_subgroup_val_mode`` /
  ``_external_val_mode``。

约定
----
- 单向依赖：``modules.pipeline`` → ``modules.pipeline_phases`` → ``modules.pipeline_core``；
  本文件不 import 另两层，避免循环。
- 不在 import 时读 ``cfg``；所有配置读取都在函数调用时发生。
运行: 由 modules.pipeline / modules.pipeline_phases 导入，不单独执行。
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from modules import config as cfg
from modules.config.blocks import active_blocks, skipped_blocks
from modules.stats import clinical as clin_select
from modules.stats import data_io
from modules.stats import radiomics
from modules.stats import selectors
from modules.stats.curves_roc import plot_roc
from modules.stats.val_mode import refit_radscore_ols, resolve_val_mode


def _token(s: str) -> str:
    return str(s).strip().lower().replace(" ", "").replace("_", "")


# Steps whose failure makes the whole run FAILED rather than INCOMPLETE.
CRITICAL_STEPS = {"external_load", "table2_all", "table2_test"}

# Unknown overlay keys recorded by _apply_console_overlay for run_pipeline to ledger.
_overlay_unknown_keys: list[str] = []


class RunStatus:
    """Fail-closed ledger: requested analyses that raise are marked, not silent."""

    def __init__(self) -> None:
        self.failures: List[Dict[str, object]] = []

    def warn(self, name: str, exc: object, *, critical: bool = False) -> None:
        msg = str(exc)
        self.failures.append({"name": name, "error": msg, "critical": bool(critical)})
        tag = "FAILED" if critical else "INCOMPLETE"
        print(f"  ⚠ [{tag}] {name}: {msg}")

    @contextmanager
    def guard(self, name: str, *, critical: bool | None = None):
        """Wrap a degradable step: on exception, ledger + print, do not abort the run.

        Usage::

            with run_status.guard("table2_all"):
                ...
        """
        try:
            yield
        except Exception as exc:  # noqa: BLE001  — this is the single swallow point
            crit = (name in CRITICAL_STEPS) if critical is None else critical
            self.warn(name, exc, critical=crit)

    @property
    def status(self) -> str:
        if not self.failures:
            return "OK"
        if any(bool(x.get("critical")) for x in self.failures):
            return "FAILED"
        return "INCOMPLETE"

    def as_dict(self) -> Dict[str, object]:
        return {"status": self.status, "failures": list(self.failures)}


_NRI_MODEL_TOKENS = {
    "clinical", "clin", "combined", "comb", "combine", "clinrad", "radscore", "rad",
}


def _nri_spec_items(spec) -> List[str]:
    if spec is None:
        return []
    if isinstance(spec, str):
        text = str(spec).strip()
        return [text] if text else []
    return [str(x).strip() for x in spec if str(x).strip()]


def _nri_slug(label: str) -> str:
    chars = []
    for ch in str(label).strip():
        chars.append(ch if (ch.isalnum() or ch in "._-") else "_")
    slug = "".join(chars).strip("._")
    while "__" in slug:
        slug = slug.replace("__", "_")
    return slug or "old"


def _is_nri_reader_name(name: str, readers: List[str]) -> bool:
    if name in set(readers):
        return True
    return str(name).strip().lower().startswith("reader")


def _is_nri_model_name(name: str, score_names: Optional[List[str]] = None) -> bool:
    """令牌、组学分数名或其展示名 → 算一个独立的旧模型。

    score_names 为空时看已登记的 `radiomics.SCORE_DISPLAY`（分数名 → 展示名）。
    """
    if _token(name) in _NRI_MODEL_TOKENS:
        return True
    pool = list(score_names) if score_names else list(radiomics.SCORE_DISPLAY)
    for score_name in pool:
        display = radiomics.score_display_name(score_name)
        if _token(name) in (_token(score_name), _token(display)):
            return True
    return False


def nri_old_arms(spec, readers: Optional[List[str]] = None,
                 score_names: Optional[List[str]] = None) -> List[List[str]]:
    """一个旧模型返回一项。多个 Reader / 组学分数 / 模型名各自成一项，上下各出一份 NRI。

    普通临床列（如体积 + 病灶数）仍合成一个旧模型。
    """
    items = _nri_spec_items(spec)
    if len(items) <= 1:
        return [items] if items else [[]]
    pool = list(getattr(cfg, "READER_COLS", None) or []) if readers is None else list(readers)
    if all(
        _is_nri_model_name(x, score_names) or _is_nri_reader_name(x, pool)
        for x in items
    ):
        return [[x] for x in items]
    return [items]


_NRI_MODEL_DISPLAY = {
    "combined": "Combined", "comb": "Combined",
    "clinical": "Clinical", "clin": "Clinical",
    "radscore": "RadScore", "rad": "RadScore",
}


def nri_pair_new_specs(spec, arms) -> tuple[list, bool]:
    """把 NRI_MODEL_NEW 拆到每个旧模型侧。

    旧模型是新模型的前身时（Reader1_without_nomo → Reader1_with_nomo、
    Reader2_without_nomo → Reader2_with_nomo），两侧名单一一对应，逐对比较；
    否则所有侧共用同一个新模型（旧行为）。

    返回 ``(每个旧模型侧的新模型, 是否逐对)``。
    """
    arms = list(arms or [])
    items = [spec] if isinstance(spec, str) else list(spec or [])
    paired = (
        len(arms) > 1
        and len(items) == len(arms)
        and all(len(a) == 1 for a in arms)
    )
    if paired:
        return [[x] for x in items], True
    return [spec for _ in arms], False


def nri_new_label(spec) -> str:
    """NRI 新模型在结果页标题里的显示名（combined → Combined）。"""
    toks = [
        str(x).strip()
        for x in ([spec] if isinstance(spec, str) else list(spec or []))
        if str(x).strip()
    ]
    if len(toks) == 1:
        return _NRI_MODEL_DISPLAY.get(toks[0].lower(), toks[0])
    return ", ".join(toks) or "Combined"


def _spec_to_prob(spec, p_clin, p_rad, p_comb, score_probs=None):
    """Map NRI_MODEL_* to locked probability vectors. None → caller refits.

    解析顺序：令牌（clinical / clin / combined / radscore）→ 组学分数名或其展示名
    （单特征块如 CTA 的分数展示名是 Eccentricity_index）→ 返回 None 交给调用方重拟合。
    score_probs：{组学分数名: 该分数在评估层的概率}。
    """
    if spec is None:
        return None
    items = [spec] if isinstance(spec, str) else list(spec)
    if len(items) != 1:
        return None
    t = _token(items[0])
    if t in ("clinical", "clin"):
        return p_clin
    if t in ("combined", "comb"):
        return p_comb
    if t in ("radscore", "rad"):
        if p_rad is not None:
            return p_rad
        # 分数名不是字面 RadScore（如块分数名 US）时，唯一一份组学分数的概率即为它。
        probs = [v for v in dict(score_probs or {}).values() if v is not None]
        return probs[0] if len(probs) == 1 else None
    for score_name, prob in dict(score_probs or {}).items():
        if t in (_token(score_name), _token(radiomics.score_display_name(score_name))):
            return prob
    return None


def group_label_map(dat: data_io.DataLayer) -> Dict[int, str]:
    """从 DataLayer 提取 label 0/1 → 展示名。优先用组列上已经写好的展示名。"""
    y = np.asarray(dat.label).astype(int)
    g = dat.group
    pos = str(getattr(cfg, "GROUP_DISPLAY_POS", "") or "").strip()
    neg = str(getattr(cfg, "GROUP_DISPLAY_NEG", "") or "").strip()
    out: Dict[int, str] = {}
    for val in (0, 1):
        idx = np.where(y == val)[0]
        if len(idx) > 0 and g is not None:
            out[val] = str(g.iloc[int(idx[0])])
        elif val == 1 and pos:
            out[val] = str(pos)
        elif val == 0 and neg:
            out[val] = str(neg)
        else:
            out[val] = "Negative" if val == 0 else "Positive"
    return out


def resolve_model_frame(
    spec,
    clin_df: pd.DataFrame,
    clin_features: List[str],
    radscore: Optional[np.ndarray],
    side_name: str = "model",
    score_payload: Optional[Dict[str, np.ndarray]] = None,
) -> pd.DataFrame:
    """
    将 NRI/IDI 配置解析为预测矩阵。
    spec 可为 str 或 list；令牌 clinical / radscore / combined，组学分数名或其展示名
    （如 Eccentricity_index），或 clin 列名。
    score_payload：{组学分数名: 评估层分数向量}，用于解析组学分数名。
    """
    if spec is None:
        items: List[str] = []
    elif isinstance(spec, str):
        items = [spec]
    else:
        items = list(spec)

    parts: List[pd.Series] = []
    used = set()
    n = len(clin_df)

    def _add_col(name: str, arr):
        if name in used:
            return
        a = np.asarray(arr, dtype=float).ravel()
        if len(a) != n:
            raise ValueError(f"{side_name}: '{name}' length {len(a)} != n={n}")
        parts.append(pd.Series(a, name=name))
        used.add(name)

    def _add_numeric_col(name: str, series) -> None:
        """临床列按数值取。整列都转不出数（文字/阅片列没写 0/1）就响亮报错，不喂 NaN。"""
        arr = pd.to_numeric(series, errors="coerce").to_numpy(dtype=float)
        if not np.isfinite(arr).any():
            raise ValueError(
                f"{side_name}: '{name}' 取不到数值 —— 文字 / 阅片列先在"
                "「文本编码 → 阅片列方向」写 0/1（或不要放进 SKIP_CLIN_FEATURES）"
            )
        _add_col(name, arr)

    def _rad_vector():
        """组学分数向量：显式 radscore 优先；否则用 score_payload 里唯一一份。

        块分数名可自定义（如 US），此时 RadScore 令牌仍指那一份分数。
        """
        if radscore is not None:
            return "RadScore", np.asarray(radscore, dtype=float)
        payload = score_payload if isinstance(score_payload, dict) else {}
        pairs = [(str(k), v) for k, v in payload.items() if v is not None]
        if len(pairs) == 1:
            return pairs[0][0], np.asarray(pairs[0][1], dtype=float)
        return None

    for item in items:
        t = _token(item)
        if t in ("clinical", "clin"):
            for f in clin_features:
                if f in clin_df.columns:
                    _add_col(f, pd.to_numeric(clin_df[f], errors="coerce"))
        elif t in ("radscore", "rad"):
            got = _rad_vector()
            if got is None:
                raise ValueError(f"{side_name}: RadScore unavailable")
            _add_col(got[0], got[1])
        elif t in ("combined", "combine", "clinrad"):
            for f in clin_features:
                if f in clin_df.columns:
                    _add_col(f, pd.to_numeric(clin_df[f], errors="coerce"))
            got = _rad_vector()
            if got is None:
                raise ValueError(f"{side_name}: RadScore unavailable for combined")
            _add_col(got[0], got[1])
        else:
            # clin 列名（大小写不敏感）
            cmap = { _token(c): c for c in clin_df.columns }
            if t in cmap:
                c = cmap[t]
                _add_numeric_col(c, clin_df[c])
            elif item in clin_df.columns:
                _add_numeric_col(item, clin_df[item])
            else:
                # 组学分数名或其展示名（单特征块用特征名显示，如 Eccentricity_index）
                payload = score_payload if isinstance(score_payload, dict) else {}
                hit = next(
                    (
                        str(name) for name, vec in payload.items()
                        if vec is not None
                        and t in (_token(name), _token(radiomics.score_display_name(name)))
                    ),
                    "",
                )
                if hit:
                    _add_col(hit, payload[hit])
                else:
                    raise ValueError(
                        f"{side_name}: unknown feature/token {item!r} "
                        "（可接受：clinical / radscore / combined、组学分数名或其展示名、或临床列名）"
                    )

    if not parts:
        raise ValueError(f"{side_name}: empty feature set from spec={spec!r}")
    return pd.concat(parts, axis=1)


def _vectors_for_roc_names(layer, names) -> Dict[str, np.ndarray]:
    """按名单取数值列。临床表优先，其次组学表，最后被 SKIP 掉的对照列。长度须与该层 label 一致。"""
    clin = getattr(layer, "clin", None)
    rad = getattr(layer, "rad", None)
    pre = getattr(layer, "pre_skip_clin", None)
    label = getattr(layer, "label", None)
    n = None if label is None else len(np.asarray(label))
    out: Dict[str, np.ndarray] = {}
    for raw in list(names or []):
        name = str(raw).strip()
        if not name or name in out:
            continue
        src = None
        if clin is not None and name in clin.columns:
            src = clin[name]
        elif rad is not None and name in rad.columns:
            src = rad[name]
        elif pre is not None and name in pre.columns:
            src = pre[name]
        if src is None:
            continue
        vec = pd.to_numeric(src, errors="coerce").to_numpy()
        if n is not None and len(vec) != n:
            continue
        if not np.isfinite(vec).any():
            print(
                f"  ⚠ 列 {name!r} 取不到数值 — 跳过"
                "（阅片/文字列先在「文本编码 → 阅片列方向」写 0/1）",
                flush=True,
            )
            continue
        out[name] = vec
    return out


def _prefit_feature_vectors(layer, rad_res) -> Dict[str, np.ndarray]:
    """线性拟合前的入选特征（临床列 + 组学入选特征），按该层取值。"""
    feats = radiomics.selected_feature_names(rad_res)
    return _vectors_for_roc_names(layer, feats)


def _roc_model_name_is_score(name: str, score_names) -> bool:
    """ROC 里算分数曲线（Clinical / RadScore / 各块分数 / 单特征展示名）的名字。"""
    tok = _token(name)
    if tok in ("clinical", "clin", "radscore"):
        return True
    for score_name in score_names or []:
        if tok in (_token(score_name), _token(radiomics.score_display_name(score_name))):
            return True
    return False


def build_models(clin_df: pd.DataFrame, radscore_vec: Optional[np.ndarray],
                  clin_features: Optional[List[str]] = None) -> Dict[str, np.ndarray]:
    models: Dict[str, np.ndarray] = {}
    if radscore_vec is not None:
        models["RadScore"] = radscore_vec
    force = list(getattr(cfg, "FORCE_CLIN_FOR_ROC", []))
    candidates = list(clin_features or []) + force
    seen = set()
    for col in candidates:
        if col in clin_df.columns and col not in seen:
            models[col] = pd.to_numeric(clin_df[col], errors="coerce").to_numpy()
            seen.add(col)
    return models


def empty_radiomics_result() -> radiomics.RadiomicsResult:
    return radiomics.RadiomicsResult(
        features=[], coefs=np.array([]), radscore=None, intercept=None, betas=None,
        ols=None, lambda_used=np.nan, formula_df=None, formula_text=None,
    )


# ═════════════════════════════════════════════════════════════════
# Helper: 单数据层完整分析
# ═════════════════════════════════════════════════════════════════
def run_analysis(dat: data_io.DataLayer, label_str: str,
                  rad_override: Optional[radiomics.RadiomicsResult] = None,
                  fixed_clin_features: Optional[List[str]] = None,
                  skip_roc: bool = False,
                  roc_clin_features: Optional[List[str]] = None) -> Dict:
    """
    单层分析。skip_roc=True 时不画 ROC（由 Combined 层合并绘制）。
    roc_clin_features：若给定，仅用该列表（而非 clin_res.features）构建单临床 ROC。
    """
    clin_res = clin_select.select_clinical(
        dat.clin, dat.label, dat.group,
        force_inter_features=cfg.FORCE_INTER_FEATURES,
        force_remove_features=cfg.FORCE_REMOVE_FEATURES,
        force_model_features=getattr(cfg, "FORCE_MODEL_FEATURES", None),
        p_threshold=cfg.TABLE1_P_THRESHOLD,
        dataset_label=label_str,
        fixed_features=fixed_clin_features,
        table1_only=fixed_clin_features is None and not bool(getattr(cfg, "DO_CLIN", True)),
    )

    if rad_override is None:
        block_specs = active_blocks()
        if block_specs:
            for b in skipped_blocks():
                print(f"  块 {b.name!r} 未选方法 → 跳过（MODALITY_BLOCKS.method 留空）")
            missing = [b.name for b in block_specs if b.name not in (dat.blocks or {})]
            if missing:
                raise ValueError(
                    f"配置了块 {missing}，但数据层没有这些块（现有: {list((dat.blocks or {}))}）"
                )
            rad_res = selectors.run_blocks(
                {b.name: dat.blocks[b.name] for b in block_specs},
                dat.label, block_specs, dataset_label=label_str, group=dat.group,
            )
            skip_lasso = False
            do_rad_log = True
            no_rad = False
        else:
            skip_lasso = not bool(getattr(cfg, "DO_LASSO", True))
            do_rad_log = bool(getattr(cfg, "DO_RAD_LOGISTIC", False))
            no_rad = dat.rad is None or dat.rad.empty or dat.rad.shape[1] == 0
            if no_rad:
                rad_res = empty_radiomics_result()
            elif do_rad_log:
                if not skip_lasso:
                    print("  DO_RAD_LOGISTIC=True — skip LASSO.")
                rad_res = radiomics.run_radiomics_logistic(
                    dat.rad.drop(columns=["Name"], errors="ignore"),
                    dat.label, dataset_label=label_str, group=dat.group,
                )
            elif skip_lasso:
                print("  DO_LASSO=False — skip LASSO.")
                rad_res = empty_radiomics_result()
            else:
                rad_frame = dat.rad.drop(columns=["Name"], errors="ignore")
                if radiomics.prefix_group_plan(list(rad_frame.columns)):
                    print("  Prefix categories apply to logistic — this LASSO run stays one model.")
                rad_res = radiomics.run_radiomics(
                    rad_frame, dat.label, dataset_label=label_str, group=dat.group,
                )
    else:
        rad_res = rad_override

    if not skip_roc:
        clin_for_roc = (list(roc_clin_features) if roc_clin_features is not None
                        else list(clin_res.features))
        payload_scores = radiomics.score_map(rad_res)
        # 单特征分数在 ROC 图/表与 DCA 图例里用特征名（如 Eccentricity_index），不用块名。
        radiomics.register_score_display(rad_res)
        grouped = bool(list(getattr(rad_res, "groups", None) or []))
        if grouped or (payload_scores and set(payload_scores) != {"RadScore"}):
            ml = build_models(dat.clin, None, clin_features=clin_for_roc)
            for _sname, _svec in payload_scores.items():
                ml[str(_sname)] = _svec
        else:
            ml = build_models(dat.clin, rad_res.radscore, clin_features=clin_for_roc)
        if bool(getattr(cfg, "ROC_PLOT_FEATURES", False)):
            for _fname, _fvec in _prefit_feature_vectors(dat, rad_res).items():
                ml.setdefault(_fname, _fvec)
        if not bool(getattr(cfg, "ROC_PLOT_SCORE_CURVES", True)):
            ml = {k: v for k, v in ml.items()
                  if not _roc_model_name_is_score(str(k), list(payload_scores))}
        if len(ml) > 0:
            plot_roc(ml, dat.label, dataset_label=label_str)

    return {"clin": clin_res, "rad": rad_res}


def _maybe_td_rocs(dataset_label: str, model_list, layer, *, ipcw_required: bool = True) -> None:
    _maybe_landmark_roc(dataset_label, model_list, layer)
    _maybe_ipcw_roc(dataset_label, model_list, layer, required=ipcw_required)


def _maybe_ipcw_roc(dataset_label: str, model_list, layer, *, required: bool = True) -> None:
    if not cfg.ipcw_roc_on():
        return
    if not model_list or layer is None:
        return
    ipcw = getattr(layer, "ipcw", None)
    if not ipcw:
        msg = (
            f"时间依赖性 ROC（IPCW）[{dataset_label}]: 这一层没有 IPCW 时间/状态。"
            "检查 TD_IPCW_TIME_COL / TD_IPCW_STATUS_COL。"
        )
        if required:
            raise ValueError(msg)
        print(f"  ⚠ {msg} 外验跳过。")
        return
    from modules.stats.curves_ipcw import plot_ipcw_roc
    plot_ipcw_roc(model_list, ipcw, dataset_label=dataset_label)


def _maybe_landmark_roc(dataset_label: str, model_list, layer) -> None:
    """同一套分数在各时间点标签上的 Landmark ROC。关着或没有状态列则跳过。"""
    if not cfg.landmark_roc_on():
        return
    if not model_list or layer is None:
        return
    landmarks = getattr(layer, "landmark", None) or {}
    if not landmarks:
        print(f"  ⚠ Landmark ROC [{dataset_label}]: no landmark labels on this layer")
        return
    from modules.stats.curves_roc import plot_landmark_roc
    plot_landmark_roc(model_list, landmarks, dataset_label=dataset_label)


# ═════════════════════════════════════════════════════════════════
# RadScore 应用：训练公式 / 验证层重拟合（原 run_pipeline 内闭包，20261210e 提出）
# res_train 显式传参；不再依赖闭包捕获，调用方各自持有一份。
# ═════════════════════════════════════════════════════════════════
def _score_payload(rad_res):
    """ROC / 列线图：只有一份 RadScore 时仍传数组；分类后传 {分数名: 数组}。"""
    smap = radiomics.score_map(rad_res) if rad_res is not None else {}
    if not smap:
        return None
    grouped = bool(list(getattr(rad_res, "groups", None) or []))
    if not grouped and set(smap) == {"RadScore"}:
        return smap["RadScore"]
    return smap


def _apply_train_radscore(
    layer: data_io.DataLayer, res_train,
) -> radiomics.RadiomicsResult:
    """用 TRAIN 公式在验证层 / 全队列计算 RadScore（不重新筛选）。"""
    rad = res_train["rad"]
    if list(getattr(rad, "groups", None) or []):
        return radiomics.apply_locked_result(rad, layer.rad)
    if len(rad.features) == 0 or rad.betas is None or rad.intercept is None:
        return empty_radiomics_result()
    rs = radiomics.apply_locked_radscore(rad, layer.rad)
    return radiomics.RadiomicsResult(
        features=list(rad.features), coefs=rad.coefs, radscore=rs,
        intercept=rad.intercept, betas=rad.betas, ols=None,
        lambda_used=rad.lambda_used, formula_df=rad.formula_df,
        formula_text=rad.formula_text,
        method=str(getattr(rad, "method", "") or "lasso"),
        preprocess=getattr(rad, "preprocess", None),
        score_name=getattr(rad, "score_name", None),
        score_fit=str(getattr(rad, "score_fit", "logit") or "logit"),
    )


def _validation_radscore(layer: data_io.DataLayer, applied, res_train):
    """重新拟合：LASSO 重估原始尺度 OLS；Logistic 锁定特征和训练集标准化，只重估系数。"""
    rad = res_train["rad"]
    if list(getattr(rad, "groups", None) or []):
        refit = radiomics.refit_locked_result(rad, layer.rad, layer.label)
        return radiomics.score_map(refit) or None
    rs = None if applied is None else applied.radscore
    feats = list(rad.features or [])
    if not feats:
        return rs
    if str(getattr(rad, "method", "") or "") == "logistic":
        if str(getattr(rad, "score_fit", "logit") or "logit") == "ols":
            rs_new = refit_radscore_ols(layer.rad, layer.label, feats)
            if rs_new is None:
                print("  ⚠ RadScore OLS refit failed — keep train formula")
                return rs
            print(f"  Refit RadScore OLS ({len(feats)} locked features, raw scale)")
            return rs_new
        rs_new = radiomics.refit_radscore_logistic(rad, layer.rad, layer.label)
        if rs_new is None:
            print("  ⚠ RadScore logistic refit failed — keep train formula")
            return rs
        print(f"  Refit RadScore logistic ({len(feats)} locked features, train scaling)")
        return rs_new
    rs_new = refit_radscore_ols(layer.rad, layer.label, feats)
    if rs_new is None:
        print("  ⚠ RadScore refit failed — keep train formula")
        return rs
    print(f"  Refit RadScore OLS ({len(feats)} locked features)")
    return rs_new


def _merged_roc_models(layer: data_io.DataLayer, radscore, roc_clin_feats,
                       p_clin=None, p_comb=None, rad_res=None):
    """入选特征（线性拟合前）+ 可选分数曲线 + 可选 Clinical/Combined → 一张 ROC。

    ROC_PLOT_FEATURES（默认关）把入选的临床 / 组学特征各画一条；
    ROC_PLOT_SCORE_CURVES（默认开）画 Clinical / RadScore / 各块分数曲线。
    ``roc_clin_feats`` 显式传参（原为 run_pipeline 内闭包捕获）。
    """
    if isinstance(radscore, dict):
        ml = build_models(layer.clin, None, clin_features=roc_clin_feats)
        for name, vec in radscore.items():
            if vec is None:
                continue
            ml[str(name)] = np.asarray(vec, dtype=float)
    else:
        ml = build_models(layer.clin, radscore, clin_features=roc_clin_feats)
    if p_clin is not None:
        ml["Clinical"] = np.asarray(p_clin, dtype=float)
    if p_comb is not None:
        ml["Combined"] = np.asarray(p_comb, dtype=float)
    if rad_res is not None and bool(getattr(cfg, "ROC_PLOT_FEATURES", False)):
        for name, vec in _prefit_feature_vectors(layer, rad_res).items():
            ml.setdefault(name, vec)
    for name, vec in _vectors_for_roc_names(
        layer, getattr(cfg, "FORCE_CLIN_FOR_ROC", []) or [],
    ).items():
        ml.setdefault(name, vec)
    if not bool(getattr(cfg, "ROC_PLOT_SCORE_CURVES", True)):
        score_names = list(radscore) if isinstance(radscore, dict) else (
            ["RadScore"] if radscore is not None else []
        )
        ml = {k: v for k, v in ml.items()
              if not _roc_model_name_is_score(str(k), score_names)}
    return ml


# ═════════════════════════════════════════════════════════════════
# 配对字符串解析（PAIRWISE_GROUPS：whitespace-bounded "vs"）
# ═════════════════════════════════════════════════════════════════
# Pair separator: whitespace-bounded "vs" / "vs.", case-insensitive.
# Names that merely contain the substring "vs" (Canvas, Ravs) must not split.
_PAIR_SEP = re.compile(r"\s+vs\.?\s+", flags=re.IGNORECASE)


def _split_pair(text: str) -> tuple[str, str] | None:
    parts = _PAIR_SEP.split(str(text).strip(), maxsplit=1)
    if len(parts) != 2:
        return None
    a, b = parts[0].strip(), parts[1].strip()
    return (a, b) if a and b and a != b else None


def _parse_pairwise(raw) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for item in list(raw or []):
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            a, b = str(item[0]).strip(), str(item[1]).strip()
            if a and b and a != b:
                pairs.append((a, b))
            continue
        if isinstance(item, str):
            split = _split_pair(item)
            if split:
                pairs.append(split)
    return pairs


# ═════════════════════════════════════════════════════════════════
# 配置解析：外验规格 / 亚组与外验切点
# ═════════════════════════════════════════════════════════════════

def _resolve_external_specs(input_file: str) -> list:
    """控制台三格（文件/临床sheet/组学sheet）或旧 EXTERNAL_TESTS 列表。
    必须有外验文件 + 临床 sheet；组学 sheet 或 sheets（块表映射）二者其一。
    仅默认 sheet 名、无文件 = 不做外验。
    （与 console sync_external_tests 一致；勿把主表 input 冒充外验。）
    """
    specs = list(getattr(cfg, "EXTERNAL_TESTS", []) or [])
    if not specs:
        cs = str(getattr(cfg, "EXTERNAL_CLIN_SHEET", "") or "").strip()
        rs = str(getattr(cfg, "EXTERNAL_RAD_SHEET", "") or "").strip()
        f = str(getattr(cfg, "EXTERNAL_FILE", "") or "").strip()
        if f and cs and rs:
            specs = [{"name": "ext", "file": f, "clin_sheet": cs, "rad_sheet": rs}]
    blocks = active_blocks()
    out = []
    for spec in specs:
        if not isinstance(spec, dict):
            continue
        cs = str(spec.get("clin_sheet") or "").strip()
        rs = str(spec.get("rad_sheet") or "").strip()
        f = str(spec.get("file") or "").strip()
        raw_sheets = spec.get("sheets")
        sheets: dict = {}
        if isinstance(raw_sheets, dict):
            for k, v in raw_sheets.items():
                kk = str(k).strip()
                vv = str(v or "").strip()
                if kk and vv:
                    sheets[kk] = vv
        if not f or not cs:
            continue
        if blocks:
            block_sheets = {b.name: sheets.get(b.name) or b.resolved_sheet for b in blocks}
        else:
            block_sheets = dict(sheets)
        if not rs and not block_sheets:
            continue
        if not rs and block_sheets:
            rs = next(iter(block_sheets.values()))
        item = {
            "name": str(spec.get("name") or "ext"),
            "file": f,
            "clin_sheet": cs,
            "rad_sheet": rs,
        }
        if block_sheets:
            item["sheets"] = block_sheets
        rid = str(spec.get("rad_id_col") or "").strip()
        if rid:
            item["rad_id_col"] = rid
        out.append(item)
    return out


def _subgroup_eval_mode() -> bool:
    """SUBGROUP_COL 与结局不同：只评估主模型，不按亚组重训。"""
    sub = str(getattr(cfg, "SUBGROUP_COL", "") or "").strip()
    outcome = str(getattr(cfg, "GROUP_SOURCE_COL", "") or "").strip()
    return bool(sub and sub != outcome)


def _subgroup_val_mode() -> str:
    """亚组切点：只用 SUBGROUP_VAL_MODE，不跟随内部验证。"""
    raw = str(getattr(cfg, "SUBGROUP_VAL_MODE", "") or "").strip()
    return resolve_val_mode(raw or "apply_formula")


def _external_val_mode() -> str:
    """外验切点：只用 EXTERNAL_VAL_MODE，不跟随内部验证。

    空白默认 lock_threshold（独立外验）；refit 须显式配置，且不得当作独立验证。
    """
    raw = str(getattr(cfg, "EXTERNAL_VAL_MODE", "") or "").strip()
    return resolve_val_mode(raw or "lock_threshold")
