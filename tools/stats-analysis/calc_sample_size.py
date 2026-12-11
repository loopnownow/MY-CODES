#!/usr/bin/env python3
"""Sample-size / power calculator for the lab's three study shapes.

The skill side (``02_data-processing/base/calc-sample-size/``) states *which*
method applies to which design; this file is the runnable, light CLI half.
It is deliberately dependency-light: numpy / scipy / statsmodels only -- no
``pmsampsize`` R package, no ``pingouin``.

Design -> mode map
------------------
Prospective (前瞻性)
  ``survival``    time-to-event, log-rank: Schoenfeld event-count formula
  ``two-prop``    two-arm rate difference (parallel RCT / cohort)
  ``two-mean``    two-arm mean difference
Retrospective (回顾性)
  ``auc-single``  one-sample AUC precision (Hanley-McNeil SE, solve for N)
  ``auc-compare`` two correlated AUCs, DeLong-style power approximation
High-dimensional / big data (大数据 | 高维)
  ``epv``         events-per-variable rule (N events = EPV x predictors)
  ``riley``       Riley minimum sample size, criterion 1 (shrinkage S=0.9)

Usage
-----
    python tools/stats-analysis/calc_sample_size.py --list-modes
    python tools/stats-analysis/calc_sample_size.py --mode survival --hr 0.6 --event-rate 0.30
    python tools/stats-analysis/calc_sample_size.py --mode two-prop --p1 0.50 --p2 0.30
    python tools/stats-analysis/calc_sample_size.py --mode two-mean --delta 5 --sd 12
    python tools/stats-analysis/calc_sample_size.py --mode auc-single --auc 0.80 --half-width 0.05
    python tools/stats-analysis/calc_sample_size.py --mode auc-compare --auc1 0.85 --auc2 0.75 --corr 0.5
    python tools/stats-analysis/calc_sample_size.py --mode epv --n-predictors 12 --epv 10 --prevalence 0.25
    python tools/stats-analysis/calc_sample_size.py --mode riley --n-predictors 12 --r2-nagelkerke 0.30 --prevalence 0.25

Notes
-----
* ``riley`` implements **criterion 1 only** (shrinkage factor S=0.9). Riley et
  al. 2019 / the ``pmsampsize`` R package define four criteria; criteria 2-4 are
  *not* implemented here because their exact formulas were not verified against
  the R source. Treat this mode as a lower bound and cross-check with
  ``pmsampsize::pmsampsize(type="b")`` before writing a number into a protocol.
* ``auc-compare`` is an approximation: it uses Hanley-McNeil SEs plus a user
  supplied correlation. It is not a full DeLong variance decomposition.
* Every mode reports the number needed for the *analysis* sample. Inflate for
  dropout / exclusions in the protocol text, and record the inflation rate.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from typing import Dict, Optional

from scipy import optimize
from scipy.stats import norm

Z = norm


def _z(alpha: float = 0.05, power: float = 0.80) -> tuple[float, float]:
    """Two-sided alpha and one-sided beta quantiles."""
    return Z.ppf(1 - alpha / 2.0), Z.ppf(power)


def _arm_sizes(n1: float, ratio: float) -> tuple[int, int]:
    n1 = int(-(-n1 // 1))  # ceil
    n2 = int(-(-n1 * ratio // 1))
    return n1, n2


# --------------------------------------------------------------------------
# Prospective
# --------------------------------------------------------------------------
def survival(
    hr: float, event_rate: float, ratio: float = 1.0, alpha: float = 0.05, power: float = 0.80
) -> Dict:
    """Schoenfeld: number of *events* drives power, then divide by event rate."""
    za, zb = _z(alpha, power)
    p1 = 1.0 / (1.0 + ratio)
    p2 = ratio / (1.0 + ratio)
    events = (za + zb) ** 2 / (p1 * p2 * (math.log(hr)) ** 2)
    n = events / event_rate
    n1, n2 = _arm_sizes(n * p1, ratio)
    return {
        "mode": "survival",
        "method": "Schoenfeld event-count formula (log-rank)",
        "inputs": {"hr": hr, "event_rate": event_rate, "ratio": ratio, "alpha": alpha, "power": power},
        "events_required": int(-(-events // 1)),
        "n_total": n1 + n2,
        "n_arm1": n1,
        "n_arm2": n2,
    }


def two_prop(
    p1: float, p2: float, ratio: float = 1.0, alpha: float = 0.05, power: float = 0.80
) -> Dict:
    """Two-arm rate difference, normal approximation (pooled under H0)."""
    za, zb = _z(alpha, power)
    p_bar = (p1 + ratio * p2) / (1.0 + ratio)
    a = za * (p_bar * (1 - p_bar) * (1 + 1.0 / ratio)) ** 0.5
    b = zb * (p1 * (1 - p1) + p2 * (1 - p2) / ratio) ** 0.5
    n1, n2 = _arm_sizes((a + b) ** 2 / (p1 - p2) ** 2, ratio)
    return {
        "mode": "two-prop",
        "method": "Two-proportion normal approximation",
        "inputs": {"p1": p1, "p2": p2, "ratio": ratio, "alpha": alpha, "power": power},
        "n_total": n1 + n2,
        "n_arm1": n1,
        "n_arm2": n2,
    }


def two_mean(
    delta: float, sd: float, ratio: float = 1.0, alpha: float = 0.05, power: float = 0.80
) -> Dict:
    """Two-arm mean difference, equal-variance normal approximation."""
    za, zb = _z(alpha, power)
    n1, n2 = _arm_sizes((za + zb) ** 2 * sd**2 * (1 + 1.0 / ratio) / delta**2, ratio)
    return {
        "mode": "two-mean",
        "method": "Two-mean normal approximation (equal SD)",
        "inputs": {"delta": delta, "sd": sd, "ratio": ratio, "alpha": alpha, "power": power},
        "n_total": n1 + n2,
        "n_arm1": n1,
        "n_arm2": n2,
    }


# --------------------------------------------------------------------------
# Retrospective (diagnostic accuracy)
# --------------------------------------------------------------------------
def _hanley_se(auc: float, n_pos: float, n_neg: float) -> float:
    """Hanley-McNeil standard error of a single AUC."""
    q1 = auc / (2.0 - auc)
    q2 = 2.0 * auc**2 / (1.0 + auc)
    num = auc * (1 - auc) + (n_pos - 1) * (q1 - auc**2) + (n_neg - 1) * (q2 - auc**2)
    return (num / (n_pos * n_neg)) ** 0.5


def auc_single(
    auc: float,
    half_width: float,
    pos_neg_ratio: float = 1.0,
    alpha: float = 0.05,
    _unused_power: Optional[float] = None,
) -> Dict:
    """Solve for N so that the 95% CI half-width of AUC is <= ``half_width``."""
    za = Z.ppf(1 - alpha / 2.0)

    def gap(n_pos: float) -> float:
        n_neg = n_pos * pos_neg_ratio
        return za * _hanley_se(auc, n_pos, n_neg) - half_width

    lo, hi = 2.0, 10_000_000.0
    if gap(lo) < 0:
        n_pos = lo
    elif gap(hi) > 0:
        raise SystemExit("前向失败：即使是极大样本也达不到该半宽，请放宽 --half-width 或调整 --auc。")
    else:
        n_pos = optimize.brentq(gap, lo, hi)
    n_pos = int(-(-n_pos // 1))
    n_neg = int(-(-(n_pos * pos_neg_ratio) // 1))
    return {
        "mode": "auc-single",
        "method": "Hanley-McNeil SE, CI half-width target (not a hypothesis test)",
        "inputs": {
            "auc": auc,
            "half_width": half_width,
            "pos_neg_ratio": pos_neg_ratio,
            "alpha": alpha,
        },
        "n_total": n_pos + n_neg,
        "n_pos": n_pos,
        "n_neg": n_neg,
    }


def auc_compare(
    auc1: float,
    auc2: float,
    corr: float = 0.5,
    pos_neg_ratio: float = 1.0,
    alpha: float = 0.05,
    power: float = 0.80,
) -> Dict:
    """Approximate power for two correlated AUCs on the same subjects."""
    za, zb = _z(alpha, power)
    delta = abs(auc1 - auc2)
    if delta == 0:
        raise SystemExit("--auc1 与 --auc2 不能相等。")

    def ratio_at(n_pos: float) -> float:
        n_neg = n_pos * pos_neg_ratio
        se1 = _hanley_se(auc1, n_pos, n_neg)
        se2 = _hanley_se(auc2, n_pos, n_neg)
        var_diff = se1**2 + se2**2 - 2.0 * corr * se1 * se2
        if var_diff <= 0:
            return float("inf")
        return delta / var_diff**0.5

    lo, hi = 2.0, 10_000_000.0
    if ratio_at(hi) < za + zb:
        raise SystemExit("前向失败：样本量极大仍不足，请减小 --corr 或放宽 --power。")
    n_pos = optimize.brentq(lambda n: ratio_at(n) - (za + zb), lo, hi)
    n_pos = int(-(-n_pos // 1))
    n_neg = int(-(-(n_pos * pos_neg_ratio) // 1))
    return {
        "mode": "auc-compare",
        "method": "Hanley-McNeil SE + correlation approximation (NOT a DeLong variance decomposition)",
        "inputs": {
            "auc1": auc1,
            "auc2": auc2,
            "corr": corr,
            "pos_neg_ratio": pos_neg_ratio,
            "alpha": alpha,
            "power": power,
        },
        "n_total": n_pos + n_neg,
        "n_pos": n_pos,
        "n_neg": n_neg,
    }


# --------------------------------------------------------------------------
# High-dimensional / big data
# --------------------------------------------------------------------------
def epv(n_predictors: int, epv_target: float = 10.0, prevalence: float = 0.5) -> Dict:
    """Events-per-variable rule: N_events = EPV x p, then N = events / prevalence."""
    events = epv_target * n_predictors
    n = events / prevalence
    return {
        "mode": "epv",
        "method": f"EPV rule (EPV={epv_target:g}); a floor, not a power calculation",
        "inputs": {
            "n_predictors": n_predictors,
            "epv": epv_target,
            "prevalence": prevalence,
        },
        "events_required": int(-(-events // 1)),
        "n_total": int(-(-n // 1)),
    }


def riley(
    n_predictors: int,
    r2_nagelkerke: float,
    prevalence: float = 0.5,
    shrinkage: float = 0.90,
) -> Dict:
    """Riley criterion 1 (shrinkage). Converts Nagelkerke R2 to Cox-Snell first."""
    phi = prevalence
    max_r2_cs = 1.0 - (phi**phi * (1 - phi) ** (1 - phi)) ** 2
    r2_cs = r2_nagelkerke * max_r2_cs
    if r2_cs / shrinkage >= 1.0:
        raise SystemExit(
            f"Cox-Snell R2={r2_cs:.4f} 相对 S={shrinkage} 过大，收缩准则无解；请加大 --shrinkage 或核对 R2。"
        )
    n = n_predictors / ((shrinkage - 1.0) * math.log(1.0 - r2_cs / shrinkage))
    return {
        "mode": "riley",
        "method": "Riley 2019 criterion 1 (shrinkage S=0.9). Criteria 2-4 NOT implemented.",
        "inputs": {
            "n_predictors": n_predictors,
            "r2_nagelkerke": r2_nagelkerke,
            "prevalence": prevalence,
            "shrinkage": shrinkage,
        },
        "r2_cox_snell": round(r2_cs, 6),
        "events_required": int(-(-(n * prevalence) // 1)),
        "n_total": int(-(-n // 1)),
    }


MODES = {
    "survival": survival,
    "two-prop": two_prop,
    "two-mean": two_mean,
    "auc-single": auc_single,
    "auc-compare": auc_compare,
    "epv": epv,
    "riley": riley,
}

MODE_HELP = {
    "survival": "前瞻性 时间-事件 / log-rank：需要 --hr --event-rate [--ratio]",
    "two-prop": "前瞻性 两组率：需要 --p1 --p2 [--ratio]",
    "two-mean": "前瞻性 两组均值：需要 --delta --sd [--ratio]",
    "auc-single": "回顾性 单组 AUC 精度：需要 --auc --half-width [--pos-neg-ratio]",
    "auc-compare": "回顾性 两组 AUC 比较：需要 --auc1 --auc2 [--corr --pos-neg-ratio]",
    "epv": "高维 EPV 下限：需要 --n-predictors [--epv --prevalence]",
    "riley": "高维 Riley 准则1：需要 --n-predictors --r2-nagelkerke [--prevalence --shrinkage]",
}


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Lab sample-size / power calculator (prospective / retrospective / high-dimensional).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="各模式的必填参数见 --list-modes。",
    )
    p.add_argument("--mode", choices=sorted(MODES), help="研究类型对应的计算模式")
    p.add_argument("--list-modes", action="store_true", help="列出全部模式与必填参数")
    p.add_argument("--alpha", type=float, default=0.05)
    p.add_argument("--power", type=float, default=0.80)

    # prospective
    p.add_argument("--hr", type=float)
    p.add_argument("--event-rate", type=float)
    p.add_argument("--p1", type=float)
    p.add_argument("--p2", type=float)
    p.add_argument("--delta", type=float)
    p.add_argument("--sd", type=float)
    p.add_argument("--ratio", type=float, default=1.0, help="n_arm2 / n_arm1")

    # retrospective
    p.add_argument("--auc", type=float)
    p.add_argument("--auc1", type=float)
    p.add_argument("--auc2", type=float)
    p.add_argument("--half-width", type=float, default=0.05)
    p.add_argument("--corr", type=float, default=0.5)
    p.add_argument("--pos-neg-ratio", type=float, default=1.0, help="n_neg / n_pos")

    # high-dimensional
    p.add_argument("--n-predictors", type=int)
    p.add_argument("--epv", type=float, default=10.0)
    p.add_argument("--prevalence", type=float, default=0.5)
    p.add_argument("--r2-nagelkerke", type=float)
    p.add_argument("--shrinkage", type=float, default=0.90)

    p.add_argument("--json", action="store_true", help="输出 JSON 而非表格")
    return p


def _require(args, *names) -> None:
    missing = [n for n in names if getattr(args, n.replace("-", "_"), None) is None]
    if missing:
        raise SystemExit(f"--mode {args.mode} 缺少必填参数: " + ", ".join("--" + m for m in missing))


def main(argv: Optional[list[str]] = None) -> int:
    args = _build_parser().parse_args(argv)

    if args.list_modes or not args.mode:
        print("可用模式：")
        for name in sorted(MODES):
            print(f"  {name:<12} {MODE_HELP[name]}")
        return 0 if args.list_modes else 2

    if args.mode == "survival":
        _require(args, "hr", "event-rate")
        if args.hr <= 0:
            raise SystemExit("--hr 必须 > 0。")
        result = survival(args.hr, args.event_rate, args.ratio, args.alpha, args.power)
    elif args.mode == "two-prop":
        _require(args, "p1", "p2")
        result = two_prop(args.p1, args.p2, args.ratio, args.alpha, args.power)
    elif args.mode == "two-mean":
        _require(args, "delta", "sd")
        result = two_mean(args.delta, args.sd, args.ratio, args.alpha, args.power)
    elif args.mode == "auc-single":
        _require(args, "auc")
        result = auc_single(args.auc, args.half_width, args.pos_neg_ratio, args.alpha)
    elif args.mode == "auc-compare":
        _require(args, "auc1", "auc2")
        result = auc_compare(
            args.auc1, args.auc2, args.corr, args.pos_neg_ratio, args.alpha, args.power
        )
    elif args.mode == "epv":
        _require(args, "n-predictors")
        result = epv(args.n_predictors, args.epv, args.prevalence)
    elif args.mode == "riley":
        _require(args, "n-predictors", "r2-nagelkerke")
        result = riley(args.n_predictors, args.r2_nagelkerke, args.prevalence, args.shrinkage)
    else:  # pragma: no cover - argparse choices already guard this
        raise SystemExit(f"未知模式: {args.mode}")

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    print(f"模式      : {result['mode']}")
    print(f"方法      : {result['method']}")
    for k, v in result["inputs"].items():
        print(f"  {k:<16}: {v}")
    print("-" * 46)
    if "events_required" in result:
        print(f"所需事件数: {result['events_required']}")
    if "n_pos" in result:
        print(f"阳性例数  : {result['n_pos']}   阴性例数: {result['n_neg']}")
    if "n_arm1" in result:
        print(f"臂1 / 臂2 : {result['n_arm1']} / {result['n_arm2']}")
    print(f"总样本量  : {result['n_total']}")
    print()
    print("提醒：这是分析样本量。方案正文需另加脱落/排除膨胀率，并写明该膨胀率。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
