#!/usr/bin/env python3
"""Report-only scan for effect-size wording that may not match the model.

Flags a document when it contains odds ratio / OR wording and also contains
risk-language terms that commonly indicate an OR-as-risk / OR-as-RR error:
relative risk, risk ratio, RR, "risk of", "risk for", increased/decreased/
higher/lower/reduced/greater risk, risk increase/decrease/reduction, or
percentage-risk wording. The scan is heuristic and report-only: hits list
locations for manual review and do not change any file or exit non-zero for
findings. Hard rule: MY-RULES projects/manuscript-docx.md section M6.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

try:
    import openpyxl
except Exception:  # pragma: no cover - openpyxl is a core dependency
    openpyxl = None  # type: ignore[assignment]

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
SUPPORTED = {".docx", ".pdf", ".xlsx", ".xlsm", ".md", ".txt"}

OR_TERMS: list[tuple[str, str, int]] = [
    ("odds ratio", r"\bodds\s+ratios?\b", re.I),
    ("OR", r"\bORs?\b", 0),
]

RISK_TERMS: list[tuple[str, str, int]] = [
    ("relative risk", r"\brelative\s+risks?\b", re.I),
    ("risk ratio", r"\brisk\s+ratios?\b", re.I),
    ("RR", r"\bRRs?\b", 0),
    ("risk of", r"\brisk\s+of\b", re.I),
    ("risk for", r"\brisk\s+for\b", re.I),
    ("increased risk", r"\b(?:increased|decreased|higher|lower|reduced|greater)\s+risks?\b", re.I),
    ("risk increase/decrease/reduction", r"\brisk\s+(?:increase|decrease|reduction|elevation|increment)s?\b", re.I),
    (
        "percentage risk",
        r"\b(?:increased|decreased|higher|lower|reduced|greater)\s+risk\b[^.\n]{0,40}\b\d+(?:\.\d+)?\s*%|\b\d+(?:\.\d+)?\s*%[^.\n]{0,40}\brisk\b|\brisk\b[^.\n]{0,40}\b\d+(?:\.\d+)?\s*%",
        re.I,
    ),
]


def normalize_space(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def snippet(text: str, match: re.Match[str], width: int = 140) -> str:
    text = normalize_space(text)
    start = max(0, match.start() - 45)
    end = min(len(text), match.end() + 75)
    return text[start:end]


def scan(text: str, location: str, patterns: list[tuple[str, str, int]]) -> list[dict[str, str]]:
    hits: list[dict[str, str]] = []
    for label, pattern, flags in patterns:
        for match in re.finditer(pattern, text, flags):
            hits.append({
                "term": label,
                "location": location,
                "match": match.group(0),
                "snippet": snippet(text, match),
            })
            if len(hits) >= 100:
                return hits
    return hits


def docx_segments(path: Path) -> list[tuple[str, str]]:
    segments: list[tuple[str, str]] = []
    with zipfile.ZipFile(path) as zf:
        names = sorted(
            n for n in zf.namelist()
            if n == "word/document.xml"
            or re.match(r"word/(?:header\d+|footer\d+|footnotes|endnotes)\.xml$", n)
        )
        for part in names:
            root = ET.fromstring(zf.read(part))
            for idx, para in enumerate(root.iter(f"{{{W_NS}}}p"), 1):
                text = "".join(t.text or "" for t in para.iter(f"{{{W_NS}}}t"))
                if text.strip():
                    segments.append((f"{part} p{idx}", text))
    return segments


def pdf_segments(path: Path) -> tuple[list[tuple[str, str]], list[str]]:
    errors: list[str] = []
    segments: list[tuple[str, str]] = []
    try:
        from pypdf import PdfReader
    except Exception as exc:
        return [], [f"pypdf unavailable: {exc}"]
    reader = PdfReader(str(path))
    for pno, page in enumerate(reader.pages, 1):
        try:
            text = page.extract_text() or ""
        except Exception as exc:
            errors.append(f"page {pno}: text extraction failed: {exc}")
            continue
        if not text.strip():
            errors.append(f"page {pno}: empty text layer")
        for line_no, line in enumerate(text.splitlines(), 1):
            if line.strip():
                segments.append((f"page {pno} L{line_no}", line))
    return segments, errors


def xlsx_segments(path: Path) -> tuple[list[tuple[str, str]], list[str]]:
    if openpyxl is None:
        return [], ["openpyxl unavailable"]
    segments: list[tuple[str, str]] = []
    wb = openpyxl.load_workbook(path, read_only=True, data_only=False)
    try:
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    if cell.value is not None:
                        text = str(cell.value)
                        if text.strip():
                            segments.append((f"{ws.title}!{cell.coordinate}", text))
    finally:
        wb.close()
    return segments, []


def text_segments(path: Path) -> tuple[list[tuple[str, str]], list[str]]:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError as exc:
        return [], [str(exc)]
    return [(f"L{i}", line) for i, line in enumerate(text.splitlines(), 1) if line.strip()], []


def scan_file(path: Path, root: Path | None = None) -> dict[str, Any]:
    suffix = path.suffix.lower()
    errors: list[str] = []
    if suffix == ".docx":
        try:
            segments = docx_segments(path)
        except Exception as exc:
            segments, errors = [], [f"docx read failed: {exc}"]
    elif suffix == ".pdf":
        segments, errors = pdf_segments(path)
    elif suffix in (".xlsx", ".xlsm"):
        try:
            segments, errors = xlsx_segments(path)
        except Exception as exc:
            segments, errors = [], [f"xlsx read failed: {exc}"]
    else:
        segments, errors = text_segments(path)
    or_hits: list[dict[str, str]] = []
    risk_hits: list[dict[str, str]] = []
    for location, text in segments:
        or_hits.extend(scan(text, location, OR_TERMS))
        risk_hits.extend(scan(text, location, RISK_TERMS))
    status = "REVIEW" if (or_hits and risk_hits) else "PASS"
    rel = path.relative_to(root).as_posix() if root else path.name
    return {
        "file": rel,
        "status": status,
        "errors": errors,
        "or_hits": or_hits,
        "risk_hits": risk_hits,
        "note": "report-only: OR/odds ratio present together with risk-language candidates; manual review required"
                if status == "REVIEW" else "report-only: no OR + risk-language co-occurrence found",
    }


def collect(paths: list[str]) -> tuple[list[Path], list[str]]:
    files: list[Path] = []
    errors: list[str] = []
    for raw in paths:
        path = Path(raw).resolve()
        if not path.exists():
            errors.append(f"path not found: {raw}")
            continue
        if path.is_file():
            if path.suffix.lower() not in SUPPORTED:
                errors.append(f"unsupported file type: {path.name}")
            else:
                files.append(path)
            continue
        for item in sorted(path.rglob("*")):
            if not item.is_file():
                continue
            if any(part.startswith(".") or part == "__pycache__" for part in item.relative_to(path).parts):
                continue
            if item.suffix.lower() in SUPPORTED:
                files.append(item)
    return files, errors


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Report-only scan for OR / risk-language wording candidates")
    ap.add_argument("paths", nargs="+", help="file(s) or folder(s) to scan (docx/pdf/xlsx/md/txt)")
    ap.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = ap.parse_args(argv)

    files, errors = collect(args.paths)
    root = Path(args.paths[0]).resolve() if len(args.paths) == 1 and Path(args.paths[0]).resolve().is_dir() else None
    results = [scan_file(f, root) for f in files]
    review = [r for r in results if r["status"] == "REVIEW"]

    if args.json:
        print(json.dumps({
            "report_only": True,
            "files": results,
            "errors": errors,
            "review_needed": [r["file"] for r in review],
        }, ensure_ascii=False, indent=2))
    else:
        print("Effect-size wording scan (report-only; MY-RULES manuscript-docx.md §M6)")
        print(f"Scanned files: {len(results)}; REVIEW candidates: {len(review)}; input errors: {len(errors)}")
        if errors:
            print("Input errors:")
            for err in errors:
                print(f"- {err}")
        print()
        print("| File | OR/odds ratio hits | Risk-language hits | Status |")
        print("|---|---:|---:|---|")
        for res in results:
            print(f"| `{res['file']}` | {len(res['or_hits'])} | {len(res['risk_hits'])} | {res['status']} |")
        if results:
            print()
            print("Candidate hits for manual review (OR/odds ratio + risk language in same document):")
            found = False
            for res in results:
                if res["errors"]:
                    print(f"- {res['file']}: ERROR " + "; ".join(res["errors"]))
                if res["status"] != "REVIEW":
                    continue
                found = True
                print(f"- {res['file']}:")
                for hit in res["risk_hits"]:
                    print(f"  - risk language `{hit['term']}` @ {hit['location']}: {hit['snippet']}")
                for hit in res["or_hits"][:8]:
                    print(f"  - OR context `{hit['term']}` @ {hit['location']}: {hit['snippet']}")
            if not found:
                print("- none")
        print()
        print("Note: report-only heuristic; no file is changed. Review hits against the model: "
              "logistic reports OR / higher-lower odds; Cox reports HR; RR only when risk is estimable.")
    return 2 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
