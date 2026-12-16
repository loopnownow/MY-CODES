# -*- coding: utf-8 -*-
"""Single DDL source for the optional standard-v1 extraction staging module.

``schema-v1.md`` documents the module; ``schema.sql`` embeds this module's DDL
under ``-- @section staging`` (see ``mkschema.py``); ``newdb.py --with-staging``
and ``migrate_staging_v1.py`` both consume the same definitions.  Extraction
code (``u_extract``) checks/creates the same tables and never keeps a second
copy of the DDL.
"""
from __future__ import annotations

STAGING_VERSION = "v1"
STAGING_META_KEY = "staging_version"
STAGING_TABLES = ("extract_run", "extract_hit", "extract_review", "extract_apply")

STAGING_DDL = (
    """
    CREATE TABLE IF NOT EXISTS extract_run (
      run_id TEXT PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT,
      rule_snapshot_sha256 TEXT NOT NULL, src_files TEXT,
      status TEXT NOT NULL CHECK (status IN ('running','done','failed')),
      operator TEXT, note TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS extract_hit (
      hit_id INTEGER PRIMARY KEY,
      run_id TEXT NOT NULL REFERENCES extract_run(run_id) ON DELETE CASCADE,
      canonical_id TEXT NOT NULL, rule_id TEXT NOT NULL, rule_version INTEGER NOT NULL,
      field_kind TEXT NOT NULL, family_uid TEXT,
      src_id INTEGER REFERENCES src(src_id), src_file TEXT NOT NULL, src_sha256 TEXT,
      page INTEGER, block_no INTEGER, cell_row INTEGER, cell_col INTEGER,
      line INTEGER, sent_no INTEGER, char_start INTEGER NOT NULL, char_end INTEGER NOT NULL,
      matched_text TEXT NOT NULL, label_text TEXT,
      raw_value TEXT, raw_value2 TEXT, raw_unit TEXT, op TEXT, qualifier TEXT,
      value_num REAL, value_enum TEXT, value_text TEXT,
      unit_raw TEXT, unit_si TEXT, conversion_factor TEXT,
      decimals INTEGER, value_rounded REAL, plausibility TEXT,
      review_reason TEXT,
      status TEXT NOT NULL DEFAULT 'staged'
        CHECK (status IN ('staged','accepted','rejected','promoted')),
      reader TEXT,
      created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS extract_review (
      review_id INTEGER PRIMARY KEY,
      run_id TEXT NOT NULL REFERENCES extract_run(run_id) ON DELETE CASCADE,
      hit_id INTEGER REFERENCES extract_hit(hit_id) ON DELETE CASCADE,
      canonical_id TEXT, reason TEXT NOT NULL, severity TEXT NOT NULL DEFAULT 'P2',
      detail TEXT, status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open','resolved','ignored')),
      resolution TEXT, resolved_by TEXT, resolved_at TEXT, created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS extract_apply (
      hit_id INTEGER PRIMARY KEY REFERENCES extract_hit(hit_id) ON DELETE CASCADE,
      run_id TEXT NOT NULL REFERENCES extract_run(run_id),
      family_uid TEXT NOT NULL,
      target_table TEXT NOT NULL, target_column TEXT NOT NULL,
      src_id INTEGER NOT NULL REFERENCES src(src_id), src_row INTEGER,
      applied_at TEXT NOT NULL
    )
    """,
)

STAGING_INDEX_DDL = (
    "CREATE INDEX IF NOT EXISTS ix_extract_hit_run_id ON extract_hit(run_id)",
    "CREATE INDEX IF NOT EXISTS ix_extract_hit_canonical_id ON extract_hit(canonical_id)",
    "CREATE INDEX IF NOT EXISTS ix_extract_hit_status ON extract_hit(status)",
    "CREATE INDEX IF NOT EXISTS ix_extract_review_run_id ON extract_review(run_id)",
    "CREATE INDEX IF NOT EXISTS ix_extract_review_hit_id ON extract_review(hit_id)",
    "CREATE INDEX IF NOT EXISTS ix_extract_review_status ON extract_review(status)",
    "CREATE INDEX IF NOT EXISTS ix_extract_apply_run_id ON extract_apply(run_id)",
)

STAGING_SECTION_SQL = "\n\n".join(
    [ddl.strip().rstrip(";") + ";" for ddl in STAGING_DDL]
    + [ddl.strip().rstrip(";") + ";" for ddl in STAGING_INDEX_DDL]
)

STAGING_EXPECTED_COLUMNS = {
    "extract_run": [
        "run_id", "started_at", "finished_at", "rule_snapshot_sha256",
        "src_files", "status", "operator", "note",
    ],
    "extract_hit": [
        "hit_id", "run_id", "canonical_id", "rule_id", "rule_version",
        "field_kind", "family_uid", "src_id", "src_file", "src_sha256",
        "page", "block_no", "cell_row", "cell_col", "line", "sent_no",
        "char_start", "char_end", "matched_text", "label_text", "raw_value",
        "raw_value2", "raw_unit", "op", "qualifier", "value_num",
        "value_enum", "value_text", "unit_raw", "unit_si",
        "conversion_factor", "decimals", "value_rounded", "plausibility",
        "review_reason", "status", "reader", "created_at",
    ],
    "extract_review": [
        "review_id", "run_id", "hit_id", "canonical_id", "reason",
        "severity", "detail", "status", "resolution", "resolved_by",
        "resolved_at", "created_at",
    ],
    "extract_apply": [
        "hit_id", "run_id", "family_uid", "target_table", "target_column",
        "src_id", "src_row", "applied_at",
    ],
}

STAGING_FK_DDL = {
    "extract_hit": [
        ("run_id", "extract_run", "run_id"),
        ("src_id", "src", "src_id"),
    ],
    "extract_review": [
        ("run_id", "extract_run", "run_id"),
        ("hit_id", "extract_hit", "hit_id"),
    ],
    "extract_apply": [
        ("hit_id", "extract_hit", "hit_id"),
        ("run_id", "extract_run", "run_id"),
        ("src_id", "src", "src_id"),
    ],
}
