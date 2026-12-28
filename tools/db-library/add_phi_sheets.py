#!/usr/bin/env python3
"""Add the fixed lowercase `phi` worksheet to current subproject workbooks.

Tool contract
-------------
* Input root is the `_DataBase`-like root. Only active leaf workbooks are
  discovered: ``<root>/<family>/<slug>/<slug>.xlsx`` where ``<family>`` is a
  non-underscore family directory and ``<slug>`` is a leaf directory other than
  ``_PHI``/``__zip``/``paper`` (not starting with ``_``). Paper-only leaves,
  ``FinalData_*.xlsx``, ``__zip`` archives and ``_index.csv`` are outside this
  tool.
* The identity source is the family PHI database
  ``<root>/<family>/_PHI/<family>db``. The row order and key set come from
  ``<root>/<family>/<slug>/<slug>db`` table ``person`` (one ``phi`` row per
  ``person`` row, keyed by ``family_uid``). ``Patient_ID`` = ``uid`` =
  ``family_uid``. Values are mirrored as stored (no further masking or
  unmasking); a missing id record yields an empty identity block.
* The workbook is edited at the OOXML zip-member level: add one new worksheet
  part, add the workbook sheet entry, add one workbook relationship, and add
  one Content_Types override. Every other original zip member is copied
  byte-for-byte. Existing charts/formatting are therefore untouched.
* Idempotent: if a worksheet named ``phi`` (case-insensitive) already exists,
  the workbook is skipped and reported.
* Dry-run is the default. `--apply` is required to write. Output (stdout, JSON
  and optional Markdown report) contains only counts, hashes, and workbook
  labels; it never prints names, dates, identity numbers, or uids.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import sqlite3
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

OPC_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
SPREADSHEET_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
WORKSHEET_REL = SPREADSHEET_REL_NS + "/worksheet"
CONTENT_TYPES_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
WORKSHEET_CONTENT = "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"

PHI_SHEET = "phi"
PHI_HEADERS = (
    "Patient_ID", "uid", "Name", "Name_Suffix", "Sex", "BirthDate",
    "StudyDate", "Phone", "ID_Card", "Address", "Outpatient_No",
    "Inpatient_No", "Pathology_No", "Imaging_No", "Sample_No",
    "Physical_Exam_No", "MRN", "Other_No", "ID_Status", "Note",
)
# Columns whose non-empty value means the row "has a number" for the dry-run
# report. Address is a text field and is deliberately not counted here.
NUMBER_COLUMNS = (
    "Phone", "ID_Card", "Outpatient_No", "Inpatient_No", "Pathology_No",
    "Imaging_No", "Sample_No", "Physical_Exam_No", "MRN", "Other_No",
)
NUMBER_KIND_TO_FIELD = {
    "outpatient": "Outpatient_No",
    "inpatient": "Inpatient_No",
    "pathology": "Pathology_No",
    "imaging": "Imaging_No",
    "sample": "Sample_No",
    "mrn": "MRN",
    "other": "Other_No",
    "phone": "Phone",
}
# Direct id-table columns mirrored into the identity-number fields. `study_uid`
# is not one of the fixed phi columns; `misc_id` is the id-table miscellaneous
# number (schema-v1: 杂号; more values go to id_number kind='other').
ID_COLUMN_TO_FIELD = {
    "phone": "Phone",
    "outpatient_no": "Outpatient_No",
    "inpatient_no": "Inpatient_No",
    "pathology_no": "Pathology_No",
    "imaging_no": "Imaging_No",
    "sample_no": "Sample_No",
    "mrn": "MRN",
    "misc_id": "Other_No",
}
ID_COLUMNS = (
    "name", "sex", "birth_date", "id_card", "phone", "address",
    "outpatient_no", "inpatient_no", "pathology_no", "imaging_no",
    "sample_no", "mrn", "misc_id", "id_status", "note",
)


class ToolError(RuntimeError):
    """Error safe to surface: it never contains identity values."""


@dataclass(frozen=True)
class BookPlan:
    family: str
    leaf: str
    workbook: Path
    rows: int
    rows_with_name: int
    rows_with_numbers: int
    original_sha256: str
    status: str
    existing_phi_sheet: str | None = None
    new_sha256: str | None = None
    error: str | None = None

    def to_public_dict(self) -> dict:
        return {
            "family": self.family,
            "leaf": self.leaf,
            "workbook": self.workbook.as_posix(),
            "rows": self.rows,
            "rows_with_name": self.rows_with_name,
            "rows_with_numbers": self.rows_with_numbers,
            "original_sha256": self.original_sha256,
            "status": self.status,
            "new_sha256": self.new_sha256,
            "error": self.error,
        }


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    text = str(value)
    return "" if text.strip() == "" else text


def discover_leaf_workbooks(root: Path) -> list[tuple[str, str, Path]]:
    """Return (family, leaf, workbook) for active leaf workbooks, sorted."""
    root = Path(root)
    if not root.is_dir():
        raise ToolError(f"root not found: {root}")
    out: list[tuple[str, str, Path]] = []
    for family_dir in sorted(root.iterdir(), key=lambda p: p.name):
        if not family_dir.is_dir() or family_dir.name.startswith("_"):
            continue
        for leaf_dir in sorted(family_dir.iterdir(), key=lambda p: p.name):
            if not leaf_dir.is_dir() or leaf_dir.name.startswith("_"):
                continue
            if leaf_dir.name in {"_PHI", "__zip", "paper"}:
                continue
            wb = leaf_dir / f"{leaf_dir.name}.xlsx"
            if wb.is_file():
                out.append((family_dir.name, leaf_dir.name, wb))
    return out


def _read_person_uids(leaf_db: Path) -> list[str]:
    if not leaf_db.is_file():
        raise ToolError(f"leaf db missing: {leaf_db.name}")
    uri = f"file:{leaf_db.as_posix()}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    try:
        has_person = con.execute(
            "select 1 from sqlite_master where type='table' and name='person'"
        ).fetchone()
        if not has_person:
            raise ToolError(f"person table missing in leaf db: {leaf_db.name}")
        cols = {row[1] for row in con.execute("PRAGMA table_info(person)")}
        if "family_uid" not in cols:
            raise ToolError(f"person.family_uid missing in leaf db: {leaf_db.name}")
        try:
            rows = con.execute("select family_uid from person order by rowid").fetchall()
        except sqlite3.OperationalError:
            rows = con.execute("select family_uid from person").fetchall()
    finally:
        con.close()
    uids = [_cell_text(r[0]) for r in rows]
    if any(not uid for uid in uids):
        raise ToolError(f"person.family_uid contains a blank value in {leaf_db.name}")
    if len(set(uids)) != len(uids):
        raise ToolError(f"person.family_uid has duplicates in {leaf_db.name}")
    return uids


def _read_family_identity(family_db: Path | None) -> tuple[dict[str, dict], dict[str, dict[str, list[str]]], str | None]:
    """Read only the identity data needed for phi; never print it.

    Returns (id_by_uid, numbers_by_uid_kind, note). If the PHI db or id table is
    absent, returns empty maps (an unknown/animal uid still gets a phi row).
    """
    if family_db is None or not family_db.is_file():
        return {}, {}, "phi db absent or not found; identity columns left blank"
    uri = f"file:{family_db.as_posix()}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    try:
        tables = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        id_by_uid: dict[str, dict] = {}
        numbers: dict[str, dict[str, list[str]]] = {}
        if "id" in tables:
            cols = [r[1] for r in con.execute("PRAGMA table_info(id)")]
            if "family_uid" not in cols:
                raise ToolError(f"id.family_uid missing in PHI db: {family_db.name}")
            wanted = ["family_uid"] + [c for c in ID_COLUMNS if c in cols]
            sql = "select " + ", ".join(f'"{c}"' for c in wanted) + " from id"
            for row in con.execute(sql):
                uid = _cell_text(row[0])
                if not uid:
                    continue
                if uid in id_by_uid:
                    raise ToolError(f"duplicate id.family_uid in PHI db: {family_db.name}")
                id_by_uid[uid] = dict(zip(wanted, row))
        if "id_number" in tables:
            num_cols = {r[1] for r in con.execute("PRAGMA table_info(id_number)")}
            if not {"family_uid", "kind", "value"}.issubset(num_cols):
                raise ToolError(f"id_number schema incomplete in PHI db: {family_db.name}")
            for uid_raw, kind_raw, value_raw in con.execute(
                "select family_uid, kind, value from id_number"
            ):
                uid = _cell_text(uid_raw)
                kind = _cell_text(kind_raw).lower()
                value = _cell_text(value_raw)
                if not uid or not value:
                    continue
                if kind not in NUMBER_KIND_TO_FIELD:
                    raise ToolError(
                        f"unsupported id_number kind in {family_db.name}: {kind!r}; "
                        "extend the fixed phi mapping before running"
                    )
                numbers.setdefault(uid, {}).setdefault(NUMBER_KIND_TO_FIELD[kind], []).append(value)
        return id_by_uid, numbers, None
    finally:
        con.close()


def _combined(values: list[str]) -> str:
    """Deduplicate and stable-sort multiple same-kind values; join with '; '."""
    cleaned = [v for v in values if _cell_text(v) != ""]
    if not cleaned:
        return ""
    return "; ".join(sorted(set(cleaned)))


def build_phi_rows(root: Path, family: str, leaf: str) -> list[dict[str, str]]:
    """Build phi rows from the leaf person table and family PHI database."""
    root = Path(root)
    leaf_db = root / family / leaf / f"{leaf}db"
    family_db = root / family / "_PHI" / f"{family}db"
    uids = _read_person_uids(leaf_db)
    id_by_uid, numbers, _ = _read_family_identity(family_db if family_db.is_file() else None)
    rows: list[dict[str, str]] = []
    for uid in uids:
        id_row = id_by_uid.get(uid)
        if id_row is None:
            # No id record (animal / no-PHI family / missing identity): the row
            # is still present, keyed by the person uid, with identity blank.
            blank = {header: "" for header in PHI_HEADERS}
            blank["Patient_ID"] = uid
            blank["uid"] = uid
            rows.append(blank)
            continue
        row: dict[str, str] = {}
        row["Patient_ID"] = uid
        row["uid"] = uid
        row["Name"] = _cell_text(id_row.get("name"))
        row["Name_Suffix"] = ""
        row["Sex"] = _cell_text(id_row.get("sex"))
        row["BirthDate"] = _cell_text(id_row.get("birth_date"))
        row["StudyDate"] = ""
        row["Phone"] = _combined(
            [_cell_text(id_row.get("phone"))] + numbers.get(uid, {}).get("Phone", [])
        )
        row["ID_Card"] = _cell_text(id_row.get("id_card"))
        row["Address"] = _cell_text(id_row.get("address"))
        for id_col, field_name in ID_COLUMN_TO_FIELD.items():
            if field_name in ("Phone",):
                continue  # Phone already merged with id_number kind='phone' above
            row[field_name] = _combined(
                [_cell_text(id_row.get(id_col))] + numbers.get(uid, {}).get(field_name, [])
            )
        row["Physical_Exam_No"] = ""
        row["ID_Status"] = _cell_text(id_row.get("id_status"))
        row["Note"] = _cell_text(id_row.get("note"))
        # Ensure the exact fixed heading order and no extra keys.
        rows.append({header: row.get(header, "") for header in PHI_HEADERS})
    return rows


def summarize_rows(rows: list[dict[str, str]]) -> tuple[int, int, int]:
    rows_with_name = sum(1 for row in rows if _cell_text(row.get("Name")))
    rows_with_numbers = sum(
        1 for row in rows if any(_cell_text(row.get(col)) for col in NUMBER_COLUMNS)
    )
    return len(rows), rows_with_name, rows_with_numbers


def _col_letter(index: int) -> str:
    out = ""
    n = index + 1
    while n:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _sheet_xml(rows: list[dict[str, str]]) -> bytes:
    """Minimal valid worksheet using inline strings (no sharedStrings edit)."""
    last_row = len(rows) + 1
    chunks = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        f'<dimension ref="A1:{_col_letter(len(PHI_HEADERS) - 1)}{last_row}"/>',
        '<sheetViews><sheetView workbookViewId="0"/></sheetViews>',
        '<sheetFormatPr defaultRowHeight="15"/>',
        '<sheetData>',
    ]

    def row_xml(row_idx: int, values: tuple[str, ...] | dict[str, str]) -> str:
        cells = []
        if isinstance(values, dict):
            iterable = [(i, values.get(h, "")) for i, h in enumerate(PHI_HEADERS)]
        else:
            iterable = list(enumerate(values))
        for col, value in iterable:
            text = _cell_text(value)
            if text == "":
                continue
            ref = f"{_col_letter(col)}{row_idx}"
            cells.append(
                f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">'
                f'{escape(text)}</t></is></c>'
            )
        return f'<row r="{row_idx}">{"".join(cells)}</row>'

    chunks.append(row_xml(1, PHI_HEADERS))
    for idx, row in enumerate(rows, start=2):
        chunks.append(row_xml(idx, row))
    chunks.append("</sheetData>")
    chunks.append('<pageMargins left="0.7" right="0.7" top="0.75" bottom="0.75" header="0.3" footer="0.3"/>')
    chunks.append("</worksheet>")
    return "".join(chunks).encode("utf-8")


def _sheet_names(doc_xml: bytes) -> list[str]:
    root = ET.fromstring(doc_xml)
    names: list[str] = []
    for elem in root.iter():
        if _local(elem.tag) in {"sheet", "chartsheet"}:
            name = elem.attrib.get("name")
            if name is not None:
                names.append(name)
    return names


def _max_sheet_id(doc_xml: bytes) -> int:
    root = ET.fromstring(doc_xml)
    values = []
    for elem in root.iter():
        val = elem.attrib.get("sheetId")
        if val is not None and val.isdigit():
            values.append(int(val))
    return max(values, default=0)


def _max_rel_id(rels_xml: bytes) -> int:
    root = ET.fromstring(rels_xml)
    values = []
    for elem in root.iter():
        if _local(elem.tag) == "Relationship":
            rid = elem.attrib.get("Id") or ""
            m = re.fullmatch(r"rId(\d+)", rid)
            if m:
                values.append(int(m.group(1)))
    return max(values, default=0)


def _next_sheet_number(zip_names: set[str]) -> int:
    nums = []
    for name in zip_names:
        m = re.fullmatch(r"xl/worksheets/sheet(\d+)\.xml", name)
        if m:
            nums.append(int(m.group(1)))
    n = max(nums, default=0) + 1
    while f"xl/worksheets/sheet{n}.xml" in zip_names:
        n += 1
    return n


def _insert_before(xml_text: str, closing: str, fragment: str, what: str) -> str:
    if closing not in xml_text:
        raise ToolError(f"cannot find {closing} in {what}")
    return xml_text.replace(closing, fragment + closing, 1)


def _new_workbook_parts(
    doc_xml: bytes, rels_xml: bytes, ct_xml: bytes, zip_names: set[str], rows: list[dict[str, str]]
) -> tuple[dict[str, bytes], str]:
    existing_names = _sheet_names(doc_xml)
    if any(n.strip().lower() == PHI_SHEET for n in existing_names):
        raise ToolError(f"worksheet {PHI_SHEET!r} already exists (case-insensitive)")
    sheet_no = _next_sheet_number(zip_names)
    sheet_part = f"xl/worksheets/sheet{sheet_no}.xml"
    rid = f"rId{_max_rel_id(rels_xml) + 1}"
    sheet_id = _max_sheet_id(doc_xml) + 1

    doc_text = doc_xml.decode("utf-8")
    sheet_fragment = (
        f'<sheet xmlns:r="{SPREADSHEET_REL_NS}" name="{PHI_SHEET}" '
        f'sheetId="{sheet_id}" state="visible" r:id="{rid}"/>'
    )
    if "</sheets>" in doc_text:
        doc_text = doc_text.replace("</sheets>", sheet_fragment + "</sheets>", 1)
    elif re.search(r"<sheets\s*/>", doc_text):
        doc_text = re.sub(r"<sheets\s*/>", f"<sheets>{sheet_fragment}</sheets>", doc_text, count=1)
    else:
        raise ToolError("cannot locate sheets element in xl/workbook.xml")

    rels_text = rels_xml.decode("utf-8")
    rel_fragment = (
        f'<Relationship Id="{rid}" '
        f'Type="{WORKSHEET_REL}" Target="worksheets/sheet{sheet_no}.xml"/>'
    )
    rels_text = _insert_before(rels_text, "</Relationships>", rel_fragment, "xl/_rels/workbook.xml.rels")

    ct_text = ct_xml.decode("utf-8")
    ct_fragment = (
        f'<Override PartName="/{sheet_part}" ContentType="{WORKSHEET_CONTENT}"/>'
    )
    ct_text = _insert_before(ct_text, "</Types>", ct_fragment, "[Content_Types].xml")

    return {
        "xl/workbook.xml": doc_text.encode("utf-8"),
        "xl/_rels/workbook.xml.rels": rels_text.encode("utf-8"),
        "[Content_Types].xml": ct_text.encode("utf-8"),
        sheet_part: _sheet_xml(rows),
    }, sheet_part


def _write_xlsx_ooxml(src: Path, new_parts: dict[str, bytes], sheet_part: str) -> None:
    """Rewrite xlsx adding/replacing only the given OOXML members; atomic replace."""
    stat = src.stat()
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=src.parent, prefix=f".{src.stem}.phi-", suffix=".tmp", delete=False
        ) as fh:
            tmp_path = Path(fh.name)
        with zipfile.ZipFile(src, "r") as zin, zipfile.ZipFile(tmp_path, "w") as zout:
            orig = {}
            for info in zin.infolist():
                data = zin.read(info.filename)
                orig[info.filename] = data
                payload = new_parts.get(info.filename, data)
                zout.writestr(info, payload)
            new_info = zipfile.ZipInfo(sheet_part, date_time=datetime.now().timetuple()[:6])
            new_info.compress_type = zipfile.ZIP_DEFLATED
            zout.writestr(new_info, new_parts[sheet_part])
        os.chmod(tmp_path, stat.st_mode)
        os.replace(tmp_path, src)
        tmp_path = None
        _verify_written(src, orig, new_parts, sheet_part)
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except FileNotFoundError:
                pass


def _verify_written(src: Path, orig: dict[str, bytes], new_parts: dict[str, bytes], sheet_part: str) -> None:
    with zipfile.ZipFile(src, "r") as z:
        names = set(z.namelist())
        if not set(orig).issubset(names):
            raise ToolError("write verification failed: original zip member lost")
        if sheet_part not in names:
            raise ToolError("write verification failed: phi worksheet part missing")
        for name, data in orig.items():
            if name in new_parts:
                if z.read(name) != new_parts[name]:
                    raise ToolError("write verification failed: modified OOXML part mismatch")
            else:
                if z.read(name) != data:
                    raise ToolError("write verification failed: unrelated zip member changed")
    # Re-open workbook.xml to confirm the sheet entry and relation resolve.
    with zipfile.ZipFile(src, "r") as z:
        custom = z.read("xl/workbook.xml")
        if not any(n.strip().lower() == PHI_SHEET for n in _sheet_names(custom)):
            raise ToolError("write verification failed: phi sheet entry not visible in workbook.xml")


def _family_phi_db(root: Path, family: str) -> Path | None:
    p = root / family / "_PHI" / f"{family}db"
    return p if p.is_file() else None


def plan_workbook(root: Path, family: str, leaf: str, workbook: Path) -> BookPlan:
    original_hash = _sha256(workbook)
    try:
        with zipfile.ZipFile(workbook, "r") as z:
            existing_sheet = next(
                (n for n in _sheet_names(z.read("xl/workbook.xml")) if n.strip().lower() == PHI_SHEET),
                None,
            )
        rows = build_phi_rows(root, family, leaf)
        rc, rn, rno = summarize_rows(rows)
        status = "would_skip_existing" if existing_sheet is not None else "would_add"
        return BookPlan(family, leaf, workbook, rc, rn, rno, original_hash, status, existing_sheet)
    except ToolError as exc:
        # A plan failure must not leak row values. The error text is controlled
        # by this module and contains only paths / schema / kind labels.
        rows_error = str(exc)
        try:
            with zipfile.ZipFile(workbook, "r") as z:
                existing_sheet = next(
                    (n for n in _sheet_names(z.read("xl/workbook.xml")) if n.strip().lower() == PHI_SHEET),
                    None,
                )
        except Exception:
            existing_sheet = None
        return BookPlan(family, leaf, workbook, 0, 0, 0, original_hash, "error", existing_sheet, error=rows_error)


def apply_plan(root: Path, plan: BookPlan) -> BookPlan:
    if plan.status == "would_skip_existing":
        return BookPlan(plan.family, plan.leaf, plan.workbook, plan.rows, plan.rows_with_name,
                        plan.rows_with_numbers, plan.original_sha256, "skipped_existing",
                        plan.existing_phi_sheet)
    if plan.status == "error":
        return plan
    try:
        rows = build_phi_rows(root, plan.family, plan.leaf)
        with zipfile.ZipFile(plan.workbook, "r") as z:
            names = set(z.namelist())
            doc = z.read("xl/workbook.xml")
            rels = z.read("xl/_rels/workbook.xml.rels")
            ct = z.read("[Content_Types].xml")
        new_parts, sheet_part = _new_workbook_parts(doc, rels, ct, names, rows)
        _write_xlsx_ooxml(plan.workbook, new_parts, sheet_part)
        return BookPlan(plan.family, plan.leaf, plan.workbook, plan.rows, plan.rows_with_name,
                        plan.rows_with_numbers, plan.original_sha256, "written",
                        new_sha256=_sha256(plan.workbook))
    except ToolError as exc:
        return BookPlan(plan.family, plan.leaf, plan.workbook, plan.rows, plan.rows_with_name,
                        plan.rows_with_numbers, plan.original_sha256, "error", error=str(exc))


def _run(root: Path, apply: bool) -> list[BookPlan]:
    plans = []
    for family, leaf, workbook in discover_leaf_workbooks(root):
        plan = plan_workbook(root, family, leaf, workbook)
        plans.append(apply_plan(root, plan) if apply else plan)
    return plans


def _totals(plans: list[BookPlan]) -> dict:
    return {
        "workbook_count": len(plans),
        "would_add": sum(1 for p in plans if p.status == "would_add"),
        "skipped_existing": sum(1 for p in plans if p.status in {"skipped_existing", "would_skip_existing"}),
        "written": sum(1 for p in plans if p.status == "written"),
        "errors": sum(1 for p in plans if p.status == "error"),
        "total_rows": sum(p.rows for p in plans),
        "total_rows_with_name": sum(p.rows_with_name for p in plans),
        "total_rows_with_numbers": sum(p.rows_with_numbers for p in plans),
    }


def _write_markdown_report(path: Path, root: Path, apply: bool, plans: list[BookPlan]) -> None:
    totals = _totals(plans)
    lines = [
        "# `phi` worksheet dry-run report" if not apply else "# `phi` worksheet apply report",
        "",
        f"- Mode: {'apply' if apply else 'dry-run (no workbook writes)'}",
        f"- Root: `{root}`",
        f"- Workbooks discovered: {totals['workbook_count']}",
        f"- Existing `phi` skipped: {totals['skipped_existing']}",
        f"- Would add / written: {totals['would_add'] if not apply else totals['written']}",
        f"- Errors: {totals['errors']}",
        f"- Total person / phi rows: {totals['total_rows']}",
        f"- Rows with a non-empty Name: {totals['total_rows_with_name']}",
        f"- Rows with at least one identity number: {totals['total_rows_with_numbers']}",
        "",
        "`rows_with_numbers` counts rows with at least one non-empty value among "
        "`Phone`, `ID_Card`, `Outpatient_No`, `Inpatient_No`, `Pathology_No`, "
        "`Imaging_No`, `Sample_No`, `Physical_Exam_No`, `MRN`, and `Other_No`; it "
        "does not count `Address`.",
        "",
        "| family | leaf | rows | rows_with_name | rows_with_numbers | original_sha256 | status |",
        "|---|---|---:|---:|---:|---|---|",
    ]
    for plan in plans:
        lines.append(
            f"| {plan.family} | {plan.leaf} | {plan.rows} | {plan.rows_with_name} | "
            f"{plan.rows_with_numbers} | `{plan.original_sha256}` | {plan.status} |"
        )
    if totals["errors"]:
        lines += ["", "## Errors", ""]
        for plan in plans:
            if plan.error:
                lines.append(f"- {plan.family}/{plan.leaf}: {plan.error}")
    lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Add the fixed phi worksheet to current subproject workbooks")
    ap.add_argument("--root", default=os.environ.get("PHI_SHEET_ROOT") or os.environ.get("DB5T_RAW"),
                    help="DataBase root (default: PHI_SHEET_ROOT or DB5T_RAW)")
    grp = ap.add_mutually_exclusive_group()
    grp.add_argument("--dry-run", action="store_true", help="report counts/hashes only; never write (default)")
    grp.add_argument("--apply", action="store_true", help="write the phi worksheet into each workbook")
    ap.add_argument("--json", action="store_true", help="emit machine-readable counts/hashes JSON")
    ap.add_argument("--report-md", metavar="PATH", help="optional local report path (counts/hashes only)")
    args = ap.parse_args(argv)
    if not args.root:
        ap.error("--root is required (or set PHI_SHEET_ROOT / DB5T_RAW)")
    root = Path(args.root)
    apply = bool(args.apply)
    try:
        plans = _run(root, apply)
    except ToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    totals = _totals(plans)
    payload = {
        "mode": "apply" if apply else "dry-run",
        "root": root.as_posix(),
        "phi_headers": list(PHI_HEADERS),
        "totals": totals,
        "books": [p.to_public_dict() for p in plans],
    }
    if args.report_md:
        _write_markdown_report(Path(args.report_md), root, apply, plans)
    if args.json:
        import json
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"mode={'apply' if apply else 'dry-run'} root={root} workbooks={totals['workbook_count']} "
              f"would_add={totals['would_add']} written={totals['written']} "
              f"skipped_existing={totals['skipped_existing']} errors={totals['errors']} "
              f"rows={totals['total_rows']} name_rows={totals['total_rows_with_name']} "
              f"number_rows={totals['total_rows_with_numbers']}")
        for p in plans:
            line = (f"[{p.status}] {p.family}/{p.leaf} rows={p.rows} "
                    f"name_rows={p.rows_with_name} number_rows={p.rows_with_numbers} "
                    f"sha256={p.original_sha256}")
            if p.new_sha256:
                line += f" new_sha256={p.new_sha256}"
            if p.error:
                line += f" error={p.error}"
            print(line)
    return 1 if totals["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
