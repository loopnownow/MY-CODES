# -*- coding: utf-8 -*-
"""Check / migrate the optional standard-v1 extraction staging module.

Default is a read-only check (exit 1 when tables, indexes, foreign keys or the
``meta.staging_version`` marker are missing).  ``--apply --backup-to`` performs
the explicit migration on a project library DB; existing staging rows and all
business tables are preserved.

Usage:
  python -B tools/db-library/db5t/migrate_staging_v1.py --db <slug>db
  python -B tools/db-library/db5t/migrate_staging_v1.py --db <slug>db \
      --apply --backup-to <snapshot path>
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import pathlib
import shutil
import sqlite3
import sys
from pathlib import Path

HERE = pathlib.Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
from modules.utils.extract_schema import (  # noqa: E402
    STAGING_DDL,
    STAGING_EXPECTED_COLUMNS,
    STAGING_FK_DDL,
    STAGING_INDEX_DDL,
    STAGING_META_KEY,
    STAGING_TABLES,
    STAGING_VERSION,
)


def sha256_path(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _table_names(conn: sqlite3.Connection) -> set[str]:
    return {
        r[0]
        for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }


def _table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA table_info('{table}')")]


def _table_fks(conn: sqlite3.Connection, table: str) -> set[tuple[str, str, str]]:
    return {
        (str(r[3]), str(r[2]), str(r[4]))
        for r in conn.execute(f"PRAGMA foreign_key_list('{table}')")
    }


def inspect(db_path: str | Path) -> dict:
    """Read-only check of the staging module."""
    p = Path(db_path)
    if not p.exists():
        return {"ok": False, "db": str(p), "problems": ["database not found"]}
    conn = sqlite3.connect(f"file:{p.resolve().as_posix()}?mode=ro", uri=True)
    problems: list[str] = []
    try:
        tables = _table_names(conn)
        details: dict[str, dict] = {}
        for table in STAGING_TABLES:
            if table not in tables:
                problems.append(f"missing table {table}")
                details[table] = {"present": False}
                continue
            cols = _table_columns(conn, table)
            expected = STAGING_EXPECTED_COLUMNS[table]
            fks = _table_fks(conn, table)
            expected_fks = {
                (src_col, ref_table, ref_col)
                for src_col, ref_table, ref_col in STAGING_FK_DDL.get(table, [])
                if ref_table in tables
            }
            details[table] = {
                "present": True,
                "columns_match": cols == expected,
                "foreign_keys": sorted(fks),
                "foreign_keys_match": expected_fks <= fks,
            }
            if cols != expected:
                problems.append(f"table {table} columns differ from staging v1")
            if expected_fks and not expected_fks <= fks:
                problems.append(f"table {table} lacks staging v1 foreign keys")
        indexes = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
            if r[0] and not str(r[0]).startswith("sqlite_autoindex")
        }
        expected_index_names = []
        for ddl in STAGING_INDEX_DDL:
            name = ddl.split("EXISTS ", 1)[1].split(" ", 1)[0]
            expected_index_names.append(name)
        missing_idx = [n for n in expected_index_names if n not in indexes]
        if missing_idx:
            problems.extend(f"missing index {n}" for n in missing_idx)
        marker = None
        if "meta" in tables:
            row = conn.execute(
                "SELECT v FROM meta WHERE k=?", (STAGING_META_KEY,)
            ).fetchone()
            marker = row[0] if row else None
        if marker != STAGING_VERSION:
            problems.append(
                f"meta.{STAGING_META_KEY} is {marker!r}, expected {STAGING_VERSION!r}"
            )
        details["meta"] = {"staging_version": marker}
    finally:
        conn.close()
    return {
        "ok": not problems,
        "db": str(p),
        "staging_version": STAGING_VERSION,
        "tables": details,
        "problems": problems,
    }


def _verify_backup(db_path: Path, backup_to: Path) -> dict:
    if backup_to.exists():
        if sha256_path(backup_to) != sha256_path(db_path):
            raise SystemExit(
                f"backup already exists and differs from live project DB: {backup_to}; "
                "choose a new --backup-to path"
            )
        method = "existing-identical"
    else:
        backup_to.parent.mkdir(parents=True, exist_ok=True)
        wal = Path(str(db_path) + "-wal")
        if wal.exists() and wal.stat().st_size > 0:
            src = sqlite3.connect(str(db_path))
            dst = sqlite3.connect(str(backup_to))
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
            method = "sqlite-backup-api (WAL present)"
        else:
            shutil.copy2(db_path, backup_to)
            method = "shutil.copy2"
    bak = sqlite3.connect(f"file:{backup_to.resolve().as_posix()}?mode=ro", uri=True)
    try:
        integrity = bak.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        bak.close()
    if integrity != "ok":
        raise SystemExit(f"backup integrity_check failed: {integrity}")
    return {
        "path": str(backup_to),
        "sha256": sha256_path(backup_to),
        "live_sha256": sha256_path(db_path),
        "method": method,
        "integrity": integrity,
    }


def _rebuild_table(conn: sqlite3.Connection, table: str) -> None:
    """Rebuild a legacy staging table with the canonical DDL, preserving rows."""
    expected = STAGING_EXPECTED_COLUMNS[table]
    old_cols = _table_columns(conn, table)
    if set(expected) - set(old_cols):
        missing = sorted(set(expected) - set(old_cols))
        raise SystemExit(
            f"cannot migrate legacy {table}: missing columns {missing}; backup kept"
        )
    legacy = f"__staging_migr_{table}"
    conn.execute(f'ALTER TABLE "{table}" RENAME TO "{legacy}"')
    create_sql = None
    for ddl in STAGING_DDL:
        if f"CREATE TABLE IF NOT EXISTS {table} " in ddl or f"CREATE TABLE IF NOT EXISTS {table}(" in ddl:
            create_sql = ddl.replace("IF NOT EXISTS ", "")
            break
    if create_sql is None:
        raise SystemExit(f"canonical DDL not found for {table}")
    conn.execute(create_sql)
    conn.execute(
        f'INSERT INTO "{table}" ({", ".join(expected)}) '
        f'SELECT {", ".join(expected)} FROM "{legacy}"'
    )
    conn.execute(f'DROP TABLE "{legacy}"')


def migrate(db_path: str | Path, *, backup_to: str | Path | None = None) -> dict:
    p = Path(db_path)
    if not p.exists():
        raise SystemExit(f"project library DB not found: {p}")
    if not backup_to:
        raise SystemExit("--apply requires --backup-to (fresh snapshot before writing)")
    backup_info = _verify_backup(p, Path(backup_to))
    conn = sqlite3.connect(str(p))
    conn.isolation_level = None
    conn.execute("PRAGMA foreign_keys=OFF")
    before = inspect(p)
    try:
        conn.execute("BEGIN IMMEDIATE")
        tables = _table_names(conn)
        for table in STAGING_TABLES:
            if table not in tables:
                for ddl in STAGING_DDL:
                    if f"CREATE TABLE IF NOT EXISTS {table} " in ddl or f"CREATE TABLE IF NOT EXISTS {table}(" in ddl:
                        conn.execute(ddl)
                        break
                continue
            cols = _table_columns(conn, table)
            expected = STAGING_EXPECTED_COLUMNS[table]
            fks = _table_fks(conn, table)
            expected_fks = {
                (src_col, ref_table, ref_col)
                for src_col, ref_table, ref_col in STAGING_FK_DDL.get(table, [])
            }
            # Rebuild when the legacy table lacks canonical columns or FKs.
            needs_rebuild = cols != expected or not expected_fks <= fks
            if needs_rebuild:
                _rebuild_table(conn, table)
        for ddl in STAGING_INDEX_DDL:
            conn.execute(ddl)
        if "meta" in _table_names(conn):
            conn.execute(
                "INSERT OR REPLACE INTO meta(k, v) VALUES (?, ?)",
                (STAGING_META_KEY, STAGING_VERSION),
            )
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk:
            raise SystemExit(f"foreign_key_check failed after migration: {fk[:5]}")
        conn.execute("COMMIT")
        conn.execute("PRAGMA foreign_keys=ON")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        conn.close()
    after = inspect(p)
    return {
        "applied": True,
        "db": str(p),
        "backup": backup_info,
        "before": before,
        "after": after,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="check/migrate standard v1 extraction staging")
    ap.add_argument("--db", required=True, help="project library DB (<slug>db)")
    ap.add_argument("--apply", action="store_true", help="write the migration (default check only)")
    ap.add_argument("--backup-to", default=None, help="fresh snapshot path (required with --apply)")
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args(argv)
    if args.apply:
        rep = migrate(args.db, backup_to=args.backup_to)
        rep["done_at"] = dt.datetime.now().astimezone().isoformat(timespec="seconds")
        ok = bool(rep["after"]["ok"])
    else:
        rep = inspect(args.db)
        ok = bool(rep["ok"])
    if args.json_out:
        pathlib.Path(args.json_out).write_text(
            json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
