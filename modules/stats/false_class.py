"""
false_class.py — 假阳性/假阴性个体分类
═══════════════════════════════════════════════════════════════════
默认：控制台打印宽表 + 写入本次结果夹 false_classification.xlsx
      （与 Results{子项目}.html 同目录，随 OUT_DIR；不写工程根）
工作表：
  false_classification — ID | Split | Group | Pattern | 各模型 TP/TN/FP/FN（开发队列）
  exc — 排除名单：**不再预建空表**；只有该文件里已填过排除 ID 时才原样保留
  false_classification_ext — 外验逐例块（仅 FALSE_CLASS_EXTERNAL=true；见本文件尾部
      build_external_false_class_block / append_external_false_class_sheet）
Pattern：all_FN / all_FP（仅当各模型非空单元格全为 FN 或全为 FP）；其余为空
═══════════════════════════════════════════════════════════════════
"""

from __future__ import annotations
import os
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
from sklearn.metrics import roc_curve
import statsmodels.api as sm

_POS_CODES = {"TP", "FN"}
_NEG_CODES = {"TN", "FP"}
_VALID_CODES = _POS_CODES | _NEG_CODES
_META_COLS = ("ID", "Split", "Group", "Pattern")


def compute_false_class(
    somescore: np.ndarray,
    label: np.ndarray,
    labels: Optional[Sequence[str]] = None,
    dataset_label: str = "all",
    model_name: str = "Model",
) -> Tuple[pd.DataFrame, Dict]:
    """
    计算个体分类结果，不绘图。

    返回
    ----
    detail_df : 逐样本表 (PatientID, Label, Score, Prob, Threshold, Class, ...)
    summary   : 汇总 dict
    """
    from modules.utils import dry_run as _dry
    print(f"\n═══ FALSE CLASS [{dataset_label} / {model_name}] ═══")
    if _dry.exit_after_plan("false_class", [
        f"dataset={dataset_label} model={model_name}",
        f"n={len(np.asarray(label))}",
        "Youden classify (skipped)",
    ]):
        return pd.DataFrame(), {}
    somescore = np.asarray(somescore, dtype=float)
    y = np.asarray(label).astype(int)
    assert len(somescore) == len(y) and len(somescore) > 0

    X = sm.add_constant(somescore)
    fit = sm.GLM(y, X, family=sm.families.Binomial()).fit()
    prob = np.asarray(fit.predict(X), dtype=float)

    fpr, tpr, thresholds = roc_curve(y, prob)
    youden = tpr - fpr
    idx_y = int(np.argmax(youden))
    thr, sens, spec = float(thresholds[idx_y]), float(tpr[idx_y]), float(1 - fpr[idx_y])
    print(f"  Youden={thr:.4f} (Sens={sens:.3f}, Spec={spec:.3f})")

    pred_class = (prob >= thr).astype(int)
    cls = np.where(
        (y == 1) & (pred_class == 1), "TP",
        np.where(
            (y == 0) & (pred_class == 0), "TN",
            np.where((y == 0) & (pred_class == 1), "FP", "FN"),
        ),
    )
    tp, tn = int((cls == "TP").sum()), int((cls == "TN").sum())
    fp, fn = int((cls == "FP").sum()), int((cls == "FN").sum())
    print(f"  TP={tp} TN={tn} FP={fp} FN={fn}")

    n = len(prob)
    if labels is not None and len(labels) == n:
        pid = [str(x) for x in labels]
    else:
        pid = [str(i + 1) for i in range(n)]

    detail_df = pd.DataFrame({
        "PatientID": pid,
        "Label": y,
        "Score": somescore,
        "Prob": prob,
        "Threshold": thr,
        "Class": cls,
        "Layer": dataset_label,
        "Model": model_name,
    })
    summary = {
        "Layer": dataset_label,
        "Model": model_name,
        "N": n,
        "Youden": thr,
        "Sens": sens,
        "Spec": spec,
        "TP": tp,
        "TN": tn,
        "FP": fp,
        "FN": fn,
    }
    return detail_df, summary


def _row_classes(row: pd.Series, model_cols: Sequence[str]) -> List[str]:
    out: List[str] = []
    for c in model_cols:
        v = row[c]
        if pd.isna(v):
            continue
        s = str(v).strip().upper()
        if s in _VALID_CODES:
            out.append(s)
    return out


def _pattern_for(classes: Sequence[str]) -> str:
    if not classes:
        return ""
    if all(c == "FN" for c in classes):
        return "all_FN"
    if all(c == "FP" for c in classes):
        return "all_FP"
    return ""


def _infer_group_from_classes(
    classes: Sequence[str],
    pos_lab: str,
    neg_lab: str,
) -> Optional[str]:
    if not classes:
        return None
    has_pos = any(c in _POS_CODES for c in classes)
    has_neg = any(c in _NEG_CODES for c in classes)
    if has_pos and has_neg:
        return None
    return pos_lab if has_pos else neg_lab


def _default_display_labels(
    group_labels: Optional[Dict[int, str]] = None,
) -> Tuple[str, str]:
    if group_labels:
        pos = str(group_labels.get(1, "Positive"))
        neg = str(group_labels.get(0, "Negative"))
        return pos, neg
    return "Positive", "Negative"


def enrich_false_classification_wide(
    wide: pd.DataFrame,
    group_labels: Optional[Dict[int, str]] = None,
    label_by_id: Optional[Dict[str, int]] = None,
) -> pd.DataFrame:
    """
    在宽表上追加 Group（第3列）与 Pattern（第4列）。
    Group 优先用 label_by_id + group_labels；否则由 TP/FN vs TN/FP 推断。
    Pattern：all_FN / all_FP / 空。
    """
    if wide is None or len(wide) == 0:
        return wide

    df = wide.copy()
    for c in ("Group", "Pattern"):
        if c in df.columns:
            df = df.drop(columns=[c])

    model_cols = [c for c in df.columns if c not in ("ID", "Split", "PatientID")]
    pos_lab, neg_lab = _default_display_labels(group_labels)

    groups: List[Optional[str]] = []
    patterns: List[str] = []
    for _, row in df.iterrows():
        classes = _row_classes(row, model_cols)
        g: Optional[str] = None
        if label_by_id is not None:
            pid = str(row["ID"]) if "ID" in df.columns else str(row.get("PatientID", ""))
            lab = label_by_id.get(pid)
            if lab is None:
                try:
                    lab = label_by_id.get(int(pid))  # type: ignore[arg-type]
                except Exception:
                    lab = None
            if lab is not None and group_labels:
                g = str(group_labels.get(int(lab), pos_lab if int(lab) == 1 else neg_lab))
            elif lab is not None:
                g = pos_lab if int(lab) == 1 else neg_lab
        if g is None:
            g = _infer_group_from_classes(classes, pos_lab, neg_lab)
        groups.append(g)
        patterns.append(_pattern_for(classes))

    if "Split" in df.columns:
        split_idx = list(df.columns).index("Split")
        df.insert(split_idx + 1, "Group", groups)
        df.insert(split_idx + 2, "Pattern", patterns)
    else:
        df.insert(1, "Group", groups)
        df.insert(2, "Pattern", patterns)

    front = [c for c in ("ID", "Split", "Group", "Pattern") if c in df.columns]
    rest = [c for c in df.columns if c not in front]
    return df[front + rest]


def build_false_classification_wide(
    details: Dict[str, pd.DataFrame],
    split_by_id: Optional[Dict[str, str]] = None,
    group_labels: Optional[Dict[int, str]] = None,
) -> Optional[pd.DataFrame]:
    """
    组装宽表：ID | Split | Group | Pattern | <model1> | <model2> | ...
    单元格为 TP/TN/FP/FN。仅使用 Layer==all 的结果。
    """
    all_parts = []
    for key, df in details.items():
        if df is None or len(df) == 0:
            continue
        if "Layer" in df.columns:
            sub = df[df["Layer"].astype(str).str.lower() == "all"].copy()
        else:
            if str(key).lower().startswith("train") or str(key).lower().startswith("test"):
                continue
            sub = df.copy()
        if len(sub) == 0:
            continue
        all_parts.append(sub)

    if not all_parts:
        return None

    wide = None
    model_order: List[str] = []
    label_by_id: Dict[str, int] = {}
    for sub in all_parts:
        m = str(sub["Model"].iloc[0])
        if m not in model_order:
            model_order.append(m)
        piece = sub[["PatientID", "Class"]].copy()
        piece = piece.rename(columns={"Class": m})
        piece["PatientID"] = piece["PatientID"].astype(str)
        piece = piece.drop_duplicates(subset=["PatientID"], keep="first")
        if "Label" in sub.columns:
            for pid, lab in zip(
                sub["PatientID"].astype(str),
                sub["Label"].astype(int),
            ):
                if pid not in label_by_id:
                    label_by_id[pid] = int(lab)
        if wide is None:
            wide = piece
        else:
            wide = wide.merge(piece, on="PatientID", how="outer")

    assert wide is not None
    if split_by_id:
        wide["Split"] = wide["PatientID"].map(
            lambda x: split_by_id.get(str(x), split_by_id.get(x, ""))
        )
    else:
        wide["Split"] = ""

    cols = ["PatientID", "Split"] + [m for m in model_order if m in wide.columns]
    for c in wide.columns:
        if c not in cols:
            cols.append(c)
    wide = wide[cols].rename(columns={"PatientID": "ID"})
    return enrich_false_classification_wide(
        wide,
        group_labels=group_labels,
        label_by_id=label_by_id or None,
    )


def print_false_classification(
    details: Dict[str, pd.DataFrame],
    split_by_id: Optional[Dict[str, str]] = None,
    group_labels: Optional[Dict[int, str]] = None,
) -> Optional[pd.DataFrame]:
    """仅打印 false_classification 宽表，不写文件、不输出其他表。"""
    wide = build_false_classification_wide(
        details, split_by_id=split_by_id, group_labels=group_labels,
    )
    if wide is None or len(wide) == 0:
        print("  ⚠ false_classification: no data — skip print")
        return None
    models = [c for c in wide.columns if c not in _META_COLS]
    print(f"\n═══ false_classification (print only)  N={len(wide)}  models={models} ═══")
    with pd.option_context(
        "display.max_rows", None, "display.max_columns", None,
        "display.width", 200, "display.max_colwidth", 40,
    ):
        print(wide.to_string(index=False))
    print("═══ end false_classification ═══\n")
    return wide


_FC_FILLS = {
    "FN": "FFC7CE",
    "FP": "FCE4D6",
    "all_FN": "FFC7CE",
    "all_FP": "FCE4D6",
    "TP": "C6EFCE",
    "TN": "DDEBF7",
}
_FC_FONTS = {
    "FN": "9C0006",
    "FP": "C65911",
    "all_FN": "9C0006",
    "all_FP": "C65911",
    "TP": "006100",
    "TN": "1F4E79",
}


def _apply_false_class_colors(ws) -> int:
    """为 false_classification 工作表的 FN/FP（及 Pattern）上色；返回着色单元格数。"""
    from openpyxl.styles import Font, PatternFill

    fills = {
        k: PatternFill(start_color=v, end_color=v, fill_type="solid")
        for k, v in _FC_FILLS.items()
    }
    fonts = {
        k: Font(color=v, bold=True)
        for k, v in _FC_FONTS.items()
    }
    n_colored = 0
    max_r = ws.max_row or 0
    max_c = ws.max_column or 0
    if max_r < 2 or max_c < 1:
        return 0
    for r in range(2, max_r + 1):
        for c in range(1, max_c + 1):
            cell = ws.cell(r, c)
            val = cell.value
            if val is None:
                continue
            key = str(val).strip()
            if key in fills:
                cell.fill = fills[key]
                cell.font = fonts[key]
                n_colored += 1
    return n_colored


def save_false_classification_xlsx(
    details: Dict[str, pd.DataFrame],
    out_path: str,
    split_by_id: Optional[Dict[str, str]] = None,
    group_labels: Optional[Dict[int, str]] = None,
) -> None:
    """写入 false_classification.xlsx：宽表 + exc 排除单（保留已填 ID）。"""
    from modules.utils import dry_run as _dry
    if _dry.skip_write(out_path, what="false_classification xlsx"):
        return
    parent = os.path.dirname(str(out_path).strip())
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    wide = build_false_classification_wide(
        details, split_by_id=split_by_id, group_labels=group_labels,
    )
    if wide is None:
        print("  ⚠ false_classification: no all-layer data — skip write")
        return
    models = [c for c in wide.columns if c not in _META_COLS]
    n_all_fn = int((wide["Pattern"] == "all_FN").sum()) if "Pattern" in wide.columns else 0
    n_all_fp = int((wide["Pattern"] == "all_FP").sum()) if "Pattern" in wide.columns else 0
    n_colored = 0
    from modules import config as _cfg

    exc_sheet = str(getattr(_cfg, "EXCLUDE_SHEET", "exc") or "exc")
    exc_col = str(getattr(_cfg, "EXCLUDE_COL", "exc") or "exc")
    # 报告表不预建空 exc 工作单（CC 2026-12-14）。只有旧文件里已填过排除 ID
    # （该列有非空值）才原样保留，避免丢掉用户已填名单。
    exc_df = None
    if os.path.isfile(out_path):
        try:
            xl = pd.ExcelFile(out_path)
            names = [str(s) for s in xl.sheet_names]
            hit = exc_sheet if exc_sheet in names else next(
                (s for s in names if s.lower() == exc_sheet.lower()), None
            )
            if hit is not None:
                kept = pd.read_excel(xl, sheet_name=hit)
                if kept is not None and not kept.empty:
                    col_series = (
                        kept[exc_col] if exc_col in kept.columns else kept.iloc[:, 0]
                    )
                    filled = col_series.notna() & (
                        col_series.astype(str).str.strip() != ""
                    )
                    if bool(filled.any()):
                        exc_df = kept
                        print(
                            f"  keep existing exclude sheet {hit!r} "
                            f"({int(filled.sum())} filled row(s))"
                        )
        except Exception as e:
            print(f"  ⚠ could not reuse existing exc sheet: {e}")

    with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
        wide.to_excel(writer, sheet_name="false_classification", index=False)
        if exc_df is not None:
            try:
                exc_df.to_excel(writer, sheet_name=exc_sheet, index=False)
            except Exception as e:
                print(f"  ⚠ write exc sheet failed: {e}")
        else:
            print("  exc 工作单未写入（无已填排除 ID；报告表不预建空表）")
        try:
            ws = writer.sheets["false_classification"]
            n_colored = _apply_false_class_colors(ws)
        except Exception as e:
            print(f"  ⚠ false_classification color failed: {e}")
    print(
        f"  ✓ false_classification.xlsx → {out_path}  "
        f"(N={len(wide)}, models={models}, all_FN={n_all_fn}, all_FP={n_all_fp}, "
        f"colored_cells={n_colored})"
    )


# ═════════════════════════════════════════════════════════════════
# 外验逐例块（FALSE_CLASS_EXTERNAL）：只增不减地追加一张工作表
# ═════════════════════════════════════════════════════════════════

EXT_SHEET_DEFAULT = "false_classification_ext"


def build_external_false_class_block(
    roc_label: str,
    sample_labels: Optional[Sequence[str]],
    label: np.ndarray,
    group_labels: Optional[Dict[int, str]] = None,
    cohort: Optional[str] = None,
) -> Optional[pd.DataFrame]:
    """外验逐例错分块（锁定训练阈值口径）。

    数据源是 ``curves_roc`` 同一次 ``plot_roc`` 落下的 ``ROC_PROBS`` / ``ROC_METRICS``
    （逐样本概率 + 截点），所以单元格与该层 ROC 表的 SEN/SPE 严格同源，不另拟合：

    * ``Threshold_source == "train"``：用**锁定训练截点**分类，写 TP/TN/FP/FN；
    * 其它（缺 train 锁，或该层不是 ``lock_threshold``）：该模型整列 ``NA``，
      **不在外验上重拟合**（口径见 02 ``advanced/analysis/pipeline.md``），原因写 ``Note``。

    列：``ID | Split(=ext:<cohort>) | Group | Pattern | <模型…> | Thr_Source | Note``
    """
    from modules.stats.curves_roc import ROC_METRICS, ROC_PROBS
    from modules.stats.radiomics import score_display_name

    ds = str(roc_label)
    probs = ROC_PROBS.get(ds)
    metrics = ROC_METRICS.get("roc" if ds == "all" else f"roc_{ds}")
    if not probs or metrics is None or len(metrics) == 0:
        print(f"  ⚠ false_classification_ext: {ds} 无 ROC 概率/指标 — skip")
        return None

    y = np.asarray(label, dtype=float)
    n = len(y)
    ids = (
        [str(x) for x in sample_labels]
        if sample_labels is not None and len(sample_labels) == n
        else [str(i + 1) for i in range(n)]
    )
    pos_lab, neg_lab = _default_display_labels(group_labels)

    raw_by_display = {str(score_display_name(k)): k for k in probs}
    cols: Dict[str, List[str]] = {}
    notes: List[str] = []
    sources: List[str] = []
    for _, row in metrics.iterrows():
        disp = str(row.get("Model"))
        raw = raw_by_display.get(disp, disp)
        col = str(raw).replace(" ", "") or disp
        prob = probs.get(raw)
        src = str(row.get("Threshold_source") or "")
        thr = row.get("Threshold")
        usable = (
            src == "train"
            and prob is not None
            and pd.notna(thr)
            and np.isfinite(float(thr))
        )
        if usable:
            p = np.asarray(prob, dtype=float)
            ok = np.isfinite(p) & np.isfinite(y)
            cls = np.array(["NA"] * n, dtype=object)
            hit = ok & (p >= float(thr))
            cls[hit & (y == 1)] = "TP"
            cls[hit & (y == 0)] = "FP"
            cls[ok & ~hit & (y == 0)] = "TN"
            cls[ok & ~hit & (y == 1)] = "FN"
            cols[col] = list(cls)
            sources.append("train")
            if not ok.all():
                notes.append(f"{col}: {int((~ok).sum())} 例概率不可用 → NA")
        else:
            cols[col] = ["NA"] * n
            sources.append(src or "missing")
            notes.append(f"{col}: 无 train 锁 → 整列 NA（不在外验上重拟合）")

    if not cols:
        return None
    model_cols = list(cols.keys())
    rows = []
    for i in range(n):
        classes = [cols[c][i] for c in model_cols]
        rows.append({
            "ID": ids[i],
            "Split": f"ext:{cohort or ds}",
            "Group": (pos_lab if y[i] == 1 else neg_lab) if np.isfinite(y[i]) else "",
            "Pattern": _pattern_for([c for c in classes if c in _VALID_CODES]),
            **{c: cols[c][i] for c in model_cols},
        })
    wide = pd.DataFrame(rows)
    if sources and all(s == "train" for s in sources):
        wide["Thr_Source"] = "locked_train"
    elif sources and all(s != "train" for s in sources):
        wide["Thr_Source"] = "NA_no_train_lock"
    else:
        wide["Thr_Source"] = "mixed"
    wide["Note"] = "; ".join(dict.fromkeys(notes))
    return wide


def append_external_false_class_sheet(
    out_path: str,
    blocks: Sequence[pd.DataFrame],
    sheet_name: str = EXT_SHEET_DEFAULT,
) -> int:
    """把外验块写成 ``false_classification_ext`` 工作表；返回着色单元格数。

    只增不减：``false_classification``（开发队列）与 ``exc``（排除名单）原样保留，
    不重写、不重算，避免动到既有下游依赖。文件不存在时新建，且**不预建空 ``exc``**
    （CC 2026-12-14：报告表只放错分名单）。
    """
    from modules.utils import dry_run as _dry
    if _dry.skip_write(out_path, what="false_classification ext sheet"):
        return 0
    parts = [b for b in (blocks or []) if b is not None and len(b)]
    if not parts:
        print("  false_classification_ext: 无块 — skip")
        return 0
    ext = pd.concat(parts, ignore_index=True, sort=False)

    parent = os.path.dirname(str(out_path).strip())
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)

    import openpyxl
    if os.path.isfile(out_path):
        wb = openpyxl.load_workbook(out_path)
    else:
        # 报告表不预建空 exc 工作单
        wb = openpyxl.Workbook()
        wb.remove(wb.active)
    if sheet_name in wb.sheetnames:
        del wb[sheet_name]
    ws = wb.create_sheet(sheet_name)
    ws.append([str(c) for c in ext.columns])
    for rec in ext.itertuples(index=False):
        row = []
        for v in rec:
            try:
                row.append(None if pd.isna(v) else v)
            except (TypeError, ValueError):
                row.append(v)
        ws.append(row)
    n_colored = _apply_false_class_colors(ws)
    wb.save(out_path)
    per_cohort = ext.groupby("Split", dropna=False).size().to_dict()
    print(
        f"  ✓ {sheet_name} → {out_path}  "
        f"(N={len(ext)}, 块={per_cohort}, colored_cells={n_colored})"
    )
    return n_colored
