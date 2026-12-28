"""tools/db-library/add_phi_sheets.py: OOXML phi-sheet injection and dry-run counts."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import zipfile
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Font, PatternFill

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "db-library" / "add_phi_sheets.py"
HEADERS = [
    "Patient_ID", "uid", "Name", "Name_Suffix", "Sex", "BirthDate",
    "StudyDate", "Phone", "ID_Card", "Address", "Outpatient_No",
    "Inpatient_No", "Pathology_No", "Imaging_No", "Sample_No",
    "Physical_Exam_No", "MRN", "Other_No", "ID_Status", "Note",
]
# Synthetic fixture values only; none are real patient data.
SECRET_VALUES = [
    "测试甲", "测试乙", "138****0002", "139****9992", "110***********5678",
    "OP1-A", "OP2", "PATH1", "IMG2", "S1", "OTHER2", "备注2",
]
UID_VALUES = ["FAM-000001", "FAM-000002", "FAM-000003"]


def _run(root: Path, *args: str) -> tuple[subprocess.CompletedProcess[str], dict]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "--root", str(root), "--json", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60, env=env,
    )
    if proc.returncode != 0:
        raise AssertionError(f"CLI failed ({proc.returncode}): {proc.stderr}\n{proc.stdout}")
    return proc, json.loads(proc.stdout)


def _make_family_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute(
        "create table id (family_uid text primary key, name text, sex text, birth_date text, "
        "id_card text, phone text, address text, inpatient_no text, outpatient_no text, "
        "mrn text, imaging_no text, pathology_no text, sample_no text, study_uid text, "
        "misc_id text, id_status text, note text)"
    )
    con.execute(
        "create table id_number (family_uid text, kind text, value text, issuer text)"
    )
    con.executemany(
        "insert into id values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        [
            ("FAM-000001", "测试乙", "Female", None, "110***********1234", None,
             None, None, None, None, None, None, None, None, None, "keyed_full", "note-1"),
            ("FAM-000002", "测试甲", "Male", "1980-01", "110***********5678",
             "138****0002", "上海", "IN2", "OP2", "MR2", "IMG2", "PATH2", "S2",
             None, "MISC2", "keyed_partial", "备注2"),
        ],
    )
    con.executemany(
        "insert into id_number(family_uid, kind, value, issuer) values (?,?,?,?)",
        [
            ("FAM-000001", "outpatient", "OP1-B", "i"), ("FAM-000001", "outpatient", "OP1-A", "i"),
            ("FAM-000001", "inpatient", "IN1", "i"), ("FAM-000001", "pathology", "PATH1", "i"),
            ("FAM-000001", "sample", "S1", "i"), ("FAM-000001", "mrn", "MR1", "i"),
            ("FAM-000001", "other", "OTH1", "i"), ("FAM-000001", "phone", "PHONE1", "i"),
            ("FAM-000002", "phone", "139****9992", "i"),
            ("FAM-000002", "sample", "S2-B", "i"), ("FAM-000002", "sample", "S2-A", "i"),
            ("FAM-000002", "sample", "S2-A", "i"), ("FAM-000002", "other", "OTHER2", "i"),
            ("FAM-000002", "imaging", "IMG2", "i"), ("FAM-000002", "pathology", "PATH2", "i"),
            ("FAM-000002", "outpatient", "OP2", "i"),
        ],
    )
    con.commit()
    con.close()


def _make_leaf_db(path: Path, uids: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("create table person (family_uid text, subject_label text, id_status text)")
    con.executemany(
        "insert into person values (?,?,?)",
        [(uid, "L", "label_only") for uid in uids],
    )
    con.commit()
    con.close()


def _make_workbook(path: Path, with_chart: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "clin"
    ws["A1"] = "ID"
    ws["B1"] = "Value"
    ws["A2"] = "p1"
    ws["B2"] = 1
    ws["A1"].font = Font(bold=True, color="FFFFFF")
    ws["A1"].fill = PatternFill("solid", fgColor="336699")
    if with_chart:
        chart = BarChart()
        chart.title = "fixture chart"
        data = Reference(ws, min_col=2, min_row=1, max_row=2)
        cats = Reference(ws, min_col=1, min_row=2, max_row=2)
        chart.add_data(data, titles_from_data=True)
        chart.set_categories(cats)
        ws.add_chart(chart, "D2")
    wb.save(path)
    wb.close()


def _fixture(tmp_path: Path) -> Path:
    root = tmp_path / "DataBase"
    fam = root / "FAM"
    _make_family_db(fam / "_PHI" / "FAMdb")
    leaf = fam / "demo_leaf"
    _make_leaf_db(leaf / "demo_leafdb", ["FAM-000002", "FAM-000001", "FAM-000003"])
    _make_workbook(leaf / "demo_leaf.xlsx")
    return root


def test_dry_run_counts_and_hashes_only(tmp_path: Path) -> None:
    root = _fixture(tmp_path)
    wb = root / "FAM" / "demo_leaf" / "demo_leaf.xlsx"
    before = wb.read_bytes()
    proc, data = _run(root, "--dry-run")
    assert proc.returncode == 0
    assert data["mode"] == "dry-run"
    assert data["totals"]["workbook_count"] == 1
    assert data["totals"]["would_add"] == 1
    assert data["totals"]["total_rows"] == 3
    book = data["books"][0]
    assert book["rows"] == 3
    assert book["rows_with_name"] == 2
    assert book["rows_with_numbers"] == 2
    assert book["original_sha256"] == data["books"][0]["original_sha256"]
    assert book["status"] == "would_add"
    assert wb.read_bytes() == before  # dry-run never writes
    for secret in SECRET_VALUES:
        assert secret not in proc.stdout
        assert secret not in proc.stderr
    for uid in UID_VALUES:
        assert uid not in proc.stdout
        assert uid not in proc.stderr


def test_apply_writes_phi_and_preserves_other_zip_members(tmp_path: Path) -> None:
    root = _fixture(tmp_path)
    wb = root / "FAM" / "demo_leaf" / "demo_leaf.xlsx"
    with zipfile.ZipFile(wb) as z:
        original = {n: z.read(n) for n in z.namelist()}
    assert any(n.startswith("xl/charts/") for n in original)
    proc, data = _run(root, "--apply")
    assert proc.returncode == 0
    assert data["totals"]["written"] == 1
    book = data["books"][0]
    assert book["status"] == "written"
    assert book["new_sha256"] != book["original_sha256"]
    with zipfile.ZipFile(wb) as z:
        after = {n: z.read(n) for n in z.namelist()}
    changed = {"xl/workbook.xml", "xl/_rels/workbook.xml.rels", "[Content_Types].xml"}
    assert set(original).issubset(after)
    for name, data_before in original.items():
        if name not in changed:
            assert after[name] == data_before, name
    new_parts = [n for n in after if n not in original]
    assert new_parts and new_parts[0].startswith("xl/worksheets/")
    for secret in SECRET_VALUES:
        assert secret not in proc.stdout

    wb2 = load_workbook(wb, data_only=True)
    assert wb2.sheetnames[-1] == "phi"
    ws = wb2["phi"]
    rows = list(ws.iter_rows(values_only=True))
    assert list(rows[0]) == HEADERS
    assert len(rows) == 4
    # person row order is preserved: U2, U1, U3.
    assert rows[1][0] == rows[1][1] == "FAM-000002"
    assert rows[2][0] == rows[2][1] == "FAM-000001"
    assert rows[3][0] == rows[3][1] == "FAM-000003"
    assert rows[1][2] == "测试甲"
    assert rows[2][2] == "测试乙"
    assert rows[1][7] == "138****0002; 139****9992"       # Phone: id + id_number, sorted
    assert rows[1][8] == "110***********5678"              # ID_Card
    assert rows[1][10] == "OP2"                            # Outpatient_No deduped
    assert rows[1][11] == "IN2"                            # Inpatient_No
    assert rows[1][13] == "IMG2"                           # Imaging_No deduped
    assert rows[1][14] == "S2; S2-A; S2-B"                 # Sample_No sorted unique
    assert rows[1][16] == "MR2"
    assert rows[1][17] == "MISC2; OTHER2"                  # misc_id + kind other
    assert rows[1][18] == "keyed_partial"
    assert rows[1][19] == "备注2"
    assert rows[2][18] == "keyed_full"
    assert rows[2][19] == "note-1"
    for col in (3, 6, 15):
        assert rows[1][col] is None or rows[1][col] == ""  # no-source columns
    assert rows[2][7] == "PHONE1"
    assert rows[2][10] == "OP1-A; OP1-B"
    assert rows[2][11] == "IN1"
    assert rows[2][12] == "PATH1"
    assert rows[2][14] == "S1"
    assert rows[2][16] == "MR1"
    assert rows[2][17] == "OTH1"
    # U3 has no id record: row exists, keys filled, identity columns blank.
    assert all(v is None or v == "" for v in rows[3][2:])
    # chart and style are preserved.
    assert any(n.startswith("xl/charts/") for n in after)
    assert wb2["clin"]["A1"].font.bold is True
    assert wb2["clin"]["A1"].fill.fgColor.rgb.endswith("336699")


def test_apply_is_idempotent(tmp_path: Path) -> None:
    root = _fixture(tmp_path)
    wb = root / "FAM" / "demo_leaf" / "demo_leaf.xlsx"
    _, first = _run(root, "--apply")
    assert first["totals"]["written"] == 1
    after_first = wb.read_bytes()
    _, second = _run(root, "--apply")
    assert second["totals"]["written"] == 0
    assert second["totals"]["skipped_existing"] == 1
    assert second["books"][0]["status"] == "skipped_existing"
    assert second["books"][0]["new_sha256"] is None
    assert wb.read_bytes() == after_first


def test_report_contains_counts_not_secret_values(tmp_path: Path) -> None:
    root = _fixture(tmp_path)
    report = tmp_path / "dryrun.md"
    proc, data = _run(root, "--dry-run", "--report-md", str(report))
    text = report.read_text(encoding="utf-8")
    assert data["totals"]["workbook_count"] == 1
    assert "rows_with_name" in text
    assert "rows_with_numbers" in text
    assert data["books"][0]["original_sha256"] in text
    assert "3" in text
    for secret in SECRET_VALUES:
        assert secret not in text
        assert secret not in proc.stdout
    for uid in UID_VALUES:
        assert uid not in text
        assert uid not in proc.stdout


def test_no_phi_db_rows_still_built_with_blank_identity(tmp_path: Path) -> None:
    root = tmp_path / "DataBase"
    fam = root / "NOPHI"
    leaf = fam / "animal_leaf"
    _make_leaf_db(leaf / "animal_leafdb", ["ANIMAL-000001"])
    _make_workbook(leaf / "animal_leaf.xlsx", with_chart=False)
    proc, data = _run(root, "--apply")
    assert proc.returncode == 0
    assert data["totals"]["written"] == 1
    wb = load_workbook(leaf / "animal_leaf.xlsx", data_only=True)
    assert wb.sheetnames[-1] == "phi"
    rows = list(wb["phi"].iter_rows(values_only=True))
    assert len(rows) == 2
    assert rows[1][0] == rows[1][1] == "ANIMAL-000001"
    assert all(v is None or v == "" for v in rows[1][2:])
    wb.close()
