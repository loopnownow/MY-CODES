"""Data standard v1 ``meta`` sheet reader and outcome gate.

The v1 ``meta`` sheet is one long table with a header row:

    scope | name | value | cluster | full_name | dtype | unit_si | unit_old |
    conversion_factor | conversion_offset | conversion_source | enum_values |
    decimals | plausible_low | plausible_high | role | outcome_candidate |
    derivation | reader | source | note

``scope=workbook`` rows describe workbook-level keys (``name`` -> ``value``);
``scope=column`` rows describe one standard column per row.

Historical workbooks may have an unrelated ``meta`` sheet (for example an old
key/value run-statistics sheet). Such a sheet is not v1 meta and this reader
returns ``None`` for it. Only a header carrying ``scope``, ``name`` and
``outcome_candidate`` (case/whitespace tolerant) is treated as v1 meta.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable, Optional

import pandas as pd

META_SHEET_NAME = "meta"
REQUIRED_HEADERS = ("scope", "name", "outcome_candidate")

# Header order in the v1 layout. Also the set of keys a column record can hold.
META_FIELDS = (
    "scope",
    "name",
    "value",
    "cluster",
    "full_name",
    "dtype",
    "unit_si",
    "unit_old",
    "conversion_factor",
    "conversion_offset",
    "conversion_source",
    "enum_values",
    "decimals",
    "plausible_low",
    "plausible_high",
    "role",
    "outcome_candidate",
    "derivation",
    "reader",
    "source",
    "note",
)


def _norm_header(name: Any) -> str:
    """Header cell -> canonical key (case/whitespace tolerant)."""
    s = str(name).replace("\ufeff", "").strip().lower()
    return re.sub(r"\s+", "_", s)


def _norm_sheet_name(name: Any) -> str:
    return str(name).strip().lower()


def _is_missing(v: Any) -> bool:
    if v is None:
        return True
    try:
        if bool(pd.isna(v)):
            return True
    except (TypeError, ValueError):
        pass
    if isinstance(v, str) and not v.strip():
        return True
    return False


def _clean(v: Any) -> Any:
    """Cell -> value; pandas NaN / blank -> None; strings stripped."""
    if _is_missing(v):
        return None
    if isinstance(v, str):
        return v.strip()
    return v


def _parse_bool(v: Any) -> Optional[bool]:
    """Case-insensitive true/false; anything else is unset (None)."""
    if _is_missing(v):
        return None
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s == "true":
        return True
    if s == "false":
        return False
    return None


def _meta_sheet_frame(path: Path) -> Optional[pd.DataFrame]:
    """Read the ``meta`` sheet (case-insensitive name) or return None."""
    suffix = path.suffix.lower()
    if suffix in (".xlsx", ".xlsm"):
        try:
            from modules.utils.xlsx_sheet import read_sheet, workbook_info

            names = [str(s.get("name") or "") for s in workbook_info(path)]
        except Exception:
            names = None
        if names is not None:
            hit = next(
                (n for n in names if _norm_sheet_name(n) == META_SHEET_NAME), None
            )
            if hit is None:
                return None
            try:
                return read_sheet(path, hit)
            except Exception:
                pass  # fall through to pandas (e.g. unusual XML)
    xl = pd.ExcelFile(path)
    try:
        names = [str(s) for s in xl.sheet_names]
        hit = next(
            (n for n in names if _norm_sheet_name(n) == META_SHEET_NAME), None
        )
        if hit is None:
            return None
        return pd.read_excel(xl, sheet_name=hit)
    finally:
        xl.close()


def read_meta_workbook(path: Any) -> Optional[dict]:
    """Read v1 ``meta`` from a workbook.

    Returns ``{"path": str, "workbook": {key: value}, "columns": {name: record}}``
    when the workbook has a v1 ``meta`` sheet, else ``None`` (missing sheet,
    legacy/unrelated meta, or a header lacking ``scope``/``name``/``outcome_candidate``).

    ``scope=workbook`` rows fill ``workbook`` (name -> value); ``scope=column``
    rows fill ``columns`` (name -> record). Pandas NaN cells become ``None``.
    ``outcome_candidate`` is parsed case-insensitively to ``True``/``False``;
    unparseable or missing values are ``None``.
    """
    if path is None or not str(path).strip():
        return None
    p = Path(str(path))
    if not p.is_file():
        return None
    df = _meta_sheet_frame(p)
    if df is None:
        return None

    rename: dict[Any, str] = {}
    for col in df.columns:
        key = _norm_header(col)
        if key and key not in rename.values():
            rename[col] = key
    if not all(h in rename.values() for h in REQUIRED_HEADERS):
        return None
    out = df.rename(columns=rename)

    workbook: dict[str, Any] = {}
    columns: dict[str, dict] = {}
    for _, row in out.iterrows():
        scope = _clean(row.get("scope"))
        name = _clean(row.get("name"))
        if not isinstance(scope, str) or not name:
            continue
        scope_key = scope.strip().lower()
        name = str(name)
        if scope_key == "workbook":
            workbook[name] = _clean(row.get("value"))
        elif scope_key == "column":
            record = {field: _clean(row.get(field)) for field in META_FIELDS}
            record["scope"] = "column"
            record["name"] = name
            record["outcome_candidate"] = _parse_bool(row.get("outcome_candidate"))
            columns[name] = record

    return {"path": str(p), "workbook": workbook, "columns": columns}


def validate_outcomes(
    meta: Optional[dict],
    outcome_cols: Optional[Iterable[Any]],
) -> list[str]:
    """List issues for selected outcomes that v1 meta does not mark.

    Every selected outcome column must exist as a ``scope=column`` row with
    ``outcome_candidate=true``. Returns an empty list when all pass (or when
    ``meta`` is None: legacy workbooks are exempt).
    """
    if not meta:
        return []
    columns = meta.get("columns") or {}
    issues: list[str] = []
    seen: set[str] = set()
    for raw in outcome_cols or []:
        name = str(raw or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        record = columns.get(name)
        if record is None:
            issues.append(
                f"outcome column {name!r} is selected in OUTCOME_COLS but has no "
                "scope=column row in meta"
            )
        elif record.get("outcome_candidate") is not True:
            issues.append(
                f"outcome column {name!r} is selected in OUTCOME_COLS but "
                "outcome_candidate is not true in meta"
            )
    return issues
