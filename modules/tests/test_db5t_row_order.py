"""D107 ingest row order freeze (report-only) and row_order.py baseline writer."""
from __future__ import annotations

import importlib.util
import json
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


GATES = _load("db5t_gates_d107", DB5T / "gates.py")
ROW_ORDER = _load("db5t_row_order", DB5T / "row_order.py")


def _lib(tmp_path, slug="demo"):
    leaf = tmp_path / slug
    leaf.mkdir()
    db = leaf / f"{slug}db"
    c = sqlite3.connect(db)
    c.execute("create table meta(k text primary key, v text not null)")
    c.execute("create table person(family_uid text primary key)")
    c.execute("create table clin(family_uid text, period_month text, unk_seq integer,"
              " v text, primary key(family_uid, period_month, unk_seq))")
    c.executemany("insert into person values (?)", [("A-1",), ("A-2",), ("A-3",)])
    c.executemany("insert into clin values (?,?,?,?)", [
        ("A-1", "2020-01", 0, "x"),
        ("A-2", "2020-01", 0, "x"),
        ("A-3", "2020-01", 0, "x"),
    ])
    c.commit()
    c.close()
    return slug, db


def _apply(db):
    assert ROW_ORDER.main(["--db", str(db), "--apply"]) == 0


def test_unregistered_baseline_is_not_a_violation(tmp_path):
    slug, db = _lib(tmp_path)
    lines, n_bad, n_unreg = GATES.d107_row_order([(slug, db)])
    assert n_bad == 0
    assert n_unreg == 2
    assert "入库行序被改动" not in "\n".join(lines)


def test_baseline_written_by_tool_and_tail_append_passes(tmp_path):
    slug, db = _lib(tmp_path)
    _apply(db)
    c = sqlite3.connect(db)
    c.execute("insert into clin values ('B-1','2020-01',0,'x')")
    c.execute("insert into person values ('B-1')")
    c.commit()
    c.close()
    lines, n_bad, n_unreg = GATES.d107_row_order([(slug, db)])
    assert n_bad == 0
    assert n_unreg == 0
    assert "前缀保持" in "\n".join(lines)


def test_reorder_fails(tmp_path):
    slug, db = _lib(tmp_path)
    _apply(db)
    c = sqlite3.connect(db)
    rows = c.execute("select family_uid,period_month,unk_seq,v from clin order by rowid").fetchall()
    c.execute("delete from clin")
    c.executemany("insert into clin values (?,?,?,?)", [rows[1], rows[0], rows[2]])
    c.commit()
    c.close()
    lines, n_bad, _ = GATES.d107_row_order([(slug, db)])
    assert n_bad == 1
    assert "入库行序被改动" in "\n".join(lines)


def test_middle_delete_fails(tmp_path):
    slug, db = _lib(tmp_path)
    _apply(db)
    c = sqlite3.connect(db)
    c.execute("delete from clin where family_uid='A-2'")
    c.commit()
    c.close()
    lines, n_bad, _ = GATES.d107_row_order([(slug, db)])
    assert n_bad >= 1
    assert "入库行序被改动" in "\n".join(lines)


def test_baseline_columns_follow_pk_order(tmp_path):
    slug, db = _lib(tmp_path)
    _apply(db)
    c = sqlite3.connect(db)
    raw = c.execute("select v from meta where k='row_order.clin'").fetchone()[0]
    c.close()
    base = json.loads(raw)
    assert base["keys"] == ["family_uid", "period_month", "unk_seq"]
    assert base["n"] == 3
    assert base["seq"][0] == ["A-1", "2020-01", "0"]


def test_dry_run_does_not_write(tmp_path):
    slug, db = _lib(tmp_path)
    assert ROW_ORDER.main(["--db", str(db)]) == 0
    c = sqlite3.connect(db)
    assert c.execute("select count(*) from meta where k like 'row_order.%'").fetchone()[0] == 0
    c.close()