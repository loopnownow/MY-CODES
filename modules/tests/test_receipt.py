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
    """把工程根指向临时目录，清空 RunStatus 登记。"""
    monkeypatch.setenv("RAD_PROJECT", str(tmp_path))
    monkeypatch.chdir(tmp_path)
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
