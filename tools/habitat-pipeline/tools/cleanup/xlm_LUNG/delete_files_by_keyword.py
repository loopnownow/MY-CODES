# -*- coding: utf-8 -*-
"""xlm_LUNG 的 checkpoints 清理（薄壳）。

实现在 `_Codes\\tools\\cleanup\\_shared\\cleanup_core.py`；
配置读工程 `settings.ini` 的 [tools] 段（CLEANUP_TARGET_DIR / CLEANUP_ERR_CSV / CLEANUP_KEYWORDS）。
用法：python delete_files_by_keyword.py --project xlm_LUNG [--execute]
"""
from __future__ import annotations
from pathlib import Path

_HABITAT_CORE_ROOT = next(
    (_parent for _parent in Path(__file__).resolve().parents
     if (_parent / "habitat_core").is_dir()),
    None,
)
if _HABITAT_CORE_ROOT is None:
    raise RuntimeError("habitat_core root not found; set HABITAT_CORE_ROOT")


import os
import sys

_CORE = os.environ.get("HABITAT_CORE_ROOT") or str(_HABITAT_CORE_ROOT)
_SHARED = os.path.join(_CORE, "tools", "cleanup", "_shared")
for _p in (_SHARED, _CORE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from cleanup_core import main  # noqa: E402

if __name__ == "__main__":
    main()
