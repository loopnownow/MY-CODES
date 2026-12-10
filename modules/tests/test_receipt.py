"""运行回执：字段完整性、status 映射、dry-run 不写、异常不阻断、产物扫描过滤。"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from modules import config as cfg
from modules import receipt
from modules.pipeline_core import RunStatus


@pytest.fixture(autouse=True)
def _isolated_project(monkeypatch, tmp_path):
    """把工程根指向临时目录，清空 RunStatus 登记与结果页登记（后者是模块级全局）。"""
    from modules.stats import report

    monkeypatch.setenv("RAD_PROJECT", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(report, "_WRITTEN_RESULTS_HTML", [], raising=False)
    receipt.reset_tracking()
    yield
    receipt.reset_tracking()


def _write_settings(tmp_path: Path, *, seed_line: bool = True) -> Path:
    ref = tmp_path / "ref"
    ref.mkdir(parents=True, exist_ok=True)
    text = "[repro]\nTRAIN_RATIO = 0.7\nSPLIT_COL = \"\"\nVAL_MODE = \"lock_threshold\"\n"
    if seed_line:
        text = "[repro]\nSEED = 66666\nTRAIN_RATIO = 0.7\nSPLIT_COL = \"\"\nVAL_MODE = \"lock_threshold\"\n"
    path = ref / "settings.ini"
    path.write_text(text, encoding="utf-8")
    return path


def test_receipt_fields_complete(tmp_path, monkeypatch):
    _write_settings(tmp_path)
    data = tmp_path / "input.csv"
    data.write_text("ID,Group\n1,0\n2,1\n3,0\n", encoding="utf-8")
    monkeypatch.setattr(cfg, "INPUT", str(data), raising=False)
    monkeypatch.setattr(cfg, "EXTERNAL_FILE", "", raising=False)
    monkeypatch.setattr(cfg, "EXTERNAL_TESTS", [], raising=False)

    rec = receipt.build_receipt(started_at=time.time())

    for key in (
        "task", "fine_ids", "codes", "config", "seed", "inputs", "outputs",
        "env", "started_at", "finished_at", "status",
    ):
        assert key in rec, key
    assert rec["status"] == "ok"
    assert rec["fine_ids"] == []
    assert set(rec["codes"]) >= {"version", "commit", "modules_dir", "canonical"}
    assert rec["config"]["path"].endswith("settings.ini")
    assert rec["config"]["sha256"]
    assert set(rec["config"]["keys"]) == set(receipt.CONFIG_KEYS)
    assert rec["seed"]["source"] == "config"
    assert len(rec["inputs"]) == 1
    assert rec["inputs"][0]["rows"] == 3
    assert rec["inputs"][0]["bytes"] == data.stat().st_size
    assert rec["started_at"].startswith("20")


def test_seed_source_is_default_when_ini_has_no_key(tmp_path):
    _write_settings(tmp_path, seed_line=False)
    rec = receipt.build_receipt(started_at=time.time())
    assert rec["seed"]["source"] in {"code default", "config"}


def test_status_mapping_three_states():
    assert receipt._status_summary()[0] == "ok"

    soft = RunStatus()
    soft.warn("subgroup", "no column", critical=False)
    receipt.track(soft)
    assert receipt._status_summary()[0] == "partial"

    hard = RunStatus()
    hard.warn("table2_all", "boom", critical=True)
    receipt.track(hard)
    status, reason = receipt._status_summary()
    assert status == "failed"
    assert "table2_all" in reason


def test_tracked_statuses_aggregate_to_worst():
    ok = RunStatus()
    partial = RunStatus()
    partial.warn("external", "missing file", critical=False)
    receipt.track(ok)
    receipt.track(partial)
    assert receipt._status_summary()[0] == "partial"

    failed = RunStatus()
    failed.warn("external_load", "missing", critical=True)
    receipt.track(failed)
    assert receipt._status_summary()[0] == "failed"


def test_failed_flag_overrides_status():
    rec = receipt.build_receipt(started_at=time.time(), failed=True)
    assert rec["status"] == "failed"
    assert rec["status_reason"]


def test_outputs_scan_filters_noise(tmp_path, monkeypatch):
    out_dir = tmp_path / "Group"
    (out_dir / "PNG").mkdir(parents=True)
    (out_dir / "ResultsGroup.html").write_text("<html></html>", encoding="utf-8")
    (out_dir / "TablesGroup.xlsx").write_bytes(b"xlsx")
    (out_dir / "PNG" / "roc.png").write_bytes(b"png")
    (out_dir / "~$temp.xlsx").write_bytes(b"lock")
    (out_dir / "old.bak").write_text("bak", encoding="utf-8")
    (out_dir / "run-receipt-20261211-010101.json").write_text("{}", encoding="utf-8")
    (out_dir / "notes.txt").write_text("skip", encoding="utf-8")

    from modules.stats import report

    monkeypatch.setattr(
        report,
        "written_results_html",
        lambda: [{"out_dir": str(out_dir), "outcome": "Group"}],
    )
    entries = receipt._output_entries()
    names = sorted(Path(e["path"]).name for e in entries)
    assert names == ["ResultsGroup.html", "TablesGroup.xlsx", "roc.png"]
    kinds = {Path(e["path"]).name: e["kind"] for e in entries}
    assert kinds["roc.png"] == "figure"
    assert kinds["TablesGroup.xlsx"] == "table"
    assert all(e["outcome"] == "Group" for e in entries)


def test_emit_writes_json_once(tmp_path):
    _write_settings(tmp_path)
    target = receipt.emit_run_receipt(started_at=time.time())
    assert target is not None and target.is_file()
    assert target.name.startswith(receipt.PREFIX) and target.name.endswith(".json")
    assert target.parent.name == "pipeline"
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["status"] == "ok"


def test_dry_run_writes_nothing(tmp_path, monkeypatch):
    from modules.utils import dry_run

    _write_settings(tmp_path)
    monkeypatch.setattr(dry_run, "enabled", lambda *a, **k: True)
    assert receipt.emit_run_receipt(started_at=time.time()) is None
    assert not (tmp_path / "ref" / "pipeline").exists() or not list(
        (tmp_path / "ref" / "pipeline").glob("run-receipt-*.json")
    )


def test_emit_swallows_errors(tmp_path, monkeypatch):
    from modules.config import ini_io

    def _boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(ini_io, "project_pipeline_dir", _boom)
    assert receipt.emit_run_receipt(started_at=time.time()) is None


def test_missing_input_is_recorded_not_guessed(tmp_path, monkeypatch):
    _write_settings(tmp_path)
    monkeypatch.setattr(cfg, "INPUT", str(tmp_path / "nope.csv"), raising=False)
    monkeypatch.setattr(cfg, "EXTERNAL_FILE", "", raising=False)
    monkeypatch.setattr(cfg, "EXTERNAL_TESTS", [], raising=False)
    rec = receipt.build_receipt(started_at=time.time())
    entry = rec["inputs"][0]
    assert entry["sha256"] is None
    assert entry["bytes"] is None
    assert entry["note"]


def _stub_results(monkeypatch, mapping):
    from modules.stats import report

    monkeypatch.setattr(
        report,
        "written_results_html",
        lambda: [{"out_dir": str(d), "outcome": o} for d, o in mapping],
    )


def test_receipt_lands_in_single_result_dir(tmp_path, monkeypatch):
    _write_settings(tmp_path)
    out_dir = tmp_path / "Group"
    out_dir.mkdir()
    _stub_results(monkeypatch, [(out_dir, "Group")])

    target = receipt.emit_run_receipt(started_at=time.time())

    assert target is not None
    assert target.parent == out_dir


def test_multi_outcome_keeps_one_receipt_in_pipeline_dir(tmp_path, monkeypatch):
    _write_settings(tmp_path)
    first = tmp_path / "A"
    second = tmp_path / "B"
    for folder, name in ((first, "ResultsA.html"), (second, "ResultsB.html")):
        folder.mkdir()
        (folder / name).write_text("<html></html>", encoding="utf-8")
    _stub_results(monkeypatch, [(first, "A"), (second, "B")])

    target = receipt.emit_run_receipt(started_at=time.time())

    assert target is not None
    assert target.parent.name == "pipeline" and target.parent.parent.name == "ref"
    assert len(list((tmp_path / "ref" / "pipeline").glob(receipt.PREFIX + "*.json"))) == 1
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert {entry["outcome"] for entry in payload["outputs"]} == {"A", "B"}


def test_inputs_include_external_file(tmp_path, monkeypatch):
    _write_settings(tmp_path)
    main_file = tmp_path / "main.csv"
    main_file.write_text("ID,Group\n1,0\n", encoding="utf-8")
    ext_file = tmp_path / "ext.csv"
    ext_file.write_text("ID,Group\n9,1\n", encoding="utf-8")
    monkeypatch.setattr(cfg, "INPUT", str(main_file), raising=False)
    monkeypatch.setattr(cfg, "EXTERNAL_FILE", str(ext_file), raising=False)
    monkeypatch.setattr(cfg, "EXTERNAL_TESTS", [], raising=False)

    rec = receipt.build_receipt(started_at=time.time())

    assert [Path(entry["path"]).name for entry in rec["inputs"]] == ["main.csv", "ext.csv"]
    assert [entry["rows"] for entry in rec["inputs"]] == [1, 1]


def test_outputs_collect_tables_xlsx(tmp_path, monkeypatch):
    _write_settings(tmp_path)
    out_dir = tmp_path / "Group"
    out_dir.mkdir()
    (out_dir / "TablesGroup.xlsx").write_bytes(b"xlsx")
    (out_dir / "ResultsGroup.html").write_text("<html></html>", encoding="utf-8")
    _stub_results(monkeypatch, [(out_dir, "Group")])

    names = {Path(entry["path"]).name for entry in receipt._output_entries()}

    assert {"TablesGroup.xlsx", "ResultsGroup.html"} <= names


def test_receipt_retries_in_pipeline_dir_when_result_dir_unwritable(tmp_path, monkeypatch):
    _write_settings(tmp_path)
    out_dir = tmp_path / "Group"
    out_dir.mkdir()
    _stub_results(monkeypatch, [(out_dir, "Group")])
    real_write = receipt._write
    calls = {"n": 0}

    def flaky(target, record):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("read-only result folder")
        return real_write(target, record)

    monkeypatch.setattr(receipt, "_write", flaky)
    target = receipt.emit_run_receipt(started_at=time.time())

    assert target is not None
    assert target.parent.name == "pipeline"


def _complete_record() -> dict:
    return {
        "task": "demo",
        "fine_ids": [],
        "codes": {
            "version": "4.3.4",
            "commit": None,
            "modules_dir": "D:/x/modules",
            "canonical": True,
        },
        "config": {
            "path": "D:/x/ref/settings.ini",
            "sha256": "abc",
            "keys": {"SEED": 1, "TRAIN_RATIO": 0.7, "SPLIT_COL": "", "VAL_MODE": "lock_threshold"},
        },
        "seed": {"value": 1, "source": "config"},
        "inputs": [{"path": "D:/x/data.xlsx", "sha256": "def", "bytes": 10, "rows": 3}],
        "outputs": [
            {"path": "D:/x/Group/ResultsGroup.html", "sha256": "ghi", "bytes": 5, "kind": "report"}
        ],
        "env": {},
        "started_at": "2026-12-11T00:00:00+08:00",
        "finished_at": "2026-12-11T00:01:00+08:00",
        "status": "ok",
        "status_reason": "",
    }


def test_validate_receipt_passes_on_complete_record():
    assert receipt.validate_receipt(_complete_record()) == []


def test_validate_receipt_flags_missing_fields():
    record = _complete_record()
    record["task"] = ""
    record["config"]["sha256"] = None
    record["seed"]["source"] = ""
    record["inputs"] = []
    record["started_at"] = ""

    missing = receipt.validate_receipt(record)

    assert {"task", "config.sha256", "seed.source", "inputs", "started_at"} <= set(missing)


def test_validate_receipt_allows_null_input_with_note():
    record = _complete_record()
    record["inputs"] = [{"path": "D:/x/nope.csv", "sha256": None, "note": "file not found"}]
    assert receipt.validate_receipt(record) == []


def test_validate_receipt_requires_outputs_only_when_ok():
    record = _complete_record()
    record["outputs"] = []
    assert "outputs" in receipt.validate_receipt(record)

    record["status"] = "failed"
    assert "outputs" not in receipt.validate_receipt(record)


def test_emit_reports_incomplete_when_config_unreadable(tmp_path):
    # 不写 settings.ini → config.sha256 为 null → 门禁应报缺
    target = receipt.emit_run_receipt(started_at=time.time())

    assert target is not None
    assert "config.sha256" in receipt.incomplete_fields()


def test_emit_marks_gate_failure_when_write_raises(tmp_path, monkeypatch):
    _write_settings(tmp_path)

    def boom(target, record):
        raise OSError("disk full")

    monkeypatch.setattr(receipt, "_write", boom)
    target = receipt.emit_run_receipt(started_at=time.time())

    assert target is None
    assert "receipt" in receipt.incomplete_fields()


def test_gate_passes_on_real_emit(tmp_path, monkeypatch):
    _write_settings(tmp_path)
    out_dir = tmp_path / "Group"
    out_dir.mkdir()
    (out_dir / "ResultsGroup.html").write_text("<html></html>", encoding="utf-8")
    _stub_results(monkeypatch, [(out_dir, "Group")])

    target = receipt.emit_run_receipt(started_at=time.time())

    assert target is not None
    assert receipt.incomplete_fields() == []


def test_dry_run_clears_gate_flag(tmp_path, monkeypatch):
    from modules.utils import dry_run

    _write_settings(tmp_path)
    receipt._last_missing.append("stale")
    monkeypatch.setattr(dry_run, "enabled", lambda *a, **k: True)

    assert receipt.emit_run_receipt(started_at=time.time()) is None
    assert receipt.incomplete_fields() == []


def test_gate_exit_code_keeps_existing_failure():
    receipt.reset_tracking()
    assert receipt.gate_exit_code(0) == 0
    assert receipt.gate_exit_code(2) == 2

    receipt._last_missing.append("task")
    assert receipt.gate_exit_code(0) == 1
    assert receipt.gate_exit_code(2) == 2
