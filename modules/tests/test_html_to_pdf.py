# -*- coding: utf-8 -*-
"""Minimal coverage for Results HTML → PDF helper (t2937u / AIT-184 delivery)."""
from __future__ import annotations

from pathlib import Path
from unittest import mock

import modules.utils.html_to_pdf as html_to_pdf


def test_results_pdf_path_sibling(tmp_path: Path):
    html = tmp_path / "ResultsDemo.html"
    assert html_to_pdf.results_pdf_path(html) == tmp_path / "ResultsDemo.pdf"
    pairwise = tmp_path / "Pos_vs_Neg-results.html"
    assert html_to_pdf.results_pdf_path(pairwise) == tmp_path / "Pos_vs_Neg-results.pdf"


def test_write_results_pdf_soft_fail_without_browser(tmp_path: Path, monkeypatch):
    html = tmp_path / "ResultsDemo.html"
    html.write_text("<html><body><h1>demo</h1></body></html>", encoding="utf-8")
    monkeypatch.setattr(html_to_pdf, "find_headless_browser", lambda: None)
    assert html_to_pdf.write_results_pdf(html) is False
    assert not (tmp_path / "ResultsDemo.pdf").exists()


def test_write_results_pdf_soft_fail_missing_html(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(html_to_pdf, "find_headless_browser", lambda: r"C:\\missing\\chrome.exe")
    assert html_to_pdf.write_results_pdf(tmp_path / "nope.html") is False


def test_write_results_pdf_dry_run_skips(tmp_path: Path, monkeypatch):
    html = tmp_path / "ResultsDemo.html"
    html.write_text("<html><body>x</body></html>", encoding="utf-8")
    monkeypatch.setattr(
        "modules.utils.dry_run.skip_write",
        lambda path, what="": True,
    )
    with mock.patch.object(html_to_pdf, "find_headless_browser") as find:
        assert html_to_pdf.write_results_pdf(html) is False
        find.assert_not_called()
