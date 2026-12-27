"""tools/checks/check_effect_size_wording.py: report-only OR/risk-language scan."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "checks" / "check_effect_size_wording.py"


def _run(path: Path) -> tuple[subprocess.CompletedProcess[str], dict]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), str(path), "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        env=env,
    )
    return proc, json.loads(proc.stdout)


def test_or_and_risk_language_marks_review_without_failing(tmp_path: Path) -> None:
    file = tmp_path / "candidate.md"
    file.write_text(
        "Logistic regression reported odds ratio (OR) for risk of high burden.\n",
        encoding="utf-8",
    )
    proc, data = _run(file)
    assert proc.returncode == 0
    assert data["report_only"] is True
    assert data["review_needed"] == ["candidate.md"]
    item = data["files"][0]
    assert item["status"] == "REVIEW"
    assert any(hit["term"] == "OR" for hit in item["or_hits"])
    assert any(hit["term"] == "risk of" for hit in item["risk_hits"])


def test_or_only_passes(tmp_path: Path) -> None:
    file = tmp_path / "or_only.md"
    file.write_text("The adjusted odds ratio was 1.20 (95% CI 1.01-1.42).\n", encoding="utf-8")
    proc, data = _run(file)
    assert proc.returncode == 0
    item = data["files"][0]
    assert item["status"] == "PASS"
    assert item["or_hits"]
    assert not item["risk_hits"]


def test_risk_only_passes(tmp_path: Path) -> None:
    file = tmp_path / "risk_only.md"
    file.write_text("Relative risk was 1.20 in the cohort.\n", encoding="utf-8")
    proc, data = _run(file)
    assert proc.returncode == 0
    item = data["files"][0]
    assert item["status"] == "PASS"
    assert not item["or_hits"]
    assert item["risk_hits"]
