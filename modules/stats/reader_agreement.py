# -*- coding: utf-8 -*-
"""reader_agreement.py — multiclass reader/model vs pathology agreement.

Independent of the binary Reader ROC / NRI / DCA path. Does not call
READER_VALUE_MAP or recode diagnoses as 0/1.

Enabled only when DO_READER_AGREEMENT is true (default false). Circles,
per-circle exclusion flags, optional subsets, category order, and metric
options come from AGREEMENT_* keys in settings.ini.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
import warnings as _warnings

import numpy as np
import pandas as pd
from sklearn.metrics import (
    accuracy_score,
    cohen_kappa_score,
    confusion_matrix,
    recall_score,
)

from modules import config as cfg


# ---------------------------------------------------------------------------
# Config helpers
# ---------------------------------------------------------------------------

def _as_list(raw: Any) -> List[Any]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, tuple):
        return list(raw)
    return [raw]


def _as_str_list(raw: Any) -> List[str]:
    out: List[str] = []
    for x in _as_list(raw):
        s = str(x).strip()
        if s:
            out.append(s)
    return out


def _truthy_token(v: Any) -> bool:
    if v is True:
        return True
    if v is False or v is None:
        return False
    if isinstance(v, (int, float, np.integer, np.floating)):
        if pd.isna(v):
            return False
        return bool(v) and float(v) != 0.0
    s = str(v).strip().lower()
    return s in {"1", "true", "yes", "y", "t"}


def is_missing_label(v: Any) -> bool:
    """Missing for agreement: NaN / None / blank / NA tokens.

    Literal 0 (int/float/str) is NOT missing — exclusion flags decide
    whether a literal 0 is analyzable.
    """
    if v is None:
        return True
    try:
        if pd.isna(v):
            return True
    except (TypeError, ValueError):
        pass
    if isinstance(v, (int, float, np.integer, np.floating)):
        # numeric 0 is a real token, not missing
        return False
    s = str(v).strip()
    if s == "":
        return True
    if s.lower() in {"nan", "none", "nat", "na", "<na>", "null", "missing"}:
        return True
    return False


def normalize_label(v: Any) -> Optional[str]:
    if is_missing_label(v):
        return None
    if isinstance(v, (int, float, np.integer, np.floating)):
        if float(v) == int(float(v)):
            return str(int(float(v)))
        return str(v)
    return str(v).strip()


def _resolve_n_boot(n_boot: Optional[int] = None) -> int:
    if n_boot is not None:
        return max(0, int(n_boot))
    return max(0, int(getattr(cfg, "BOOTSTRAP_N", 1000) or 1000))


def _resolve_seed(seed: Optional[int] = None) -> int:
    if seed is not None:
        return int(seed)
    return int(getattr(cfg, "SEED", 66666) or 66666)


def default_category_order() -> List[str]:
    """类别顺序 = AGREEMENT_CATEGORY_ORDER。**留空 = 按数据里实际出现的类别**，不预设任何类。

    历史：留空时回退皮肤项目的七类（SCC/BCC/MM/AK/SK/CN/Other），别的项目报告里因此
    多出一整套空类别，还会连带出现 "Abbreviations: SCC…" 这类注（2026-12-14 去掉）。
    """
    raw = getattr(cfg, "AGREEMENT_CATEGORY_ORDER", None)
    return _as_str_list(raw)


def descriptive_classes_for(item: dict) -> List[str]:
    """圈级 / 全局的「仅描述类」。显式空列表 = 一个都不标。

    历史：空列表被当成「用 MM」，皮肤项目的默认漏到所有项目（2026-12-14 去掉）。
    """
    if item.get("descriptive_classes") is not None:
        return _as_str_list(item.get("descriptive_classes"))
    return _as_str_list(getattr(cfg, "AGREEMENT_DESCRIPTIVE_CLASSES", None))


def gold_scope_label(circles: Optional[Sequence[Dict[str, Any]]],
                     default_gold: str = "") -> str:
    """报告口径：这个 κ 是「对着谁」算的。

    金标准本身是读者列（圈内 / READER_COLS / FORCE_CLIN_FOR_ROC / 名字以 reader 开头，
    如 AGREEMENT_GOLD_COL="Reader_without_nomo"）→ ``reader-vs-reader``；否则
    ``vs <金标准列>``。Cohen's kappa 对称：A 当金标准、B 当读者 与反过来数值一样，
    这里只是把文案写对，不写 "vs pathology"。多个圈口径不同就并列。
    """
    reader_pool = {
        str(x).strip()
        for x in (
            list(getattr(cfg, "READER_COLS", None) or [])
            + list(getattr(cfg, "FORCE_CLIN_FOR_ROC", None) or [])
        )
        if str(x).strip()
    }
    for c in circles or []:
        reader_pool.update(str(r).strip() for r in ((c or {}).get("reader_cols") or []))

    def _is_reader(col: str) -> bool:
        s = str(col).strip()
        return bool(s) and (s in reader_pool or s.lower().startswith("reader"))

    labels: List[str] = []
    for c in circles or []:
        gold = str((c or {}).get("gold_col") or default_gold or "").strip()
        if gold and _is_reader(gold):
            labels.append("reader-vs-reader")
        elif gold:
            labels.append(f"vs {gold}")
    uniq = list(dict.fromkeys(labels))
    if not uniq:
        return "vs pathology"
    return uniq[0] if len(uniq) == 1 else " / ".join(uniq[:3])


def default_exclude_row() -> List[str]:
    raw = getattr(cfg, "AGREEMENT_EXCLUDE_ROW", None)
    rows = _as_str_list(raw)
    if rows:
        return rows
    # Fall back to global EXCLUDE_ROW when set; else boolean True token.
    rows = _as_str_list(getattr(cfg, "EXCLUDE_ROW", None))
    return rows or ["True"]


def normalize_circles(raw: Any = None) -> List[Dict[str, Any]]:
    """Normalize AGREEMENT_CIRCLES into a list of circle dicts."""
    if raw is None:
        raw = getattr(cfg, "AGREEMENT_CIRCLES", None)
    items = _as_list(raw)
    out: List[Dict[str, Any]] = []
    for i, item in enumerate(items):
        if not isinstance(item, dict):
            raise ValueError(
                f"AGREEMENT_CIRCLES[{i}] must be an object, got {type(item).__name__}"
            )
        name = str(item.get("name") or f"circle_{i + 1}").strip()
        readers = _as_str_list(
            item.get("reader_cols")
            or item.get("readers")
            or item.get("reader_columns")
        )
        if not readers:
            raise ValueError(f"AGREEMENT_CIRCLES[{i}] ({name}): reader_cols required")
        gold = str(
            item.get("gold_col")
            or getattr(cfg, "AGREEMENT_GOLD_COL", "Pathology")
            or "Pathology"
        ).strip()
        exclude_col = str(
            item.get("exclude_flag_col")
            or item.get("exclude_col")
            or ""
        ).strip()
        exclude_row = _as_str_list(item.get("exclude_row")) or default_exclude_row()
        cat_order = _as_str_list(item.get("category_order")) or None
        subsets_raw = item.get("subsets") or []
        if subsets_raw and not isinstance(subsets_raw, list):
            raise ValueError(f"AGREEMENT_CIRCLES[{i}].subsets must be a list")
        subsets: List[Dict[str, Any]] = []
        for j, sub in enumerate(subsets_raw):
            if not isinstance(sub, dict):
                raise ValueError(
                    f"AGREEMENT_CIRCLES[{i}].subsets[{j}] must be an object"
                )
            subsets.append(
                {
                    "name": str(sub.get("name") or f"subset_{j + 1}").strip(),
                    "include_mask_col": str(sub.get("include_mask_col") or "").strip(),
                    "include_ids_file": str(sub.get("include_ids_file") or "").strip(),
                    "id_col": str(sub.get("id_col") or "").strip(),
                    "pair_mode": (
                        str(sub.get("pair_mode") or "").strip().lower() or None
                    ),
                    "complement_of": str(sub.get("complement_of") or "").strip(),
                    "expected_n": sub.get("expected_n", None),
                    "notes": str(sub.get("notes") or ""),
                }
            )
        paired = item.get("paired", None)
        if paired is None:
            paired = len(readers) >= 2
        out.append(
            {
                "name": name,
                "label": str(item.get("label") or name).strip(),
                "gold_col": gold,
                "reader_cols": readers,
                "exclude_flag_col": exclude_col,
                "exclude_row": exclude_row,
                "category_order": cat_order,
                "drop_gold_outside_order": bool(
                    item.get("drop_gold_outside_order", False)
                ),
                "paired": bool(paired),
                "subsets": subsets,
                "notes": str(item.get("notes") or ""),
                "descriptive_classes": descriptive_classes_for(item),
            }
        )
    return out


# ---------------------------------------------------------------------------
# Exclusion list (per-circle flags; independent of DO_EXCLUDE_SAMPLES)
# ---------------------------------------------------------------------------

def _project_root() -> Path:
    from modules.config.ini_io import resolve_project_dir

    return Path(resolve_project_dir())


def _resolve_exclude_path(settings: Optional[dict] = None) -> Optional[Path]:
    from modules.stats.data_io import resolve_exclude_files

    files = resolve_exclude_files(settings)
    for f in files:
        p = Path(f)
        if p.is_file():
            return p
    return None


def load_exclusion_frame(
    settings: Optional[dict] = None,
) -> Optional[pd.DataFrame]:
    """Load the exclusion workbook sheet used for per-circle flags.

    Does not consult DO_EXCLUDE_SAMPLES — reader-agreement circles always
    read flags themselves when a circle names exclude_flag_col.
    """
    path = _resolve_exclude_path(settings)
    if path is None:
        return None
    sheet = str(
        (settings or {}).get("EXCLUDE_SHEET")
        if settings is not None
        else getattr(cfg, "EXCLUDE_SHEET", "") or ""
    ).strip() or "exclusion"
    try:
        xl = pd.ExcelFile(path)
        names = [str(s) for s in xl.sheet_names]
        hit = sheet if sheet in names else next(
            (s for s in names if s.lower() == sheet.lower()), None
        )
        if hit is None:
            print(
                f"  reader_agreement: exclusion sheet {sheet!r} missing in {path}"
            )
            return None
        df = pd.read_excel(xl, sheet_name=hit)
        if df is None or df.empty:
            return None
        return df
    except Exception as e:
        print(f"  ⚠ reader_agreement: exclusion read failed ({path}): {e}")
        return None


def _row_flag_excluded(val: Any, exclude_row: Sequence[str]) -> bool:
    if not exclude_row:
        return _truthy_token(val)
    targets = {str(x).strip().lower() for x in exclude_row}
    if val is True and ("true" in targets or "1" in targets):
        return True
    if val is False and ("false" in targets or "0" in targets):
        return True
    if is_missing_label(val):
        # Not on the exclusion list / blank flag → keep
        return False
    return str(val).strip().lower() in targets


def apply_circle_exclusion(
    clin: pd.DataFrame,
    exclusion: Optional[pd.DataFrame],
    *,
    flag_col: str,
    exclude_row: Sequence[str],
    id_col: str,
) -> Tuple[pd.DataFrame, Dict[str, int]]:
    """Drop rows whose exclusion flag matches exclude_row for this circle.

    Rows absent from the exclusion sheet are kept (not the 1399-only set).
    """
    n_in = len(clin)
    if not flag_col:
        return clin.copy(), {
            "n_input": n_in,
            "n_excluded": 0,
            "n_kept": n_in,
            "n_flag_true": 0,
            "n_not_in_exclusion_sheet": n_in,
        }
    if exclusion is None or flag_col not in exclusion.columns:
        print(
            f"  reader_agreement: exclude flag {flag_col!r} unavailable — "
            "keeping all rows for this circle"
        )
        return clin.copy(), {
            "n_input": n_in,
            "n_excluded": 0,
            "n_kept": n_in,
            "n_flag_true": 0,
            "n_not_in_exclusion_sheet": n_in,
        }
    if id_col not in clin.columns:
        raise ValueError(
            f"reader_agreement: clin missing id_col {id_col!r} for exclusion join"
        )
    if id_col not in exclusion.columns:
        raise ValueError(
            f"reader_agreement: exclusion sheet missing id_col {id_col!r}"
        )
    flags = exclusion[[id_col, flag_col]].copy()
    flags[id_col] = flags[id_col].map(
        lambda x: str(x).strip() if not is_missing_label(x) else ""
    )
    flags = flags[flags[id_col] != ""].drop_duplicates(subset=[id_col], keep="first")
    flag_map = {
        str(i): v for i, v in zip(flags[id_col].tolist(), flags[flag_col].tolist())
    }
    left = clin.copy()
    ids = left[id_col].map(
        lambda x: str(x).strip() if not is_missing_label(x) else ""
    )
    flag_vals = ids.map(lambda i: flag_map.get(i, None))
    excluded_mask = flag_vals.map(lambda v: _row_flag_excluded(v, exclude_row))
    n_flag = int(excluded_mask.sum())
    n_absent = int(sum(1 for i in ids if i not in flag_map))
    kept = left.loc[~excluded_mask.to_numpy()].copy()
    return kept.reset_index(drop=True), {
        "n_input": n_in,
        "n_excluded": n_flag,
        "n_kept": int(len(kept)),
        "n_flag_true": n_flag,
        "n_not_in_exclusion_sheet": n_absent,
    }


# ---------------------------------------------------------------------------
# Subsets
# ---------------------------------------------------------------------------

def _load_id_set(path_str: str, project: Optional[Path] = None) -> set:
    raw = str(path_str or "").strip()
    if not raw:
        return set()
    p = Path(raw)
    if not p.is_file():
        root = project or _project_root()
        cand = root / raw
        if cand.is_file():
            p = cand
        else:
            print(f"  reader_agreement: subset id file not found: {raw}")
            return set()
    ids: set = set()
    if p.suffix.lower() in {".xlsx", ".xls"}:
        df = pd.read_excel(p)
        col = df.columns[0]
        for v in df[col].tolist():
            if not is_missing_label(v):
                ids.add(str(v).strip())
    else:
        for line in p.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#"):
                ids.add(s)
    return ids


def apply_subset_mask(
    clin: pd.DataFrame,
    subset: Dict[str, Any],
    *,
    reader_cols: Sequence[str],
    default_id_col: str,
    prior_masks: Dict[str, np.ndarray],
) -> np.ndarray:
    """Return boolean mask (len == len(clin)) for one subset rule."""
    n = len(clin)
    mask = np.ones(n, dtype=bool)

    mcol = str(subset.get("include_mask_col") or "").strip()
    if mcol:
        if mcol not in clin.columns:
            raise ValueError(f"subset mask column missing: {mcol}")
        mask &= clin[mcol].map(_truthy_token).to_numpy()

    id_file = str(subset.get("include_ids_file") or "").strip()
    if id_file:
        id_col = str(subset.get("id_col") or default_id_col).strip()
        if id_col not in clin.columns:
            raise ValueError(f"subset id_col missing: {id_col}")
        allowed = _load_id_set(id_file)
        mask &= clin[id_col].map(
            lambda v: (not is_missing_label(v)) and str(v).strip() in allowed
        ).to_numpy()

    pair_mode = subset.get("pair_mode")
    if pair_mode:
        if len(reader_cols) < 2:
            raise ValueError("pair_mode requires two reader_cols")
        a = clin[reader_cols[0]].map(normalize_label)
        b = clin[reader_cols[1]].map(normalize_label)
        both = a.notna() & b.notna()
        eq = both & (a == b)
        if pair_mode in {"equal", "eq", "same"}:
            mask &= eq.to_numpy()
        elif pair_mode in {"unequal", "ne", "diff", "different"}:
            mask &= (both & (a != b)).to_numpy()
        else:
            raise ValueError(f"unknown pair_mode: {pair_mode}")

    comp = str(subset.get("complement_of") or "").strip()
    if comp:
        if comp not in prior_masks:
            raise ValueError(
                f"subset complement_of={comp!r} not found among earlier subsets"
            )
        mask &= ~prior_masks[comp]

    return mask


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

def _bootstrap_accuracy_ci(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    *,
    n_boot: int,
    seed: int,
) -> Tuple[float, float, float]:
    y_true = np.asarray(y_true)
    y_pred = np.asarray(y_pred)
    n = len(y_true)
    if n == 0:
        return float("nan"), float("nan"), float("nan")
    acc = float(accuracy_score(y_true, y_pred))
    if n_boot <= 0 or n < 2:
        return acc, float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    boots = np.empty(n_boot, dtype=float)
    for i in range(n_boot):
        idx = rng.integers(0, n, size=n)
        boots[i] = float(accuracy_score(y_true[idx], y_pred[idx]))
    lo, hi = np.percentile(boots, [2.5, 97.5])
    return acc, float(lo), float(hi)


def _bootstrap_kappa_ci(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    *,
    labels: Sequence[str],
    weights: Optional[str],
    n_boot: int,
    seed: int,
) -> Tuple[float, float]:
    """Cohen's kappa 的百分位自助 95% CI（与 accuracy CI 同款重采样、同 seed）。

    重采样后只剩一个类别时 kappa 无法计算 → 记为 NaN 并排除，不吃掉整个 CI。
    """
    yt = np.asarray(y_true)
    yp = np.asarray(y_pred)
    n = len(yt)
    if n_boot <= 0 or n < 2:
        return float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    boots = np.empty(n_boot, dtype=float)
    with _warnings.catch_warnings():
        # 退化重采样（只剩一个类别）会让 sklearn 打除零警告；这里按 NaN 处理，不打扰日志。
        _warnings.simplefilter("ignore", RuntimeWarning)
        for i in range(n_boot):
            idx = rng.integers(0, n, size=n)
            try:
                boots[i] = float(
                    cohen_kappa_score(yt[idx], yp[idx], labels=list(labels), weights=weights)
                )
            except Exception:
                boots[i] = float("nan")
    finite = boots[np.isfinite(boots)]
    if not len(finite):
        return float("nan"), float("nan")
    lo, hi = np.percentile(finite, [2.5, 97.5])
    return float(lo), float(hi)


def _kappa_weights() -> Optional[str]:
    raw = getattr(cfg, "AGREEMENT_KAPPA_WEIGHTS", None)
    if raw is None or raw is False:
        return None
    s = str(raw).strip().lower()
    if s in {"", "none", "null", "unweighted", "false", "0"}:
        return None
    if s in {"linear", "quadratic"}:
        return s
    raise ValueError(
        f"AGREEMENT_KAPPA_WEIGHTS must be null/unweighted/linear/quadratic; got {raw!r}"
    )


def mcnemar_paired_accuracy(
    y_true: np.ndarray,
    y_a: np.ndarray,
    y_b: np.ndarray,
    *,
    n_boot: int,
    seed: int,
) -> Dict[str, Any]:
    """McNemar on correct/incorrect vs gold, plus paired accuracy difference CI."""
    y_true = np.asarray(y_true)
    y_a = np.asarray(y_a)
    y_b = np.asarray(y_b)
    correct_a = y_a == y_true
    correct_b = y_b == y_true
    # b: A wrong, B right; c: A right, B wrong (McNemar table)
    n01 = int((~correct_a & correct_b).sum())
    n10 = int((correct_a & ~correct_b).sum())
    n00 = int((~correct_a & ~correct_b).sum())
    n11 = int((correct_a & correct_b).sum())
    acc_a = float(correct_a.mean()) if len(y_true) else float("nan")
    acc_b = float(correct_b.mean()) if len(y_true) else float("nan")
    diff = acc_b - acc_a
    # Exact McNemar (binomial on discordant pairs), continuity not applied.
    from scipy.stats import binomtest

    disc = n01 + n10
    if disc == 0:
        p_mc = 1.0
    else:
        p_mc = float(binomtest(n01, n=disc, p=0.5, alternative="two-sided").pvalue)

    lo = hi = float("nan")
    if n_boot > 0 and len(y_true) >= 2:
        rng = np.random.default_rng(seed)
        boots = np.empty(n_boot, dtype=float)
        n = len(y_true)
        for i in range(n_boot):
            idx = rng.integers(0, n, size=n)
            boots[i] = float(correct_b[idx].mean() - correct_a[idx].mean())
        lo, hi = [float(x) for x in np.percentile(boots, [2.5, 97.5])]

    return {
        "n": int(len(y_true)),
        "acc_a": acc_a,
        "acc_b": acc_b,
        "acc_diff_b_minus_a": float(diff),
        "acc_diff_ci_low": lo,
        "acc_diff_ci_high": hi,
        "mcnemar_n01_a_wrong_b_right": n01,
        "mcnemar_n10_a_right_b_wrong": n10,
        "mcnemar_n00_both_wrong": n00,
        "mcnemar_n11_both_right": n11,
        "mcnemar_p": p_mc,
        "noninferiority_margin": None,
        "note": (
            "Paired comparison on the same rows: McNemar exact test on "
            "correct/incorrect vs gold; bootstrap 95% CI for accuracy difference "
            "(B − A). No non-inferiority margin in this version."
        ),
    }


def compute_reader_metrics(
    y_true: Sequence[Any],
    y_pred: Sequence[Any],
    *,
    labels: Sequence[str],
    n_boot: Optional[int] = None,
    seed: Optional[int] = None,
    descriptive_classes: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    labels = [str(x) for x in labels]
    yt = np.asarray([normalize_label(v) for v in y_true], dtype=object)
    yp = np.asarray([normalize_label(v) for v in y_pred], dtype=object)
    ok = np.array([(a is not None and b is not None) for a, b in zip(yt, yp)], dtype=bool)
    yt = yt[ok]
    yp = yp[ok]
    n = int(ok.sum())
    n_boot_i = _resolve_n_boot(n_boot)
    seed_i = _resolve_seed(seed)
    weights = _kappa_weights()
    if n == 0:
        return {
            "n": 0,
            "accuracy": float("nan"),
            "accuracy_ci_low": float("nan"),
            "accuracy_ci_high": float("nan"),
            "kappa": float("nan"),
            "kappa_ci_low": float("nan"),
            "kappa_ci_high": float("nan"),
            "kappa_weighted": bool(weights),
            "kappa_weights": weights,
            "recall_by_class": {},
            "confusion_matrix": None,
            "confusion_labels": list(labels),
            "descriptive_only": {},
            "notes": ["no complete cases"],
        }

    # Keep label order; append unseen labels at end for matrix stability.
    present = []
    for lab in labels:
        if lab not in present:
            present.append(lab)
    for lab in list(yt) + list(yp):
        if lab not in present:
            present.append(str(lab))

    acc, lo, hi = _bootstrap_accuracy_ci(yt, yp, n_boot=n_boot_i, seed=seed_i)
    try:
        kappa = float(
            cohen_kappa_score(yt, yp, labels=present, weights=weights)
        )
    except Exception:
        kappa = float("nan")
    kappa_lo, kappa_hi = _bootstrap_kappa_ci(
        yt, yp, labels=present, weights=weights, n_boot=n_boot_i, seed=seed_i,
    )

    cm = confusion_matrix(yt, yp, labels=present)
    recalls = recall_score(
        yt, yp, labels=present, average=None, zero_division=0
    )
    recall_map = {lab: float(r) for lab, r in zip(present, recalls)}

    desc_set = set(_as_str_list(descriptive_classes))
    max_n = int(getattr(cfg, "AGREEMENT_DESCRIPTIVE_MAX_N", 4) or 4)
    descriptive_only: Dict[str, Any] = {}
    for lab in desc_set:
        n_lab = int((yt == lab).sum())
        if n_lab <= max_n:
            descriptive_only[lab] = {
                "n_true": n_lab,
                "n_pred": int((yp == lab).sum()),
                "recall": recall_map.get(lab, float("nan")),
                "note": (
                    f"{lab} has n_true={n_lab} (≤{max_n}); "
                    "report descriptively only — not for robust inference."
                ),
            }

    notes = []
    if "Other" in present:
        notes.append(
            "Other is a residual bucket, not a homogeneous disease class."
        )
    if weights is None:
        notes.append("Cohen's kappa is unweighted (nominal multiclass).")
    else:
        notes.append(f"Cohen's kappa uses {weights} weights.")

    return {
        "n": n,
        "accuracy": acc,
        "accuracy_ci_low": lo,
        "accuracy_ci_high": hi,
        "kappa": kappa,
        "kappa_ci_low": kappa_lo,
        "kappa_ci_high": kappa_hi,
        "kappa_weighted": bool(weights),
        "kappa_weights": weights,
        "recall_by_class": recall_map,
        "confusion_matrix": cm.tolist(),
        "confusion_labels": present,
        "descriptive_only": descriptive_only,
        "notes": notes,
        "bootstrap_n": n_boot_i,
    }


# ---------------------------------------------------------------------------
# Circle / cohort runners
# ---------------------------------------------------------------------------

def _complete_pair_frame(
    clin: pd.DataFrame,
    gold_col: str,
    reader_col: str,
    *,
    category_order: Optional[Sequence[str]] = None,
    drop_gold_outside_order: bool = False,
) -> pd.DataFrame:
    if gold_col not in clin.columns:
        raise ValueError(f"gold column missing: {gold_col}")
    if reader_col not in clin.columns:
        raise ValueError(f"reader column missing: {reader_col}")
    out = clin.copy()
    out["_gold"] = out[gold_col].map(normalize_label)
    out["_pred"] = out[reader_col].map(normalize_label)
    out = out[out["_gold"].notna() & out["_pred"].notna()].copy()
    if drop_gold_outside_order and category_order:
        allowed = set(category_order)
        out = out[out["_gold"].isin(allowed) & out["_pred"].isin(allowed)].copy()
    return out.reset_index(drop=True)


def evaluate_reader_on_frame(
    clin: pd.DataFrame,
    *,
    gold_col: str,
    reader_col: str,
    category_order: Optional[Sequence[str]] = None,
    drop_gold_outside_order: bool = False,
    descriptive_classes: Optional[Sequence[str]] = None,
    n_boot: Optional[int] = None,
    seed: Optional[int] = None,
) -> Dict[str, Any]:
    order = list(category_order) if category_order else default_category_order()
    frame = _complete_pair_frame(
        clin,
        gold_col,
        reader_col,
        category_order=order,
        drop_gold_outside_order=drop_gold_outside_order,
    )
    metrics = compute_reader_metrics(
        frame["_gold"],
        frame["_pred"],
        labels=order,
        n_boot=n_boot,
        seed=seed,
        descriptive_classes=descriptive_classes,
    )
    metrics["reader_col"] = reader_col
    metrics["gold_col"] = gold_col
    return metrics


def run_circle(
    clin: pd.DataFrame,
    circle: Dict[str, Any],
    exclusion: Optional[pd.DataFrame],
    *,
    id_col: str,
    n_boot: Optional[int] = None,
    seed: Optional[int] = None,
    train_ratio: Optional[float] = None,
) -> Dict[str, Any]:
    """Run one agreement circle (and optional subsets) on the given clin frame.

    Uses the full provided frame. Caller must pass the full cohort when
    TRAIN_RATIO=1 (no internal split). Never intersects circles into a
    shared 1399 cohort.
    """
    if train_ratio is None:
        train_ratio = float(getattr(cfg, "TRAIN_RATIO", 1.0) or 1.0)
    # Explicit: ratio 1 means full cohort — we do not slice clin here.
    _ = train_ratio

    kept, excl_stats = apply_circle_exclusion(
        clin,
        exclusion,
        flag_col=str(circle.get("exclude_flag_col") or ""),
        exclude_row=_as_str_list(circle.get("exclude_row")) or default_exclude_row(),
        id_col=id_col,
    )
    order = circle.get("category_order") or default_category_order()
    readers = list(circle["reader_cols"])
    gold = str(circle["gold_col"])
    drop_out = bool(circle.get("drop_gold_outside_order", False))
    desc = _as_str_list(circle.get("descriptive_classes"))

    reader_results: Dict[str, Any] = {}
    for rcol in readers:
        reader_results[rcol] = evaluate_reader_on_frame(
            kept,
            gold_col=gold,
            reader_col=rcol,
            category_order=order,
            drop_gold_outside_order=drop_out,
            descriptive_classes=desc,
            n_boot=n_boot,
            seed=seed,
        )

    paired = None
    if circle.get("paired") and len(readers) >= 2:
        a, b = readers[0], readers[1]
        # Paired complete cases: gold + both readers present
        tmp = kept.copy()
        tmp["_g"] = tmp[gold].map(normalize_label)
        tmp["_a"] = tmp[a].map(normalize_label)
        tmp["_b"] = tmp[b].map(normalize_label)
        tmp = tmp[tmp["_g"].notna() & tmp["_a"].notna() & tmp["_b"].notna()]
        if drop_out:
            allowed = set(order)
            tmp = tmp[
                tmp["_g"].isin(allowed)
                & tmp["_a"].isin(allowed)
                & tmp["_b"].isin(allowed)
            ]
        paired = mcnemar_paired_accuracy(
            tmp["_g"].to_numpy(),
            tmp["_a"].to_numpy(),
            tmp["_b"].to_numpy(),
            n_boot=_resolve_n_boot(n_boot),
            seed=_resolve_seed(seed),
        )
        paired["reader_a"] = a
        paired["reader_b"] = b

    # Subsets: each reported separately; never as a shared cross-circle cohort.
    prior_masks: Dict[str, np.ndarray] = {}
    subset_results: Dict[str, Any] = {}
    for sub in circle.get("subsets") or []:
        smask = apply_subset_mask(
            kept,
            sub,
            reader_cols=readers,
            default_id_col=id_col,
            prior_masks=prior_masks,
        )
        prior_masks[str(sub["name"])] = smask
        sub_clin = kept.loc[smask].reset_index(drop=True)
        sub_readers: Dict[str, Any] = {}
        for rcol in readers:
            sub_readers[rcol] = evaluate_reader_on_frame(
                sub_clin,
                gold_col=gold,
                reader_col=rcol,
                category_order=order,
                drop_gold_outside_order=drop_out,
                descriptive_classes=desc,
                n_boot=n_boot,
                seed=seed,
            )
        sub_paired = None
        if circle.get("paired") and len(readers) >= 2:
            a, b = readers[0], readers[1]
            tmp = sub_clin.copy()
            tmp["_g"] = tmp[gold].map(normalize_label)
            tmp["_a"] = tmp[a].map(normalize_label)
            tmp["_b"] = tmp[b].map(normalize_label)
            tmp = tmp[tmp["_g"].notna() & tmp["_a"].notna() & tmp["_b"].notna()]
            if drop_out:
                allowed = set(order)
                tmp = tmp[
                    tmp["_g"].isin(allowed)
                    & tmp["_a"].isin(allowed)
                    & tmp["_b"].isin(allowed)
                ]
            sub_paired = mcnemar_paired_accuracy(
                tmp["_g"].to_numpy(),
                tmp["_a"].to_numpy(),
                tmp["_b"].to_numpy(),
                n_boot=_resolve_n_boot(n_boot),
                seed=_resolve_seed(seed),
            )
            sub_paired["reader_a"] = a
            sub_paired["reader_b"] = b
        expected = sub.get("expected_n", None)
        subset_results[str(sub["name"])] = {
            "n_rows_in_subset": int(smask.sum()),
            "expected_n": expected,
            "readers": sub_readers,
            "paired": sub_paired,
            "notes": str(sub.get("notes") or ""),
            "rules": {
                "include_mask_col": sub.get("include_mask_col") or "",
                "include_ids_file": sub.get("include_ids_file") or "",
                "pair_mode": sub.get("pair_mode"),
                "complement_of": sub.get("complement_of") or "",
            },
        }

    return {
        "name": circle["name"],
        "label": circle.get("label") or circle["name"],
        "gold_col": gold,
        "reader_cols": readers,
        "exclude_flag_col": circle.get("exclude_flag_col") or "",
        "exclusion": excl_stats,
        "n_after_exclusion": int(len(kept)),
        "category_order": list(order),
        "drop_gold_outside_order": drop_out,
        "readers": reader_results,
        "paired": paired,
        "subsets": subset_results,
        "notes": str(circle.get("notes") or ""),
    }



def decode_clin_level_maps(clin: pd.DataFrame) -> pd.DataFrame:
    """Restore factor / English codes to original string labels via CLIN_LEVEL_MAPS.

    load_data factor-encodes multiclass reader columns for modeling. Agreement
    needs the original class strings (SCC/BCC/…). Safe no-op when maps are
    empty or a column is already textual.
    """
    if clin is None or clin.empty:
        return clin
    try:
        from modules.stats import data_io as _dio
        maps = getattr(_dio, "CLIN_LEVEL_MAPS", None) or {}
    except Exception:
        maps = {}
    if not maps:
        return clin
    out = clin.copy()
    for col, mapping in maps.items():
        if col not in out.columns or not mapping:
            continue
        series = out[col]
        # Only decode when values look like codes present in the map.
        def _one(v, mm=mapping):
            if is_missing_label(v):
                return v
            try:
                key = float(v)
            except (TypeError, ValueError):
                return v
            if key in mm:
                return mm[key]
            # int-key fallback (0 vs 0.0)
            ik = int(key) if float(key) == int(key) else None
            if ik is not None and float(ik) in mm:
                return mm[float(ik)]
            return v
        out[col] = series.map(_one)
    return out


def run_reader_agreement(
    clin: pd.DataFrame,
    *,
    exclusion: Optional[pd.DataFrame] = None,
    circles: Optional[Any] = None,
    id_col: Optional[str] = None,
    n_boot: Optional[int] = None,
    seed: Optional[int] = None,
    train_ratio: Optional[float] = None,
    load_exclusion: bool = True,
) -> Dict[str, Any]:
    """Run all configured agreement circles.

    Parameters
    ----------
    clin:
        Clinical frame. Prefer a frame that still holds the gold column as
        original labels (cox_clin when OUTCOME/Pathology was SKIP-dropped from
        the modeling frame). Factor-coded reader columns are decoded via
        CLIN_LEVEL_MAPS. This function never applies READER_VALUE_MAP.
    """
    # Guard: this module must not import/call the 0/1 reader map path.
    # (Tests assert 'READER_VALUE_MAP' is unused here.)
    if train_ratio is None:
        train_ratio = float(getattr(cfg, "TRAIN_RATIO", 1.0) or 1.0)
    clin = decode_clin_level_maps(clin)
    circles_n = normalize_circles(circles)
    if not circles_n:
        return {
            "enabled": True,
            "circles": {},
            "warnings": ["AGREEMENT_CIRCLES is empty — nothing to run"],
            "pending_note": str(
                getattr(cfg, "AGREEMENT_PENDING_NOTE", "") or ""
            ),
            "shared_cohort_intersection_used": False,
            "train_ratio": train_ratio,
        }

    idc = str(
        id_col
        or getattr(cfg, "AGREEMENT_ID_COL", "")
        or "files"
    ).strip()
    if idc not in clin.columns:
        fallback = str(getattr(cfg, "CLIN_ID_COL", "Patient_ID") or "Patient_ID")
        if fallback in clin.columns:
            idc = fallback
        elif any(
            (c.get("exclude_flag_col") or c.get("subsets")) for c in circles_n
        ):
            # 有排除旗标 / 子集时行标识是真身份，缺了不能猜。
            raise ValueError(
                f"reader_agreement: id column {idc!r} not in clin "
                f"(columns include {list(clin.columns)[:12]}…)"
            )
        else:
            # 圈既没有排除旗标也没有子集：id 只用于对齐位置，位置号就够（不猜身份）。
            clin = clin.copy()
            idc = "_row_id"
            clin[idc] = np.arange(len(clin), dtype=int)
            print(
                "  reader_agreement: 帧里没有 id 列（AGREEMENT_ID_COL / CLIN_ID_COL "
                "都不在）；各圈不用排除旗标与子集，改用位置号对齐。",
                flush=True,
            )

    excl = exclusion
    if excl is None and load_exclusion:
        excl = load_exclusion_frame()

    results: Dict[str, Any] = {}
    ns: Dict[str, int] = {}
    for circle in circles_n:
        one = run_circle(
            clin,
            circle,
            excl,
            id_col=idc,
            n_boot=n_boot,
            seed=seed,
            train_ratio=train_ratio,
        )
        results[circle["name"]] = one
        # Prefer first reader's complete-case n as the circle's reported n
        r0 = circle["reader_cols"][0]
        ns[circle["name"]] = int(one["readers"][r0]["n"])

    pending = str(
        getattr(
            cfg,
            "AGREEMENT_PENDING_NOTE",
            "Pending-review items run under the current encoding and are noted here.",
        )
        or "Pending-review items run under the current encoding and are noted here."
    )

    return {
        "enabled": True,
        "analysis_mode": "confirmatory",
        "gold_col": str(getattr(cfg, "AGREEMENT_GOLD_COL", "Pathology") or "Pathology"),
        "id_col": idc,
        "train_ratio": float(train_ratio),
        "bootstrap_n": _resolve_n_boot(n_boot),
        "kappa_weights": _kappa_weights(),
        "category_order": default_category_order(),
        "gold_scope": gold_scope_label(
            circles_n, str(getattr(cfg, "AGREEMENT_GOLD_COL", "") or "")
        ),
        "circles": results,
        "circle_n": ns,
        "shared_cohort_intersection_used": False,
        "pending_note": pending,
        "warnings": [],
        "methods_note": (
            f"Multiclass reader/model agreement "
            f"({gold_scope_label(circles_n, str(getattr(cfg, 'AGREEMENT_GOLD_COL', '') or ''))}). "
            "Per-circle exclusion flags from the exclusion workbook "
            "(EXCLUDE_ROW match); complete-case n reported per circle. "
            "The intersection of all-complete rows is not used as a shared cohort. "
            "Does not use READER_VALUE_MAP or binary ROC/NRI/DCA paths. "
            "Accuracy and Cohen's kappa 95% CI: percentile bootstrap (BOOTSTRAP_N). "
            "Cohen's kappa: unweighted unless AGREEMENT_KAPPA_WEIGHTS is set. "
            "Same-circle ±AI: McNemar exact + bootstrap CI for paired accuracy difference; "
            "no non-inferiority margin."
        ),
    }


def agreement_summary_tables(info: Dict[str, Any]) -> Dict[str, pd.DataFrame]:
    """Build flat tables for HTML / SAVE_TABLES."""
    rows = []
    recall_rows = []
    paired_rows = []
    for cname, circle in (info.get("circles") or {}).items():
        for rcol, met in (circle.get("readers") or {}).items():
            rows.append(
                {
                    "circle": cname,
                    "subset": "(all)",
                    "reader": rcol,
                    "n": met.get("n"),
                    "accuracy": met.get("accuracy"),
                    "accuracy_ci_low": met.get("accuracy_ci_low"),
                    "accuracy_ci_high": met.get("accuracy_ci_high"),
                    "kappa": met.get("kappa"),
                    "kappa_ci_low": met.get("kappa_ci_low"),
                    "kappa_ci_high": met.get("kappa_ci_high"),
                    "kappa_weighted": met.get("kappa_weighted"),
                    "gold_col": circle.get("gold_col"),
                }
            )
            for lab, rec in (met.get("recall_by_class") or {}).items():
                recall_rows.append(
                    {
                        "circle": cname,
                        "subset": "(all)",
                        "reader": rcol,
                        "class": lab,
                        "recall": rec,
                        "descriptive_only": lab
                        in (met.get("descriptive_only") or {}),
                    }
                )
        if circle.get("paired"):
            p = circle["paired"]
            paired_rows.append(
                {
                    "circle": cname,
                    "subset": "(all)",
                    "reader_a": p.get("reader_a"),
                    "reader_b": p.get("reader_b"),
                    "n": p.get("n"),
                    "acc_a": p.get("acc_a"),
                    "acc_b": p.get("acc_b"),
                    "acc_diff_b_minus_a": p.get("acc_diff_b_minus_a"),
                    "acc_diff_ci_low": p.get("acc_diff_ci_low"),
                    "acc_diff_ci_high": p.get("acc_diff_ci_high"),
                    "mcnemar_p": p.get("mcnemar_p"),
                    "noninferiority_margin": p.get("noninferiority_margin"),
                }
            )
        for sname, sub in (circle.get("subsets") or {}).items():
            for rcol, met in (sub.get("readers") or {}).items():
                rows.append(
                    {
                        "circle": cname,
                        "subset": sname,
                        "reader": rcol,
                        "n": met.get("n"),
                        "accuracy": met.get("accuracy"),
                        "accuracy_ci_low": met.get("accuracy_ci_low"),
                        "accuracy_ci_high": met.get("accuracy_ci_high"),
                        "kappa": met.get("kappa"),
                        "kappa_ci_low": met.get("kappa_ci_low"),
                        "kappa_ci_high": met.get("kappa_ci_high"),
                        "kappa_weighted": met.get("kappa_weighted"),
                        "gold_col": circle.get("gold_col"),
                    }
                )
                for lab, rec in (met.get("recall_by_class") or {}).items():
                    recall_rows.append(
                        {
                            "circle": cname,
                            "subset": sname,
                            "reader": rcol,
                            "class": lab,
                            "recall": rec,
                            "descriptive_only": lab
                            in (met.get("descriptive_only") or {}),
                        }
                    )
            if sub.get("paired"):
                p = sub["paired"]
                paired_rows.append(
                    {
                        "circle": cname,
                        "subset": sname,
                        "reader_a": p.get("reader_a"),
                        "reader_b": p.get("reader_b"),
                        "n": p.get("n"),
                        "acc_a": p.get("acc_a"),
                        "acc_b": p.get("acc_b"),
                        "acc_diff_b_minus_a": p.get("acc_diff_b_minus_a"),
                        "acc_diff_ci_low": p.get("acc_diff_ci_low"),
                        "acc_diff_ci_high": p.get("acc_diff_ci_high"),
                        "mcnemar_p": p.get("mcnemar_p"),
                        "noninferiority_margin": p.get("noninferiority_margin"),
                    }
                )
    return {
        "summary": pd.DataFrame(rows),
        "recall": pd.DataFrame(recall_rows),
        "paired": pd.DataFrame(paired_rows),
    }
