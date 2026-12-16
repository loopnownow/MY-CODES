"""Standard v1 clinical extraction pipeline.

Rules, enum maps and unit conversions live in the global dictionary
``{RAW}\\Family\\dict.db``.  This module only *reads* that database.  Extraction
results are staged in a project library DB (``<slug>db``) in the
``extract_run`` / ``extract_hit`` / ``extract_review`` tables; a separate
``promote`` step is the only place that writes to ``clin`` and it records
``extract_apply``.

Contract (``standard-v1-extract-rules.md``):

    txt/docx/pdf -> normalize (superscripts first, NFKC, µ/μ -> u,
    full/half width, whitespace) -> label-anchored regex (named groups
    value/unit/op/qualifier) -> numeric parse (thousands, comparators, ranges,
    ±) -> SI conversion -> round to dict.decimals -> enum mapping ->
    plausibility -> staging -> review -> promote.

Never writes ``cln``/``clin`` from extraction.  PHI fields are never promoted.
Values with a comparator (``<``/``>``/``<=``/``>=``) are staged for review and
are not promoted unless ``allow_censored`` is explicitly requested.
"""
from __future__ import annotations

import bisect
import hashlib
import json
import math
import os
import re
import sqlite3
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Iterable, Optional

from modules.utils.extract_schema import STAGING_DDL, STAGING_INDEX_DDL, STAGING_VERSION

MISSING = "Missing"

# Canonical ids that identify people / contact details / dates.  They must never
# reach ``clin`` through extraction.  (Phone / address / admission numbers are
# not canonical ids in the v1 dictionary; the column-token guard below covers
# them if an override ever targets such a column.)
PHI_CANONICAL_IDS = frozenset({
    "id.patient_id",
    "id.name",
    "id.birth_date",
    "id.exam_date",
})
PHI_COLUMN_TOKENS = (
    "name",
    "id_card",
    "idcard",
    "phone",
    "tel",
    "address",
    "admission",
    "inpatient",
    "outpatient",
    "mrn",
    "birth_date",
    "exam_date",
    "pathology_no",
    "imaging_no",
    "sample_no",
)

_SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻", "0123456789+-")
_MISSING_TOKEN_RE = re.compile(
    r"^(?:未查|未做|未测|未检|未报告|未报|未提供|未检验|"
    r"not\s+reported|not\s+done|N/?A|暂无|—|–)\s*$",
    re.IGNORECASE,
)
_NEGATION_QUALIFIERS = frozenset({
    "否认", "无", "未见", "未发现", "未患", "排除", "不伴", "没有", "未", "no", "negative",
})

# Normalised unit spellings (lower-case lookup -> display token).  The display
# token matches the ``unit_si`` strings used by the global dictionary.
_UNIT_CANON = {
    "g/dl": "g/dL",
    "mg/dl": "mg/dL",
    "ng/ml": "ng/mL",
    "pg/ml": "pg/mL",
    "ug/ml": "ug/mL",
    "u/ml": "U/mL",
    "iu/ml": "IU/mL",
    "miu/ml": "mIU/mL",
    "u/l": "U/L",
    "iu/l": "IU/L",
    "miu/l": "mIU/L",
    "ku/l": "kU/L",
    "mg/l": "mg/L",
    "g/l": "g/L",
    "ug/l": "ug/L",
    "mmol/l": "mmol/L",
    "umol/l": "umol/L",
    "nmol/l": "nmol/L",
    "pmol/l": "pmol/L",
    "mol/l": "mol/L",
    "ml/min/1.73m2": "mL/min/1.73m2",
    "ml/min/1.73m^2": "mL/min/1.73m2",
    "mmhg": "mmHg",
    "kpa": "kPa",
    "cm": "cm",
    "kg": "kg",
    "kg/m2": "kg/m2",
    "109/l": "10^9/L",
    "1012/l": "10^12/L",
    "10^9/l": "10^9/L",
    "10^12/l": "10^12/L",
    "/ul": "/uL",
    "/mm3": "/mm3",
    "k/ul": "K/uL",
    "/hp": "/HP",
    "/lp": "/LP",
    "mg/lfeu": "mg/L FEU",
    "mg/lddu": "mg/L DDU",
    "s": "s",
    "sec": "s",
    "seconds": "s",
    "ratio": "ratio",
    "%": "%",
    "pg": "pg",
    "fl": "fL",
    "ml": "mL",
}


class ExtractionError(RuntimeError):
    """Raised for missing dependencies, bad rules, or unsafe DB operations."""


# ---------------------------------------------------------------------------
# Text / number / unit primitives
# ---------------------------------------------------------------------------


def normalize_text(text: Any) -> str:
    """Normalise document text per the v1 contract.

    Order matters: superscripts are expanded *before* NFKC; ``µ``/``μ`` become
    ASCII ``u``; NFKC folds full-width forms; whitespace is collapsed but
    newlines are preserved so provenance line numbers remain meaningful.
    """
    s = str(text or "")
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = s.translate(_SUPERSCRIPTS)
    s = s.replace("µ", "u").replace("μ", "u")
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("\u3000", " ")
    s = re.sub(r"[ \t]+", " ", s)
    s = "\n".join(line.rstrip() for line in s.split("\n"))
    return s.strip("\n")


def normalize_unit(unit: Any) -> str:
    """Return a canonical comparison token for a unit string."""
    s = str(unit or "").strip()
    if not s:
        return ""
    s = s.replace("µ", "u").replace("μ", "u")
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("\u3000", "").replace(" ", "")
    s = s.replace("×", "").replace("＊", "").replace("*", "^")
    low = s.lower()
    return _UNIT_CANON.get(low, s)


def _norm_token(value: Any) -> str:
    s = unicodedata.normalize("NFKC", str(value or ""))
    s = s.strip().lower()
    s = re.sub(r"\s+", " ", s)
    return s


def round_value(value: float, decimals: Optional[int]) -> Optional[float]:
    """Round half-up to the dictionary's ``decimals``."""
    if decimals is None:
        return None
    try:
        dec = Decimal(str(value))
        quantum = Decimal("1") if decimals <= 0 else Decimal("1").scaleb(-decimals)
        return float(dec.quantize(quantum, rounding=ROUND_HALF_UP))
    except (InvalidOperation, ValueError, TypeError):
        return None


_NUM_RE = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_RANGE_SEP = r"(?:[-~–—]|至|to)"
_RANGE_FULL_RE = re.compile(
    rf"^(?P<a>{_NUM_RE})\s*{_RANGE_SEP}\s*(?P<b>{_NUM_RE})$",
    re.IGNORECASE,
)


@dataclass
class NumberParse:
    value: float
    value2: Optional[float] = None
    is_range: bool = False
    note: Optional[str] = None
    raw2: Optional[str] = None


def parse_number(raw: Any, *, allow_range: bool = False) -> Optional[NumberParse]:
    """Parse a numeric capture.

    * thousands separators are stripped;
    * ``±`` (mean±SD) is always rejected, as required by the contract;
    * a range (``9-50``) is rejected unless ``allow_range`` is true, in which
      case ``value`` is the low end and ``value2`` the high end (staged for
      review, never auto-promoted);
    * comparators are captured by the named ``op`` group, not here.
    """
    s = str(raw or "").strip()
    if not s:
        return None
    if "±" in s:
        return None
    m = _RANGE_FULL_RE.match(s)
    if m:
        if not allow_range:
            return None
        try:
            a = float(m.group("a").replace(",", ""))
            b = float(m.group("b").replace(",", ""))
        except ValueError:
            return None
        if b < a:
            return None
        return NumberParse(a, b, True, "range", m.group("b"))
    if re.search(_RANGE_SEP, s):
        return None
    try:
        return NumberParse(float(s.replace(",", "")))
    except ValueError:
        return None


def _num_re(v: Any) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return re.escape(str(v))
    if f.is_integer():
        return re.escape(str(int(f))) + r"(?:\.0+)?"
    return re.escape(format(f, "g"))


def build_reference_spans(text: str, ref_ranges: Iterable["RefRange"]) -> list[tuple[int, int]]:
    """Find reference-interval spans that extraction must not consume.

    Uses (a) explicit reference-range labels followed by a numeric interval and
    (b) numeric intervals known from the global ``ref_range`` table.  Values
    are not judged abnormal from the RI; the RI is only used to exclude RI
    text and to guard against negative lab values.
    """
    spans: list[tuple[int, int]] = []
    label_re = re.compile(
        r"(?:参考范围|参考区间|参考值|正常值|正常范围|reference\s*(?:range|interval|value))"
        r"\s*[：:]?\s*",
        re.IGNORECASE,
    )
    range_re = re.compile(
        rf"({_NUM_RE})\s*{_RANGE_SEP}\s*({_NUM_RE})", re.IGNORECASE
    )
    for m in label_re.finditer(text):
        mm = range_re.search(text, m.end(), min(len(text), m.end() + 80))
        if mm:
            spans.append((mm.start(1), mm.end(2)))
    for rr in ref_ranges or []:
        if rr.ref_low is None or rr.ref_high is None:
            continue
        pat = _num_re(rr.ref_low) + r"\s*" + _RANGE_SEP + r"\s*" + _num_re(rr.ref_high)
        for m in re.finditer(pat, text, re.IGNORECASE):
            spans.append((m.start(), m.end()))
    return _merge_spans(spans)


def _merge_spans(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    ordered = sorted(span for span in spans if span[1] > span[0])
    merged: list[tuple[int, int]] = []
    for start, end in ordered:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _overlaps(start: int, end: int, spans: Iterable[tuple[int, int]]) -> bool:
    return any(start < s_end and end > s_start for s_start, s_end in spans)


def _is_missing_token(value: Any) -> bool:
    s = str(value or "").strip()
    return bool(s) and bool(_MISSING_TOKEN_RE.match(s))


def _flags_to_re(flags: Any) -> int:
    out = 0
    for ch in str(flags or ""):
        if ch == "i":
            out |= re.IGNORECASE
        elif ch == "m":
            out |= re.MULTILINE
        elif ch == "s":
            out |= re.DOTALL
        elif ch == "x":
            out |= re.VERBOSE
        elif ch:
            raise ExtractionError(f"unsupported regex flag {ch!r}")
    return out


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def new_run_id() -> str:
    return "run_" + datetime.now().strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:8]


def _fetch_dicts(conn: sqlite3.Connection, sql: str, params: Any = ()) -> list[dict]:
    cur = conn.execute(sql, params)
    cols = [d[0] for d in (cur.description or [])]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


# ---------------------------------------------------------------------------
# Dictionary model
# ---------------------------------------------------------------------------


@dataclass
class ItemMeta:
    decimals: Optional[int] = None
    unit_si: Optional[str] = None
    cluster: Optional[str] = None
    full_name: Optional[str] = None
    standard_name: Optional[str] = None
    enum_id: Optional[str] = None
    standard_version: Optional[str] = None


@dataclass
class EnumMapRow:
    enum_id: str
    src_value_norm: str
    norm_value: str
    match_kind: str = "exact"
    priority: int = 100
    review: int = 0
    active: int = 1


@dataclass
class UnitConversion:
    item_id: str
    from_unit: str
    to_unit: str
    factor: Optional[str] = None
    offset: str = "0"
    exact: int = 1
    blocked_reason: Optional[str] = None
    source: Optional[str] = None


@dataclass
class RefRange:
    canonical_id: str
    unit_si: Optional[str] = None
    ref_low: Optional[float] = None
    ref_high: Optional[float] = None
    source_path_or_cite: Optional[str] = None
    confidence: Optional[str] = None


@dataclass
class Override:
    scope: str
    canonical_id: str
    rule_id: str = "*"
    target_table: Optional[str] = None
    target_column: Optional[str] = None
    decimals: Optional[int] = None
    unit_si: Optional[str] = None
    enum_id: Optional[str] = None
    plausible_low: Optional[float] = None
    plausible_high: Optional[float] = None
    match_mode: Optional[str] = None
    disabled: int = 0
    note: Optional[str] = None


@dataclass
class Rule:
    rule_id: str
    version: int
    canonical_id: str
    field_kind: str
    priority: int
    match_mode: str
    pattern: str
    flags: str = ""
    unit_default: Optional[str] = None
    require_unit: int = 0
    enum_id: Optional[str] = None
    allow_range: int = 0
    label_value: Optional[str] = None
    context_guard: Optional[str] = None
    review_when: Optional[str] = None
    status: str = "active"
    source: Optional[str] = None
    notes: Optional[str] = None
    updated_at: Optional[str] = None
    compiled: Any = field(init=False, repr=False, default=None)
    guard_compiled: Any = field(init=False, repr=False, default=None)

    def __post_init__(self) -> None:
        try:
            self.compiled = re.compile(self.pattern, _flags_to_re(self.flags))
            self.guard_compiled = (
                re.compile(self.context_guard, _flags_to_re(self.flags))
                if self.context_guard
                else None
            )
        except re.error as exc:
            raise ExtractionError(f"bad pattern for rule {self.rule_id}: {exc}") from exc


@dataclass
class Fixture:
    rule_id: str
    rule_version: int
    fixture_no: int
    polarity: str
    text: str
    expected_value: Optional[str] = None
    expected_unit: Optional[str] = None
    expect_hit: int = 1
    note: Optional[str] = None


@dataclass
class Block:
    text: str
    page: Optional[int] = None
    block_no: int = 1
    cell_row: Optional[int] = None
    cell_col: Optional[int] = None


@dataclass
class ExtractionResult:
    hits: list[dict]
    src_files: list[dict]
    snapshot_sha: str


def _rule_from_dict(row: dict) -> Rule:
    return Rule(
        rule_id=str(row["rule_id"]),
        version=int(row["version"]),
        canonical_id=str(row["canonical_id"]),
        field_kind=str(row["field_kind"]),
        priority=int(row.get("priority") or 100),
        match_mode=str(row.get("match_mode") or "first"),
        pattern=str(row["pattern"]),
        flags=str(row.get("flags") or ""),
        unit_default=row.get("unit_default"),
        require_unit=int(row.get("require_unit") or 0),
        enum_id=row.get("enum_id"),
        allow_range=int(row.get("allow_range") or 0),
        label_value=row.get("label_value"),
        context_guard=row.get("context_guard"),
        review_when=row.get("review_when"),
        status=str(row.get("status") or "active"),
        source=row.get("source"),
        notes=row.get("notes"),
        updated_at=row.get("updated_at"),
    )


def compute_rule_snapshot_sha(conn: sqlite3.Connection) -> str:
    """Hash rule/fixture/enum/unit/conversion metadata used by one run."""
    payload: dict[str, Any] = {}
    queries = {
        "extract_rule": "SELECT * FROM extract_rule WHERE status='active' ORDER BY rule_id, version",
        "extract_fixture": "SELECT * FROM extract_fixture ORDER BY rule_id, rule_version, fixture_no",
        "enum_set": "SELECT * FROM enum_set ORDER BY enum_id",
        "enum_map": "SELECT * FROM enum_map ORDER BY enum_id, src_value_norm",
        "unit_conversion": "SELECT * FROM unit_conversion ORDER BY item_id, from_unit, to_unit",
        "extract_override": "SELECT * FROM extract_override ORDER BY scope, canonical_id, rule_id",
    }
    for table, sql in queries.items():
        if _table_exists(conn, table):
            payload[table] = _fetch_dicts(conn, sql)
    if _table_exists(conn, "canonical_item"):
        payload["canonical_item"] = _fetch_dicts(
            conn,
            "SELECT * FROM canonical_item ORDER BY canonical_id, standard_version",
        )
    if _table_exists(conn, "dict"):
        payload["dict_meta"] = _fetch_dicts(
            conn,
            "SELECT DISTINCT canonical_id, decimals, unit_si, cluster, status FROM dict "
            "WHERE canonical_id IS NOT NULL AND canonical_id<>'' "
            "ORDER BY canonical_id, decimals, unit_si, cluster, status",
        )
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


@dataclass
class ExtractConfig:
    rules: list[Rule]
    fixtures: list[Fixture]
    enum_sets: dict[str, set[str]]
    enum_maps: dict[str, list[EnumMapRow]]
    conversions: dict[tuple[str, str, str], UnitConversion]
    item_meta: dict[str, ItemMeta]
    ref_ranges: dict[str, list[RefRange]]
    overrides: list[Override]
    targets: dict[tuple[str, str], set[tuple[str, str]]]
    targets_all: dict[str, set[tuple[str, str]]]
    canonical_items: dict[str, ItemMeta]
    snapshot_sha: str

    # -- loading ---------------------------------------------------------
    @classmethod
    def from_db(
        cls,
        db_path: str | os.PathLike[str],
        *,
        connection: Optional[sqlite3.Connection] = None,
    ) -> "ExtractConfig":
        own = connection is None
        if own:
            uri = Path(db_path).resolve().as_posix()
            try:
                conn = sqlite3.connect(f"file:{uri}?mode=ro", uri=True)
            except sqlite3.Error as exc:
                raise ExtractionError(f"cannot open dictionary DB read-only: {db_path}") from exc
        else:
            conn = connection
        try:
            if not _table_exists(conn, "extract_rule"):
                raise ExtractionError(
                    f"dictionary DB has no extract_rule table: {db_path}; run the dict migration first"
                )
            rules = [
                _rule_from_dict(r)
                for r in _fetch_dicts(
                    conn,
                    "SELECT * FROM extract_rule WHERE status='active' ORDER BY priority, rule_id, version",
                )
            ]
            fixtures = [
                Fixture(
                    rule_id=str(r["rule_id"]),
                    rule_version=int(r["rule_version"]),
                    fixture_no=int(r["fixture_no"]),
                    polarity=str(r["polarity"]),
                    text=str(r["text"]),
                    expected_value=r.get("expected_value"),
                    expected_unit=r.get("expected_unit"),
                    expect_hit=int(r.get("expect_hit") if r.get("expect_hit") is not None else 1),
                    note=r.get("note"),
                )
                for r in (
                    _fetch_dicts(
                        conn,
                        "SELECT * FROM extract_fixture ORDER BY rule_id, rule_version, fixture_no",
                    )
                    if _table_exists(conn, "extract_fixture")
                    else []
                )
            ]
            enum_sets: dict[str, set[str]] = {}
            if _table_exists(conn, "enum_set"):
                for row in _fetch_dicts(conn, "SELECT * FROM enum_set"):
                    enum_sets[str(row["enum_id"])] = {
                        v.strip() for v in str(row.get("values") or "").split("|") if v.strip()
                    }
            enum_maps: dict[str, list[EnumMapRow]] = {}
            if _table_exists(conn, "enum_map"):
                for row in _fetch_dicts(
                    conn, "SELECT * FROM enum_map WHERE active=1 ORDER BY enum_id, priority, src_value_norm"
                ):
                    em = EnumMapRow(
                        enum_id=str(row["enum_id"]),
                        src_value_norm=str(row["src_value_norm"]),
                        norm_value=str(row["norm_value"]),
                        match_kind=str(row.get("match_kind") or "exact"),
                        priority=int(row.get("priority") or 100),
                        review=int(row.get("review") or 0),
                        active=int(row.get("active") if row.get("active") is not None else 1),
                    )
                    enum_maps.setdefault(em.enum_id, []).append(em)
            conversions: dict[tuple[str, str, str], UnitConversion] = {}
            if _table_exists(conn, "unit_conversion"):
                for row in _fetch_dicts(conn, "SELECT * FROM unit_conversion"):
                    conv = UnitConversion(
                        item_id=str(row["item_id"]),
                        from_unit=str(row["from_unit"]),
                        to_unit=str(row["to_unit"]),
                        factor=row.get("factor"),
                        offset=str(row.get("offset") if row.get("offset") is not None else "0"),
                        exact=int(row.get("exact") if row.get("exact") is not None else 1),
                        blocked_reason=row.get("blocked_reason"),
                        source=row.get("source"),
                    )
                    conversions[
                        (conv.item_id, normalize_unit(conv.from_unit), normalize_unit(conv.to_unit))
                    ] = conv
            item_meta: dict[str, ItemMeta] = {}
            targets: dict[tuple[str, str], set[tuple[str, str]]] = {}
            targets_all: dict[str, set[tuple[str, str]]] = {}
            canonical_items: dict[str, ItemMeta] = {}
            if _table_exists(conn, "canonical_item"):
                for row in _fetch_dicts(
                    conn,
                    "SELECT canonical_id, standard_name, unit_si, decimals, enum_id, "
                    "cluster, status, standard_version FROM canonical_item "
                    "WHERE status='active' ORDER BY canonical_id, standard_version",
                ):
                    cid = str(row["canonical_id"])
                    dec = row.get("decimals")
                    try:
                        dec = int(dec) if dec is not None else None
                    except (TypeError, ValueError):
                        dec = None
                    canonical_items[cid] = ItemMeta(
                        decimals=dec,
                        unit_si=row.get("unit_si"),
                        cluster=row.get("cluster"),
                        full_name=row.get("standard_name"),
                        standard_name=row.get("standard_name"),
                        enum_id=row.get("enum_id"),
                        standard_version=row.get("standard_version"),
                    )
            if _table_exists(conn, "dict"):
                decimals: dict[str, set[int]] = {}
                units: dict[str, set[str]] = {}
                clusters: dict[str, set[str]] = {}
                full_names: dict[str, set[str]] = {}
                for row in _fetch_dicts(
                    conn,
                    "SELECT canonical_id, decimals, unit_si, cluster, full_name_en, scope, table_name, "
                    "column_name FROM dict WHERE canonical_id IS NOT NULL AND canonical_id<>''",
                ):
                    cid = str(row["canonical_id"])
                    if row.get("decimals") is not None:
                        try:
                            decimals.setdefault(cid, set()).add(int(row["decimals"]))
                        except (TypeError, ValueError):
                            pass
                    if row.get("unit_si"):
                        units.setdefault(cid, set()).add(str(row["unit_si"]))
                    if row.get("cluster"):
                        clusters.setdefault(cid, set()).add(str(row["cluster"]))
                    if row.get("full_name_en"):
                        full_names.setdefault(cid, set()).add(str(row["full_name_en"]))
                    if str(row.get("table_name") or "").lower() == "clin" and row.get("column_name"):
                        pair = (str(row["table_name"]), str(row["column_name"]))
                        targets.setdefault((cid, str(row.get("scope") or "")), set()).add(pair)
                        targets_all.setdefault(cid, set()).add(pair)
                for cid in set(decimals) | set(units) | set(clusters) | set(full_names) | set(canonical_items):
                    ds = decimals.get(cid, set())
                    us = units.get(cid, set())
                    cs = clusters.get(cid, set())
                    fs = full_names.get(cid, set())
                    definition = canonical_items.get(cid) or ItemMeta()
                    item_meta[cid] = ItemMeta(
                        decimals=next(iter(ds)) if len(ds) == 1 else definition.decimals,
                        unit_si=next(iter(us)) if len(us) == 1 else definition.unit_si,
                        cluster=next(iter(cs)) if len(cs) == 1 else definition.cluster,
                        full_name=(next(iter(fs)) if len(fs) == 1 else None) or definition.full_name,
                        standard_name=definition.standard_name,
                        enum_id=definition.enum_id,
                        standard_version=definition.standard_version,
                    )
            else:
                item_meta.update(canonical_items)
            ref_ranges: dict[str, list[RefRange]] = {}
            if _table_exists(conn, "ref_range"):
                for row in _fetch_dicts(conn, "SELECT * FROM ref_range ORDER BY ref_id"):
                    rr = RefRange(
                        canonical_id=str(row["canonical_id"]),
                        unit_si=row.get("unit_si"),
                        ref_low=row.get("ref_low"),
                        ref_high=row.get("ref_high"),
                        source_path_or_cite=row.get("source_path_or_cite"),
                        confidence=row.get("confidence"),
                    )
                    ref_ranges.setdefault(rr.canonical_id, []).append(rr)
            overrides: list[Override] = []
            if _table_exists(conn, "extract_override"):
                for row in _fetch_dicts(conn, "SELECT * FROM extract_override"):
                    overrides.append(
                        Override(
                            scope=str(row["scope"]),
                            canonical_id=str(row["canonical_id"]),
                            rule_id=str(row.get("rule_id") or "*"),
                            target_table=row.get("target_table"),
                            target_column=row.get("target_column"),
                            decimals=row.get("decimals"),
                            unit_si=row.get("unit_si"),
                            enum_id=row.get("enum_id"),
                            plausible_low=row.get("plausible_low"),
                            plausible_high=row.get("plausible_high"),
                            match_mode=row.get("match_mode"),
                            disabled=int(row.get("disabled") or 0),
                            note=row.get("note"),
                        )
                    )
            snapshot = compute_rule_snapshot_sha(conn)
        finally:
            if own:
                conn.close()
        return cls(
            rules=rules,
            fixtures=fixtures,
            enum_sets=enum_sets,
            enum_maps=enum_maps,
            conversions=conversions,
            item_meta=item_meta,
            ref_ranges=ref_ranges,
            overrides=overrides,
            targets=targets,
            targets_all=targets_all,
            canonical_items=canonical_items,
            snapshot_sha=snapshot,
        )

    # -- lookups ---------------------------------------------------------
    def get_item_meta(self, canonical_id: str) -> ItemMeta:
        return self.item_meta.get(canonical_id) or ItemMeta()

    def all_ref_ranges(self) -> list[RefRange]:
        out: list[RefRange] = []
        for rows in self.ref_ranges.values():
            out.extend(rows)
        return out

    def find_conversion(
        self, item_id: str, from_unit: str, to_unit: Optional[str]
    ) -> Optional[UnitConversion]:
        if not to_unit:
            return None
        return self.conversions.get(
            (item_id, normalize_unit(from_unit), normalize_unit(to_unit))
        )

    def map_enum(self, enum_id: Optional[str], src: Any) -> tuple[Optional[str], bool]:
        if not enum_id:
            return None, False
        s = _norm_token(src)
        entries = self.enum_maps.get(enum_id, [])
        if not entries or not s:
            return None, False

        def pick(kind: str) -> Optional[EnumMapRow]:
            if kind == "exact":
                hits = [e for e in entries if e.match_kind == "exact" and _norm_token(e.src_value_norm) == s]
                hits.sort(key=lambda e: (e.priority, e.src_value_norm))
            elif kind == "prefix":
                hits = [
                    e
                    for e in entries
                    if e.match_kind == "prefix" and _norm_token(e.src_value_norm) and s.startswith(_norm_token(e.src_value_norm))
                ]
                hits.sort(key=lambda e: (e.priority, -len(e.src_value_norm), e.src_value_norm))
            else:
                hits = []
                for e in entries:
                    if e.match_kind != "regex":
                        continue
                    try:
                        if re.search(e.src_value_norm, s, re.IGNORECASE):
                            hits.append(e)
                    except re.error:
                        continue
                hits.sort(key=lambda e: (e.priority, e.src_value_norm))
            return hits[0] if hits else None

        for kind in ("exact", "prefix", "regex"):
            found = pick(kind)
            if found is not None:
                return found.norm_value, bool(found.review)
        return None, False

    def resolve_override(
        self,
        canonical_id: str,
        rule_id: str,
        scope: Optional[str],
        family: Optional[str],
    ) -> Optional[Override]:
        candidates: list[tuple[int, Override]] = []
        for ov in self.overrides:
            if ov.canonical_id != canonical_id:
                continue
            if ov.rule_id not in (rule_id, "*"):
                continue
            score: Optional[int] = None
            if scope and ov.scope == scope:
                score = 30
            elif family and ov.scope in (family, f"family:{family}"):
                score = 20
            elif ov.scope == "family":
                score = 10
            elif ov.scope == "*":
                score = 5
            if score is None:
                continue
            if ov.rule_id == rule_id:
                score += 2
            candidates.append((score, ov))
        if not candidates:
            return None
        candidates.sort(key=lambda item: -item[0])
        return candidates[0][1]

    def resolve_target(
        self, canonical_id: str, scope: Optional[str]
    ) -> tuple[Optional[tuple[str, str]], Optional[str]]:
        scoped = self.targets.get((canonical_id, scope), set()) if scope else set()
        if len(scoped) == 1:
            return next(iter(scoped)), None
        if len(scoped) > 1:
            return None, "target_ambiguous"
        glob = self.targets_all.get(canonical_id, set())
        if len(glob) == 1:
            return next(iter(glob)), None
        if len(glob) > 1:
            return None, "target_ambiguous"
        return None, "target_unresolved"


# ---------------------------------------------------------------------------
# Matching / extraction
# ---------------------------------------------------------------------------


def _line_and_sentence(text: str, line_starts: list[int], start: int) -> tuple[int, int]:
    line = bisect.bisect_right(line_starts, start)
    line_start = line_starts[line - 1]
    segment = text[line_start:start]
    sent = 1 + len(re.findall(r"[。！？!?；;]|\.(?=\s)", segment))
    return line, sent


def _qualifier_negates(config: ExtractConfig, qualifier: Any, enum_id: Optional[str]) -> bool:
    q = str(qualifier or "").strip()
    if not q:
        return False
    if _norm_token(q) in _NEGATION_QUALIFIERS:
        return True
    mapped, _review = config.map_enum(enum_id, q)
    return bool(mapped and str(mapped).strip().lower() == "negative")


def _plausibility(
    value: float,
    override: Optional[Override],
    ranges: list[RefRange],
) -> str:
    if override is not None:
        if override.plausible_low is not None and value < float(override.plausible_low):
            return "low"
        if override.plausible_high is not None and value > float(override.plausible_high):
            return "high"
    if value < 0 and ranges and all(
        (r.ref_low is None or float(r.ref_low) >= 0) for r in ranges
    ):
        return "negative"
    return "ok"


def _severity_for(reason: str) -> str:
    if reason.startswith("phi"):
        return "P1"
    return "P2"


def _base_hit(
    *,
    rule: Rule,
    canonical_id: str,
    matched_text: str,
    label_text: str,
    start: int,
    end: int,
    line: int,
    sent_no: int,
    raw_value: str,
    raw_unit: str,
    op: str,
    qualifier: str,
    src_file: str,
    src_sha256: Optional[str],
    family_uid: Optional[str],
    src_id: Optional[int],
    page: Optional[int],
    block_no: int,
    cell_row: Optional[int],
    cell_col: Optional[int],
    reader: Optional[str],
) -> dict:
    return {
        "run_id": None,
        "canonical_id": canonical_id,
        "rule_id": rule.rule_id,
        "rule_version": rule.version,
        "field_kind": rule.field_kind,
        "family_uid": family_uid,
        "src_id": src_id,
        "src_file": src_file,
        "src_sha256": src_sha256,
        "page": page,
        "block_no": block_no,
        "cell_row": cell_row,
        "cell_col": cell_col,
        "line": line,
        "sent_no": sent_no,
        "char_start": start,
        "char_end": end,
        "matched_text": matched_text,
        "label_text": label_text,
        "raw_value": raw_value,
        "raw_value2": None,
        "raw_unit": raw_unit or None,
        "op": op or None,
        "qualifier": qualifier or None,
        "value_num": None,
        "value_enum": None,
        "value_text": None,
        "unit_raw": raw_unit or None,
        "unit_si": None,
        "conversion_factor": None,
        "decimals": None,
        "value_rounded": None,
        "plausibility": None,
        "review_reason": None,
        "status": "staged",
        "reader": reader,
        "_reviews": [],
    }


def _add_reason(hit: dict, reason: str, detail: Optional[str] = None) -> None:
    existing = [r["reason"] for r in hit["_reviews"]]
    if reason in existing:
        return
    hit["_reviews"].append(
        {"reason": reason, "severity": _severity_for(reason), "detail": detail}
    )
    hit["review_reason"] = "; ".join(r["reason"] for r in hit["_reviews"])


def extract_block(
    config: ExtractConfig,
    text: Any,
    *,
    src_file: str,
    src_sha256: Optional[str] = None,
    family_uid: Optional[str] = None,
    src_id: Optional[int] = None,
    page: Optional[int] = None,
    block_no: int = 1,
    cell_row: Optional[int] = None,
    cell_col: Optional[int] = None,
    reader: Optional[str] = None,
    allow_censored: bool = False,
    scope: Optional[str] = None,
    family: Optional[str] = None,
    only_rule_ids: Optional[Iterable[str]] = None,
    normalize: bool = True,
) -> list[dict]:
    """Match all active rules against one normalised text block."""
    t = normalize_text(text) if normalize else str(text or "")
    if not t.strip():
        return []
    only = set(only_rule_ids) if only_rule_ids is not None else None
    ref_spans = build_reference_spans(t, config.all_ref_ranges())
    line_starts = [0] + [i + 1 for i, ch in enumerate(t) if ch == "\n"]
    hits: list[dict] = []

    for rule in config.rules:
        if only is not None and rule.rule_id not in only:
            continue
        override = config.resolve_override(rule.canonical_id, rule.rule_id, scope, family)
        if override is not None and override.disabled:
            continue
        match_mode = (override.match_mode if override and override.match_mode else rule.match_mode) or "first"
        enum_id = (override.enum_id if override and override.enum_id else rule.enum_id)
        for m in rule.compiled.finditer(t):
            groups = m.groupdict()
            raw_value = groups.get("value")
            if raw_value is None or not str(raw_value).strip():
                continue
            start, end = m.start(), m.end()
            if _overlaps(start, end, ref_spans):
                continue
            if rule.guard_compiled is not None:
                prefix = t[max(0, start - 80):start]
                if rule.guard_compiled.search(prefix):
                    continue
            raw_unit = str(groups.get("unit") or "").strip()
            op = str(groups.get("op") or "").strip()
            qualifier = str(groups.get("qualifier") or "").strip()
            line, sent_no = _line_and_sentence(t, line_starts, start)
            value_start = m.start("value")
            label_text = t[start:value_start].strip(" \t\r\n：:，,;；")
            hit = _base_hit(
                rule=rule,
                canonical_id=rule.canonical_id,
                matched_text=m.group(0),
                label_text=label_text,
                start=start,
                end=end,
                line=line,
                sent_no=sent_no,
                raw_value=str(raw_value).strip(),
                raw_unit=raw_unit,
                op=op,
                qualifier=qualifier,
                src_file=src_file,
                src_sha256=src_sha256,
                family_uid=family_uid,
                src_id=src_id,
                page=page,
                block_no=block_no,
                cell_row=cell_row,
                cell_col=cell_col,
                reader=reader,
            )
            accepted = _populate_value(
                config,
                rule,
                override,
                hit,
                raw_value=str(raw_value).strip(),
                raw_unit=raw_unit,
                op=op,
                qualifier=qualifier,
                enum_id=enum_id,
                allow_censored=allow_censored,
            )
            if not accepted:
                continue
            hits.append(hit)
            if match_mode == "first":
                break
    return hits


def _populate_value(
    config: ExtractConfig,
    rule: Rule,
    override: Optional[Override],
    hit: dict,
    *,
    raw_value: str,
    raw_unit: str,
    op: str,
    qualifier: str,
    enum_id: Optional[str],
    allow_censored: bool,
) -> bool:
    """Fill value fields on ``hit``; return False when the match is not a hit."""
    kind = rule.field_kind
    canonical_id = rule.canonical_id

    if kind == "num":
        if op and not allow_censored:
            _add_reason(hit, "censored_value", f"operator {op!r} requires review")
        parsed = parse_number(raw_value, allow_range=bool(rule.allow_range))
        if parsed is None:
            return False
        if parsed.is_range:
            hit["raw_value2"] = parsed.raw2
            _add_reason(hit, "range_value", "range values are staged for review")
        value = parsed.value
        item = config.get_item_meta(canonical_id)
        target_unit = (
            (override.unit_si if override and override.unit_si else None)
            or item.unit_si
            or rule.unit_default
        )
        decimals = (
            override.decimals
            if override is not None and override.decimals is not None
            else item.decimals
        )
        if target_unit is None:
            _add_reason(hit, "unit_target_missing")
        if raw_unit:
            raw_norm = normalize_unit(raw_unit)
            target_norm = normalize_unit(target_unit) if target_unit else None
            if target_norm and raw_norm == target_norm:
                unit_si = target_unit
            else:
                conv = config.find_conversion(canonical_id, raw_norm, target_unit)
                if conv is None:
                    _add_reason(hit, f"unit_unmapped:{raw_unit}", f"no conversion to {target_unit!r}")
                    unit_si = None
                elif conv.factor is None or conv.blocked_reason:
                    _add_reason(
                        hit,
                        f"unit_conversion_blocked:{conv.blocked_reason or raw_unit}",
                        f"{conv.from_unit} -> {conv.to_unit}",
                    )
                    unit_si = None
                else:
                    try:
                        factor = float(conv.factor)
                        offset = float(conv.offset or 0)
                        value = value * factor + offset
                    except (TypeError, ValueError):
                        _add_reason(hit, "unit_conversion_invalid", str(conv.factor))
                        unit_si = None
                    else:
                        unit_si = conv.to_unit
                        hit["conversion_factor"] = str(conv.factor)
        else:
            if rule.require_unit:
                return False
            unit_si = target_unit
        hit["unit_si"] = unit_si
        hit["decimals"] = decimals
        hit["value_num"] = value
        if decimals is None:
            _add_reason(hit, "decimals_missing", f"no dict.decimals for {canonical_id}")
        else:
            hit["value_rounded"] = round_value(value, int(decimals))
        plaus = _plausibility(value, override, config.ref_ranges.get(canonical_id, []))
        hit["plausibility"] = plaus
        if plaus != "ok":
            _add_reason(hit, f"implausible_value:{plaus}")
        return True

    if kind == "enum":
        val = raw_value.strip()
        if _is_missing_token(val):
            return False
        if _qualifier_negates(config, qualifier, enum_id):
            resolved: Optional[str] = "Negative"
        elif rule.label_value:
            resolved = rule.label_value
        else:
            resolved, review_flag = config.map_enum(enum_id, val)
            if resolved is None:
                _add_reason(hit, "enum_unmapped", f"{enum_id}: {val!r}")
            elif review_flag:
                _add_reason(hit, "enum_map_review", f"{enum_id}: {val!r}")
        if resolved is not None and enum_id in config.enum_sets:
            if resolved not in config.enum_sets[enum_id]:
                _add_reason(hit, "enum_invalid", f"{resolved!r} not in enum {enum_id}")
                resolved = None
        hit["value_enum"] = resolved
        return resolved is not None or bool(hit["_reviews"])

    # text / code
    val = raw_value.strip().strip("；;，,")
    if not val or _is_missing_token(val):
        return False
    hit["value_text"] = val[:1000]
    return True


# ---------------------------------------------------------------------------
# Readers
# ---------------------------------------------------------------------------


def read_blocks(path: str | os.PathLike[str]) -> list[Block]:
    """Read a txt/docx/pdf file into raw-text blocks with provenance."""
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix == ".txt":
        return [Block(_read_txt(p), None, 1, None, None)]
    if suffix == ".docx":
        return _read_docx(p)
    if suffix == ".pdf":
        return _read_pdf(p)
    raise ExtractionError(f"unsupported input type {p.suffix!r}: {p}")


def _read_txt(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="gb18030", errors="ignore")


def _read_docx(path: Path) -> list[Block]:
    try:
        from docx import Document
    except Exception as exc:  # pragma: no cover - optional dependency
        raise ExtractionError(
            "DOCX reader unavailable: install python-docx (pip install python-docx)"
        ) from exc
    try:
        doc = Document(str(path))
    except Exception as exc:
        raise ExtractionError(f"cannot read docx {path}: {exc}") from exc
    blocks: list[Block] = []
    n = 0
    for para in doc.paragraphs:
        if para.text and para.text.strip():
            n += 1
            blocks.append(Block(para.text, None, n, None, None))
    for table in doc.tables:
        for ri, row in enumerate(table.rows, 1):
            for ci, cell in enumerate(row.cells, 1):
                if cell.text and cell.text.strip():
                    n += 1
                    blocks.append(Block(cell.text, None, n, ri, ci))
    return blocks


def _read_pdf(path: Path) -> list[Block]:
    reader_cls = None
    try:
        from pypdf import PdfReader as reader_cls  # type: ignore[no-redef]
    except Exception:
        try:
            from PyPDF2 import PdfReader as reader_cls  # type: ignore[no-redef]
        except Exception as exc:
            raise ExtractionError(
                "PDF reader unavailable: install pypdf (pip install pypdf)"
            ) from exc
    try:
        reader = reader_cls(str(path))
    except Exception as exc:
        raise ExtractionError(f"cannot read pdf {path}: {exc}") from exc
    blocks: list[Block] = []
    for i, page in enumerate(reader.pages, 1):
        try:
            txt = page.extract_text() or ""
        except Exception:
            txt = ""
        if txt.strip():
            blocks.append(Block(txt, i, i, None, None))
    return blocks


def sha256_file(path: str | os.PathLike[str]) -> str:
    return _sha256_file(Path(path))


SUPPORTED_SUFFIXES = (".txt", ".docx", ".pdf")


def collect_input_files(inputs: Iterable[str | os.PathLike[str]]) -> list[Path]:
    files: list[Path] = []
    for item in inputs:
        p = Path(item)
        if p.is_dir():
            for suffix in SUPPORTED_SUFFIXES:
                files.extend(sorted(p.rglob(f"*{suffix}")))
            for suffix in (".TXT", ".DOCX", ".PDF"):
                files.extend(sorted(p.rglob(f"*{suffix}")))
        elif p.is_file():
            if p.suffix.lower() not in SUPPORTED_SUFFIXES:
                raise ExtractionError(f"unsupported input type {p.suffix!r}: {p}")
            files.append(p)
        else:
            raise ExtractionError(f"input not found: {p}")
    # deterministic, de-duplicated order
    seen: set[str] = set()
    out: list[Path] = []
    for f in sorted(files, key=lambda x: str(x).lower()):
        key = str(f.resolve())
        if key in seen:
            continue
        seen.add(key)
        out.append(f)
    return out


def extract_files(
    config: ExtractConfig,
    files: Iterable[str | os.PathLike[str]],
    *,
    family_uid: Optional[str] = None,
    family_uid_by_file: Optional[dict[str, Optional[str]]] = None,
    src_id_by_file: Optional[dict[str, Optional[int]]] = None,
    scope: Optional[str] = None,
    family: Optional[str] = None,
    reader: Optional[str] = None,
    allow_censored: bool = False,
) -> ExtractionResult:
    hits: list[dict] = []
    src_files: list[dict] = []
    for path in files:
        p = Path(path)
        sha = sha256_file(p)
        src_files.append({"path": str(p), "sha256": sha})
        fuid = family_uid
        if family_uid_by_file:
            fuid = family_uid_by_file.get(str(p).lower()) or family_uid_by_file.get(str(p)) or family_uid
        sid = None
        if src_id_by_file:
            sid = src_id_by_file.get(str(p).lower()) or src_id_by_file.get(str(p))
        for block in read_blocks(p):
            hits.extend(
                extract_block(
                    config,
                    block.text,
                    src_file=str(p),
                    src_sha256=sha,
                    family_uid=fuid,
                    src_id=sid,
                    page=block.page,
                    block_no=block.block_no,
                    cell_row=block.cell_row,
                    cell_col=block.cell_col,
                    reader=reader,
                    allow_censored=allow_censored,
                    scope=scope,
                    family=family,
                )
            )
    return ExtractionResult(hits=hits, src_files=src_files, snapshot_sha=config.snapshot_sha)


def fixture_coverage_problems(config: ExtractConfig) -> list[str]:
    """Every active rule needs at least one positive and one negative fixture."""
    problems: list[str] = []
    for rule in config.rules:
        own = [f for f in config.fixtures if f.rule_id == rule.rule_id and int(f.rule_version) == int(rule.version)]
        pols = {f.polarity for f in own}
        if "pos" not in pols:
            problems.append(f"{rule.rule_id} v{rule.version}: missing positive fixture")
        if "neg" not in pols:
            problems.append(f"{rule.rule_id} v{rule.version}: missing negative fixture")
    return problems


def canonical_definition_problems(config: ExtractConfig) -> list[str]:
    """Every active rule's canonical id must have an active definition.

    Numeric rules require a target unit and decimals; enum rules require an
    existing ``enum_set``.  Each active definition must be backed by at least
    one active rule and at least one fixture.
    """
    problems: list[str] = []
    rules_by_cid: dict[str, list[Rule]] = {}
    for rule in config.rules:
        rules_by_cid.setdefault(rule.canonical_id, []).append(rule)
        meta = config.canonical_items.get(rule.canonical_id)
        if meta is None:
            problems.append(
                f"{rule.rule_id} v{rule.version}: no active canonical_item definition "
                f"for {rule.canonical_id}"
            )
            continue
        if rule.field_kind == "num":
            if not meta.unit_si:
                problems.append(f"{rule.canonical_id}: definition has no unit_si")
            if meta.decimals is None:
                problems.append(f"{rule.canonical_id}: definition has no decimals")
        elif rule.field_kind == "enum":
            if not meta.enum_id:
                problems.append(f"{rule.canonical_id}: definition has no enum_id")
            elif meta.enum_id not in config.enum_sets:
                problems.append(
                    f"{rule.canonical_id}: enum_id {meta.enum_id!r} is not in enum_set"
                )
            if rule.enum_id and meta.enum_id and rule.enum_id != meta.enum_id:
                problems.append(
                    f"{rule.rule_id} v{rule.version}: rule enum_id {rule.enum_id!r} "
                    f"differs from definition enum_id {meta.enum_id!r}"
                )
    for cid in sorted(config.canonical_items):
        own_rules = rules_by_cid.get(cid, [])
        if not own_rules:
            problems.append(f"{cid}: definition has no active rule")
            continue
        rule_ids = {r.rule_id for r in own_rules}
        if not any(f.rule_id in rule_ids for f in config.fixtures):
            problems.append(f"{cid}: definition has no fixture")
    return problems


def verify_fixtures(
    config: ExtractConfig, *, only_rule_ids: Optional[Iterable[str]] = None
) -> list[dict]:
    """Run every fixture through the real matcher and compare expected output."""
    results: list[dict] = []
    only = set(only_rule_ids) if only_rule_ids is not None else None
    for rule in config.rules:
        if only is not None and rule.rule_id not in only:
            continue
        own = sorted(
            [f for f in config.fixtures if f.rule_id == rule.rule_id and int(f.rule_version) == int(rule.version)],
            key=lambda f: f.fixture_no,
        )
        for fx in own:
            hits = extract_block(
                config,
                fx.text,
                src_file=f"fixture:{rule.rule_id}:{fx.fixture_no}",
                only_rule_ids={rule.rule_id},
                allow_censored=False,
            )
            expect_hit = bool(fx.expect_hit)
            ok = True
            detail = ""
            if expect_hit:
                if not hits:
                    ok = False
                    detail = "expected a hit but matcher returned none"
                else:
                    hit = hits[0]
                    if fx.expected_value is not None:
                        if not _fixture_value_matches(hit, fx.expected_value):
                            ok = False
                            detail = (
                                f"expected value {fx.expected_value!r}, got "
                                f"{hit.get('value_rounded')!r}/{hit.get('value_enum')!r}/{hit.get('value_text')!r}"
                            )
                    if fx.expected_unit is not None and normalize_unit(hit.get("unit_si")) != normalize_unit(fx.expected_unit):
                        ok = False
                        detail = f"expected unit {fx.expected_unit!r}, got {hit.get('unit_si')!r}"
            else:
                if hits:
                    ok = False
                    detail = (
                        "negative fixture produced a hit: "
                        f"{hits[0].get('matched_text')!r} -> "
                        f"{hits[0].get('value_rounded')!r}/{hits[0].get('value_enum')!r}/{hits[0].get('value_text')!r}"
                    )
            results.append(
                {
                    "rule_id": rule.rule_id,
                    "rule_version": rule.version,
                    "fixture_no": fx.fixture_no,
                    "polarity": fx.polarity,
                    "ok": ok,
                    "detail": detail,
                }
            )
    return results


def _fixture_value_matches(hit: dict, expected: str) -> bool:
    kind = hit.get("field_kind")
    if kind == "num":
        try:
            want = float(str(expected).replace(",", ""))
            got = hit.get("value_rounded")
            return got is not None and math.isclose(float(got), want, rel_tol=1e-9, abs_tol=1e-9)
        except (TypeError, ValueError):
            return False
    if kind == "enum":
        return str(hit.get("value_enum")) == str(expected)
    return str(hit.get("value_text")) == str(expected)


# ---------------------------------------------------------------------------
# Project-library staging
# ---------------------------------------------------------------------------

HIT_INSERT_COLUMNS = (
    "run_id", "canonical_id", "rule_id", "rule_version", "field_kind", "family_uid",
    "src_id", "src_file", "src_sha256", "page", "block_no", "cell_row", "cell_col",
    "line", "sent_no", "char_start", "char_end", "matched_text", "label_text",
    "raw_value", "raw_value2", "raw_unit", "op", "qualifier", "value_num",
    "value_enum", "value_text", "unit_raw", "unit_si", "conversion_factor",
    "decimals", "value_rounded", "plausibility", "review_reason", "status",
    "reader", "created_at",
)


def ensure_staging_tables(conn: sqlite3.Connection) -> None:
    """Create-if-absent the optional staging module from the shared DDL."""
    for ddl in STAGING_DDL + STAGING_INDEX_DDL:
        conn.execute(ddl)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(extract_hit)")}
    if "reader" not in cols:
        conn.execute("ALTER TABLE extract_hit ADD COLUMN reader TEXT")
    if _table_exists(conn, "meta"):
        conn.execute(
            "INSERT OR REPLACE INTO meta(k, v) VALUES ('staging_version', ?)",
            (STAGING_VERSION,),
        )


def connect_project(db_path: str | os.PathLike[str], *, readonly: bool) -> sqlite3.Connection:
    if readonly:
        uri = Path(db_path).resolve().as_posix()
        return sqlite3.connect(f"file:{uri}?mode=ro", uri=True)
    return sqlite3.connect(str(db_path))


def project_scope(conn: Optional[sqlite3.Connection]) -> tuple[Optional[str], Optional[str]]:
    if conn is None or not _table_exists(conn, "meta"):
        return None, None
    try:
        rows = _fetch_dicts(conn, "SELECT k, v FROM meta WHERE k IN ('slug','family')")
    except sqlite3.Error:
        return None, None
    data = {str(r["k"]): r["v"] for r in rows}
    slug = data.get("slug")
    family = data.get("family")
    return (f"proj:{slug}" if slug else None), family


def resolve_family_uid(conn: Optional[sqlite3.Connection], path: str | os.PathLike[str]) -> Optional[str]:
    if conn is None or not _table_exists(conn, "person"):
        return None
    stem = Path(path).stem
    try:
        rows = _fetch_dicts(
            conn,
            "SELECT family_uid FROM person WHERE family_uid=? OR subject_label=?",
            (stem, stem),
        )
    except sqlite3.Error:
        return None
    uids = {str(r["family_uid"]) for r in rows if r.get("family_uid")}
    return next(iter(uids)) if len(uids) == 1 else None


def resolve_src_id(conn: Optional[sqlite3.Connection], sha256: str) -> Optional[int]:
    if conn is None or not _table_exists(conn, "src"):
        return None
    try:
        rows = _fetch_dicts(conn, "SELECT src_id, status FROM src WHERE sha256=?", (sha256,))
    except sqlite3.Error:
        return None
    active = [r for r in rows if str(r.get("status") or "active") == "active"]
    ids = {r["src_id"] for r in active if r.get("src_id") is not None}
    return next(iter(ids)) if len(ids) == 1 else None


def stage_result(
    conn: sqlite3.Connection,
    result: ExtractionResult,
    *,
    run_id: Optional[str] = None,
    operator: Optional[str] = None,
    note: Optional[str] = None,
) -> dict:
    """Write one extraction run, its hits, and its review rows."""
    ensure_staging_tables(conn)
    run_id = run_id or new_run_id()
    started_at = _now_iso()
    conn.execute(
        "INSERT INTO extract_run(run_id, started_at, rule_snapshot_sha256, src_files, status, operator, note) "
        "VALUES (?,?,?,?,?,?,?)",
        (
            run_id,
            started_at,
            result.snapshot_sha,
            json.dumps(result.src_files, ensure_ascii=False),
            "running",
            operator,
            note,
        ),
    )
    hit_ids: list[int] = []
    review_count = 0
    try:
        for hit in result.hits:
            row = dict(hit)
            reviews = row.pop("_reviews", []) or []
            row["run_id"] = run_id
            row["created_at"] = _now_iso()
            values = [row.get(col) for col in HIT_INSERT_COLUMNS]
            cur = conn.execute(
                f"INSERT INTO extract_hit({', '.join(HIT_INSERT_COLUMNS)}) "
                f"VALUES ({', '.join(['?'] * len(HIT_INSERT_COLUMNS))})",
                values,
            )
            hit_id = int(cur.lastrowid)
            hit_ids.append(hit_id)
            for rv in reviews:
                detail = rv.get("detail")
                locator = (
                    f"{row.get('src_file')}:{row.get('line')} "
                    f"{row.get('label_text') or ''}"
                ).strip()
                if detail:
                    locator = f"{locator} | {detail}"
                conn.execute(
                    "INSERT INTO extract_review(run_id, hit_id, canonical_id, reason, severity, detail, "
                    "status, created_at) VALUES (?,?,?,?,?,?,?,?)",
                    (
                        run_id,
                        hit_id,
                        row.get("canonical_id"),
                        rv["reason"],
                        rv.get("severity") or "P2",
                        locator,
                        "open",
                        _now_iso(),
                    ),
                )
                review_count += 1
        conn.execute(
            "UPDATE extract_run SET finished_at=?, status='done' WHERE run_id=?",
            (_now_iso(), run_id),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {
        "run_id": run_id,
        "hit_ids": hit_ids,
        "n_hits": len(hit_ids),
        "n_reviews": review_count,
    }


def run_extraction(
    project_db: str | os.PathLike[str],
    dict_db: str | os.PathLike[str],
    inputs: Iterable[str | os.PathLike[str]],
    *,
    scope: Optional[str] = None,
    family: Optional[str] = None,
    reader: Optional[str] = "doctor",
    allow_censored: bool = False,
    apply: bool = False,
    run_id: Optional[str] = None,
    operator: Optional[str] = None,
    note: Optional[str] = None,
    family_uid: Optional[str] = None,
) -> dict:
    """Extract files and (when ``apply``) stage them in the project DB."""
    config = ExtractConfig.from_db(dict_db)
    files = collect_input_files(inputs)
    proj_path = Path(project_db)
    pconn: Optional[sqlite3.Connection] = None
    if apply:
        if not proj_path.exists():
            raise ExtractionError(f"project library DB not found: {project_db}")
        pconn = connect_project(proj_path, readonly=False)
    elif proj_path.exists():
        pconn = connect_project(proj_path, readonly=True)
    try:
        if pconn is not None and (scope is None or family is None):
            s, f = project_scope(pconn)
            scope = scope or s
            family = family or f
        fuid_map: dict[str, Optional[str]] = {}
        sid_map: dict[str, Optional[int]] = {}
        for path in files:
            sha = sha256_file(path)
            fuid_map[str(path).lower()] = family_uid or (
                resolve_family_uid(pconn, path) if pconn is not None else None
            )
            sid_map[str(path).lower()] = (
                resolve_src_id(pconn, sha) if pconn is not None else None
            )
        result = extract_files(
            config,
            files,
            family_uid=family_uid,
            family_uid_by_file=fuid_map,
            src_id_by_file=sid_map,
            scope=scope,
            family=family,
            reader=reader,
            allow_censored=allow_censored,
        )
        run_id = run_id or new_run_id()
        staging: Optional[dict] = None
        if apply:
            assert pconn is not None
            staging = stage_result(pconn, result, run_id=run_id, operator=operator, note=note)
        n_reviews = sum(len(h.get("_reviews", [])) for h in result.hits)
        return {
            "run_id": run_id,
            "scope": scope,
            "family": family,
            "snapshot_sha": config.snapshot_sha,
            "files": [str(f) for f in files],
            "src_files": result.src_files,
            "n_hits": len(result.hits),
            "n_reviews": n_reviews,
            "hits": result.hits,
            "staging": staging,
            "applied": bool(apply),
        }
    finally:
        if pconn is not None:
            pconn.close()


# ---------------------------------------------------------------------------
# Review and promotion
# ---------------------------------------------------------------------------


def list_hits(
    conn: sqlite3.Connection, *, run_id: Optional[str] = None, status: Optional[str] = None
) -> list[dict]:
    if not _table_exists(conn, "extract_hit"):
        return []
    sql = "SELECT * FROM extract_hit WHERE 1=1"
    params: list[Any] = []
    if run_id:
        sql += " AND run_id=?"
        params.append(run_id)
    if status:
        sql += " AND status=?"
        params.append(status)
    sql += " ORDER BY hit_id"
    return _fetch_dicts(conn, sql, params)


def list_reviews(
    conn: sqlite3.Connection, *, run_id: Optional[str] = None, status: Optional[str] = None
) -> list[dict]:
    if not _table_exists(conn, "extract_review"):
        return []
    sql = "SELECT * FROM extract_review WHERE 1=1"
    params: list[Any] = []
    if run_id:
        sql += " AND run_id=?"
        params.append(run_id)
    if status:
        sql += " AND status=?"
        params.append(status)
    sql += " ORDER BY review_id"
    return _fetch_dicts(conn, sql, params)


def review_actions(
    project_db: str | os.PathLike[str],
    *,
    accept: Iterable[int] = (),
    reject: Iterable[int] = (),
    resolve: Iterable[int] = (),
    resolution: str = "accepted",
    operator: Optional[str] = None,
    apply: bool = False,
    run_id: Optional[str] = None,
) -> list[dict]:
    """Accept/reject hits and resolve review rows (dry-run by default)."""
    if not Path(project_db).exists():
        raise ExtractionError(f"project library DB not found: {project_db}")
    conn = connect_project(project_db, readonly=not apply)
    actions: list[dict] = []
    try:
        if not _table_exists(conn, "extract_hit"):
            raise ExtractionError("no extract_hit table; stage an extraction first")
        hit_filter = " WHERE hit_id=?" + (" AND run_id=?" if run_id else "")
        for hit_id in accept:
            params: tuple = (int(hit_id), run_id) if run_id else (int(hit_id),)
            row = _fetch_dicts(conn, "SELECT hit_id, status FROM extract_hit" + hit_filter, params)
            if not row:
                actions.append({"action": "accept", "hit_id": int(hit_id), "ok": False, "detail": "hit not found"})
                continue
            if apply:
                conn.execute(
                    "UPDATE extract_hit SET status='accepted'" + (" WHERE hit_id=? AND run_id=?" if run_id else " WHERE hit_id=?"),
                    params,
                )
            actions.append({"action": "accept", "hit_id": int(hit_id), "ok": True})
        for hit_id in reject:
            params = (int(hit_id), run_id) if run_id else (int(hit_id),)
            row = _fetch_dicts(conn, "SELECT hit_id, status FROM extract_hit" + hit_filter, params)
            if not row:
                actions.append({"action": "reject", "hit_id": int(hit_id), "ok": False, "detail": "hit not found"})
                continue
            if apply:
                conn.execute(
                    "UPDATE extract_hit SET status='rejected'" + (" WHERE hit_id=? AND run_id=?" if run_id else " WHERE hit_id=?"),
                    params,
                )
            actions.append({"action": "reject", "hit_id": int(hit_id), "ok": True})
        res_low = str(resolution or "").strip().lower()
        review_status = "ignored" if res_low in ("ignored", "ignore") else "resolved"
        hit_status = "rejected" if "reject" in res_low else ("accepted" if res_low else None)
        for review_id in resolve:
            rows = _fetch_dicts(
                conn, "SELECT review_id, hit_id, status FROM extract_review WHERE review_id=?", (int(review_id),)
            )
            if not rows:
                actions.append({"action": "resolve", "review_id": int(review_id), "ok": False, "detail": "review not found"})
                continue
            hit_id = rows[0].get("hit_id")
            if apply:
                conn.execute(
                    "UPDATE extract_review SET status=?, resolution=?, resolved_by=?, resolved_at=? WHERE review_id=?",
                    (review_status, resolution, operator, _now_iso(), int(review_id)),
                )
                if hit_id is not None and hit_status and res_low not in ("ignored", "ignore"):
                    conn.execute("UPDATE extract_hit SET status=? WHERE hit_id=?", (hit_status, hit_id))
            actions.append(
                {
                    "action": "resolve",
                    "review_id": int(review_id),
                    "hit_id": hit_id,
                    "status": review_status,
                    "resolution": resolution,
                    "ok": True,
                }
            )
        if apply:
            conn.commit()
    finally:
        conn.close()
    return actions


def _is_phi_column(column: str) -> bool:
    low = str(column or "").strip().lower()
    if not low:
        return False
    if low in PHI_COLUMN_TOKENS:
        return True
    return any(tok in low for tok in PHI_COLUMN_TOKENS if len(tok) > 3)


def _hit_value(hit: dict) -> tuple[Any, Optional[str]]:
    kind = str(hit.get("field_kind") or "")
    if kind == "num":
        val = hit.get("value_rounded")
        if val is None and hit.get("value_num") is not None and hit.get("decimals") is not None:
            val = round_value(float(hit["value_num"]), int(hit["decimals"]))
        return val, ("value_rounded" if val is not None else None)
    if kind == "enum":
        return hit.get("value_enum"), ("value_enum" if hit.get("value_enum") is not None else None)
    if kind in ("text", "code"):
        return hit.get("value_text"), ("value_text" if hit.get("value_text") is not None else None)
    return None, None


def _values_equal(current: Any, new: Any, field_kind: str) -> bool:
    if current is None:
        return new is None
    if field_kind == "num":
        try:
            return math.isclose(float(current), float(new), rel_tol=1e-9, abs_tol=1e-9)
        except (TypeError, ValueError):
            return False
    return str(current) == str(new)


def promote(
    project_db: str | os.PathLike[str],
    dict_db: str | os.PathLike[str],
    *,
    run_id: Optional[str] = None,
    scope: Optional[str] = None,
    family: Optional[str] = None,
    apply: bool = False,
    allow_censored: bool = False,
    operator: Optional[str] = None,
) -> dict:
    """Promote accepted, review-resolved hits into ``clin`` (dry-run default)."""
    if not Path(project_db).exists():
        raise ExtractionError(f"project library DB not found: {project_db}")
    config = ExtractConfig.from_db(dict_db)
    conn = connect_project(project_db, readonly=not apply)
    actions: list[dict] = []
    try:
        if not _table_exists(conn, "extract_hit"):
            return {"promoted": 0, "blocked": 0, "actions": [], "applied": bool(apply)}
        if scope is None or family is None:
            s, f = project_scope(conn)
            scope = scope or s
            family = family or f
        sql = (
            "SELECT h.* FROM extract_hit h LEFT JOIN extract_apply a ON a.hit_id=h.hit_id "
            "WHERE h.status='accepted' AND a.hit_id IS NULL"
        )
        params: list[Any] = []
        if run_id:
            sql += " AND h.run_id=?"
            params.append(run_id)
        sql += " ORDER BY h.hit_id"
        hits = _fetch_dicts(conn, sql, params)

        def add_review(hit: dict, reason: str, severity: str = "P2", detail: Optional[str] = None) -> None:
            if not apply:
                return
            existing = _fetch_dicts(
                conn,
                "SELECT review_id FROM extract_review WHERE hit_id=? AND reason=? AND status='open'",
                (hit["hit_id"], reason),
            )
            if existing:
                return
            conn.execute(
                "INSERT INTO extract_review(run_id, hit_id, canonical_id, reason, severity, detail, status, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (
                    hit["run_id"],
                    hit["hit_id"],
                    hit.get("canonical_id"),
                    reason,
                    severity,
                    detail,
                    "open",
                    _now_iso(),
                ),
            )

        def block(hit: dict, reason: str, severity: str = "P2", detail: Optional[str] = None) -> None:
            add_review(hit, reason, severity, detail)
            actions.append(
                {
                    "action": "blocked",
                    "hit_id": hit["hit_id"],
                    "canonical_id": hit.get("canonical_id"),
                    "reason": reason,
                }
            )

        for hit in hits:
            hit_id = hit["hit_id"]
            canonical_id = str(hit.get("canonical_id") or "")
            if canonical_id in PHI_CANONICAL_IDS:
                block(hit, "phi_field_forbidden", "P1")
                continue
            if hit.get("op") and not allow_censored:
                block(hit, "censored_value", detail=f"operator {hit.get('op')!r}")
                continue
            open_rows = _fetch_dicts(
                conn,
                "SELECT review_id FROM extract_review WHERE hit_id=? AND status='open'",
                (hit_id,),
            )
            if open_rows:
                actions.append(
                    {
                        "action": "blocked",
                        "hit_id": hit_id,
                        "canonical_id": canonical_id,
                        "reason": "open_review",
                    }
                )
                continue
            rejected_rows = _fetch_dicts(
                conn,
                "SELECT review_id FROM extract_review WHERE hit_id=? AND status='resolved' "
                "AND lower(coalesce(resolution,'')) LIKE '%reject%'",
                (hit_id,),
            )
            if rejected_rows:
                block(hit, "review_rejected")
                continue
            field_kind = str(hit.get("field_kind") or "")
            value, _value_col = _hit_value(hit)
            if value is None:
                block(hit, "no_value")
                continue
            if field_kind == "num" and not hit.get("unit_si"):
                # A blocked/unmapped unit conversion must not silently write a
                # number into a field whose canonical unit is different.
                block(hit, "unit_unresolved")
                continue
            target_override = config.resolve_override(canonical_id, str(hit.get("rule_id") or ""), scope, family)
            if target_override is not None and target_override.disabled:
                block(hit, "rule_disabled_by_override")
                continue
            target_table: Optional[str] = None
            target_column: Optional[str] = None
            if target_override is not None and target_override.target_table and target_override.target_column:
                target_table = str(target_override.target_table)
                target_column = str(target_override.target_column)
            else:
                resolved_target, err = config.resolve_target(canonical_id, scope)
                if err:
                    block(hit, err)
                    continue
                target_table, target_column = resolved_target  # type: ignore[misc]
            if str(target_table or "").lower() not in ("clin", "cln"):
                block(hit, "target_table_not_clin", detail=str(target_table))
                continue
            if _is_phi_column(str(target_column or "")):
                block(hit, "phi_field_forbidden", "P1", detail=str(target_column))
                continue
            family_uid = hit.get("family_uid")
            if not family_uid:
                block(hit, "family_uid_missing")
                continue
            if hit.get("src_id") is None:
                # The document must be registered in src first; a target row's
                # own src_id must never stand in for the document provenance.
                block(hit, "src_id_missing")
                continue
            clin_cols = {row[1] for row in conn.execute("PRAGMA table_info(clin)")}
            if target_column not in clin_cols:
                block(hit, "target_column_missing", detail=str(target_column))
                continue
            rows = _fetch_dicts(
                conn,
                f'SELECT rowid AS _rowid, src_id, src_row, "{target_column}" AS current_value '
                "FROM clin WHERE family_uid=?",
                (family_uid,),
            )
            if hit.get("src_id") is not None:
                filtered = [r for r in rows if r.get("src_id") == hit.get("src_id")]
                if len(filtered) == 1:
                    rows = filtered
                elif len(filtered) > 1:
                    block(hit, "row_ambiguous", detail="multiple clin rows for src_id")
                    continue
                elif len(rows) != 1:
                    block(hit, "row_missing", detail="no clin row for src_id")
                    continue
            if len(rows) != 1:
                block(hit, "row_ambiguous" if len(rows) > 1 else "row_missing")
                continue
            row = rows[0]
            current = row.get("current_value")
            if _values_equal(current, value, field_kind):
                actions.append(
                    {
                        "action": "already_same",
                        "hit_id": hit_id,
                        "canonical_id": canonical_id,
                        "target_table": target_table,
                        "target_column": target_column,
                    }
                )
                continue
            if current not in (None, ""):
                block(
                    hit,
                    "conflict_existing_value",
                    detail=f"{target_column} already has a different value",
                )
                continue
            src_id = hit.get("src_id")
            if src_id is None:
                src_id = row.get("src_id")
            if src_id is None:
                block(hit, "src_id_missing")
                continue
            actions.append(
                {
                    "action": "promote",
                    "hit_id": hit_id,
                    "canonical_id": canonical_id,
                    "target_table": target_table,
                    "target_column": target_column,
                    "family_uid": family_uid,
                }
            )
            if apply:
                conn.execute(
                    f'UPDATE clin SET "{target_column}"=? WHERE rowid=?',
                    (value, row["_rowid"]),
                )
                conn.execute(
                    "INSERT INTO extract_apply(hit_id, run_id, family_uid, target_table, target_column, "
                    "src_id, src_row, applied_at) VALUES (?,?,?,?,?,?,?,?)",
                    (
                        hit_id,
                        hit["run_id"],
                        family_uid,
                        target_table,
                        target_column,
                        src_id,
                        row.get("src_row"),
                        _now_iso(),
                    ),
                )
                conn.execute("UPDATE extract_hit SET status='promoted' WHERE hit_id=?", (hit_id,))
        if apply:
            conn.commit()
    finally:
        conn.close()
    promoted = sum(1 for a in actions if a["action"] == "promote")
    blocked = sum(1 for a in actions if a["action"] == "blocked")
    return {
        "promoted": promoted,
        "blocked": blocked,
        "already_same": sum(1 for a in actions if a["action"] == "already_same"),
        "actions": actions,
        "applied": bool(apply),
    }


def review_payload(conn: sqlite3.Connection, hit: dict) -> dict:
    """Convenience for callers that want a hit plus its review rows."""
    rows = []
    if _table_exists(conn, "extract_review"):
        rows = _fetch_dicts(
            conn,
            "SELECT * FROM extract_review WHERE hit_id=? ORDER BY review_id",
            (hit.get("hit_id"),),
        )
    return {"hit": hit, "reviews": rows}


def snapshot_rule_ids(conn: sqlite3.Connection) -> list[str]:
    if not _table_exists(conn, "extract_rule"):
        return []
    return [str(r["rule_id"]) for r in _fetch_dicts(conn, "SELECT rule_id FROM extract_rule WHERE status='active' ORDER BY rule_id")]


__all__ = [
    "ExtractionError",
    "ExtractConfig",
    "ExtractionResult",
    "Rule",
    "Fixture",
    "Block",
    "NumberParse",
    "normalize_text",
    "normalize_unit",
    "round_value",
    "parse_number",
    "build_reference_spans",
    "read_blocks",
    "collect_input_files",
    "extract_block",
    "extract_files",
    "fixture_coverage_problems",
    "canonical_definition_problems",
    "verify_fixtures",
    "ensure_staging_tables",
    "stage_result",
    "run_extraction",
    "list_hits",
    "list_reviews",
    "review_actions",
    "promote",
    "compute_rule_snapshot_sha",
]
