#!/usr/bin/env python3
"""Check a submission package folder for upload-file hygiene.

The check is read-only. It covers four upload-file checks:

1. non-submission wording (docx text parts, PDF text, every xlsx sheet);
2. comments or annotations (docx comments parts/body markers, PDF annotations,
   xlsx comments/threaded comments);
3. tracked changes and internal document metadata (w:ins / w:del / w:delText,
   w:trackRevisions, docProps creator/lastModifiedBy and WPS traces);
4. AI-use disclosure consistency across manuscript, cover letter,
   checklist/metadata, and portal answers, plus chat-residue terms.
5. upload file names: leading/trailing/repeated spaces, space before the
   extension, non-ASCII characters, temporary or duplicate suffixes.
6. manuscript internal names: internal dataset codes, local paths, file
   extensions, and internal version/clean tokens in the upload text.

The script prints one PASS/FAIL row per scanned upload file and an overall
verdict. Optional --include / --exclude globs name the actual upload files;
non-upload tracked/internal files can be left out of the per-file scan.
Markdown/text notes whose names mention checklist, metadata, submission,
cover, portal, answer, or questionnaire are read only for AI-consistency
evidence.
"""
from __future__ import annotations

import argparse
import fnmatch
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
SUPPORTED = {".docx", ".pdf", ".xlsx", ".xlsm"}
TEXT_NOTES = {".md", ".txt"}
TEXT_NOTE_HINTS = ("checklist", "metadata", "submission", "cover", "portal", "answer", "questionnaire")

# Upload-file wording gate. Keep this list aligned with
# MY-SKILLS/00_orchestrator/workflows/pre-submit-qc.md.
NON_SUBMISSION_TERMS: list[tuple[str, str]] = [
    ("待确认", r"待\s*确认"),
    ("待 CC", r"待\s*CC"),
    ("未核实", r"未核实"),
    ("占位", r"占位"),
    ("TODO", r"\bTODO\b"),
    ("TBD", r"\bTBD\b"),
    ("XXX", r"\bXXX\b"),
    ("placeholder", r"\bplaceholder\b"),
    ("内部备注", r"内部备注"),
    ("送审前删", r"送审前删"),
    ("待补", r"待补"),
    ("待核", r"待核"),
    ("待定", r"待定"),
    ("internal note", r"internal\s+note"),
    ("do not submit", r"do\s+not\s+submit"),
]

# Upload-file name gate. Keep this list aligned with
# MY-SKILLS/00_orchestrator/workflows/pre-submit-qc.md check 10.
NAME_DUPLICATE_SUFFIX = re.compile(r"(?i)(\(\d+\)|(?:\b|_)(?:copy|final)(?:\b|_|$)|副本|~\$)")

# Manuscript internal-name gate. Keep the built-in patterns aligned with
# MY-RULES projects/manuscript-docx.md §M7 and MY-SKILLS
# 00_orchestrator/workflows/pre-submit-qc.md check 12.
INTERNAL_NAME_PATTERNS: list[tuple[str, str, int]] = [
    ("internal dataset code", r"\b(?:ePIC|iPIC)\b", 0),
    ("local file path", r"(?<![A-Za-z0-9])[A-Za-z]:\\|\bref\\", 0),
    ("file extension", r"\.(?:docx|doc|xlsx|xls|csv|tsv|tiff?)\b", re.I),
    ("internal version/clean token", r"_(?:V|R|P)\d+(?:\.\d+)?\b|_(?:clean|tracked)\b", re.I),
]


def filename_issues(rel: str) -> list[str]:
    """Return suspicious file-name patterns for one upload file (report only)."""
    issues: list[str] = []
    name = Path(rel).name
    if name != name.strip():
        issues.append("leading or trailing whitespace")
    if re.search(r"\s{2,}", name):
        issues.append("repeated whitespace")
    if re.search(r"\s+\.", name):
        issues.append("space before extension")
    if any(ord(ch) > 127 for ch in rel):
        issues.append("non-ASCII characters")
    if NAME_DUPLICATE_SUFFIX.search(name):
        issues.append("temporary or duplicate suffix")
    return issues


def _internal_patterns(extra_terms: list[str] | None = None) -> list[tuple[str, str, int]]:
    patterns = list(INTERNAL_NAME_PATTERNS)
    for term in extra_terms or []:
        term = term.strip()
        if term:
            patterns.append(
                (
                    f"internal term {term}",
                    rf"(?<![A-Za-z0-9_]){re.escape(term)}(?![A-Za-z0-9_])",
                    0,
                )
            )
    return patterns


def scan_internal_names(
    text: str, location: str, extra_terms: list[str] | None = None
) -> list[dict[str, str]]:
    """Report internal manuscript names in one text unit (report only)."""
    hits: list[dict[str, str]] = []
    for label, pattern, flags in _internal_patterns(extra_terms):
        rx = re.compile(pattern, flags)
        for match in rx.finditer(text):
            hits.append({
                "term": label,
                "location": location,
                "match": match.group(0),
                "snippet": snippet(text, match),
            })
            if len(hits) >= 50:
                return hits
    return hits


AI_RESIDUE: list[tuple[str, str]] = [
    ("as an AI", r"\bas\s+an\s+AI\b"),
    ("as a language model", r"\bas\s+a\s+(?:large\s+)?language\s+model\b"),
    ("I am an AI", r"\bI\s*(?:'m|am)\s+(?:an?\s+)?AI\b"),
    ("I am a language model", r"\bI\s*(?:'m|am)\s+(?:a\s+)?(?:large\s+)?language\s+model\b"),
    ("ChatGPT", r"\bChatGPT\b"),
    ("OpenAI", r"\bOpenAI\b"),
    ("DeepSeek", r"\bDeepSeek\b"),
    ("Gemini", r"\bGemini\b"),
    ("Claude", r"\bClaude\b"),
    ("Copilot", r"\bCopilot\b"),
]

AI_NEGATIVE: list[str] = [
    r"\bno\s+(?:use\s+of\s+)?(?:generative\s+)?AI\b",
    r"\bno\s+AI\s+(?:use|usage|statement|disclosure|was\s+used)\b",
    r"\bAI\s+(?:was|were|is|are)\s+not\s+used\b",
    r"\bAI\s+not\s+used\b",
    r"\bdo\s+not\s+(?:add|write)\s+(?:an?\s+)?AI\s+(?:statement|disclosure)\b",
    r"answer[^\n]{0,80}\bnot\s+used\b",
    r"AI\s*未使用",
    r"无\s*AI\s*使用",
    r"不写披露",
    r"未使用\s*AI",
]

AI_PENDING: list[str] = [
    r"AI[^\n]{0,100}(?:待确认|待\s*CC|未核实|待\s*作者确认|not\s+confirmed|to\s+be\s+confirmed|pending|unknown|cannot\s+be\s+confirmed|whether\s+AI\s+was\s+used\s+not\s+confirmed)",
    r"(?:待确认|待\s*CC|未核实)[^\n]{0,100}AI",
    r"AI\s+used[^\n]{0,60}(?:not\s+confirmed|待确认)",
    r"AI[^\n]{0,100}未见披露",
]

AI_POSITIVE: list[tuple[str, str]] = [
    ("AI used", r"\b(?:used|use\s+of|using|utilized|employed)\s+(?:a\s+)?(?:generative\s+)?AI\b"),
    ("AI was used", r"\bAI\s+(?:was|were)\s+used\b"),
    ("AI-assisted writing", r"\bAI[- ]assisted\s+(?:writing|editing|drafting|translation|preparation)\b"),
    ("AI tools used", r"\bAI\s+tools?\s+(?:were\s+)?used\b"),
    ("ChatGPT", r"\bChatGPT\b"),
    ("OpenAI", r"\bOpenAI\b"),
    ("DeepSeek", r"\bDeepSeek\b"),
    ("Gemini", r"\bGemini\b"),
    ("Claude", r"\bClaude\b"),
    ("Copilot", r"\bCopilot\b"),
    ("large language model", r"\blarge\s+language\s+model\b"),
    ("AI use/disclosure", r"\bAI\s+(?:use|usage|disclosure|statement)\b"),
]

AI_TOOL_TOKENS: list[tuple[str, str]] = [
    ("chatgpt", r"\bChatGPT\b"),
    ("openai", r"\bOpenAI\b"),
    ("deepseek", r"\bDeepSeek\b"),
    ("gemini", r"\bGemini\b"),
    ("claude", r"\bClaude\b"),
    ("copilot", r"\bCopilot\b"),
    ("generative ai", r"\bgenerative\s+AI\b"),
    ("large language model", r"\blarge\s+language\s+model\b"),
]


def normalize_space(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def snippet(text: str, match: re.Match[str] | None = None, width: int = 90) -> str:
    text = normalize_space(text)
    if match is None:
        return text[:width]
    start = max(0, match.start() - 35)
    end = min(len(text), match.end() + 55)
    return text[start:end]


def scan_text(text: str, location: str, patterns: list[tuple[str, str]]) -> list[dict[str, str]]:
    hits: list[dict[str, str]] = []
    for label, pattern in patterns:
        rx = re.compile(pattern, re.I)
        for match in rx.finditer(text):
            hits.append({
                "term": label,
                "location": location,
                "match": match.group(0),
                "snippet": snippet(text, match),
            })
            if len(hits) >= 50:
                return hits
    return hits


def scan_ai(text: str, location: str) -> dict[str, Any]:
    segments: list[str] = []
    for line in text.splitlines():
        parts = line.split("|") if "|" in line else [line]
        for part in parts:
            for seg in re.split(r"(?<=[.!?。！？])\s+|(?<=[；;])\s*", part):
                if seg.strip():
                    segments.append(seg)
    negative = [m for seg in segments for pat in AI_NEGATIVE for m in re.finditer(pat, seg, re.I)]
    pending = [m for seg in segments for pat in AI_PENDING for m in re.finditer(pat, seg, re.I)]
    positive: list[tuple[str, re.Match[str]]] = []
    for seg in segments:
        for label, pat in AI_POSITIVE:
            for m in re.finditer(pat, seg, re.I):
                positive.append((label, m))
    residue = scan_text(text, location, AI_RESIDUE)
    tools = sorted({label for label, pat in AI_TOOL_TOKENS if re.search(pat, text, re.I)})
    status = "NONE"
    if pending:
        status = "PENDING"
    elif negative:
        status = "NONE"
    elif positive:
        status = "DISCLOSED"
    return {
        "status": status,
        "negative": len(negative),
        "pending": len(pending),
        "positive": [{"term": label, "snippet": snippet(text, m)} for label, m in positive],
        "tools": tools,
        "residue": residue,
        "location": location,
    }


def classify_note(fname: str) -> list[str]:
    stem = Path(fname).stem.lower()
    roles: list[str] = []
    if "cover" in stem:
        roles.append("cover_letter")
    if any(k in stem for k in ("checklist", "metadata", "submission", "strobe")):
        roles.append("checklist_metadata")
        if "submission" in stem and "metadata" in stem:
            roles.append("portal_answers")
    if any(k in stem for k in ("portal", "answer", "questionnaire")):
        roles.append("portal_answers")
    if "manuscript" in stem and not roles:
        roles.append("manuscript")
    return sorted(set(roles))


def classify_file(path: Path, root: Path) -> str:
    fname = path.name.lower()
    if fname.endswith(".docx"):
        if "cover" in fname:
            return "cover_letter"
        if any(k in fname for k in ("checklist", "metadata")):
            return "checklist_metadata"
        if "manuscript" in fname:
            return "manuscript"
        return "other"
    if fname.endswith(".pdf"):
        if "cover" in fname:
            return "cover_letter"
        if any(k in fname for k in ("checklist", "metadata")):
            return "checklist_metadata"
        if "manuscript" in fname:
            return "manuscript"
        return "other"
    if fname.endswith((".xlsx", ".xlsm")):
        if any(k in fname for k in ("checklist", "metadata")):
            return "checklist_metadata"
        return "other"
    return "other"


def paragraph_texts(part_xml: bytes) -> list[str]:
    root = ET.fromstring(part_xml)
    paras: list[str] = []
    for p in root.iter(f"{{{W_NS}}}p"):
        text = "".join(t.text or "" for t in p.iter(f"{{{W_NS}}}t"))
        if text.strip():
            paras.append(text)
    return paras


def docx_text_parts(zf: zipfile.ZipFile) -> list[tuple[str, bytes]]:
    names = zf.namelist()
    wanted = []
    for name in sorted(names):
        if name == "word/document.xml" or re.match(r"word/(?:header\d+|footer\d+|footnotes|endnotes)\.xml$", name):
            wanted.append(name)
    return [(name, zf.read(name)) for name in wanted]


def check_docx(path: Path, extra_terms: list[str] | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {
        "wording": [], "comments": {}, "revisions": {},
        "ai_residue": [], "ai": [], "internal_names": [], "errors": [],
    }
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        text_parts = docx_text_parts(zf)
        all_text = ""
        for part, data in text_parts:
            for idx, ptxt in enumerate(paragraph_texts(data), 1):
                all_text += "\n" + ptxt
                result["wording"].extend(scan_text(ptxt, f"{part} p{idx}", NON_SUBMISSION_TERMS))
                result["internal_names"].extend(
                    scan_internal_names(ptxt, f"{part} p{idx}", extra_terms)
                )
        # comments parts and body markers
        comment_parts = sorted(
            n for n in names
            if n in {"word/comments.xml", "word/commentsExtended.xml", "word/people.xml"}
            or re.match(r"word/comments[^/]*\.xml$", n)
        )
        marker_counts: dict[str, int] = {}
        for part, data in text_parts:
            raw = data.decode("utf-8", errors="ignore")
            for tag in ("commentReference", "commentRangeStart", "commentRangeEnd"):
                marker_counts[tag] = marker_counts.get(tag, 0) + len(re.findall(fr"<w:{tag}\b", raw))
        result["comments"] = {
            "parts": comment_parts,
            "markers": marker_counts,
            "count": len(comment_parts) + sum(marker_counts.values()),
        }
        # tracked changes in document and text parts
        rev_counts = {"ins": 0, "del": 0, "delText": 0}
        for part, data in text_parts:
            try:
                root = ET.fromstring(data)
            except ET.ParseError:
                continue
            for elem in root.iter():
                local = elem.tag.rsplit("}", 1)[-1]
                if local in rev_counts:
                    rev_counts[local] += 1
        track_rev = False
        if "word/settings.xml" in names:
            raw_settings = zf.read("word/settings.xml").decode("utf-8", errors="ignore")
            track_rev = bool(re.search(r"<w:trackRevisions(?:\s|/|>)", raw_settings))
        # docProps creator / lastModifiedBy / WPS traces
        docprops: list[str] = []
        for part in ("docProps/core.xml", "docProps/app.xml", "docProps/custom.xml"):
            if part not in names:
                continue
            raw = zf.read(part).decode("utf-8", errors="ignore")
            try:
                root = ET.fromstring(raw)
                for elem in root.iter():
                    local = elem.tag.rsplit("}", 1)[-1]
                    if local in ("creator", "lastModifiedBy"):
                        value = (elem.text or "").strip()
                        if value:
                            docprops.append(f"{part}:{local}={value}")
            except ET.ParseError:
                pass
            if re.search(r"\bWPS\b|Kingsoft|WPS\s+Office", raw, re.I):
                docprops.append(f"{part}:WPS/Kingsoft trace")
        result["revisions"] = {
            "ins": rev_counts["ins"],
            "del": rev_counts["del"],
            "delText": rev_counts["delText"],
            "trackRevisions": track_rev,
            "docprops": sorted(set(docprops)),
        }
        # AI residue and disclosure signals
        for part, data in text_parts:
            for idx, ptxt in enumerate(paragraph_texts(data), 1):
                result["ai_residue"].extend(scan_text(ptxt, f"{part} p{idx}", AI_RESIDUE))
        ai_sig = scan_ai(all_text, "word text")
        result["ai"] = [ai_sig]
    return result


def check_pdf(path: Path, extra_terms: list[str] | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {
        "wording": [], "comments": {}, "revisions": {},
        "ai_residue": [], "ai": [], "internal_names": [], "errors": [],
    }
    try:
        from pypdf import PdfReader
    except Exception as exc:
        result["errors"].append(f"pypdf unavailable: {exc}")
        return result
    reader = PdfReader(str(path))
    all_text = ""
    annots: list[str] = []
    for pno, page in enumerate(reader.pages, 1):
        try:
            text = page.extract_text() or ""
        except Exception as exc:
            result["errors"].append(f"page {pno}: text extraction failed: {exc}")
            text = ""
        if not text.strip():
            result["errors"].append(f"page {pno}: empty text layer")
        all_text += "\n" + text
        for line_no, line in enumerate(text.splitlines(), 1):
            result["wording"].extend(scan_text(line, f"page {pno} L{line_no}", NON_SUBMISSION_TERMS))
            result["ai_residue"].extend(scan_text(line, f"page {pno} L{line_no}", AI_RESIDUE))
            result["internal_names"].extend(
                scan_internal_names(line, f"page {pno} L{line_no}", extra_terms)
            )
        try:
            annots_raw = page.get("/Annots")
            if annots_raw is not None:
                if hasattr(annots_raw, "get_object"):
                    annots_raw = annots_raw.get_object()
                for a in annots_raw or []:
                    obj = a.get_object() if hasattr(a, "get_object") else a
                    subtype = str(obj.get("/Subtype", "annotation")) if hasattr(obj, "get") else "annotation"
                    annots.append(f"page {pno}:{subtype}")
        except Exception as exc:
            result["errors"].append(f"page {pno}: annotation read failed: {exc}")
    meta = reader.metadata or {}
    meta_bad: list[str] = []
    for key, value in dict(meta).items():
        text = str(value)
        if re.search(r"\bWPS\b|Kingsoft|WPS\s+Office", text, re.I):
            meta_bad.append(f"PDF metadata {key}={text}")
    result["comments"] = {"annotations": annots, "count": len(annots)}
    result["revisions"] = {"pdf_metadata": sorted(set(meta_bad))}
    result["ai"] = [scan_ai(all_text, "PDF text")]
    return result


def check_xlsx(path: Path, extra_terms: list[str] | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {
        "wording": [], "comments": {}, "revisions": {},
        "ai_residue": [], "ai": [], "internal_names": [], "errors": [],
    }
    if openpyxl is None:
        result["errors"].append("openpyxl unavailable")
        return result
    wb = openpyxl.load_workbook(path, read_only=True, data_only=False)
    all_text = ""
    try:
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for cell in row:
                    if cell.value is None:
                        continue
                    text = str(cell.value)
                    all_text += "\n" + text
                    loc = f"{ws.title}!{cell.coordinate}"
                    result["wording"].extend(scan_text(text, loc, NON_SUBMISSION_TERMS))
                    result["ai_residue"].extend(scan_text(text, loc, AI_RESIDUE))
                    result["internal_names"].extend(
                        scan_internal_names(text, loc, extra_terms)
                    )
    finally:
        wb.close()
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        comment_parts = sorted(
            n for n in names
            if n.startswith("xl/comments") or "threadedComments" in n or n.startswith("xl/persons/")
        )
        rev_parts = sorted(n for n in names if n.startswith("xl/revisions"))
        docprops: list[str] = []
        for part in ("docProps/core.xml", "docProps/app.xml", "docProps/custom.xml"):
            if part not in names:
                continue
            raw = zf.read(part).decode("utf-8", errors="ignore")
            try:
                root = ET.fromstring(raw)
                for elem in root.iter():
                    local = elem.tag.rsplit("}", 1)[-1]
                    if local in ("creator", "lastModifiedBy"):
                        value = (elem.text or "").strip()
                        if value:
                            docprops.append(f"{part}:{local}={value}")
            except ET.ParseError:
                pass
            if re.search(r"\bWPS\b|Kingsoft|WPS\s+Office", raw, re.I):
                docprops.append(f"{part}:WPS/Kingsoft trace")
    result["comments"] = {"parts": comment_parts, "count": len(comment_parts)}
    result["revisions"] = {"revision_parts": rev_parts, "docprops": sorted(set(docprops))}
    result["ai"] = [scan_ai(all_text, "xlsx sheets")]
    return result


def file_pass(kind: str, res: dict[str, Any]) -> bool:
    if res.get("errors"):
        return False
    if res.get("wording"):
        return False
    if res.get("internal_names"):
        return False
    if kind == "docx":
        c = res.get("comments", {})
        if c.get("count", 0) != 0:
            return False
        r = res.get("revisions", {})
        if any(int(r.get(k, 0)) for k in ("ins", "del", "delText")) or r.get("trackRevisions") or r.get("docprops"):
            return False
    elif kind == "pdf":
        if res.get("comments", {}).get("count", 0) != 0:
            return False
        if res.get("revisions", {}).get("pdf_metadata"):
            return False
    elif kind == "xlsx":
        if res.get("comments", {}).get("count", 0) != 0 or res.get("revisions", {}).get("revision_parts") or res.get("revisions", {}).get("docprops"):
            return False
    if res.get("ai_residue"):
        return False
    return True


def collect_ai_places(folder: Path, files: list[Path], ai_notes: list[Path]) -> dict[str, Any]:
    places: dict[str, list[dict[str, Any]]] = {
        "manuscript": [], "cover_letter": [], "checklist_metadata": [], "portal_answers": []
    }
    for path in files:
        kind = classify_file(path, folder)
        if kind not in places:
            continue
        if path.suffix.lower() == ".docx":
            res = check_docx(path)
        elif path.suffix.lower() == ".pdf":
            res = check_pdf(path)
        else:
            res = check_xlsx(path)
        for sig in res.get("ai", []):
            places[kind].append({
                "file": path.relative_to(folder).as_posix(),
                **sig,
            })
    for path in ai_notes:
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        roles = classify_note(path.name)
        for role in roles:
            places[role].append({
                "file": path.relative_to(folder).as_posix(),
                **scan_ai(text, "text note"),
            })
        # submission_metadata records portal answers too
        if "submission_metadata" in path.name.lower().replace("-", "_") and "portal_answers" not in roles:
            places["portal_answers"].append({
                "file": path.relative_to(folder).as_posix(),
                **scan_ai(text, "portal metadata"),
            })
    return places


def summarize_place(evidence: list[dict[str, Any]], missing: bool) -> dict[str, Any]:
    if not evidence:
        return {"status": "MISSING" if missing else "NONE", "evidence": []}
    statuses = [e.get("status", "NONE") for e in evidence]
    tools = sorted({t for e in evidence for t in e.get("tools", [])})
    if any(s == "PENDING" for s in statuses):
        status = "PENDING"
    elif any(s == "DISCLOSED" for s in statuses):
        status = "DISCLOSED"
    else:
        status = "NONE"
    if status == "DISCLOSED" and not tools:
        status = "INCOMPLETE"
    return {"status": status, "tools": tools, "evidence": evidence}


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Check a submission folder for upload-file hygiene")
    ap.add_argument("folder", help="submission package folder")
    ap.add_argument("--include", action="append", default=[], help="glob of upload files to scan (can repeat)")
    ap.add_argument("--exclude", action="append", default=[], help="glob of files to leave out (can repeat)")
    ap.add_argument(
        "--internal-terms",
        default="",
        help="comma-separated extra internal code terms to flag (case-sensitive)",
    )
    ap.add_argument("--json", action="store_true", help="print machine-readable JSON")
    args = ap.parse_args(argv)
    extra_terms = [t.strip() for t in args.internal_terms.split(",") if t.strip()]

    folder = Path(args.folder).resolve()
    if not folder.is_dir():
        print(f"not a folder: {folder}", file=sys.stderr)
        return 2

    candidates = sorted(
        p for p in folder.rglob("*")
        if p.is_file() and p.suffix.lower() in SUPPORTED
    )
    files: list[Path] = []
    excluded: list[str] = []
    for path in candidates:
        rel = path.relative_to(folder).as_posix()
        name = path.name
        inc_ok = not args.include or any(fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(name, pat) for pat in args.include)
        exc = any(fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(name, pat) for pat in args.exclude)
        if inc_ok and not exc:
            files.append(path)
        else:
            excluded.append(rel)

    ai_notes = sorted(
        p for p in folder.rglob("*")
        if p.is_file() and p.suffix.lower() in TEXT_NOTES
        and any(h in p.name.lower() for h in TEXT_NOTE_HINTS)
    )

    rows: list[dict[str, Any]] = []
    for path in files:
        kind = path.suffix.lower().lstrip(".")
        rel = path.relative_to(folder).as_posix()
        try:
            if path.suffix.lower() == ".docx":
                res = check_docx(path, extra_terms)
            elif path.suffix.lower() == ".pdf":
                res = check_pdf(path, extra_terms)
            else:
                res = check_xlsx(path, extra_terms)
        except Exception as exc:
            res = {
                "wording": [], "comments": {}, "revisions": {}, "ai_residue": [],
                "ai": [], "internal_names": [], "errors": [str(exc)],
            }
        ok = file_pass("docx" if path.suffix.lower() == ".docx" else "pdf" if path.suffix.lower() == ".pdf" else "xlsx", res)
        rows.append({"file": rel, "kind": kind, "pass": ok, "result": res})

    name_rows: list[dict[str, Any]] = []
    for path in sorted(folder.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(folder).as_posix()
        if rel in excluded:
            continue
        if args.include and not any(fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(path.name, pat) for pat in args.include):
            continue
        issues = filename_issues(rel)
        name_rows.append({"file": rel, "name_pass": not issues, "name_issues": issues})

    places = collect_ai_places(folder, files, ai_notes)
    available_roles = set()
    for path in files:
        role = classify_file(path, folder)
        if role in ("manuscript", "cover_letter", "checklist_metadata", "portal_answers"):
            available_roles.add(role)
    for path in ai_notes:
        for role in classify_note(path.name):
            available_roles.add(role)
    ai_summary = {
        role: summarize_place(places[role], missing=role not in available_roles)
        for role in ("manuscript", "cover_letter", "checklist_metadata", "portal_answers")
    }
    if "cover_letter" not in available_roles:
        ai_summary["cover_letter"]["status"] = "NA"
    # cover_letter is optional; manuscript, checklist/metadata and portal answers are required.
    statuses = {role: ai_summary[role]["status"] for role in ai_summary if role != "cover_letter" or available_roles.__contains__("cover_letter")}
    disclosed = [role for role, st in statuses.items() if st == "DISCLOSED"]
    pending = [role for role, st in statuses.items() if st in ("PENDING", "INCOMPLETE")]
    missing_required = [role for role in ("manuscript", "checklist_metadata", "portal_answers") if role not in available_roles]
    ai_reasons: list[str] = []
    if pending:
        ai_reasons.append("unresolved AI status: " + ", ".join(pending))
    if disclosed:
        missing_disclosed = [role for role, st in statuses.items() if st != "DISCLOSED"]
        if missing_disclosed:
            ai_reasons.append("AI disclosed in " + ", ".join(disclosed) + " but not consistently in " + ", ".join(missing_disclosed))
        else:
            tool_sets = {role: tuple(ai_summary[role].get("tools", [])) for role in disclosed}
            if len(set(tool_sets.values())) > 1:
                ai_reasons.append("AI tool sets differ: " + json.dumps({k: list(v) for k, v in tool_sets.items()}, ensure_ascii=False))
    if missing_required:
        ai_reasons.append("missing AI evidence source: " + ", ".join(missing_required))
    ai_pass = not ai_reasons
    names_pass = all(row["name_pass"] for row in name_rows)
    internal_names_pass = all(not row["result"].get("internal_names") for row in rows)
    overall_pass = ai_pass and names_pass and internal_names_pass and all(row["pass"] for row in rows)

    if args.json:
        payload = {
            "folder": str(folder), "files": rows, "excluded": excluded,
            "file_names": name_rows,
            "ai_consistency": ai_summary, "ai_reasons": ai_reasons,
            "ai_pass": ai_pass, "names_pass": names_pass,
            "internal_names_pass": internal_names_pass, "overall_pass": overall_pass,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if overall_pass else 1

    print(f"Submission folder: {folder}")
    print(f"Scanned upload files: {len(rows)}; excluded: {len(excluded)}")
    if excluded:
        print("Excluded (not scanned): " + ", ".join(excluded))
    print()
    print("| File | Wording | Comments | Revisions | AI | Verdict |")
    print("|---|---|---|---|---|---|")
    for row in rows:
        res = row["result"]
        def st(ok: bool) -> str:
            return "PASS" if ok else "FAIL"
        w_ok = not res.get("wording") and not res.get("errors")
        c_ok = (res.get("comments", {}).get("count", 0) == 0) if row["kind"] != "docx" else (
            res.get("comments", {}).get("count", 0) == 0
        )
        if row["kind"] == "docx":
            rev = res.get("revisions", {})
            r_ok = not any(int(rev.get(k, 0)) for k in ("ins", "del", "delText")) and not rev.get("trackRevisions") and not rev.get("docprops")
        elif row["kind"] == "pdf":
            r_ok = not res.get("revisions", {}).get("pdf_metadata")
        else:
            rev = res.get("revisions", {})
            r_ok = not rev.get("revision_parts") and not rev.get("docprops")
        a_ok = not res.get("ai_residue")
        verdict = "PASS" if row["pass"] else "FAIL"
        print(f"| `{row['file']}` | {st(w_ok)} | {st(c_ok)} | {st(r_ok)} | {st(a_ok)} | {verdict} |")
    print()
    print("Evidence and hits:")
    for row in rows:
        res = row["result"]
        if res.get("errors"):
            print(f"- {row['file']}: ERROR " + "; ".join(res["errors"]))
        for hit in res.get("wording", []):
            print(f"- {row['file']}: wording `{hit['term']}` @ {hit['location']}: {hit['snippet']}")
        for key in ("parts", "markers", "annotations"):
            if res.get("comments", {}).get(key):
                print(f"- {row['file']}: comments {key}={res['comments'][key]}")
        rev = res.get("revisions", {})
        if any(int(rev.get(k, 0)) for k in ("ins", "del", "delText")) or rev.get("trackRevisions"):
            print(f"- {row['file']}: revisions ins={rev.get('ins', 0)} del={rev.get('del', 0)} delText={rev.get('delText', 0)} trackRevisions={rev.get('trackRevisions')}")
        if rev.get("docprops"):
            print(f"- {row['file']}: docProps " + "; ".join(rev["docprops"]))
        if rev.get("pdf_metadata"):
            print(f"- {row['file']}: PDF metadata " + "; ".join(rev["pdf_metadata"]))
        for hit in res.get("ai_residue", []):
            print(f"- {row['file']}: AI residue `{hit['term']}` @ {hit['location']}: {hit['snippet']}")
        for hit in res.get("internal_names", []):
            print(f"- {row['file']}: internal name `{hit['term']}` (`{hit['match']}`) @ {hit['location']}: {hit['snippet']}")
    print()
    print("AI-use consistency:")
    for role in ("manuscript", "cover_letter", "checklist_metadata", "portal_answers"):
        s = ai_summary[role]
        print(f"- {role}: {s['status']}" + (f" tools={s['tools']}" if s.get("tools") else ""))
    print(f"AI consistency: {'PASS' if ai_pass else 'FAIL'}" + (" — " + "; ".join(ai_reasons) if ai_reasons else ""))
    print("File name check:")
    name_bad = [row for row in name_rows if not row["name_pass"]]
    if not name_bad:
        print("- PASS: no suspicious spaces, temporary/duplicate suffixes, or non-ASCII characters in scanned upload file names")
    else:
        for row in name_bad:
            print(f"- {row['file']}: " + "; ".join(row["name_issues"]))
    print("Manuscript internal-name check:")
    name_hit_rows = [row for row in rows if row["result"].get("internal_names")]
    if not name_hit_rows:
        print("- PASS: no internal dataset codes, local paths, file extensions, or internal version/clean tokens in scanned upload text")
    else:
        for row in name_hit_rows:
            for hit in row["result"]["internal_names"]:
                print(f"- {row['file']}: `{hit['term']}` (`{hit['match']}`) @ {hit['location']}: {hit['snippet']}")
    print(f"OVERALL: {'PASS' if overall_pass else 'FAIL'}")
    return 0 if overall_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
