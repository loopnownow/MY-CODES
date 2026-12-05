# -*- coding: utf-8 -*-
"""Declarative multivariable / piecewise / stability Cox (default off).

Legacy univariable risk-score Cox stays in curves_survival.fit_cox_ph.
New keys: DO_COX_MODELS, COX_MODELS, COX_LR_TESTS, DO_COX_PIECEWISE, DO_COX_STABILITY.
Missing keys keep old pipeline behaviour.
"""
from __future__ import annotations

import re
from typing import Any, Optional, Sequence

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import stats

from modules import config as cfg

COX_MODEL_METRICS: dict[str, pd.DataFrame] = {}
COX_LR_METRICS: dict[str, pd.DataFrame] = {}
COX_PIECEWISE_METRICS: dict[str, pd.DataFrame] = {}
COX_STABILITY_METRICS: dict[str, pd.DataFrame] = {}

_C_TERM = re.compile(r"^C\((.+)\)$")


def null_cox_llf(time: np.ndarray, event: np.ndarray) -> float:
    """Breslow-style null (beta=0) partial log-likelihood for LR baselines."""
    t = np.asarray(time, dtype=float)
    e = np.asarray(event, dtype=float)
    ok = np.isfinite(t) & (t >= 0) & np.isfinite(e)
    t, e = t[ok], e[ok]
    ll = 0.0
    for ti in np.unique(t[e == 1]):
        d = float(np.sum((t == ti) & (e == 1)))
        r = float(np.sum(t >= ti))
        if d > 0 and r > 0:
            ll -= d * np.log(r)
    return float(ll)


class _NullCoxResult:
    def __init__(self, llf: float):
        self.llf = float(llf)
        self.params = np.array([])


def _ties() -> str:
    raw = str(getattr(cfg, "COX_TIES", "breslow") or "breslow").strip().lower()
    if raw not in ("breslow", "efron"):
        raise ValueError(f"COX_TIES must be breslow|efron; got {raw!r}")
    return raw


def _parse_term(term: str) -> tuple[str, bool]:
    s = str(term).strip()
    m = _C_TERM.match(s)
    if m:
        return m.group(1).strip(), True
    return s, False


def _design_matrix(
    frame: pd.DataFrame,
    terms: Sequence[str],
    ref_map: dict[str, str],
) -> tuple[pd.DataFrame, list[str]]:
    """Build numeric design without intercept; categorical -> dummy with drop ref."""
    cols: list[pd.Series] = []
    names: list[str] = []
    for term in terms:
        col, is_cat = _parse_term(term)
        if col not in frame.columns:
            raise ValueError(f"Cox term column {col!r} not in frame")
        if is_cat or (not pd.api.types.is_numeric_dtype(frame[col]) and frame[col].dtype == object):
            s = frame[col].astype(str).str.strip()
            levels = [x for x in pd.unique(s) if x and x.lower() != "nan"]
            ref = str(ref_map.get(col, "") or "").strip()
            if not ref or ref not in levels:
                levels_sorted = sorted(levels)
                ref = levels_sorted[0]
            for lv in levels:
                if lv == ref:
                    continue
                name = f"{col}[T.{lv}]"
                cols.append((s == lv).astype(float))
                names.append(name)
        else:
            cols.append(pd.to_numeric(frame[col], errors="coerce").astype(float))
            names.append(col)
    if not cols:
        X = pd.DataFrame(index=frame.index)
    else:
        X = pd.concat(cols, axis=1)
        X.columns = names
    return X, names


def fit_cox_model(
    time: np.ndarray,
    event: np.ndarray,
    X: pd.DataFrame,
    *,
    ties: str | None = None,
) -> Any:
    ties = ties or _ties()
    t = np.asarray(time, dtype=float)
    e = np.asarray(event, dtype=float)
    ok = np.isfinite(t) & (t >= 0) & np.isfinite(e)
    if X is not None and len(X):
        ok = ok & np.isfinite(X.to_numpy(dtype=float)).all(axis=1)
        X_ok = X.loc[ok].reset_index(drop=True)
    else:
        X_ok = pd.DataFrame(index=np.arange(int(ok.sum())))
    t_ok = t[ok]
    e_ok = e[ok]
    if len(t_ok) < 5 or int(np.nansum(e_ok == 1)) < 2:
        raise ValueError("insufficient events/rows for Cox")
    # PHReg needs a formula or exog; use DataFrame API
    df = X_ok.copy()
    df["__time__"] = t_ok
    df["__event__"] = e_ok
    if len(X_ok.columns) == 0:
        return _NullCoxResult(null_cox_llf(t_ok, e_ok)), int(ok.sum()), int(np.nansum(e_ok == 1))
    else:
        rhs = " + ".join(f"Q('{c}')" for c in X_ok.columns)
        model = sm.PHReg.from_formula(
            f"__time__ ~ {rhs}",
            data=df,
            status=df["__event__"],
            ties=ties,
        )
    return model.fit(disp=False), int(ok.sum()), int(np.nansum(e_ok == 1))


def _param_names(res) -> list[str]:
    names = list(getattr(getattr(res, "model", None), "exog_names", None) or [])
    params = np.asarray(res.params).ravel()
    if names and len(names) == len(params):
        return [str(x) for x in names]
    return [f"x{i}" for i in range(len(params))]


def _coef_rows(res, model_id: str, n: int, events: int) -> list[dict[str, Any]]:
    rows = []
    params = np.asarray(res.params, dtype=float).ravel()
    names = _param_names(res)
    try:
        ci = np.asarray(res.conf_int(), dtype=float)
    except Exception:
        ci = None
    pvals = getattr(res, "pvalues", None)
    pvals = None if pvals is None else np.asarray(pvals, dtype=float).ravel()
    for i, name in enumerate(names):
        if str(name) in ("Intercept", "__zero__", "Q('__zero__')"):
            continue
        hr = float(np.exp(params[i]))
        if ci is not None and ci.ndim == 2 and i < ci.shape[0]:
            lo = float(np.exp(ci[i, 0]))
            hi = float(np.exp(ci[i, 1]))
        else:
            lo = hi = float("nan")
        p = float(pvals[i]) if pvals is not None and i < len(pvals) else float("nan")
        rows.append({
            "model": model_id,
            "term": str(name).replace("Q('", "").replace("')", ""),
            "HR": hr,
            "CI_low": lo,
            "CI_high": hi,
            "P": p,
            "N": n,
            "Events": events,
            "ties": _ties(),
        })
    return rows


def _llf(res) -> float:
    for attr in ("llf", "llnull"):
        pass
    llf = getattr(res, "llf", None)
    if llf is not None and np.isfinite(llf):
        return float(llf)
    # statsmodels PHRegResults uses llf
    return float(res.model.loglike(res.params))


def likelihood_ratio_test(full_res, reduced_res, df: int) -> dict[str, Any]:
    ll_f = _llf(full_res)
    ll_r = _llf(reduced_res)
    stat = 2.0 * (ll_f - ll_r)
    df = int(df)
    p = float(stats.chi2.sf(stat, df)) if df > 0 and np.isfinite(stat) else float("nan")
    return {"LR_stat": stat, "df": df, "P": p, "ll_full": ll_f, "ll_reduced": ll_r}


def run_cox_models(
    clin: pd.DataFrame,
    time: np.ndarray,
    event: np.ndarray,
    *,
    dataset_label: str = "all",
) -> dict[str, Any]:
    """Fit COX_MODELS and COX_LR_TESTS; store tables in module-level dicts."""
    COX_MODEL_METRICS.pop(dataset_label, None)
    COX_LR_METRICS.pop(dataset_label, None)
    if not bool(getattr(cfg, "DO_COX_MODELS", False)):
        return {}
    specs = list(getattr(cfg, "COX_MODELS", None) or [])
    if not specs:
        print("  DO_COX_MODELS=True but COX_MODELS empty — skip")
        return {}
    base_ref = dict(getattr(cfg, "COX_FACTOR_REF", None) or {})
    fitted: dict[str, Any] = {}
    coef_rows: list[dict[str, Any]] = []
    frame = clin.reset_index(drop=True)
    t = np.asarray(time, dtype=float)
    e = np.asarray(event, dtype=float)
    if len(frame) != len(t):
        raise ValueError("clin/time length mismatch for Cox models")

    for spec in specs:
        if not isinstance(spec, dict):
            raise ValueError(f"COX_MODELS item must be object; got {type(spec).__name__}")
        mid = str(spec.get("id") or "").strip()
        if not mid:
            raise ValueError("COX_MODELS item missing id")
        terms = [str(x).strip() for x in (spec.get("terms") or []) if str(x).strip()]
        ref = dict(base_ref)
        ref.update({str(k): str(v) for k, v in (spec.get("ref") or {}).items()})
        X, _names = _design_matrix(frame, terms, ref)
        # complete cases across used columns + time/event
        use_cols = []
        for term in terms:
            col, _ = _parse_term(term)
            use_cols.append(col)
        ok = np.isfinite(t) & (t >= 0) & np.isfinite(e)
        for c in use_cols:
            s = frame[c]
            if pd.api.types.is_numeric_dtype(s):
                ok = ok & np.isfinite(pd.to_numeric(s, errors="coerce").to_numpy(dtype=float))
            else:
                ok = ok & s.astype(str).str.strip().ne("") & s.astype(str).str.strip().str.lower().ne("nan")
        res, n, ev = fit_cox_model(t[ok], e[ok], X.loc[ok].reset_index(drop=True))
        fitted[mid] = {"res": res, "n": n, "events": ev, "terms": terms, "ref": ref}
        coef_rows.extend(_coef_rows(res, mid, n, ev))
        print(f"  Cox model {mid}: n={n} events={ev} terms={terms}")

    if coef_rows:
        COX_MODEL_METRICS[dataset_label] = pd.DataFrame(coef_rows)

    lr_rows = []
    for spec in list(getattr(cfg, "COX_LR_TESTS", None) or []):
        if not isinstance(spec, dict):
            raise ValueError("COX_LR_TESTS item must be object")
        lid = str(spec.get("id") or f"{spec.get('full')}_vs_{spec.get('reduced')}").strip()
        full_id = str(spec.get("full") or "").strip()
        red_id = str(spec.get("reduced") or "").strip()
        if full_id not in fitted:
            raise ValueError(f"COX_LR_TESTS full model {full_id!r} not fitted")
        # Align complete cases: re-fit reduced on full's complete-case mask if needed
        full = fitted[full_id]
        if red_id == "":
            terms_f = full["terms"]
            ok = np.isfinite(t) & (t >= 0) & np.isfinite(e)
            for term in terms_f:
                col, _ = _parse_term(term)
                s = frame[col]
                if pd.api.types.is_numeric_dtype(s):
                    ok = ok & np.isfinite(pd.to_numeric(s, errors="coerce").to_numpy(dtype=float))
                else:
                    ok = ok & s.astype(str).str.strip().ne("")
            # Refit full on complete cases; null uses analytic beta=0 llf
            Xf, _ = _design_matrix(frame.loc[ok], terms_f, full["ref"])
            fres, _, _ = fit_cox_model(t[ok], e[ok], Xf.reset_index(drop=True))
            red_res = _NullCoxResult(null_cox_llf(t[ok], e[ok]))
            df = int(spec["df"]) if spec.get("df") is not None else int(
                sum(1 for n in _param_names(fres) if "__zero__" not in str(n))
            )
            out = likelihood_ratio_test(fres, red_res, df)
        else:
            if red_id not in fitted:
                raise ValueError(f"COX_LR_TESTS reduced model {red_id!r} not fitted")
            # Prefer explicit df; else difference in coefficient counts
            n_full = sum(1 for n in _param_names(full["res"]) if "__zero__" not in str(n))
            n_red = sum(1 for n in _param_names(fitted[red_id]["res"]) if "__zero__" not in str(n))
            df = int(spec["df"]) if spec.get("df") is not None else max(n_full - n_red, 1)
            # Refit both on intersection complete cases of union terms for fair LR
            terms_u = list(dict.fromkeys(full["terms"] + fitted[red_id]["terms"]))
            ref = dict(base_ref)
            ref.update(full["ref"])
            ref.update(fitted[red_id]["ref"])
            ok = np.isfinite(t) & (t >= 0) & np.isfinite(e)
            for term in terms_u:
                col, _ = _parse_term(term)
                s = frame[col]
                if pd.api.types.is_numeric_dtype(s):
                    ok = ok & np.isfinite(pd.to_numeric(s, errors="coerce").to_numpy(dtype=float))
                else:
                    ok = ok & s.astype(str).str.strip().ne("")
            Xf, _ = _design_matrix(frame.loc[ok], full["terms"], full["ref"])
            Xr, _ = _design_matrix(frame.loc[ok], fitted[red_id]["terms"], fitted[red_id]["ref"])
            fres, _, _ = fit_cox_model(t[ok], e[ok], Xf.reset_index(drop=True))
            rres, _, _ = fit_cox_model(t[ok], e[ok], Xr.reset_index(drop=True))
            out = likelihood_ratio_test(fres, rres, df)
        lr_rows.append({"id": lid, "full": full_id, "reduced": red_id or "(intercept)", **out})
        print(f"  Cox LR {lid}: P={out['P']:.4g} df={out['df']}")

    if lr_rows:
        COX_LR_METRICS[dataset_label] = pd.DataFrame(lr_rows)
    return {"coefs": coef_rows, "lr": lr_rows, "fitted": fitted}


def run_piecewise_cox(
    clin: pd.DataFrame,
    time: np.ndarray,
    event: np.ndarray,
    *,
    dataset_label: str = "all",
) -> pd.DataFrame:
    """Exploratory early/late coefficients via tt(exposure)*I(t>cut) style PHReg."""
    COX_PIECEWISE_METRICS.pop(dataset_label, None)
    if not bool(getattr(cfg, "DO_COX_PIECEWISE", False)):
        return pd.DataFrame()
    specs = list(getattr(cfg, "COX_PIECEWISE", None) or [])
    cut = float(getattr(cfg, "COX_PIECEWISE_CUT", 730.5) or 730.5)
    if not specs:
        print("  DO_COX_PIECEWISE=True but COX_PIECEWISE empty — skip")
        return pd.DataFrame()
    rows = []
    frame = clin.reset_index(drop=True)
    t = np.asarray(time, dtype=float)
    e = np.asarray(event, dtype=float)
    for spec in specs:
        mid = str(spec.get("id") or spec.get("exposure") or "piecewise").strip()
        exposure = str(spec.get("exposure") or "").strip()
        covs = [str(x).strip() for x in (spec.get("covariates") or []) if str(x).strip()]
        if not exposure or exposure not in frame.columns:
            raise ValueError(f"piecewise exposure {exposure!r} missing")
        # Counting-process split at cut
        parts = []
        for i in range(len(frame)):
            ti = t[i]
            ei = e[i]
            if not np.isfinite(ti) or ti < 0 or not np.isfinite(ei):
                continue
            row = frame.iloc[i]
            x0 = float(pd.to_numeric(row[exposure], errors="coerce"))
            if not np.isfinite(x0):
                continue
            cov_vals = {}
            good = True
            for c in covs:
                if c not in frame.columns:
                    good = False
                    break
                if pd.api.types.is_numeric_dtype(frame[c]):
                    v = float(pd.to_numeric(row[c], errors="coerce"))
                    if not np.isfinite(v):
                        good = False
                        break
                    cov_vals[c] = v
                else:
                    cov_vals[c] = str(row[c]).strip()
            if not good:
                continue
            # early interval
            t1 = min(ti, cut)
            e1 = ei if ti <= cut else 0.0
            parts.append({"start": 0.0, "stop": t1, "event": e1, "x_early": x0, "x_late": 0.0, **cov_vals, "id": i})
            if ti > cut:
                parts.append({"start": cut, "stop": ti, "event": ei, "x_early": 0.0, "x_late": x0, **cov_vals, "id": i})
        if len(parts) < 10:
            print(f"  ⚠ piecewise {mid}: too few split rows")
            continue
        pdf = pd.DataFrame(parts)
        # Build formula
        rhs_terms = ["x_early", "x_late"] + [f"Q('{c}')" for c in covs if pd.api.types.is_numeric_dtype(frame[c])]
        # categorical covs as C()
        for c in covs:
            if not pd.api.types.is_numeric_dtype(frame[c]):
                rhs_terms.append(f"C(Q('{c}'))")
        formula = "stop ~ " + " + ".join(rhs_terms)
        model = sm.PHReg.from_formula(
            formula,
            data=pdf,
            status=pdf["event"],
            entry=pdf["start"],
            ties=_ties(),
        )
        res = model.fit(disp=False)
        # Early / late HR
        names = _param_names(res)
        params = np.asarray(res.params, dtype=float).ravel()
        try:
            ci_arr = np.asarray(res.conf_int(), dtype=float)
        except Exception:
            ci_arr = None
        pvals = np.asarray(res.pvalues, dtype=float).ravel() if getattr(res, "pvalues", None) is not None else None
        for term, episode in (("x_early", "0-cut"), ("x_late", ">cut")):
            if term not in names:
                continue
            i = names.index(term)
            hr = float(np.exp(params[i]))
            if ci_arr is not None and i < ci_arr.shape[0]:
                lo, hi = float(np.exp(ci_arr[i, 0])), float(np.exp(ci_arr[i, 1]))
            else:
                lo = hi = float("nan")
            p = float(pvals[i]) if pvals is not None and i < len(pvals) else float("nan")
            rows.append({
                "model": mid,
                "exposure": exposure,
                "episode": episode,
                "cut": cut,
                "HR": hr,
                "CI_low": lo,
                "CI_high": hi,
                "P": p,
                "ties": _ties(),
            })
        # Time interaction: compare model with x_early+x_late vs single x on unsplit
        # LR for interaction: full has both; reduced forces x_early==x_late via single x
        pdf2 = pdf.copy()
        pdf2["x"] = pdf2["x_early"] + pdf2["x_late"]
        rhs_red = ["x"] + [f"Q('{c}')" for c in covs if pd.api.types.is_numeric_dtype(frame[c])]
        for c in covs:
            if not pd.api.types.is_numeric_dtype(frame[c]):
                rhs_red.append(f"C(Q('{c}'))")
        red = sm.PHReg.from_formula(
            "stop ~ " + " + ".join(rhs_red),
            data=pdf2,
            status=pdf2["event"],
            entry=pdf2["start"],
            ties=_ties(),
        ).fit(disp=False)
        inter = likelihood_ratio_test(res, red, 1)
        rows.append({
            "model": mid,
            "exposure": exposure,
            "episode": "time_interaction",
            "cut": cut,
            "HR": float("nan"),
            "CI_low": float("nan"),
            "CI_high": float("nan"),
            "P": inter["P"],
            "LR_stat": inter["LR_stat"],
            "df": inter["df"],
            "ties": _ties(),
        })
        # Joint 2 df test of early+late vs null exposure
        rhs_null = [f"Q('{c}')" for c in covs if pd.api.types.is_numeric_dtype(frame[c])]
        for c in covs:
            if not pd.api.types.is_numeric_dtype(frame[c]):
                rhs_null.append(f"C(Q('{c}'))")
        if rhs_null:
            null = sm.PHReg.from_formula(
                "stop ~ " + " + ".join(rhs_null),
                data=pdf,
                status=pdf["event"],
                entry=pdf["start"],
                ties=_ties(),
            ).fit(disp=False)
        else:
            pdf["__zero__"] = 0.0
            null = sm.PHReg.from_formula(
                "stop ~ __zero__",
                data=pdf,
                status=pdf["event"],
                entry=pdf["start"],
                ties=_ties(),
            ).fit(disp=False)
        joint = likelihood_ratio_test(res, null, 2)
        rows.append({
            "model": mid,
            "exposure": exposure,
            "episode": "joint_2df",
            "cut": cut,
            "HR": float("nan"),
            "CI_low": float("nan"),
            "CI_high": float("nan"),
            "P": joint["P"],
            "LR_stat": joint["LR_stat"],
            "df": joint["df"],
            "ties": _ties(),
        })
        print(f"  piecewise {mid}: interaction P={inter['P']:.4g} joint P={joint['P']:.4g}")

    out = pd.DataFrame(rows)
    if len(out):
        COX_PIECEWISE_METRICS[dataset_label] = out
    return out


def run_cox_stability(
    clin: pd.DataFrame,
    time: np.ndarray,
    event: np.ndarray,
    fitted_bundle: dict[str, Any] | None = None,
    *,
    dataset_label: str = "all",
) -> pd.DataFrame:
    """Bootstrap percentile CI + leave-one-out HR range for one model term."""
    COX_STABILITY_METRICS.pop(dataset_label, None)
    if not bool(getattr(cfg, "DO_COX_STABILITY", False)):
        return pd.DataFrame()
    mid = str(getattr(cfg, "COX_STABILITY_MODEL", "") or "").strip()
    term = str(getattr(cfg, "COX_STABILITY_TERM", "") or "").strip()
    n_boot = int(getattr(cfg, "COX_BOOTSTRAP_N", 1000) or 1000)
    specs = {str(s.get("id")): s for s in (getattr(cfg, "COX_MODELS", None) or []) if isinstance(s, dict)}
    if mid not in specs:
        print(f"  ⚠ COX_STABILITY_MODEL {mid!r} not in COX_MODELS — skip")
        return pd.DataFrame()
    spec = specs[mid]
    terms = [str(x).strip() for x in (spec.get("terms") or []) if str(x).strip()]
    base_ref = dict(getattr(cfg, "COX_FACTOR_REF", None) or {})
    ref = dict(base_ref)
    ref.update({str(k): str(v) for k, v in (spec.get("ref") or {}).items()})
    frame = clin.reset_index(drop=True)
    t = np.asarray(time, dtype=float)
    e = np.asarray(event, dtype=float)
    X, names = _design_matrix(frame, terms, ref)
    if not term:
        # default first non-ref geometry-like term
        term = names[0] if names else ""
    if term not in names and term not in X.columns:
        # allow short name match
        hits = [n for n in names if term in n]
        if len(hits) == 1:
            term = hits[0]
        else:
            print(f"  ⚠ COX_STABILITY_TERM {term!r} not in design {names} — skip")
            return pd.DataFrame()

    ok = np.isfinite(t) & (t >= 0) & np.isfinite(e) & np.isfinite(X.to_numpy(dtype=float)).all(axis=1)
    idx = np.where(ok)[0]
    Xo = X.loc[ok].reset_index(drop=True)
    to = t[ok]
    eo = e[ok]
    n = len(idx)
    rng = np.random.RandomState(int(getattr(cfg, "SEED", 66666) or 66666))
    boots = []
    for _ in range(n_boot):
        b = rng.randint(0, n, n)
        try:
            res, _, _ = fit_cox_model(to[b], eo[b], Xo.iloc[b].reset_index(drop=True))
            names = _param_names(res)
            params = np.asarray(res.params, dtype=float).ravel()
            key = term if term in names else next((k for k in names if term in str(k)), None)
            if key is None:
                continue
            boots.append(float(np.exp(params[names.index(key)])))
        except Exception:
            continue
    loo = []
    for i in range(n):
        keep = np.ones(n, dtype=bool)
        keep[i] = False
        try:
            res, _, _ = fit_cox_model(to[keep], eo[keep], Xo.loc[keep].reset_index(drop=True))
            names = _param_names(res)
            params = np.asarray(res.params, dtype=float).ravel()
            key = term if term in names else next((k for k in names if term in str(k)), None)
            if key is None:
                continue
            loo.append(float(np.exp(params[names.index(key)])))
        except Exception:
            continue
    out = pd.DataFrame([{
        "model": mid,
        "term": term,
        "bootstrap_n_ok": len(boots),
        "bootstrap_p2.5": float(np.percentile(boots, 2.5)) if boots else float("nan"),
        "bootstrap_p97.5": float(np.percentile(boots, 97.5)) if boots else float("nan"),
        "loo_n_ok": len(loo),
        "loo_min": float(np.min(loo)) if loo else float("nan"),
        "loo_max": float(np.max(loo)) if loo else float("nan"),
    }])
    COX_STABILITY_METRICS[dataset_label] = out
    print(f"  Cox stability {mid}/{term}: boot={len(boots)} loo={len(loo)}")
    return out
