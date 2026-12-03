"""Make ``modules`` importable when an entry point is run from its own folder."""

from __future__ import annotations

import sys
from pathlib import Path


def repo_root(start: str | Path | None = None) -> Path:
    here = Path(start).resolve() if start is not None else Path(__file__).resolve()
    for parent in (here, *here.parents):
        if (parent / "modules" / "__init__.py").is_file():
            return parent
    raise RuntimeError("cannot locate the repository root (modules/__init__.py not found)")


def ensure_repo_root() -> Path:
    root = repo_root()
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    return root
