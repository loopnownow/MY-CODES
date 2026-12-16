# -*- coding: utf-8 -*-
"""Standard v1 global-dict migration helpers: alias exclusions and decisions."""
from __future__ import annotations

import importlib.util
import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DB5T = REPO / "tools" / "db-library" / "db5t"


def _load(name: str, path: Path):
    root = str(path.parent)
    if root not in sys.path:
        sys.path.insert(0, root)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


MIG = _load("db5t_migrate_dict_v1_test", DB5T / "migrate_dict_v1.py")


def test_item_alias_seed_excludes_wrong_and_ambiguous_mappings():
    rows = MIG.item_alias_rows([
        {"alias": "nlr", "canonical_id": "lab.neutrophil"},
        {"alias": "plr", "canonical_id": "lab.lymphocyte"},
        {"alias": "egfr", "canonical_id": "lab.egfr"},
        {"alias": "egfr", "canonical_id": "pth.egfr"},
    ])
    pairs = {(r[0], r[1]) for r in rows}
    assert ("lab.neutrophil", "nlr") not in pairs
    assert ("lab.lymphocyte", "plr") not in pairs
    assert not any(alias == "egfr" for _cid, alias, *_ in rows)
    assert ("lab.nlr", "nlr") in pairs
    assert ("lab.plr", "plr") in pairs


def test_alias_cleanup_and_project_column_decisions():
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute(
            "CREATE TABLE item_alias(canonical_id TEXT, alias_norm TEXT, lang TEXT, "
            "alias_kind TEXT, priority INTEGER, source TEXT)"
        )
        conn.executemany(
            "INSERT INTO item_alias VALUES (?,?,?,?,?,?)",
            [
                ("lab.neutrophil", "nlr", "en", "alias_map", 100, "x"),
                ("lab.lymphocyte", "plr", "en", "alias_map", 100, "x"),
                ("lab.egfr", "egfr", "en", "standard_name", 10, "x"),
                ("pth.egfr", "egfr", "en", "standard_name", 10, "x"),
                ("lab.nlr", "nlr", "en", "standard_name", 10, "x"),
                ("lab.plr", "plr", "en", "standard_name", 10, "x"),
            ],
        )
        rep = MIG.cleanup_alias_ambiguity(conn)
        assert rep == {"removed": 4, "remaining_ambiguous": 0}
        assert conn.execute("SELECT COUNT(*) FROM item_alias").fetchone()[0] == 2

        conn.execute(
            "CREATE TABLE dict(scope TEXT, table_name TEXT, column_name TEXT, "
            "canonical_id TEXT, role TEXT, unit TEXT, unit_si TEXT, decimals INTEGER, "
            "cluster TEXT, full_name_en TEXT, status TEXT, description TEXT)"
        )
        conn.executemany(
            "INSERT INTO dict(scope, table_name, column_name) VALUES (?,?,?)",
            [
                ("proj:wky_OEM", "clin", "nlr"),
                ("proj:wky_OEM", "clin", "plr"),
                ("proj:zjl_WML", "clin", "egfr"),
            ],
        )
        changed = MIG.resolve_project_column_ambiguity(conn)
        assert changed == {
            "proj:wky_OEM.nlr": 1,
            "proj:wky_OEM.plr": 1,
            "proj:zjl_WML.egfr": 1,
        }
        rows = {
            (r[0], r[1]): r
            for r in conn.execute(
                "SELECT scope, column_name, canonical_id, role, unit, unit_si, "
                "decimals, cluster, status, description FROM dict"
            )
        }
        nlr = rows[("proj:wky_OEM", "nlr")]
        assert nlr[2] == "lab.nlr" and nlr[3] == "derived" and nlr[4] == "ratio"
        assert nlr[6] == 2 and nlr[7] == "derived" and "NLR" in nlr[9]
        egfr = rows[("proj:zjl_WML", "egfr")]
        assert egfr[2] == "lab.egfr" and egfr[5] == "mL/min/1.73m2"
        assert egfr[6] == 1 and egfr[7] == "lab_biochem"
    finally:
        conn.close()
