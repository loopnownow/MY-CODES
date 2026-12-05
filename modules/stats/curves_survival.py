"""
curves_survival.py — Kaplan–Meier + Cox（KM/log-rank 用 statsmodels.survfunc；Cox 用 PHReg）
═══════════════════════════════════════════════════════════════════
时间：config.SURVIVAL_TIME_COL
事件：二分类结局 label（1=事件，0=删失）

输出：
  - km_overall.png          全队列
  - km_by_risk_*.png        按风险中位数分层 + log-rank + Cox HR
  - KM 汇总 → SURVIVAL_METRICS；Cox → COX_METRICS
"""

from __future__ import annotations
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from scipy import stats
from statsmodels.duration.hazard_regression import PHReg
from statsmodels.duration.survfunc import SurvfuncRight, survdiff

from modules import config as cfg
from modules.config.fig_labels import fig_label

SURVIVAL_METRICS: Dict[str, pd.DataFrame] = {}


def _median_col(time_unit: str) -> str:
    unit = str(time_unit or "months").strip().lower() or "months"
    return f"Median_{unit}"
COX_METRICS: Dict[str, pd.DataFrame] = {}


def _km_steps(time: np.ndarray, event: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """
    返回阶梯坐标 (t_plot, s_plot) 与风险集摘要。

    S(t) 取 statsmodels 的乘积极限估计；时间网格仍保留「仅删失」时刻（图上阶梯保持水平），
    风险人数按 t >= ut 计数，与既有 SURVIVAL_METRICS 列一致。
    """
    t = np.asarray(time, dtype=float)
    e = np.asarray(event, dtype=int)
    ok = np.isfinite(t) & (t >= 0) & np.isfinite(e)
    t, e = t[ok], e[ok].astype(int)
    if len(t) == 0:
        return np.array([0.0]), np.array([1.0]), np.array([]), np.array([])

    uniq = np.unique(t)
    n_risk = len(t) - np.searchsorted(np.sort(t), uniq, side="left")
    if not np.any(e == 1):
        s_at = np.ones(len(uniq), dtype=float)
    else:
        sf = SurvfuncRight(t, e)
        lib_t = np.asarray(sf.surv_times, dtype=float)
        lib_s = np.asarray(sf.surv_prob, dtype=float)
        pos = np.searchsorted(lib_t, uniq, side="right") - 1
        s_at = np.where(pos >= 0, lib_s[np.clip(pos, 0, len(lib_s) - 1)], 1.0)
    return (
        np.concatenate(([0.0], uniq)),
        np.concatenate(([1.0], np.asarray(s_at, dtype=float))),
        uniq,
        np.asarray(n_risk, dtype=int),
    )


def _median_survival(t_steps: np.ndarray, s_steps: np.ndarray) -> float:
    """S(t) 首次 ≤ 0.5 的时间；未达到则 nan。"""
    below = np.where(s_steps <= 0.5)[0]
    if len(below) == 0:
        return float("nan")
    return float(t_steps[below[0]])


def logrank_two_groups(
    time: np.ndarray, event: np.ndarray, group: np.ndarray
) -> Tuple[float, float]:
    """两样本 log-rank（statsmodels survdiff），返回 (chi2, p)；无事件或分组不足时为 nan。"""
    t = np.asarray(time, dtype=float)
    e = np.asarray(event, dtype=int)
    g = np.asarray(group)
    ok = np.isfinite(t) & (t >= 0) & np.isfinite(e) & pd.notna(g)
    t, e, g = t[ok], e[ok].astype(int), g[ok]
    levels = pd.unique(g)
    if len(levels) != 2 or len(t) < 4 or not np.any(e == 1):
        return float("nan"), float("nan")
    g2 = levels[1]
    chi2, p = survdiff(t, e, (g == g2).astype(int))
    return float(chi2), float(p)



def logrank_k_groups(
    time: np.ndarray, event: np.ndarray, group: np.ndarray
) -> Tuple[float, float]:
    """k-sample log-rank (Mantel extension). Returns (chi2, p).

    Two groups delegate to logrank_two_groups. k>2 uses the multi-group
    hypergeometric variance form on the pooled event times.
    """
    time = np.asarray(time, dtype=float)
    event = np.asarray(event, dtype=float)
    group = np.asarray(group)
    ok = np.isfinite(time) & (time >= 0) & np.isfinite(event)
    time, event, group = time[ok], event[ok], group[ok]
    levels = [g for g in pd.unique(group.astype(str)) if str(g) not in ("", "nan", "None")]
    if len(levels) < 2:
        return float("nan"), float("nan")
    if len(levels) == 2:
        return logrank_two_groups(time, event, group)
    # Multi-group
    g = pd.Series(group).astype(str).to_numpy()
    k = len(levels)
    level_index = {lv: i for i, lv in enumerate(levels)}
    event_times = np.unique(time[event == 1])
    if len(event_times) == 0:
        return float("nan"), float("nan")
    observed = np.zeros(k, dtype=float)
    E = np.zeros(k, dtype=float)
    V = np.zeros((k, k), dtype=float)
    for ti in event_times:
        at_risk = time >= ti
        d_total = int(np.sum((time == ti) & (event == 1)))
        if d_total <= 0:
            continue
        n_total = int(np.sum(at_risk))
        if n_total <= 1:
            continue
        n_g = np.zeros(k, dtype=float)
        d_g = np.zeros(k, dtype=float)
        for lv, i in level_index.items():
            m = g == lv
            n_g[i] = float(np.sum(at_risk & m))
            d_g[i] = float(np.sum((time == ti) & (event == 1) & m))
        observed += d_g
        E += d_total * (n_g / n_total)
        # covariance
        factor = d_total * (n_total - d_total) / (n_total * n_total * (n_total - 1))
        for i in range(k):
            for j in range(k):
                if i == j:
                    V[i, j] += factor * n_g[i] * (n_total - n_g[i])
                else:
                    V[i, j] -= factor * n_g[i] * n_g[j]
    # Use first k-1 dimensions (singular V)
    diff = (observed - E)[:-1]
    VV = V[:-1, :-1]
    try:
        chi2 = float(diff @ np.linalg.solve(VV, diff))
    except np.linalg.LinAlgError:
        chi2 = float(diff @ np.linalg.pinv(VV) @ diff)
    df = k - 1
    from scipy import stats as _stats
    p = float(_stats.chi2.sf(chi2, df)) if np.isfinite(chi2) else float("nan")
    return chi2, p


def _fmt_cox_p(p: float) -> str:
    if not np.isfinite(p):
        return "NA"
    if p < 0.001:
        return "<0.001"
    return f"{p:.3f}"


def _schoenfeld_p(res, time: np.ndarray) -> float:
    """Grambsch–Therneau-style PH check for one covariate.

    Scaled Schoenfeld residual vs rank(time) among event times (Pearson).
    Residuals are defined at event times; censored rows are dropped.
    """
    try:
        sr = np.asarray(res.schoenfeld_residuals, dtype=float).ravel()
    except Exception:
        return float("nan")
    t = np.asarray(time, dtype=float).ravel()
    if sr.size != t.size:
        return float("nan")
    ok = np.isfinite(sr) & np.isfinite(t)
    if int(ok.sum()) < 8:
        return float("nan")
    sr_e, t_e = sr[ok], t[ok]
    try:
        cov = np.asarray(res.cov_params(), dtype=float)
        v = float(cov.ravel()[0]) if cov.size else np.nan
        scaled = sr_e / v if np.isfinite(v) and v > 0 else sr_e
    except Exception:
        scaled = sr_e
    g = stats.rankdata(t_e)
    try:
        _r, p = stats.pearsonr(scaled, g)
    except Exception:
        return float("nan")
    return float(p) if np.isfinite(p) else float("nan")


def fit_cox_ph(
    time: np.ndarray,
    event: np.ndarray,
    x: np.ndarray,
    predictor: str,
    contrast: str,
) -> Dict[str, object]:
    """Univariable Cox PH. Returns HR, 95% CI, Wald p, Schoenfeld p."""
    t = np.asarray(time, dtype=float)
    e = np.asarray(event, dtype=int)
    z = np.asarray(x, dtype=float)
    ok = np.isfinite(t) & (t >= 0) & np.isfinite(e) & np.isfinite(z)
    t, e, z = t[ok], e[ok].astype(int), z[ok]
    n = int(len(t))
    n_ev = int((e == 1).sum())
    row: Dict[str, object] = {
        "Predictor": predictor,
        "Contrast": contrast,
        "HR": np.nan,
        "CI_low": np.nan,
        "CI_high": np.nan,
        "P": np.nan,
        "N": n,
        "Events": n_ev,
        "PH_p": np.nan,
    }
    if n < 10 or n_ev < 5 or np.unique(np.round(z, 12)).size < 2:
        return row
    if np.nanmax(t) - np.nanmin(t) <= 0:
        print(f"  ⚠ Cox skipped ({predictor}): time has no spread")
        return row
    try:
        ties = str(getattr(cfg, "COX_TIES", "breslow") or "breslow").strip().lower()
        if ties not in ("breslow", "efron"):
            raise ValueError(f"COX_TIES must be breslow|efron; got {ties!r}")
        res = PHReg(t, z.reshape(-1, 1), status=e, ties=ties).fit(disp=0)
        beta = float(np.asarray(res.params).ravel()[0])
        ci = np.asarray(res.conf_int(), dtype=float)
        lo, hi = float(ci[0, 0]), float(ci[0, 1])
        p = float(np.asarray(res.pvalues).ravel()[0])
        row["HR"] = float(np.exp(beta))
        row["CI_low"] = float(np.exp(lo))
        row["CI_high"] = float(np.exp(hi))
        row["P"] = p
        row["PH_p"] = _schoenfeld_p(res, t)
    except Exception as exc:
        print(f"  ⚠ Cox failed ({predictor}): {exc}")
    return row


def _high_vs_low_dummy(group: np.ndarray, levels: List[str]) -> Tuple[np.ndarray, str]:
    """High (or last level) = 1. Contrast string for the Cox row."""
    high = [lv for lv in levels if "high" in str(lv).lower()]
    if len(high) == 1:
        pos, neg = high[0], [x for x in levels if x != high[0]][0]
    else:
        pos, neg = levels[-1], levels[0]
    dummy = (np.asarray(group) == pos).astype(float)
    return dummy, f"{pos} vs {neg}"


def _store_cox_rows(dataset_label: str, rows: List[dict]) -> None:
    if not rows:
        return
    key = str(dataset_label or "all")
    add = pd.DataFrame(rows)
    prev = COX_METRICS.get(key)
    COX_METRICS[key] = add if prev is None or len(prev) == 0 else pd.concat([prev, add], ignore_index=True)


def _draw_km(
    ax,
    time: np.ndarray,
    event: np.ndarray,
    label: str,
    color: str,
) -> Dict[str, float]:
    t_s, s_s, _, _ = _km_steps(time, event)
    n = int(np.isfinite(time).sum())
    n_ev = int((np.asarray(event)[np.isfinite(time)] == 1).sum()) if n else 0
    med = _median_survival(t_s, s_s)
    med_txt = f"{med:.1f}" if np.isfinite(med) else "NR"
    ax.step(
        t_s, s_s, where="post", color=color, linewidth=2.0,
        label=f"{label} (n={n}, events={n_ev}, median={med_txt})",
    )
    return {"n": n, "events": n_ev, "median_months": med}


def plot_km_overall(
    time: np.ndarray,
    event: np.ndarray,
    dataset_label: str = "all",
    time_unit: str = "months",
    title: Optional[str] = None,
) -> Optional[plt.Figure]:
    """全队列 Kaplan–Meier（复发/无事件生存）。"""
    print(f"\n═══ SURVIVAL KM overall [{dataset_label}] ═══")
    time = np.asarray(time, dtype=float)
    event = np.asarray(event, dtype=int)
    ok = np.isfinite(time) & (time >= 0) & np.isfinite(event)
    time, event = time[ok], event[ok]
    if len(time) < 5:
        print("  ⚠ too few cases with time — skip KM")
        return None

    fig, ax = cfg.style_new_axes(figsize=(7.2, 5.6))
    color = getattr(cfg, "ROC_COLOR_MAP", {}).get("Combined", "#B2182B")
    stats_row = _draw_km(ax, time, event, "All patients", color)
    ax.set_ylim(-0.02, 1.05)
    ax.set_xlim(left=0)
    ax.set_xlabel(fig_label("km", "xlabel", unit=time_unit))
    ax.set_ylabel(fig_label("km", "ylabel"))
    ttl = title or f"Kaplan–Meier — Recurrence-free ({dataset_label})"
    ax.set_title(cfg.panel_title(ttl))
    ax.legend(loc="best", frameon=True)
    cfg.apply_clean_theme(ax, grid=True, legend=True)
    fig.tight_layout()

    fn = "km_overall" if dataset_label == "all" else f"km_overall_{dataset_label}"
    if cfg.save_plot(fn, fig, width=7.2, height=5.6, dpi=200):
        print(f"  → PNG/{fn}.png  n={stats_row['n']} events={stats_row['events']} "
              f"median={stats_row['median_months']}")

    SURVIVAL_METRICS[fn] = pd.DataFrame([{
        "Stratum": "All",
        "N": stats_row["n"],
        "Events": stats_row["events"],
        _median_col(time_unit): stats_row["median_months"],
        "Logrank_chi2": np.nan,
        "Logrank_p": np.nan,
    }])
    return fig


def plot_km_by_group(
    time: np.ndarray,
    event: np.ndarray,
    group: Sequence,
    dataset_label: str = "all",
    group_name: str = "Group",
    time_unit: str = "months",
    colors: Optional[Dict[str, str]] = None,
    title: Optional[str] = None,
    do_cox: bool = False,
) -> Optional[plt.Figure]:
    """按分组绘制 KM + k 样本 log-rank（保留全部水平，不收成二分类）。"""
    print(f"\n═══ SURVIVAL KM by {group_name} [{dataset_label}] ═══")
    time = np.asarray(time, dtype=float)
    event = np.asarray(event, dtype=int)
    group = pd.Series(group).astype(str).to_numpy()
    ok = np.isfinite(time) & (time >= 0) & np.isfinite(event) & (group != "nan")
    time, event, group = time[ok], event[ok], group[ok]
    levels = [g for g in pd.unique(group) if str(g) not in ("", "nan", "None")]
    if len(time) < 5 or len(levels) < 1:
        print("  ⚠ insufficient data — skip stratified KM")
        return None

    palette = list(getattr(cfg, "ROC_FALLBACK_COLORS", [])) or [
        "#B2182B", "#2166AC", "#D55E00", "#117733", "#332288",
    ]
    if colors is None:
        colors = {}
    for i, lv in enumerate(levels):
        if lv not in colors:
            colors[lv] = palette[i % len(palette)]

    fig, ax = cfg.style_new_axes(figsize=(7.4, 5.8))
    med_key = _median_col(time_unit)
    rows = []
    for lv in levels:
        m = group == lv
        row = _draw_km(ax, time[m], event[m], str(lv), colors[lv])
        rows.append({
            "Stratum": str(lv),
            "N": row["n"],
            "Events": row["events"],
            med_key: row["median_months"],
        })
        print(f"  {lv}: n={row['n']} events={row['events']} median={row['median_months']}")

    chi2, p = float("nan"), float("nan")
    cox_row = None
    if len(levels) >= 2:
        chi2, p = logrank_k_groups(time, event, group)
        p_txt = _fmt_cox_p(p)
        note = f"Log-rank p = {p_txt}"
        if do_cox and len(levels) == 2:
            dummy, contrast = _high_vs_low_dummy(group, levels)
            cox_row = fit_cox_ph(time, event, dummy, group_name, contrast)
            hr = cox_row.get("HR")
            if hr is not None and np.isfinite(float(hr)):
                note += (
                    f"\nCox HR = {float(hr):.2f} "
                    f"({float(cox_row['CI_low']):.2f}–{float(cox_row['CI_high']):.2f}), "
                    f"p = {_fmt_cox_p(float(cox_row['P']))}"
                )
                print(
                    f"  Cox HR={float(hr):.3f} "
                    f"({float(cox_row['CI_low']):.3f}–{float(cox_row['CI_high']):.3f})  "
                    f"p={_fmt_cox_p(float(cox_row['P']))}  PH p={_fmt_cox_p(float(cox_row['PH_p']))}"
                )
        ax.text(
            0.98, 0.05, note,
            transform=ax.transAxes, ha="right", va="bottom", fontsize=10,
            color="#222222",
        )
        print(f"  Log-rank χ²={chi2:.3f}, p={p_txt}")

    ax.set_ylim(-0.02, 1.05)
    ax.set_xlim(left=0)
    ax.set_xlabel(fig_label("km", "xlabel", unit=time_unit))
    ax.set_ylabel(fig_label("km", "ylabel"))
    ttl = title or f"Kaplan–Meier by {group_name} ({dataset_label})"
    ax.set_title(cfg.panel_title(ttl))
    ax.legend(loc="best", frameon=True)
    cfg.apply_clean_theme(ax, grid=True, legend=True)
    fig.tight_layout()

    safe = str(group_name).strip().lower().replace(" ", "_")
    fn = f"km_by_{safe}" if dataset_label == "all" else f"km_by_{safe}_{dataset_label}"
    if cfg.save_plot(fn, fig, width=7.4, height=5.8, dpi=200):
        print(f"  → PNG/{fn}.png")

    df = pd.DataFrame(rows)
    df["Logrank_chi2"] = chi2
    df["Logrank_p"] = p
    if cox_row is not None:
        df["Cox_HR"] = cox_row["HR"]
        df["Cox_CI_low"] = cox_row["CI_low"]
        df["Cox_CI_high"] = cox_row["CI_high"]
        df["Cox_p"] = cox_row["P"]
        _store_cox_rows(dataset_label, [cox_row])
    SURVIVAL_METRICS[fn] = df
    return fig


def plot_survival_bundle(
    time: np.ndarray,
    event: np.ndarray,
    risk_score: Optional[np.ndarray] = None,
    risk_name: str = "Combined",
    dataset_label: str = "all",
    time_unit: str = "months",
    median_cut: Optional[float] = None,
    do_cox: bool = False,
    group: Optional[Sequence] = None,
    group_name: str = "Group",
    do_group: bool = False,
) -> Dict[str, Optional[plt.Figure]]:
    """
    一站式：全队列 KM +（可选）临床分组 KM +（可选）按 risk_score 中位数分层。
    median_cut：若提供则用该阈值（建议用 train 中位数），否则用本队列中位数。
    do_cox：控制台 DO_COX；开则 High vs Low 与每 1 SD 单因素 Cox。
    do_group：按临床 group 分层（保留全部水平；不做 EH vs non_EH 收并）。
    """
    from modules.utils import dry_run as _dry
    if _dry.exit_after_plan("curves_survival", [
        f"dataset={dataset_label} n={len(np.asarray(time))} do_cox={do_cox}",
        "KM / Cox bundle (skipped)",
    ]):
        return {}
    COX_METRICS.pop(str(dataset_label or "all"), None)
    out: Dict[str, Optional[plt.Figure]] = {}
    out["overall"] = plot_km_overall(
        time, event, dataset_label=dataset_label, time_unit=time_unit,
    )
    if do_group and group is not None:
        out["by_group"] = plot_km_by_group(
            time, event, group,
            dataset_label=dataset_label,
            group_name=group_name,
            time_unit=time_unit,
            do_cox=False,
        )
    if risk_score is None:
        return out
    score = np.asarray(risk_score, dtype=float)
    t = np.asarray(time, dtype=float)
    e = np.asarray(event, dtype=int)
    ok = np.isfinite(score) & np.isfinite(t) & (t >= 0) & np.isfinite(e)
    if ok.sum() < 10:
        print("  ⚠ risk score incomplete — skip risk-stratified KM / Cox")
        return out
    cut = float(np.nanmedian(score[ok])) if median_cut is None else float(median_cut)
    strata = np.where(score >= cut, f"High {risk_name}", f"Low {risk_name}")
    print(
        f"  Risk cut ({risk_name}) = {cut:.4f}  (High ≥ cut; "
        "median split is display-only, not a model threshold)"
    )
    out["by_risk"] = plot_km_by_group(
        t, e, strata,
        dataset_label=dataset_label,
        group_name=f"{risk_name}_risk",
        time_unit=time_unit,
        colors={
            f"Low {risk_name}": getattr(cfg, "ROC_COLOR_MAP", {}).get("Clinical", "#2166AC"),
            f"High {risk_name}": getattr(cfg, "ROC_COLOR_MAP", {}).get("RadScore", "#B2182B"),
        },
        title=f"Kaplan–Meier by {risk_name} median split (display only; {dataset_label})",
        do_cox=do_cox,
    )
    if do_cox:
        mu = float(np.nanmean(score[ok]))
        sd = float(np.nanstd(score[ok], ddof=1))
        if np.isfinite(sd) and sd > 0:
            z = (score - mu) / sd
            cont = fit_cox_ph(
                t, e, z, risk_name, "per 1 SD (continuous, centered)",
            )
            _store_cox_rows(dataset_label, [cont])
            if np.isfinite(float(cont["HR"])):
                print(
                    f"  Cox {risk_name} per 1 SD  HR={float(cont['HR']):.3f} "
                    f"({float(cont['CI_low']):.3f}–{float(cont['CI_high']):.3f})  "
                    f"p={_fmt_cox_p(float(cont['P']))}"
                )
    return out
