# -*- coding: utf-8 -*-
"""Executable D100-D105 data-standard gates with a JSON receipt.

    python -B tools/db-library/db5t/validate_data_gates.py \
        --project-dir <project root or library leaf> \
        --project-db <slug>db --dict-db {RAW}\\Family\\dict.db \
        --json-out <receipt.json>

Exit code is 1 on a blocking violation: D101 (P0) always, and P1 gates when
``--strict`` is passed.  Without ``--strict`` the P1 gates are report-only.
No patient values are printed or written: D101 reports counts / column names.
"""
from __future__ import annotations

import argparse
import datetime as dt
import importlib.util
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent


def _load_gates():
    root = str(HERE)
    if root not in sys.path:
        sys.path.insert(0, root)
    old_argv = sys.argv
    sys.argv = [old_argv[0]]
    try:
        spec = importlib.util.spec_from_file_location(
            "db5t_gates_for_data_validate", HERE / "gates.py"
        )
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.argv = old_argv
    return mod


def _find_project_db(project_dir: pathlib.Path) -> pathlib.Path | None:
    candidates = [
        project_dir / f"{project_dir.name}db",
        project_dir / "project.db",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="D100-D105 data-standard gates")
    ap.add_argument("--project-dir", required=True, help="project root or library leaf")
    ap.add_argument("--project-db", default=None, help="project library DB (optional)")
    ap.add_argument("--dict-db", default=None, help="global dict.db (default paths.DICT)")
    ap.add_argument("--workbook", default=None, help="override workbook path")
    ap.add_argument("--ini", default=None, help="override settings.ini path")
    ap.add_argument("--strict", action="store_true", help="make P1 gates blocking")
    ap.add_argument("--json-out", default=None)
    args = ap.parse_args(argv)

    gates = _load_gates()
    gates.STRICT = bool(args.strict)
    gates._P1 = "!! P1" if args.strict else "· 待修(report-only)"

    project_dir = pathlib.Path(args.project_dir)
    dict_db = pathlib.Path(args.dict_db) if args.dict_db else pathlib.Path(gates.B.DICT)
    project_db = (
        pathlib.Path(args.project_db) if args.project_db else _find_project_db(project_dir)
    )
    ini = pathlib.Path(args.ini) if args.ini else gates._gate_ini_path(project_dir)
    ini_vals = gates._gate_read_ini(ini)
    workbook = gates._gate_workbook_path(project_dir, args.workbook, ini_vals)
    label = project_dir.name

    results = []
    specs = [
        ("D100", "7-sheet contract", "P1", lambda: gates.d100_seven_sheets([(label, workbook)])),
        ("D101", "phi guard", "P0",
         lambda: gates.d101_phi_guard(project_dir, workbook=workbook, ini=ini)),
        ("D102", "meta <-> OUTCOME_COLS", "P1",
         lambda: gates.d102_meta_outcomes(project_dir, workbook=workbook, ini=ini)),
        ("D103", "extraction staging / fixtures", "P1",
         lambda: gates.d103_extract_staging([project_db] if project_db else [], dict_db)),
        ("D104", ">50% missing drop receipt", "P1",
         lambda: gates.d104_missingness_drop(project_dir, workbook=workbook, ini=ini)),
        ("D105", "CJK scope", "P1",
         lambda: gates.d105_cjk_scope(dict_db, [project_db] if project_db else [])),
    ]
    blocking = False
    for code, name, severity, fn in specs:
        lines, count = fn()
        is_p1 = severity == "P1"
        report_only = is_p1 and not args.strict
        gate_blocks = count > 0 and not report_only
        blocking = blocking or gate_blocks
        results.append({
            "code": code,
            "name": name,
            "severity": severity,
            "report_only": report_only,
            "status": "pass" if count == 0 else ("fail" if gate_blocks else "warn"),
            "violations": int(count),
            "details": lines,
        })
    rep = {
        "schema_version": "data-gates/v1",
        "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "strict": bool(args.strict),
        "project": {
            "label": label,
            "dir": str(project_dir),
            "workbook": str(workbook),
            "project_db": str(project_db) if project_db else None,
            "dict_db": str(dict_db),
            "ini": str(ini),
        },
        "exit_code": 1 if blocking else 0,
        "gates": results,
    }
    if args.json_out:
        outp = pathlib.Path(args.json_out)
        outp.parent.mkdir(parents=True, exist_ok=True)
        outp.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=2))
    return 1 if blocking else 0


if __name__ == "__main__":
    raise SystemExit(main())
