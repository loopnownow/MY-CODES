"""tools/manuscript-qc/check_citation_coverage.py: deterministic coverage/quota checks.

All fixtures are generated inside tmp_path; no project manuscript or external
data is read. Covers the pass case, Introduction below minimum, Discussion
with zero new refs, Introduction-cited refs not counted as Discussion-new,
docx accepted view (w:ins counted, w:del excluded, tables ignored), Markdown
# headings, the Discussion paragraph warning (does not fail), CLI threshold
overrides, and usage errors.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "manuscript-qc" / "check_citation_coverage.py"

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" '
    'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.'
    'document.main+xml"/>'
    '</Types>'
)
ROOT_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
    'officeDocument" Target="word/document.xml"/>'
    '</Relationships>'
)


def _run(manuscript: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "--manuscript", str(manuscript), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        env=env,
    )


def _payload(result: subprocess.CompletedProcess[str]) -> dict:
    return json.loads(result.stdout)


def _codes(payload: dict) -> set[str]:
    return {finding["code"] for finding in payload["findings"]}


def _single_refs(start: int, end: int) -> str:
    return " ".join(f"[{number}]" for number in range(start, end + 1))


def _mixed_refs(start: int, groups: int = 10) -> str:
    """20 refs in 10 markers: alternating [n,m] and [n-m] pairs."""
    parts = []
    for index in range(groups):
        first = start + 2 * index
        second = first + 1
        parts.append(f"[{first},{second}]" if index % 2 == 0 else f"[{first}-{second}]")
    return " ".join(parts)


def _write_md(tmp_path: Path, text: str, name: str = "manuscript.md") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _pass_md() -> str:
    return f"""# 1. Introduction

The first paragraph cites the background literature {_mixed_refs(1)}.

The second paragraph has no citation, which is allowed in this checker.

# 2. METHODS

Methods text must not be counted [{500}].

# 3. Results

Results text must not be counted [{501}].

# 4. Discussion

This first Discussion paragraph is exempt from citation coverage.

The second paragraph cites new literature {_mixed_refs(21)}.

| Column | Value |
|---|---|
| table cell | [{900}] |

# 5. Conclusion

Conclusion text must not be counted [{502}].

# References

1. Author A. Title. Journal. 2020. [{901}]
"""


def test_md_pass_with_ranges_lists_tables_and_references_ignored(tmp_path):
    path = _write_md(tmp_path, _pass_md())
    result = _run(path, "--json")
    assert result.returncode == 0, result.stderr + result.stdout
    payload = _payload(result)

    assert payload["detector"] == "check_citation_coverage"
    assert payload["format"] == "md"
    assert payload["thresholds"] == {
        "intro_min": 20,
        "intro_max": 25,
        "discussion_new_min": 20,
        "discussion_new_max": 25,
    }
    assert payload["introduction"]["unique_refs"] == 20
    assert payload["introduction"]["citation_markers"] == 10
    assert payload["introduction"]["citation_occurrences"] == 20
    assert payload["introduction"]["ref_numbers"] == list(range(1, 21))
    assert payload["introduction"]["paragraph_count"] == 2
    assert payload["discussion"]["unique_refs"] == 20
    assert payload["discussion"]["citation_markers"] == 10
    assert payload["discussion"]["citation_occurrences"] == 20
    assert payload["discussion"]["ref_numbers"] == list(range(21, 41))
    assert payload["discussion"]["paragraph_count"] == 2
    assert payload["discussion_new_refs"] == list(range(21, 41))
    assert payload["discussion_new_ref_count"] == 20
    assert payload["findings"] == []
    assert payload["warnings"] == []
    assert payload["status"] == "pass"


def test_md_introduction_below_min_fails(tmp_path):
    text = f"""# Introduction

{_single_refs(1, 19)}

# Methods

Methods text.

# Discussion

First paragraph.

Second paragraph cites {_mixed_refs(21)}.
"""
    path = _write_md(tmp_path, text)
    result = _run(path, "--json")
    assert result.returncode == 1, result.stderr + result.stdout
    payload = _payload(result)
    assert _codes(payload) == {"intro_refs_below_min"}
    finding = payload["findings"][0]
    assert finding["actual"] == 19
    assert finding["threshold"] == 20
    assert payload["introduction"]["unique_refs"] == 19
    assert payload["discussion_new_ref_count"] == 20
    assert payload["status"] == "fail"


def test_discussion_new_refs_zero_is_specific_finding(tmp_path):
    text = f"""# 1. Introduction

Background {_single_refs(1, 20)}.

# 2. METHODS

Methods text.

# 3. Results

Results text.

# 4. Discussion

First paragraph.

The Discussion only re-cites Introduction references {_single_refs(1, 20)}.

# 5. Conclusion

Conclusion text.
"""
    path = _write_md(tmp_path, text)
    result = _run(path, "--json")
    assert result.returncode == 1, result.stderr + result.stdout
    payload = _payload(result)
    assert _codes(payload) == {
        "discussion_new_refs_below_min",
        "discussion_new_refs_zero",
    }
    assert payload["discussion_new_refs"] == []
    assert payload["discussion_new_ref_count"] == 0
    assert payload["discussion"]["unique_refs"] == 20
    assert payload["status"] == "fail"


def test_introduction_refs_are_not_counted_as_discussion_new(tmp_path):
    text = f"""# 1. Introduction

Background {_single_refs(1, 20)}.

# 4. Discussion

First paragraph.

Discussion re-cites {_single_refs(1, 15)} and adds only {_single_refs(21, 25)}.
"""
    path = _write_md(tmp_path, text)
    result = _run(path, "--json")
    assert result.returncode == 1, result.stderr + result.stdout
    payload = _payload(result)
    assert payload["discussion"]["unique_refs"] == 20
    assert payload["discussion_new_refs"] == [21, 22, 23, 24, 25]
    assert payload["discussion_new_ref_count"] == 5
    assert _codes(payload) == {"discussion_new_refs_below_min"}
    assert "discussion_new_refs_zero" not in _codes(payload)


def test_discussion_paragraph_after_first_without_citation_is_warning_only(tmp_path):
    text = f"""# 1. Introduction

Background {_single_refs(1, 20)}.

# 4. Discussion

First paragraph is exempt.

Second paragraph cites {_single_refs(21, 30)}.

Third paragraph has no citation at all.

Fourth paragraph cites {_single_refs(31, 40)}.
"""
    path = _write_md(tmp_path, text)
    result = _run(path, "--json")
    assert result.returncode == 0, result.stderr + result.stdout
    payload = _payload(result)
    assert payload["findings"] == []
    assert payload["discussion_new_ref_count"] == 20
    assert payload["discussion"]["paragraph_count"] == 4
    assert payload["warnings"] == [{
        "code": "discussion_paragraph_without_citation",
        "severity": "warning",
        "paragraph_index": 3,
        "snippet": "Third paragraph has no citation at all.",
        "message": "Discussion paragraph 3 contains no citation.",
    }]


def test_cli_threshold_overrides_change_verdict(tmp_path):
    path = _write_md(tmp_path, _pass_md())

    above = _run(path, "--json", "--intro-min", "10", "--intro-max", "19")
    assert above.returncode == 1
    assert _codes(_payload(above)) == {"intro_refs_above_max"}
    assert _payload(above)["thresholds"]["intro_max"] == 19

    disc_over = _run(
        path, "--json", "--discussion-new-min", "10", "--discussion-new-max", "19"
    )
    assert disc_over.returncode == 1
    assert _codes(_payload(disc_over)) == {"discussion_new_refs_above_max"}
    assert _payload(disc_over)["thresholds"]["discussion_new_max"] == 19


def test_default_output_is_short_human_text(tmp_path):
    path = _write_md(tmp_path, _pass_md())
    result = _run(path)
    assert result.returncode == 0, result.stderr + result.stdout
    assert result.stdout.startswith("check_citation_coverage:")
    assert "Introduction: 20 unique refs" in result.stdout
    assert "Discussion: 20 unique refs; 20 new refs" in result.stdout
    assert "Findings: none" in result.stdout


def test_missing_file_is_usage_error(tmp_path):
    result = _run(tmp_path / "missing.md", "--json")
    assert result.returncode == 2
    assert "usage error" in result.stderr
    assert result.stdout == ""


# -- DOCX fixtures ---------------------------------------------------------
def _r(text: str) -> str:
    return f'<w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r>'


def _p(inner: str) -> str:
    return f"<w:p>{inner}</w:p>"


def _text_p(text: str) -> str:
    return _p(_r(text))


def _ins(inner: str, ident: str) -> str:
    return (
        f'<w:ins w:id="{ident}" w:author="Aitee" '
        'w:date="2026-01-01T00:00:00Z">'
        f"{inner}</w:ins>"
    )


def _del_with_t(inner: str, ident: str) -> str:
    return (
        f'<w:del w:id="{ident}" w:author="Aitee" '
        'w:date="2026-01-01T00:00:00Z">'
        f"{inner}</w:del>"
    )


def _del_with_deltext(text: str, ident: str) -> str:
    return (
        f'<w:del w:id="{ident}" w:author="Aitee" '
        'w:date="2026-01-01T00:00:00Z">'
        f"<w:r><w:delText>{escape(text)}</w:delText></w:r></w:del>"
    )


def _table(text: str) -> str:
    return f"<w:tbl><w:tr><w:tc>{_text_p(text)}</w:tc></w:tr></w:tbl>"


def _write_docx(path: Path, body_xml: str) -> None:
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}"><w:body>{body_xml}'
        "<w:sectPr/></w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", CONTENT_TYPES)
        archive.writestr("_rels/.rels", ROOT_RELS)
        archive.writestr("word/document.xml", document)


def _accepted_view_docx(tmp_path: Path) -> Path:
    intro_p1 = _text_p(f"Background literature {_single_refs(1, 19)}.")
    intro_p2 = _p(
        _r("An added citation ")
        + _ins(_r("[20]"), "1")
        + _del_with_t(_r("[98]"), "2")
        + _del_with_deltext("[99]", "3")
        + _r(" closes the Introduction.")
    )
    discussion_p1 = _text_p("The main findings are summarised here without citations.")
    discussion_p2 = _p(
        _r("New literature ")
        + _r(_single_refs(21, 39))
        + _ins(_r("[40]"), "4")
        + _del_with_t(_r("[97]"), "5")
        + _r(" and an old reference [1].")
    )
    body = "".join([
        _text_p("Manuscript title"),
        _text_p("1. Introduction"),
        intro_p1,
        intro_p2,
        _table("Introduction table citation [776]"),
        _text_p("2. Methods"),
        _text_p("Methods text cites [500]."),
        _table("Methods table citation [777]"),
        _text_p("3. Results"),
        _text_p("Results text cites [501]."),
        _text_p("4. Discussion"),
        discussion_p1,
        discussion_p2,
        _table("Discussion table citation [778]"),
        _text_p("5. Conclusion"),
        _text_p("Conclusion text cites [502]."),
        _text_p("References"),
        _text_p("1. Author A. Title. Journal. 2020. [901]"),
    ])
    path = tmp_path / "manuscript.docx"
    _write_docx(path, body)
    return path


def test_docx_accepted_view_counts_w_ins_and_excludes_w_del_and_tables(tmp_path):
    path = _accepted_view_docx(tmp_path)
    result = _run(path, "--json")
    assert result.returncode == 0, result.stderr + result.stdout
    payload = _payload(result)
    assert payload["format"] == "docx"

    assert payload["introduction"]["unique_refs"] == 20
    assert payload["introduction"]["ref_numbers"] == list(range(1, 21))
    assert payload["introduction"]["paragraph_count"] == 2

    assert payload["discussion"]["unique_refs"] == 21
    assert payload["discussion"]["ref_numbers"] == [1, *range(21, 41)]
    assert payload["discussion_new_refs"] == list(range(21, 41))
    assert payload["discussion_new_ref_count"] == 20
    assert payload["discussion"]["paragraph_count"] == 2

    # w:del runs (both w:t and w:delText), tables, other sections and reference
    # entries must not leak into the counted lists.
    for excluded in (97, 98, 99, 500, 501, 502, 776, 777, 778, 901):
        assert excluded not in payload["introduction"]["ref_numbers"]
        assert excluded not in payload["discussion"]["ref_numbers"]
    assert payload["findings"] == []
    assert payload["warnings"] == []
