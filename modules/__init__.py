"""RAD 共享算法库（本目录即包）。

PYTHONPATH=<repo root> 后: python -m modules.pipeline
默认以本目录为唯一真源。若需 RAD_MODULES 或 settings.ini 的 MODULES_DIR
指向另一份拷贝，须同时设置 RAD_MODULES_ALLOW_OVERRIDE=1。
"""
from __future__ import annotations

import warnings
from pathlib import Path

__version__ = "4.3.4"

_HERE = Path(__file__).resolve().parent


def _override() -> Path | None:
    """Return a non-canonical modules dir when override is explicitly allowed."""
    from modules.provenance import resolve_active_modules

    _source, active, canonical = resolve_active_modules(_HERE)
    if canonical:
        return None
    return active


_ov = _override()
if _ov is not None and str(_ov) not in __path__:
    __path__.insert(0, str(_ov))

# C2: provenance enforce (warn, or block when RAD_MODULES_STRICT=1).
# Non-strict import soft-fail must not break package load; RuntimeError from
# RAD_MODULES_STRICT must propagate (N6). pipeline/report re-emit into run log/HTML.
try:
    from modules.provenance import collect as _prov_collect, enforce as _prov_enforce

    _prov_enforce(_prov_collect(_HERE, version=__version__, include_commit=False))
except RuntimeError:
    raise
except Exception as exc:
    warnings.warn(
        f"modules provenance initialization failed: {exc}",
        UserWarning,
        stacklevel=1,
    )

