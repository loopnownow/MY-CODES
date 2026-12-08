# -*- coding: utf-8 -*-
"""HTML → PDF for formal Results pages (batch / agents delivery).

Preferred backend: Chrome/Edge headless `--print-to-pdf`. Failure must never
block the HTML write path — callers treat a False return as a soft warning.
Figure modules that already emit `.pdf` via matplotlib stay untouched.
"""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

_LOG = logging.getLogger(__name__)


def _browser_candidates() -> tuple[str, ...]:
    """Windows install paths + PATH names; kept off module-level for path policy."""
    # Program Files defaults are local fallbacks; RESULTS_PDF_BROWSER overrides.
    return (
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        "google-chrome",
        "google-chrome-stable",
        "chromium",
        "chromium-browser",
        "msedge",
        "chrome",
    )


def find_headless_browser() -> str | None:
    """Return an absolute path or PATH name for a Chromium-family browser, else None."""
    env = (os.environ.get("RESULTS_PDF_BROWSER") or "").strip()
    if env:
        return env
    for cand in _browser_candidates():
        if os.path.sep in cand or (os.path.altsep and os.path.altsep in cand):
            if os.path.isfile(cand):
                return cand
        else:
            found = shutil.which(cand)
            if found:
                return found
    return None


def results_pdf_path(html_path: str | os.PathLike[str]) -> Path:
    """Same directory / stem as the Results HTML, with `.pdf` suffix."""
    p = Path(html_path)
    return p.with_suffix(".pdf")


def write_results_pdf(html_path: str | os.PathLike[str], *, timeout_s: float = 120.0) -> bool:
    """Write a sibling `.pdf` for a formal Results HTML page.

    Respects `modules.utils.dry_run.skip_write`. On missing browser / converter
    failure, logs a warning and returns False without raising.
    """
    html = Path(html_path)
    pdf = results_pdf_path(html)
    try:
        from modules.utils import dry_run as _dry_write

        if _dry_write.skip_write(str(pdf), what="results pdf"):
            return False
    except Exception:
        pass

    if not html.is_file():
        _LOG.warning("results pdf skipped: HTML missing: %s", html)
        print(f"  ⚠ results pdf skipped: HTML missing ({html.name})")
        return False

    browser = find_headless_browser()
    if not browser:
        msg = "results pdf skipped: no Chrome/Edge headless browser found"
        _LOG.warning(msg)
        print(f"  ⚠ {msg}")
        return False

    # Chrome --print-to-pdf needs a file:// URL; use absolute resolved path.
    html_uri = html.resolve().as_uri()
    # Write to a temp file then replace, so a partial PDF is not left behind.
    tmp_dir = tempfile.mkdtemp(prefix="results-pdf-")
    tmp_pdf = Path(tmp_dir) / pdf.name
    try:
        cmd = [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-pdf-header-footer",
            f"--print-to-pdf={tmp_pdf}",
            html_uri,
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        if proc.returncode != 0 or not tmp_pdf.is_file() or tmp_pdf.stat().st_size < 64:
            err = (proc.stderr or proc.stdout or "").strip()[:400]
            msg = f"results pdf failed for {html.name}: rc={proc.returncode} {err}"
            _LOG.warning(msg)
            print(f"  ⚠ {msg}")
            return False
        pdf.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(tmp_pdf), str(pdf))
        print(f"  {pdf.name} ({pdf.stat().st_size} bytes)")
        return True
    except Exception as exc:
        msg = f"results pdf failed for {html.name}: {exc}"
        _LOG.warning(msg)
        print(f"  ⚠ {msg}")
        return False
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
