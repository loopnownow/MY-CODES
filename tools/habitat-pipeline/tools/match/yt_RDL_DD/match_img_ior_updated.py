# -*- coding: utf-8 -*-
"""yt_RDL_DD 的影像↔ROI 配对（薄壳）。

实现在 `_Codes\tools\match\_shared\shape_d.py`；配置读工程 `settings.ini` 的 `MATCH_CONFIG`。
用法：python match_img_ior_updated.py --project yt_RDL_DD [--dry-run] [--output-dir ...]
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
_SHARED = os.path.join(_CORE, "tools", "match", "_shared")
for _p in (_SHARED, _CORE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from shape_d import main  # noqa: E402

if __name__ == "__main__":
    main()
