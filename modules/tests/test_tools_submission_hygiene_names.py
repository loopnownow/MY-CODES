"""tools/checks/check_submission_hygiene.py: upload file name check."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "checks"))

import check_submission_hygiene as hygiene  # noqa: E402


def test_clean_names_have_no_issues() -> None:
    assert hygiene.filename_issues("Figure1.tif") == []
    assert hygiene.filename_issues("Manuscript_x_clean.docx") == []


def test_suspicious_names_are_reported() -> None:
    assert "space before extension" in hygiene.filename_issues("Figure 1 .tif")
    assert "repeated whitespace" in hygiene.filename_issues("Figure  1.tif")
    assert "non-ASCII characters" in hygiene.filename_issues("图1.tif")
    assert "temporary or duplicate suffix" in hygiene.filename_issues("Figure1(1).tif")
    assert "leading or trailing whitespace" in hygiene.filename_issues(" Figure1.tif")
