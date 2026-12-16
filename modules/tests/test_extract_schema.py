# -*- coding: utf-8 -*-
"""Staging DDL single source, explicit migration and a real-schema extraction run."""
from __future__ import annotations

import importlib.util
import re
import sqlite3
import sys
from pathlib import Path

from modules.utils.extract_schema import (
    STAGING_DDL,
    STAGING_EXPECTED_COLUMNS,
    STAGING_META_KEY,
    STAGING_TABLES,
    STAGING_VERSION,
)
from modules.utils.u_extract import list_hits, promote, review_actions, run_extraction

REPO = Path(__file__).resolve().parents[2]
DB5T = REPO / "tools" / "db-library" / "db5t"
MD = DB5T / "schema-v1.md"


def _load(name: str, path: Path):
    root = str(path.parent)
    if root not in sys.path:
        sys.path.insert(0, root)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


MKS = _load("db5t_mkschema_staging_test", DB5T / "mkschema.py")
NEWDB = _load("db5t_newdb_staging_test", DB5T / "newdb.py")
MIG = _load("db5t_migrate_staging_test", DB5T / "migrate_staging_v1.py")
TEST_EXTRACT = _load(
    "test_extract_pipeline_for_real_schema",
    REPO / "modules" / "tests" / "test_extract_pipeline.py",
)


def _build_project(tmp_path: Path, *, staging: bool):
    tmp_path.mkdir(parents=True, exist_ok=True)
    sql = tmp_path / "schema.sql"
    sql.write_text(MKS.render(MD), encoding="utf-8")
    args = [
        "--family", "TST", "--slug", "testproj", "--root", str(tmp_path),
        "--schema", str(sql), "--schema-md", str(MD),
    ]
    if staging:
        args.append("--with-staging")
    assert NEWDB.main(args) == 0
    return tmp_path / "TST" / "testproj" / "testprojdb"


def test_schema_sql_embeds_staging_section_and_newdb_opt_in(tmp_path):
    db = _build_project(tmp_path / "with", staging=True)
    conn = sqlite3.connect(db)
    try:
        tabs = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert set(STAGING_TABLES) <= tabs
        meta = dict(conn.execute("SELECT k, v FROM meta"))
        assert meta[STAGING_META_KEY] == STAGING_VERSION
        idx = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        assert "ix_extract_hit_run_id" in idx and "ix_extract_hit_canonical_id" in idx
        assert "ix_extract_hit_status" in idx and "ix_extract_review_hit_id" in idx
    finally:
        conn.close()
    plain = _build_project(tmp_path / "plain", staging=False)
    conn = sqlite3.connect(plain)
    try:
        tabs = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert not (set(STAGING_TABLES) & tabs)
        assert STAGING_META_KEY not in dict(conn.execute("SELECT k, v FROM meta"))
    finally:
        conn.close()


def test_staging_migration_checks_and_preserves_legacy_rows(tmp_path):
    db = _build_project(tmp_path, staging=False)
    conn = sqlite3.connect(db)
    try:
        old_ddl = [
            re.sub(
                r"\s+REFERENCES\s+[A-Za-z_]+\([A-Za-z_]+\)(?:\s+ON DELETE CASCADE)?",
                "",
                ddl,
            )
            for ddl in STAGING_DDL
        ]
        for ddl in old_ddl:
            conn.execute(ddl)
        conn.execute(
            "INSERT INTO extract_run(run_id, started_at, rule_snapshot_sha256, status) "
            "VALUES ('legacy-run','2026-12-16','sha','done')"
        )
        conn.execute(
            "INSERT INTO extract_hit(run_id, canonical_id, rule_id, rule_version, field_kind, "
            "src_file, char_start, char_end, matched_text, status, created_at) VALUES "
            "('legacy-run','lab.alt','lab.alt',2,'num','x.txt',0,2,'45','staged','2026-12-16')"
        )
        conn.commit()
    finally:
        conn.close()
    before = MIG.inspect(db)
    assert before["ok"] is False
    rep = MIG.migrate(db, backup_to=tmp_path / "backup.db")
    assert rep["applied"] is True and rep["after"]["ok"] is True
    conn = sqlite3.connect(db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM extract_hit WHERE run_id='legacy-run'").fetchone()[0] == 1
        cols = [r[1] for r in conn.execute("PRAGMA table_info(extract_hit)")]
        assert cols == STAGING_EXPECTED_COLUMNS["extract_hit"]
        fks = {
            (r[3], r[2], r[4])
            for r in conn.execute("PRAGMA foreign_key_list(extract_hit)")
        }
        assert ("run_id", "extract_run", "run_id") in fks
        assert ("src_id", "src", "src_id") in fks
        assert dict(conn.execute("SELECT k, v FROM meta"))[STAGING_META_KEY] == STAGING_VERSION
    finally:
        conn.close()


def test_real_schema_end_to_end_extraction(tmp_path):
    # Real 5t project schema + the optional staging module (not the toy DDL).
    pdb = _build_project(tmp_path, staging=True)
    ddb = TEST_EXTRACT._make_dict_db(tmp_path / "dict.db")
    TEST_EXTRACT._add_target(ddb, "lab.alt", "alt")
    conn = sqlite3.connect(pdb)
    try:
        conn.execute("ALTER TABLE clin ADD COLUMN alt REAL")
        conn.execute(
            "INSERT INTO person(family_uid, subject_label) VALUES ('P1','sample1')"
        )
        conn.execute(
            "INSERT INTO clin(family_uid, observed_on, period_month, month_ix, "
            "period_source, src_id, src_row) VALUES ('P1','2026-01-01','2026-01',24312,'exact',1,1)"
        )
        conn.commit()
    finally:
        conn.close()
    txt = tmp_path / "sample1.txt"
    txt.write_text("丙氨酸氨基转移酶 45 U/L\n", encoding="utf-8")
    TEST_EXTRACT._add_src(pdb, txt)
    res = run_extraction(pdb, ddb, [txt], apply=True, run_id="run_real", reader="doctor")
    assert res["applied"] and res["n_hits"] >= 1
    conn = sqlite3.connect(pdb)
    try:
        hits = list_hits(conn)
        hit_id = next(h["hit_id"] for h in hits if h["canonical_id"] == "lab.alt")
        assert conn.execute("SELECT alt FROM clin").fetchone()[0] is None
    finally:
        conn.close()
    review_actions(pdb, accept=[hit_id], apply=True, operator="tester")
    out = promote(pdb, ddb, run_id="run_real", apply=True)
    assert out["promoted"] == 1
    conn = sqlite3.connect(pdb)
    try:
        assert conn.execute("SELECT alt FROM clin").fetchone()[0] == 45.0
        assert conn.execute("SELECT COUNT(*) FROM extract_apply WHERE run_id='run_real'").fetchone()[0] == 1
    finally:
        conn.close()
