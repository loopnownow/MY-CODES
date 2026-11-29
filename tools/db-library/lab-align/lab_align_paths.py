# -*- coding: utf-8 -*-
"""Resolve lab-align input roots without hardcoding a machine path.

Overrides:
  DB5T_RAW / LAB_ALIGN_DB_ROOT   — `_DataBase` root (same meaning as db5t.paths.RAW)
  LAB_REF_RANGES / LAB_ALIGN_KB  — `_library/lab-ref-ranges` directory

If unset, reuse `db5t.paths.RAW` and derive the lab-ref-ranges seat as
`<raw-parent>/_Docs/_library/lab-ref-ranges`.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_LIB = _HERE.parent


def database_root() -> Path:
    env = os.environ.get("DB5T_RAW") or os.environ.get("LAB_ALIGN_DB_ROOT")
    if env:
        return Path(env)
    if str(_LIB) not in sys.path:
        sys.path.insert(0, str(_LIB))
    from db5t.paths import RAW

    return Path(RAW)


def lab_ref_ranges() -> Path:
    env = os.environ.get("LAB_REF_RANGES") or os.environ.get("LAB_ALIGN_KB")
    if env:
        return Path(env)
    return database_root().resolve().parent / "_Docs" / "_library" / "lab-ref-ranges"
