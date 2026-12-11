"""Group-level inference rules for this chain.

Voxel inference: uncorrected voxel p<0.001 to form clusters, then cluster-level
FWE p<0.05.  Permutation is preferred when the sample allows it; parametric
random-field theory is the explicit fallback.  A minimum cluster extent is an
additional filter, never a substitute for FWE.

Table inference: independent two-sample t tests, Benjamini-Hochberg FDR within
each table (seeds, networks, graph metrics are adjusted separately), q=0.05,
with Cohen's d reported.
"""

from __future__ import annotations

from typing import Iterable, Mapping, Sequence

import numpy as np
import pandas as pd
from scipy import stats

from .config import TableInferenceConfig, VoxelInferenceConfig


def bh_fdr(p_values: Iterable[float]) -> np.ndarray:
    """Benjamini-Hochberg adjusted p values (reuses the repo statistics helper)."""
    from modules.stats.assoc import bh_fdr as _bh

    values = np.asarray([float(v) for v in p_values], dtype=float)
    if values.size == 0:
        return values
    return np.asarray(_bh(values), dtype=float)


def cohen_d_two_sample(a: np.ndarray, b: np.ndarray) -> float:
    """Cohen's d with the pooled standard deviation."""
    x = np.asarray(a, dtype=float)
    y = np.asarray(b, dtype=float)
    x = x[np.isfinite(x)]
    y = y[np.isfinite(y)]
    if x.size < 2 or y.size < 2:
        return float("nan")
    pooled_var = ((x.size - 1) * x.var(ddof=1) + (y.size - 1) * y.var(ddof=1)) / (x.size + y.size - 2)
    if pooled_var <= 0:
        return float("nan")
    return float((x.mean() - y.mean()) / np.sqrt(pooled_var))


def two_sample_table(
    frame: pd.DataFrame,
    value_cols: str | Sequence[str],
    group_col: str,
    group_a: str,
    group_b: str,
    *,
    equal_var: bool = True,
) -> pd.DataFrame:
    """One row per value column: means, t, p, Cohen's d."""
    columns = [value_cols] if isinstance(value_cols, str) else list(value_cols)
    for column in [*columns, group_col]:
        if column not in frame.columns:
            raise KeyError(f"column not found: {column}")
    subset = frame[[*columns, group_col]].dropna()
    a_mask = subset[group_col] == group_a
    b_mask = subset[group_col] == group_b
    if not a_mask.any() or not b_mask.any():
        raise ValueError(f"both groups must be present: {group_a!r}, {group_b!r}")
    rows = []
    for column in columns:
        a = subset.loc[a_mask, column].to_numpy(dtype=float)
        b = subset.loc[b_mask, column].to_numpy(dtype=float)
        result = stats.ttest_ind(a, b, equal_var=equal_var, nan_policy="omit")
        rows.append(
            {
                "metric": column,
                "n_a": int(a.size),
                "n_b": int(b.size),
                "mean_a": float(np.mean(a)),
                "mean_b": float(np.mean(b)),
                "t": float(result.statistic),
                "p": float(result.pvalue),
                "cohen_d": cohen_d_two_sample(a, b),
            }
        )
    return pd.DataFrame(rows)


def apply_fdr(table: pd.DataFrame, *, p_col: str = "p", q_col: str = "q") -> pd.DataFrame:
    """Add a BH q column to one table; never merge families."""
    if p_col not in table.columns:
        raise KeyError(f"p column not found: {p_col}")
    out = table.copy()
    out[q_col] = bh_fdr(out[p_col].to_numpy(dtype=float))
    return out


def apply_fdr_per_table(
    tables: Mapping[str, pd.DataFrame],
    *,
    p_col: str = "p",
) -> dict[str, pd.DataFrame]:
    """Apply BH separately to each named family (seed, network, graph)."""
    return {name: apply_fdr(table, p_col=p_col) for name, table in tables.items()}


def significant_rows(table: pd.DataFrame, *, q: float = 0.05, q_col: str = "q") -> pd.DataFrame:
    if q_col not in table.columns:
        raise KeyError(f"q column not found: {q_col}")
    return table.loc[table[q_col] < q].sort_values(q_col)


def voxel_inference_label(cfg: VoxelInferenceConfig) -> str:
    errors = cfg.validate()
    if errors:
        raise ValueError("; ".join(errors))
    return cfg.label


def table_inference_label(cfg: TableInferenceConfig) -> str:
    errors = cfg.validate()
    if errors:
        raise ValueError("; ".join(errors))
    return (
        f"independent two-sample t test; Benjamini-Hochberg FDR per table, q={cfg.q:g}; "
        "Cohen's d reported"
    )


def describe_inference(voxel: VoxelInferenceConfig, table: TableInferenceConfig) -> dict[str, str]:
    return {
        "voxel": voxel_inference_label(voxel),
        "table": table_inference_label(table),
    }
