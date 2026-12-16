# -*- coding: utf-8 -*-
"""Machine gates D100-D105: positive and negative fixtures."""
from __future__ import annotations

import importlib.util
import json
import sqlite3
import sys
from pathlib import Path

import pandas as pd

from modules.utils.u_meta import META_FIELDS
from modules.utils.u_extract import ensure_staging_tables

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


GATES = _load("db5t_gates_data_test", DB5T / "gates.py")
TEST_EXTRACT = _load(
    "test_extract_pipeline_for_data_gates",
    REPO / "modules" / "tests" / "test_extract_pipeline.py",
)


def _meta_frame(rows):
    return pd.DataFrame(rows, columns=list(META_FIELDS))


def _write_std_workbook(path: Path, *, extra_sheet: str | None = None,
                        phi: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    cln = pd.DataFrame({
        "Patient_ID": [f"P{i}" for i in range(6)],
        "Split": ["train", "train", "train", "test", "test", "test"],
        "Feature": [None, None, 1.0, None, None, None],
        "Group": ["A", "B", "A", "B", "A", "B"],
    })
    meta = _meta_frame([
        {"scope": "workbook", "name": "dropped_columns", "value": "Feature"},
        {"scope": "column", "name": "Group", "outcome_candidate": "true"},
        {"scope": "column", "name": "Feature", "outcome_candidate": "false"},
    ])
    with pd.ExcelWriter(path) as w:
        cln.to_excel(w, sheet_name="cln", index=False)
        pd.DataFrame({"Patient_ID": ["P0"]}).to_excel(w, sheet_name="rad", index=False)
        pd.DataFrame({"note": ["qc"]}).to_excel(w, sheet_name="qc", index=False)
        pd.DataFrame({"note": ["icc"]}).to_excel(w, sheet_name="icc", index=False)
        meta.to_excel(w, sheet_name="meta", index=False)
        if phi:
            pd.DataFrame({
                "Patient_ID": ["P0"], "Name": ["secret_name_a"],
                "Phone": ["secret_phone_a"],
            }).to_excel(w, sheet_name="phi", index=False)
        else:
            pd.DataFrame({"Patient_ID": ["P0"]}).to_excel(w, sheet_name="phi", index=False)
        pd.DataFrame({"release_date": ["2026-12-16"]}).to_excel(
            w, sheet_name="changelog", index=False
        )
        if extra_sheet:
            pd.DataFrame({"x": [1]}).to_excel(w, sheet_name=extra_sheet, index=False)


def _project_dir(tmp_path: Path, *, workbook_name: str = "proj.xlsx",
                 dropped: bool = True) -> Path:
    root = tmp_path / "proj"
    (root / "ref").mkdir(parents=True)
    _write_std_workbook(root / workbook_name)
    (root / "ref" / "settings.ini").write_text(
        'CLIN_SHEET = "cln"\nRAD_SHEET = "rad"\nSPLIT_COL = "Split"\n'
        'CLIN_ID_COL = "Patient_ID"\nOUTCOME_COLS = ["Group"]\n',
        encoding="utf-8",
    )
    if dropped:
        (root / "ref" / "qc_missingness_drop.json").write_text(
            json.dumps({"missing_basis": "train", "dropped": [
                {"column": "Feature", "missing_rate": 0.6667}
            ]}),
            encoding="utf-8",
        )
    return root


def test_d100_sheet_contract_pass_and_fail(tmp_path):
    good = tmp_path / "good.xlsx"
    _write_std_workbook(good)
    lines, n = GATES.d100_seven_sheets([("good", good)])
    assert n == 0 and "7-sheet set OK" in "\n".join(lines)
    bad = tmp_path / "bad.xlsx"
    _write_std_workbook(bad, extra_sheet="Sheet1")
    lines, n = GATES.d100_seven_sheets([("bad", bad)])
    assert n == 1 and "extra" in "\n".join(lines)


def test_d102_meta_outcomes_pass_and_fail(tmp_path):
    root = _project_dir(tmp_path)
    lines, n = GATES.d102_meta_outcomes(root)
    assert n == 0, lines
    # Select an outcome not marked outcome_candidate=true.
    (root / "ref" / "settings.ini").write_text(
        'CLIN_SHEET = "cln"\nOUTCOME_COLS = ["Feature"]\n', encoding="utf-8"
    )
    lines, n = GATES.d102_meta_outcomes(root)
    assert n == 1 and "Feature" in "\n".join(lines)


def test_d104_receipt_protected_and_mirror(tmp_path):
    root = _project_dir(tmp_path)
    lines, n = GATES.d104_missingness_drop(root)
    assert n == 0, lines
    (root / "ref" / "qc_missingness_drop.json").write_text(
        json.dumps({"dropped": [{"column": "Feature", "missing_rate": 0.6667}]}),
        encoding="utf-8",
    )
    # Protected column in the drop receipt is a failure.
    (root / "ref" / "qc_missingness_drop.json").write_text(
        json.dumps({"dropped": [
            {"column": "Feature", "missing_rate": 0.6667},
            {"column": "Split", "missing_rate": 0.6667},
        ]}),
        encoding="utf-8",
    )
    lines, n = GATES.d104_missingness_drop(root)
    assert n >= 1 and "protected column" in "\n".join(lines)
    # Missing receipt: high-missing Feature must be reported.
    (root / "ref" / "qc_missingness_drop.json").unlink()
    lines, n = GATES.d104_missingness_drop(root)
    assert n >= 1 and "lack receipt" in "\n".join(lines)


def test_d101_phi_guard_pass_and_exposure(tmp_path):
    root = _project_dir(tmp_path)
    lines, n = GATES.d101_phi_guard(root)
    assert n == 0, lines
    _write_std_workbook(root / "proj.xlsx", phi=True)
    (root / "proj.html").write_text("<p>secret_name_a secret_phone_a</p>", encoding="utf-8")
    lines, n = GATES.d101_phi_guard(root)
    assert n >= 2 and "!! P0" in "\n".join(lines)
    # settings.ini pointing at phi is also P0.
    (root / "ref" / "settings.ini").write_text(
        'CLIN_SHEET = "phi"\nOUTCOME_COLS = []\n', encoding="utf-8"
    )
    lines, n = GATES.d101_phi_guard(root)
    assert n >= 1 and "ini CLIN_SHEET references phi" in "\n".join(lines)
    assert all("secret_name_a" not in x for x in lines)


def test_d103_staging_fixture_and_promotion_state(tmp_path):
    ddb = TEST_EXTRACT._make_dict_db(tmp_path / "dict.db")
    pdb = TEST_EXTRACT._make_project_db(tmp_path / "projdb")
    conn = sqlite3.connect(pdb)
    try:
        ensure_staging_tables(conn)
        conn.commit()
    finally:
        conn.close()
    lines, n = GATES.d103_extract_staging([pdb], ddb)
    assert n == 0, lines

    # break fixture coverage in the dictionary
    conn = sqlite3.connect(ddb)
    try:
        conn.execute(
            "DELETE FROM extract_fixture WHERE rule_id='lab.alt' AND polarity='neg'"
        )
        conn.commit()
    finally:
        conn.close()
    lines, n = GATES.d103_extract_staging([pdb], ddb)
    assert n >= 1 and "missing pos/neg fixture" in "\n".join(lines)


def test_d105_cjk_scope_and_extract_exception(tmp_path):
    ddb = TEST_EXTRACT._make_dict_db(tmp_path / "dict.db")
    pdb = TEST_EXTRACT._make_project_db(tmp_path / "projdb")
    lines, n = GATES.d105_cjk_scope(ddb, [pdb])
    assert n == 0, lines
    conn = sqlite3.connect(ddb)
    try:
        conn.execute(
            "UPDATE dict SET description='中文说明' WHERE scope='ref' AND column_name='lab.alt'"
        )
        conn.commit()
    finally:
        conn.close()
    lines, n = GATES.d105_cjk_scope(ddb, [pdb])
    assert n >= 1 and "dict.dict" in "\n".join(lines)


def test_validate_data_gates_cli_emits_json_receipt(tmp_path):
    cli = _load("db5t_validate_data_gates_test", DB5T / "validate_data_gates.py")
    root = _project_dir(tmp_path)
    ddb = TEST_EXTRACT._make_dict_db(tmp_path / "dict.db")
    out = tmp_path / "receipt.json"
    rc = cli.main([
        "--project-dir", str(root),
        "--dict-db", str(ddb),
        "--json-out", str(out),
    ])
    assert rc == 0
    rep = json.loads(out.read_text(encoding="utf-8"))
    assert rep["schema_version"] == "data-gates/v1"
    assert [g["code"] for g in rep["gates"]] == [
        "D100", "D101", "D102", "D103", "D104", "D105"
    ]
    assert all(g["violations"] == 0 for g in rep["gates"])
