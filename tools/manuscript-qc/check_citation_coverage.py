#!/usr/bin/env python3
"""Citation coverage and quota check for the Introduction and Discussion.

This is a deterministic citation-coverage check only. It counts numbered
in-text citation markers ([n], [n,m], [n-m], and mixed comma/range lists) in
the Introduction and Discussion and compares the unique reference numbers with
the Aitor-format quotas. Claim-support fit and reference verification remain
with 03 verify-refs / G-LIT; they are not checked here.

Input:
  *.docx  accepted / current view read directly from word/document.xml:
          text in w:ins is included, w:del / w:moveFrom is excluded, and
          tables are ignored. python-docx paragraph.text is not used.
  *.md    ATX headings (# ...); pipe tables and everything after the
          References heading are ignored.

Recognized section headings (numbering optional, case-insensitive):
  Introduction, Methods, Results, Discussion, Conclusion, References.

Quotas are soft-coded in DEFAULTS below and can be overridden on the CLI:
  Introduction 20-25 unique refs; Discussion 20-25 new unique refs, where a
  new ref is a Discussion reference number not cited in the Introduction.

Findings:
  intro_refs_below_min / intro_refs_above_max
  discussion_new_refs_below_min / discussion_new_refs_above_max
  discussion_new_refs_zero (also emitted when new refs = 0, in addition to
  discussion_new_refs_below_min when that threshold applies)

Warnings (do not change the exit code):
  discussion_paragraph_without_citation for every Discussion paragraph after
  the first that contains no valid citation marker.

Exit codes: 0 pass (warnings allowed), 1 quota finding(s), 2 usage or input /
section-structure error.

Usage:
  python check_citation_coverage.py --manuscript manuscript.docx
  python check_citation_coverage.py --manuscript manuscript.md --json
  python check_citation_coverage.py --manuscript manuscript.docx \
      --intro-min 20 --intro-max 25 --discussion-new-min 20 --discussion-new-max 25
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

DETECTOR_ID = "check_citation_coverage"

# -- CONFIG ---------------------------------------------------------------
DEFAULTS = {
    "intro_min": 20,
    "intro_max": 25,
    "discussion_new_min": 20,
    "discussion_new_max": 25,
}

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_W = f"{{{W_NS}}}"
REQUIRED_SECTIONS = ("introduction", "discussion")

SECTION_NAMES = {
    "introduction": "introduction",
    "methods": "methods",
    "materials and methods": "methods",
    "methods and materials": "methods",
    "patients and methods": "methods",
    "materials & methods": "methods",
    "methods & materials": "methods",
    "results": "results",
    "discussion": "discussion",
    "conclusion": "conclusion",
    "conclusions": "conclusion",
    "references": "references",
    "reference list": "references",
    "bibliography": "references",
}

# w:del / w:moveFrom are rejected text in the accepted view; drawings and
# nested tables are not manuscript body prose.
_EXCLUDED_INLINE = {
    "del", "moveFrom", "tbl", "drawing", "pict", "object", "txbxContent",
}
_EXCLUDED_WALK = {
    "tbl", "del", "moveFrom", "sectPr", "drawing", "pict", "object", "txbxContent",
}

ATX_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})[ \t]+(.*?)[ \t]*#*[ \t]*$")
TABLE_SEPARATOR_RE = re.compile(
    r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$"
)
_CITATION_RE = re.compile(
    r"\[(\s*\d+(?:\s*(?:,|;|-|[–—−])\s*\d+)*\s*)\]"
)
_RANGE_RE = re.compile(r"^\s*(\d+)\s*(?:-|[–—−])\s*(\d+)\s*$")
_PART_SPLIT_RE = re.compile(r"[,;]")


class InputError(Exception):
    """The manuscript cannot be evaluated (format, readability, or missing sections)."""


# -- SECTION HEADINGS -----------------------------------------------------
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _strip_md_inline(text: str) -> str:
    return text.replace("*", "").replace("_", "").replace("`", "")


def canonical_section(text: str) -> str | None:
    """Return the canonical section name for a heading/line, or None."""
    value = text.replace("\u00a0", " ").strip()
    value = re.sub(r"\s+", " ", value)
    value = _strip_md_inline(value)
    # Optional numbering: "1. Introduction", "1 Introduction", "1.1 Introduction",
    # "IV. Discussion". Text after the number must still equal a known section.
    value = re.sub(r"^\s*\d+(?:\.\d+)*\s*(?:[\.\):]\s*|\s+)", "", value)
    value = re.sub(r"^\s*[IVXLC]+\s*[\.\):]\s+", "", value, flags=re.IGNORECASE)
    value = value.strip().rstrip(".:： ").strip()
    return SECTION_NAMES.get(value.casefold())


# -- DOCX: accepted view, tables ignored -----------------------------------
def _paragraph_text(paragraph: ET.Element) -> str:
    """Accepted-view text of one paragraph: include w:ins, exclude w:del."""
    parts: list[str] = []

    def visit(node: ET.Element) -> None:
        for child in node:
            if not isinstance(child.tag, str):
                continue
            name = _local(child.tag)
            if name in _EXCLUDED_INLINE:
                continue
            if child.tag == _W + "t":
                parts.append(child.text or "")
            elif child.tag == _W + "tab":
                parts.append("\t")
            elif child.tag in (_W + "br", _W + "cr"):
                parts.append("\n")
            else:
                visit(child)

    visit(paragraph)
    return "".join(parts)


def _docx_blocks(path: Path) -> list[tuple[str, str]]:
    """(kind, value) blocks from word/document.xml; tables are skipped entirely."""
    try:
        with zipfile.ZipFile(path) as archive:
            xml_bytes = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError, OSError) as exc:
        raise InputError(f"cannot read word/document.xml from {path}: {exc}") from exc
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        raise InputError(f"word/document.xml is not well-formed XML: {exc}") from exc
    body = root.find(_W + "body")
    if body is None:
        raise InputError("word/document.xml has no w:body element")

    blocks: list[tuple[str, str]] = []

    def emit_text(text: str) -> None:
        stripped = text.strip()
        if not stripped:
            return
        section = canonical_section(stripped)
        blocks.append(("section", section) if section else ("paragraph", stripped))

    def walk(container: ET.Element) -> None:
        for child in container:
            if not isinstance(child.tag, str):
                continue
            name = _local(child.tag)
            if name in _EXCLUDED_WALK:
                continue
            if name == "p":
                emit_text(_paragraph_text(child))
            else:
                walk(child)

    walk(body)
    return blocks


# -- MARKDOWN: # headings, tables ignored ----------------------------------
def _md_table_start(lines: list[str], index: int) -> bool:
    if index + 1 >= len(lines) or "|" not in lines[index]:
        return False
    return bool(TABLE_SEPARATOR_RE.match(lines[index + 1]))


def _md_blocks(text: str) -> list[tuple[str, str]]:
    """(kind, value) blocks from Markdown; headings, tables and References are handled."""
    lines = text.splitlines()
    blocks: list[tuple[str, str]] = []
    buffer: list[str] = []

    def flush() -> None:
        if buffer:
            paragraph = "\n".join(buffer).strip()
            if paragraph:
                blocks.append(("paragraph", paragraph))
            buffer.clear()

    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            flush()
            index += 1
            continue
        heading_match = ATX_HEADING_RE.match(line)
        if heading_match:
            flush()
            heading_text = _strip_md_inline(heading_match.group(2)).strip()
            section = canonical_section(heading_text)
            if section is not None:
                blocks.append(("section", section))
            index += 1
            continue
        if _md_table_start(lines, index):
            flush()
            index += 1  # table header
            while (
                index < len(lines)
                and lines[index].strip()
                and "|" in lines[index]
            ):
                index += 1
            continue
        if line.lstrip().startswith("|"):
            flush()
            index += 1
            continue
        # Markdown manuscripts without # on section lines still work when a
        # whole line is exactly a recognized heading.
        section = canonical_section(_strip_md_inline(line))
        if section is not None:
            flush()
            blocks.append(("section", section))
            index += 1
            continue
        buffer.append(line)
        index += 1
    flush()
    return blocks


# -- SECTIONS -------------------------------------------------------------
def _extract_sections(
    blocks: list[tuple[str, str]],
) -> tuple[dict[str, list[str]], set[str]]:
    paragraphs: dict[str, list[str]] = {"introduction": [], "discussion": []}
    seen: set[str] = set()
    current: str | None = None
    for kind, value in blocks:
        if kind == "section":
            current = value
            seen.add(value)
        elif kind == "paragraph" and current in paragraphs:
            paragraphs[current].append(value)
    return paragraphs, seen


def _parse_manuscript(path: Path) -> tuple[str, dict[str, list[str]]]:
    suffix = path.suffix.lower()
    if suffix == ".docx":
        blocks = _docx_blocks(path)
        fmt = "docx"
    elif suffix in (".md", ".markdown"):
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            raise InputError(f"cannot read Markdown manuscript {path}: {exc}") from exc
        blocks = _md_blocks(text)
        fmt = "md"
    else:
        raise InputError(
            f"unsupported manuscript suffix {suffix!r}; expected .docx or .md"
        )
    sections, seen = _extract_sections(blocks)
    missing = [name for name in REQUIRED_SECTIONS if name not in seen]
    if missing:
        raise InputError("required section heading(s) not found: " + ", ".join(missing))
    return fmt, sections


# -- CITATIONS ------------------------------------------------------------
def _parse_citation(content: str) -> list[int]:
    """Expand [n,m] / [n-m] / mixed content; return [] if it is not a valid marker."""
    numbers: list[int] = []
    for part in _PART_SPLIT_RE.split(content):
        part = part.strip()
        if not part:
            return []
        match = _RANGE_RE.match(part)
        if match:
            start, end = int(match.group(1)), int(match.group(2))
            if start > end:
                start, end = end, start
            numbers.extend(range(start, end + 1))
        elif part.isdigit():
            numbers.append(int(part))
        else:
            return []
    if not numbers or any(number < 1 for number in numbers):
        return []
    return numbers


def _citation_numbers(text: str) -> list[list[int]]:
    """Every valid bracketed citation marker, as its expanded reference numbers."""
    markers: list[list[int]] = []
    for match in _CITATION_RE.finditer(text):
        numbers = _parse_citation(match.group(1))
        if numbers:
            markers.append(numbers)
    return markers


def _citation_stats(paragraphs: list[str]) -> dict:
    markers = 0
    occurrences = 0
    unique: set[int] = set()
    for paragraph in paragraphs:
        for numbers in _citation_numbers(paragraph):
            markers += 1
            occurrences += len(numbers)
            unique.update(numbers)
    return {
        "citation_markers": markers,
        "citation_occurrences": occurrences,
        "unique_refs": len(unique),
        "ref_numbers": sorted(unique),
        "paragraph_count": len(paragraphs),
    }


def _snippet(text: str, limit: int = 160) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    if len(compact) <= limit:
        return compact
    return compact[: limit - 3].rstrip() + "..."


def _discussion_warnings(paragraphs: list[str]) -> list[dict]:
    warnings: list[dict] = []
    for index, paragraph in enumerate(paragraphs[1:], start=2):
        if not _citation_numbers(paragraph):
            warnings.append({
                "code": "discussion_paragraph_without_citation",
                "severity": "warning",
                "paragraph_index": index,
                "snippet": _snippet(paragraph),
                "message": f"Discussion paragraph {index} contains no citation.",
            })
    return warnings


# -- ANALYSIS -------------------------------------------------------------
def analyze(manuscript: Path, thresholds: dict[str, int]) -> dict:
    fmt, sections = _parse_manuscript(manuscript)
    intro_paragraphs = sections["introduction"]
    disc_paragraphs = sections["discussion"]
    intro = _citation_stats(intro_paragraphs)
    discussion = _citation_stats(disc_paragraphs)
    new_refs = sorted(
        set(discussion["ref_numbers"]) - set(intro["ref_numbers"])
    )
    new_count = len(new_refs)

    findings: list[dict] = []

    def add_finding(
        code: str, section: str, actual: int, threshold: int, message: str
    ) -> None:
        findings.append({
            "code": code,
            "severity": "error",
            "section": section,
            "actual": actual,
            "threshold": threshold,
            "message": message,
        })

    intro_unique = intro["unique_refs"]
    if intro_unique < thresholds["intro_min"]:
        add_finding(
            "intro_refs_below_min", "Introduction", intro_unique,
            thresholds["intro_min"],
            f"Introduction has {intro_unique} unique cited references; "
            f"minimum is {thresholds['intro_min']}.",
        )
    if intro_unique > thresholds["intro_max"]:
        add_finding(
            "intro_refs_above_max", "Introduction", intro_unique,
            thresholds["intro_max"],
            f"Introduction has {intro_unique} unique cited references; "
            f"maximum is {thresholds['intro_max']}.",
        )
    if new_count < thresholds["discussion_new_min"]:
        add_finding(
            "discussion_new_refs_below_min", "Discussion", new_count,
            thresholds["discussion_new_min"],
            f"Discussion has {new_count} new unique references not cited in the "
            f"Introduction; minimum is {thresholds['discussion_new_min']}.",
        )
    if new_count == 0:
        add_finding(
            "discussion_new_refs_zero", "Discussion", 0,
            thresholds["discussion_new_min"],
            "Discussion cites no new references beyond those cited in the Introduction.",
        )
    if new_count > thresholds["discussion_new_max"]:
        add_finding(
            "discussion_new_refs_above_max", "Discussion", new_count,
            thresholds["discussion_new_max"],
            f"Discussion has {new_count} new unique references not cited in the "
            f"Introduction; maximum is {thresholds['discussion_new_max']}.",
        )

    return {
        "detector": DETECTOR_ID,
        "manuscript": str(manuscript),
        "format": fmt,
        "thresholds": dict(thresholds),
        "introduction": intro,
        "discussion": discussion,
        # Per CC's definition: Discussion unique numbers not cited in Introduction.
        "discussion_new_refs": new_refs,
        "discussion_new_ref_count": new_count,
        "findings": findings,
        "warnings": _discussion_warnings(disc_paragraphs),
        "status": "pass" if not findings else "fail",
    }


# -- CLI ------------------------------------------------------------------
def _print_human(payload: dict) -> None:
    thresholds = payload["thresholds"]
    intro = payload["introduction"]
    discussion = payload["discussion"]
    print(f"{DETECTOR_ID}: {payload['manuscript']} ({payload['format']})")
    print(
        f"  Introduction: {intro['unique_refs']} unique refs "
        f"(quota {thresholds['intro_min']}-{thresholds['intro_max']}); "
        f"{intro['citation_markers']} markers / "
        f"{intro['citation_occurrences']} occurrences"
    )
    print(
        f"  Discussion: {discussion['unique_refs']} unique refs; "
        f"{payload['discussion_new_ref_count']} new refs "
        f"(quota {thresholds['discussion_new_min']}-"
        f"{thresholds['discussion_new_max']}); "
        f"{discussion['citation_markers']} markers / "
        f"{discussion['citation_occurrences']} occurrences"
    )
    if payload["findings"]:
        print("  Findings:")
        for finding in payload["findings"]:
            print(f"    - {finding['code']}: {finding['message']}")
    else:
        print("  Findings: none")
    if payload["warnings"]:
        print("  Warnings:")
        for warning in payload["warnings"]:
            print(
                f"    - {warning['code']} (paragraph "
                f"{warning['paragraph_index']}): {warning['snippet']}"
            )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Check Introduction/Discussion citation coverage and the "
            "Aitor-format quotas (defaults 20-25 unique refs each)."
        )
    )
    parser.add_argument("--manuscript", required=True, type=Path,
                        help="manuscript .docx or .md")
    parser.add_argument("--json", action="store_true", dest="emit_json",
                        help="print machine-readable JSON to stdout")
    parser.add_argument("--intro-min", type=int, default=DEFAULTS["intro_min"],
                        help="minimum unique refs in Introduction")
    parser.add_argument("--intro-max", type=int, default=DEFAULTS["intro_max"],
                        help="maximum unique refs in Introduction")
    parser.add_argument("--discussion-new-min", type=int,
                        default=DEFAULTS["discussion_new_min"],
                        help="minimum new unique refs in Discussion")
    parser.add_argument("--discussion-new-max", type=int,
                        default=DEFAULTS["discussion_new_max"],
                        help="maximum new unique refs in Discussion")
    return parser


def main(argv: list[str] | None = None) -> int:
    # Keep Unicode snippets/paths printable on a non-UTF-8 Windows console or
    # pipe. JSON itself is emitted ASCII-escaped, so it stays machine-readable.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")

    parser = build_parser()
    args = parser.parse_args(argv)
    thresholds = {
        "intro_min": args.intro_min,
        "intro_max": args.intro_max,
        "discussion_new_min": args.discussion_new_min,
        "discussion_new_max": args.discussion_new_max,
    }
    if min(thresholds.values()) < 0:
        print("usage error: threshold values must be non-negative", file=sys.stderr)
        return 2
    if thresholds["intro_min"] > thresholds["intro_max"]:
        print("usage error: --intro-min must not exceed --intro-max", file=sys.stderr)
        return 2
    if thresholds["discussion_new_min"] > thresholds["discussion_new_max"]:
        print(
            "usage error: --discussion-new-min must not exceed "
            "--discussion-new-max",
            file=sys.stderr,
        )
        return 2
    if not args.manuscript.is_file():
        print(f"usage error: no such file: {args.manuscript}", file=sys.stderr)
        return 2
    try:
        payload = analyze(args.manuscript, thresholds)
    except InputError as exc:
        print(f"usage error: {exc}", file=sys.stderr)
        return 2
    if args.emit_json:
        print(json.dumps(payload, indent=2))
    else:
        _print_human(payload)
    return 1 if payload["findings"] else 0


if __name__ == "__main__":
    sys.exit(main())
