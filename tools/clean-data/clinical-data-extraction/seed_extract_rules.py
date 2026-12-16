#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Seed ``extract_rule`` / ``extract_fixture`` into the global dictionary.

Only INSERTs new rows.  Existing rules/fixtures are compared; any semantic
difference aborts the whole run instead of silently updating the live dict.
``--allow-upgrade`` explicitly retires an older active rule version before
inserting the seed version (used for the HIS rule v2 migration).
Dry-run is the default; with ``--apply`` a fresh backup is made and verified
before the transaction commits.  Fixtures are run through the real matcher and
every active rule is required to carry >=1 positive + >=1 negative fixture.

Usage:
    python tools/clean-data/clinical-data-extraction/seed_extract_rules.py \\
        --dict-db "{RAW}\\Family\\dict.db" --backup-to "<backup path>"
    ... --apply
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from extract_rules_seed import (  # noqa: E402
    FIXTURES,
    RULES,
    duplicate_fixture_keys,
    duplicate_rule_ids,
)
from modules.utils.u_extract import (  # noqa: E402
    ExtractConfig,
    canonical_definition_problems,
    fixture_coverage_problems,
    sha256_file,
    verify_fixtures,
)

_RULE_COMPARE = (
    "canonical_id", "field_kind", "priority", "match_mode", "pattern", "flags",
    "unit_default", "require_unit", "enum_id", "allow_range", "label_value",
    "context_guard", "review_when", "status", "source", "notes",
)
_FIXTURE_COMPARE = (
    "polarity", "text", "expected_value", "expected_unit", "expect_hit",
)
_COUNT_TABLES = (
    "dict", "canonical_item", "item_alias", "enum_set", "enum_map", "unit_conversion",
    "extract_rule", "extract_fixture", "extract_override", "ref_range",
)


def _row_dicts(conn: sqlite3.Connection, sql: str, params=()) -> list[dict]:
    cur = conn.execute(sql, params)
    cols = [d[0] for d in (cur.description or [])]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _counts(conn: sqlite3.Connection) -> dict[str, int]:
    out = {}
    for table in _COUNT_TABLES:
        try:
            out[table] = int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
        except sqlite3.Error:
            out[table] = -1
    return out


def _verify_backup(dict_path: Path, backup_path: Path) -> dict:
    """Copy the live dict (or verify an identical existing backup)."""
    sha_live = sha256_file(dict_path)
    if backup_path.exists():
        sha_bak = sha256_file(backup_path)
        if sha_bak != sha_live:
            raise SystemExit(
                f"backup already exists and differs from live dict: {backup_path}; "
                "choose a new --backup-to path (do not overwrite blindly)"
            )
        method = "existing-identical"
    else:
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        wal = Path(str(dict_path) + "-wal")
        if wal.exists() and wal.stat().st_size > 0:
            src = sqlite3.connect(str(dict_path))
            dst = sqlite3.connect(str(backup_path))
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
            method = "sqlite-backup-api (WAL present)"
        else:
            shutil.copy2(dict_path, backup_path)
            method = "shutil.copy2"
        sha_bak = sha256_file(backup_path)
    bak = sqlite3.connect(f"file:{backup_path.resolve().as_posix()}?mode=ro", uri=True)
    try:
        integrity = bak.execute("PRAGMA integrity_check").fetchone()[0]
        tables = sorted(
            r[0] for r in bak.execute("SELECT name FROM sqlite_master WHERE type='table'")
        )
    finally:
        bak.close()
    if integrity != "ok":
        raise SystemExit(f"backup integrity_check failed: {integrity}")
    if method != "sqlite-backup-api (WAL present)" and sha_bak != sha_live:
        raise SystemExit(f"backup sha256 mismatch: live={sha_live} backup={sha_bak}")
    return {
        "path": str(backup_path),
        "sha256": sha_bak,
        "live_sha256": sha_live,
        "method": method,
        "integrity": integrity,
        "tables": len(tables),
    }


def _plan_rule_inserts(
    conn: sqlite3.Connection, *, allow_upgrade: bool = False
) -> tuple[list[dict], list[str], list[str], list[tuple[str, int]]]:
    to_insert: list[dict] = []
    skipped: list[str] = []
    conflicts: list[str] = []
    to_retire: list[tuple[str, int]] = []
    for rule in RULES:
        existing = _row_dicts(
            conn,
            "SELECT * FROM extract_rule WHERE rule_id=? AND version=?",
            (rule["rule_id"], rule["version"]),
        )
        if existing:
            diffs = [k for k in _RULE_COMPARE if (existing[0].get(k) or None) != (rule.get(k) or None)]
            if diffs:
                conflicts.append(
                    f"rule {rule['rule_id']} v{rule['version']} differs in {diffs}"
                )
            else:
                skipped.append(f"rule {rule['rule_id']} v{rule['version']}")
            continue
        active = _row_dicts(
            conn,
            "SELECT rule_id, version FROM extract_rule WHERE rule_id=? AND status='active'",
            (rule["rule_id"],),
        )
        if active:
            active_versions = {int(a["version"]) for a in active}
            if allow_upgrade and active_versions and int(rule["version"]) not in active_versions:
                to_retire.extend((rule["rule_id"], v) for v in sorted(active_versions))
            else:
                conflicts.append(
                    f"rule {rule['rule_id']} already has active version(s) {[a['version'] for a in active]}"
                )
                continue
        to_insert.append(rule)
    return to_insert, skipped, conflicts, to_retire


def _plan_fixture_inserts(conn: sqlite3.Connection) -> tuple[list[dict], list[str], list[str]]:
    to_insert: list[dict] = []
    skipped: list[str] = []
    conflicts: list[str] = []
    for fx in FIXTURES:
        existing = _row_dicts(
            conn,
            "SELECT * FROM extract_fixture WHERE rule_id=? AND rule_version=? AND fixture_no=?",
            (fx["rule_id"], fx["rule_version"], fx["fixture_no"]),
        )
        if existing:
            diffs = [k for k in _FIXTURE_COMPARE if (existing[0].get(k) or None) != (fx.get(k) or None)]
            if diffs:
                conflicts.append(
                    f"fixture {fx['rule_id']} v{fx['rule_version']} #{fx['fixture_no']} "
                    f"differs in {diffs}"
                )
            else:
                skipped.append(f"fixture {fx['rule_id']} v{fx['rule_version']} #{fx['fixture_no']}")
            continue
        to_insert.append(fx)
    return to_insert, skipped, conflicts


def _insert_rules(conn: sqlite3.Connection, rules: list[dict]) -> None:
    cols = [r[1] for r in conn.execute("PRAGMA table_info(extract_rule)")]
    for rule in rules:
        conn.execute(
            f"INSERT INTO extract_rule({', '.join(cols)}) VALUES ({', '.join(['?'] * len(cols))})",
            [rule.get(col) for col in cols],
        )


def _insert_fixtures(conn: sqlite3.Connection, fixtures: list[dict]) -> None:
    cols = [r[1] for r in conn.execute("PRAGMA table_info(extract_fixture)")]
    for fx in fixtures:
        conn.execute(
            f"INSERT INTO extract_fixture({', '.join(cols)}) VALUES ({', '.join(['?'] * len(cols))})",
            [fx.get(col) for col in cols],
        )


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="seed extract_rule / extract_fixture (INSERT only)")
    ap.add_argument(
        "--dict-db",
        default=str(Path.home() / "dict.db"),
        help="global dict.db path (required in practice)",
    )
    ap.add_argument("--apply", action="store_true", help="commit; default is dry-run")
    ap.add_argument("--backup-to", default=None, help="fresh backup path (required with --apply)")
    ap.add_argument("--no-verify", action="store_true", help="skip fixture run (not recommended)")
    ap.add_argument(
        "--allow-upgrade",
        action="store_true",
        help="retire an older active version before inserting the seed version",
    )
    args = ap.parse_args(argv)

    dict_path = Path(args.dict_db)
    if not dict_path.exists():
        raise SystemExit(f"dict DB not found: {dict_path}")
    if args.apply and not args.backup_to:
        raise SystemExit("--apply requires --backup-to (fresh backup before writing)")

    dups = duplicate_rule_ids()
    if dups:
        raise SystemExit(f"duplicate rule ids in seed: {dups}")
    dup_fx = duplicate_fixture_keys()
    if dup_fx:
        raise SystemExit(f"duplicate fixture keys in seed: {dup_fx}")

    backup_info = None
    if args.apply:
        backup_info = _verify_backup(dict_path, Path(args.backup_to))
        print(f"backup OK: {backup_info['path']}")
        print(f"  method={backup_info['method']} sha256={backup_info['sha256']} "
              f"integrity={backup_info['integrity']}")

    conn = sqlite3.connect(str(dict_path))
    conn.isolation_level = None
    before = _counts(conn)
    conn.execute("BEGIN")
    try:
        rule_inserts, rule_skips, rule_conflicts, rule_retire = _plan_rule_inserts(
            conn, allow_upgrade=args.allow_upgrade
        )
        fx_inserts, fx_skips, fx_conflicts = _plan_fixture_inserts(conn)
        conflicts = rule_conflicts + fx_conflicts
        if conflicts:
            raise SystemExit("seed conflicts; nothing written:\n  " + "\n  ".join(conflicts))
        for rid, version in rule_retire:
            conn.execute(
                "UPDATE extract_rule SET status='retired' "
                "WHERE rule_id=? AND version=? AND status='active'",
                (rid, version),
            )
        _insert_rules(conn, rule_inserts)
        _insert_fixtures(conn, fx_inserts)
        if not args.no_verify:
            cfg = ExtractConfig.from_db(dict_path, connection=conn)
            definition_problems = canonical_definition_problems(cfg)
            if definition_problems:
                raise SystemExit(
                    "canonical definition problems; nothing written:\n  "
                    + "\n  ".join(definition_problems)
                )
            problems = fixture_coverage_problems(cfg)
            if problems:
                raise SystemExit("fixture coverage problems; nothing written:\n  " + "\n  ".join(problems))
            results = verify_fixtures(cfg)
            bad = [r for r in results if not r["ok"]]
            if bad:
                detail = "\n  ".join(
                    f"{r['rule_id']} #{r['fixture_no']} ({r['polarity']}): {r['detail']}"
                    for r in bad
                )
                raise SystemExit(f"fixtures failed; nothing written:\n  {detail}")
            print(f"fixtures OK: {len(results)} verified across {len(cfg.rules)} active rules")
        if args.apply:
            conn.execute("COMMIT")
        else:
            conn.execute("ROLLBACK")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    after = _counts(conn)
    conn.close()

    canonical_ids = sorted({r["canonical_id"] for r in RULES})
    summary = {
        "applied": bool(args.apply),
        "rules_seed": len(RULES),
        "fixtures_seed": len(FIXTURES),
        "rules_to_insert": len(rule_inserts),
        "rules_retired": len(rule_retire),
        "rules_skipped_existing": len(rule_skips),
        "fixtures_to_insert": len(fx_inserts),
        "fixtures_skipped_existing": len(fx_skips),
        "canonical_ids": canonical_ids,
        "rule_coverage": {
            rid: sum(1 for r in RULES if r["rule_id"] == rid) for rid in sorted({r["rule_id"] for r in RULES})
        },
        "counts_before": before,
        "counts_after": after,
        "backup": backup_info,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.apply:
        changed = {k: after[k] - before[k] for k in _COUNT_TABLES if after.get(k) != before.get(k)}
        print("row-count deltas:", changed)
    else:
        print("DRY-RUN: transaction rolled back; no rows written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
