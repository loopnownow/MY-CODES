"""t2357u: D100 same-table workbook shard cap (official 5t gate).

Contract (MY-RULES db-schema.md): a single target table may occupy at
most 5 workbook sheets (shards). A workbook may have more than 5
sheets when those sheets land on different tables.
"""
from __future__ import annotations

import csv
import importlib.util
import sqlite3
import sys
from pathlib import Path

from openpyxl import Workbook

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


GATES = _load("db5t_gates_d100", DB5T / "gates.py")

MAP_FIELDS = [
    "src_file", "src_sheet", "src_header_row", "src_header", "src_column",
    "target_table", "target_column", "dtype", "unit", "enum_values",
    "missing_rule", "transform", "expect_rows",
]


def _leaf(tmp_path: Path, slug: str, tables: list[str]) -> tuple[str, Path]:
    leaf = tmp_path / slug
    leaf.mkdir()
    db = leaf / f"{slug}db"
    c = sqlite3.connect(db)
    for t in tables:
        c.execute(f'create table "{t}" (x text)')
    c.commit()
    c.close()
    return slug, db


def _write_map(leaf: Path, slug: str, pairs: list[tuple[str, str]]) -> None:
    path = leaf / "map.csv"
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=MAP_FIELDS)
        w.writeheader()
        for sheet, table in pairs:
            w.writerow({
                "src_file": f"{slug}.xlsx",
                "src_sheet": sheet,
                "src_header_row": 1,
                "src_header": "x",
                "src_column": "x",
                "target_table": table,
                "target_column": "x",
                "dtype": "TEXT",
                "unit": "-",
                "enum_values": "",
                "missing_rule": "",
                "transform": "-",
                "expect_rows": 0,
            })


def _write_xlsx(leaf: Path, slug: str, sheets: list[str]) -> None:
    wb = Workbook()
    wb.remove(wb.active)
    for name in sheets:
        ws = wb.create_sheet(name)
        ws.append(["x"])
    wb.save(leaf / f"{slug}.xlsx")


def test_six_map_sheets_same_table_fail(tmp_path):
    slug, db = _leaf(tmp_path, "demo", ["clin", "person", "qc"])
    pairs = [(f"clin_{i}", "clin") for i in range(1, 7)]
    _write_map(db.parent, slug, pairs)
    _write_xlsx(db.parent, slug, [s for s, _ in pairs])
    lines, n = GATES.d100_table_shards([(slug, db)])
    assert n == 1
    text = "\n".join(lines)
    assert "!! P1" in text
    assert "clin" in text
    assert "6 个工作单" in text


def test_five_shards_plus_other_tables_pass(tmp_path):
    slug, db = _leaf(
        tmp_path, "tyq_DMN",
        ["person", "clin", "qc", "_modules_mri", "mri_value",
         "_modules_ct", "ct_value", "_modules_pet", "pet_value"],
    )
    pairs = [
        ("person", "person"),
        ("clin", "clin"),
        ("clin_2", "clin"),
        ("clin_3", "clin"),
        ("clin_4", "clin"),
        ("clin_5", "clin"),
        ("qc", "qc"),
        ("_modules_mri", "_modules_mri"),
        ("mri_value", "mri_value"),
        ("_modules_ct", "_modules_ct"),
        ("ct_value", "ct_value"),
        ("_modules_pet", "_modules_pet"),
        ("pet_value", "pet_value"),
    ]
    _write_map(db.parent, slug, pairs)
    _write_xlsx(db.parent, slug, [s for s, _ in pairs])
    lines, n = GATES.d100_table_shards([(slug, db)])
    assert n == 0
    assert "!!" not in "\n".join(lines)


def test_nine_distinct_tables_are_not_a_cap_violation(tmp_path):
    tables = [
        "person", "clin", "qc",
        "_modules_mri", "mri_value",
        "_modules_ct", "ct_value",
        "_modules_pet", "pet_value",
    ]
    slug, db = _leaf(tmp_path, "tyq_DMN", tables)
    _write_xlsx(db.parent, slug, tables)
    lines, n = GATES.d100_table_shards([(slug, db)])
    assert n == 0
    assert "!!" not in "\n".join(lines)


def test_six_xlsx_suffix_shards_fail_without_map(tmp_path):
    slug, db = _leaf(tmp_path, "demo", ["clin", "person"])
    sheets = ["clin"] + [f"clin_{i}" for i in range(2, 7)]
    _write_xlsx(db.parent, slug, sheets)
    lines, n = GATES.d100_table_shards([(slug, db)])
    assert n == 1
    assert "!! P1" in "\n".join(lines)


def test_renamed_sheets_still_count_via_map_target(tmp_path):
    """不得靠改单名绕开上限：map.csv target_table is what fill uses."""
    slug, db = _leaf(tmp_path, "demo", ["clin", "person"])
    aliases = [f"clin_part{i}" for i in range(1, 7)]
    _write_map(db.parent, slug, [(s, "clin") for s in aliases])
    _write_xlsx(db.parent, slug, aliases)
    lines, n = GATES.d100_table_shards([(slug, db)])
    assert n == 1
    text = "\n".join(lines)
    assert "clin" in text
    assert "clin_part1" in text
