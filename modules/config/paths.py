"""Lab path constants shared by the config layer.

Public-path policy (C1): the one documented drive-letter default lives here so
``modules.config`` does not import the console UI layer. Callers keep using the
env override first (``GROK_ROOT``); this is only the frozen fallback.
"""
from __future__ import annotations

from pathlib import Path

# Lab machine fallback; always prefer GROK_ROOT.
DEFAULT_GROK_ROOT = Path(r"D:\MyProjects")
