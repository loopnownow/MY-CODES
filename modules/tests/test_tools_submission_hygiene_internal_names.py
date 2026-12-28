"""tools/checks/check_submission_hygiene.py: manuscript internal-name check."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "checks"))

import check_submission_hygiene as hygiene  # noqa: E402


def test_clean_text_has_no_internal_names() -> None:
    text = (
        "The external data set was used for training. The internal data set was used for testing. "
        "We assessed the CD4/CD8 ratio and the TH_EM percentage."
    )
    assert hygiene.scan_internal_names(text, "p1") == []


def test_internal_dataset_codes_are_reported() -> None:
    hits = hygiene.scan_internal_names("We trained on ePIC and tested on iPIC.", "p1")
    assert {hit["match"] for hit in hits} == {"ePIC", "iPIC"}
    assert all(hit["term"] == "internal dataset code" for hit in hits)


def test_paths_extensions_and_internal_tokens_are_reported() -> None:
    text = r"See ref\Figures\Figure1.tif and Manuscript_x_V1_clean.docx and C:\Users\x\data.xlsx."
    hits = hygiene.scan_internal_names(text, "p1")
    labels = {hit["term"] for hit in hits}
    assert "local file path" in labels
    assert "file extension" in labels
    assert "internal version/clean token" in labels


def test_extra_internal_terms_are_optional_and_case_sensitive() -> None:
    assert hygiene.scan_internal_names("The epic approach", "p1") == []
    hits = hygiene.scan_internal_names("We used ePIC2 cohort.", "p1", ["ePIC2"])
    assert any(hit["match"] == "ePIC2" for hit in hits)


def test_file_pass_rejects_internal_names() -> None:
    res = {
        "errors": [],
        "wording": [],
        "comments": {"count": 0},
        "revisions": {},
        "ai_residue": [],
        "internal_names": [{"term": "internal dataset code", "match": "ePIC"}],
    }
    assert hygiene.file_pass("docx", res) is False
