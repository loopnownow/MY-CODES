"""Packaging contract: pyproject is the dependency SSOT; wheels omit tests (A4/A6)."""
from __future__ import annotations

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11
    import tomli as tomllib  # type: ignore
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _pyproject() -> dict:
    return tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def test_setuptools_excludes_modules_tests():
    exclude = _pyproject()["tool"]["setuptools"]["packages"]["find"]["exclude"]
    assert any(item.startswith("modules.tests") for item in exclude), exclude


def test_pywin32_is_windows_only_office_extra():
    office = _pyproject()["project"]["optional-dependencies"]["office"]
    joined = "\n".join(office)
    assert "pywin32" in joined
    assert 'sys_platform == "win32"' in joined


def test_test_extra_includes_dev_and_optional_analysis_sets():
    test_extra = _pyproject()["project"]["optional-dependencies"]["test"]
    blob = " ".join(test_extra)
    for name in ("dev", "swap-stats", "swap-refs", "partial"):
        assert name in blob, name
