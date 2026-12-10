"""Fast structural checks for the bundled `test/` QC fixture.

The 80-second end-to-end run is driven by `python -B test/run_golden.py --refresh`
(see test/README.md); this module only guards what is committed:
the golden schema, its self-consistency, and the portability of the fixture config.

Run: python -B -m pytest modules/tests/test_fixture_golden.py -q
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from modules.tests import golden_tools as gt

REPO = Path(__file__).resolve().parents[2]
TEST_DIR = REPO / "test"
GOLDEN = TEST_DIR / "expected" / "golden.json"
SETTINGS = TEST_DIR / "ref" / "settings.ini"
OVERLAY = TEST_DIR / "ref" / ".rad_console_overlay.json"
FIXTURE_XLSX = TEST_DIR / "test.xlsx"
RUNNER = TEST_DIR / "run_golden.py"

# 覆盖场景：fallback = 无联合模型回退；branches = 亚组 / 外验 / 生存 / 读者
SCENARIO_DIRS = {
    "fallback": TEST_DIR / "oos-fallback",
    "branches": TEST_DIR / "oos-branches",
}
COVERAGE_TABLES = {
    "subgroup-auc-summary",
    "external-auc-summary",
    "reader-agreement-summary",
    "km-km_overall",
    "cox-ph",
}

EXPECTED_TABLES = {
    "table1-all",
    "table2-all",
    "table1-train-test",
    "table2-train-test",
    "uni-train",
    "multivar-pool-train",
    "table2-lasso-train",
    "combined-coef-train",
    "roc-metrics-train-test",
    "hosmer-lemeshow-internal",
}
ABS_WINDOWS = re.compile(r"[A-Za-z]:\\")


def test_fixture_files_exist() -> None:
    for path in (FIXTURE_XLSX, SETTINGS, OVERLAY, GOLDEN, RUNNER):
        assert path.is_file(), f"missing {path}"


def test_golden_has_every_table() -> None:
    payload = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert set(payload["tables"]) == EXPECTED_TABLES
    assert payload["meta"]["run_status"] == "INCOMPLETE"
    for tid, table in payload["tables"].items():
        assert table["rows"], f"{tid} has no rows"
        assert table["header"], f"{tid} has no header"


def test_golden_is_self_consistent() -> None:
    payload = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert gt.compare(payload, payload) == []


def test_roc_table_uses_looser_tolerance() -> None:
    assert gt.TABLE_TOL["roc-metrics-train-test"] == 1e-6


def test_fixture_config_is_portable() -> None:
    settings = SETTINGS.read_text(encoding="utf-8")
    assert not ABS_WINDOWS.search(settings), "settings.ini must not carry an absolute path"
    assert 'MODULES_DIR = ""' in settings
    assert 'INPUT = "test.xlsx"' in settings

    overlay = json.loads(OVERLAY.read_text(encoding="utf-8-sig"))
    assert not Path(str(overlay["data"])).is_absolute()
    assert overlay["project"] == "test"


def _load_runner():
    import importlib.util

    spec = importlib.util.spec_from_file_location("run_golden_under_test", RUNNER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_runner_points_at_the_committed_goldens() -> None:
    runner = _load_runner()
    assert set(runner.SCENARIOS) == {"main", "fallback", "branches"}
    assert Path(runner.SCENARIOS["main"]["expected"]) == GOLDEN
    for name, spec in runner.SCENARIOS.items():
        expected = Path(spec["expected"])
        assert expected.is_file(), f"{name}: missing golden {expected}"
        assert spec["fixture"].is_dir(), f"{name}: missing fixture dir"
    assert runner.RESULT_HTML == Path("Group") / "ResultsGroup.html"


@pytest.mark.parametrize("name", sorted(SCENARIO_DIRS))
def test_scenario_golden_is_self_consistent(name: str) -> None:
    payload = json.loads((SCENARIO_DIRS[name] / "expected" / "golden.json").read_text(encoding="utf-8"))
    assert gt.compare(payload, payload) == []
    for tid, table in payload["tables"].items():
        assert table["rows"], f"{name}/{tid} has no rows"
        assert table["header"], f"{name}/{tid} has no header"


@pytest.mark.parametrize("name", sorted(SCENARIO_DIRS))
def test_scenario_settings_are_portable(name: str) -> None:
    settings = (SCENARIO_DIRS[name] / "ref" / "settings.ini").read_text(encoding="utf-8")
    assert not ABS_WINDOWS.search(settings), f"{name}: settings.ini carries an absolute path"
    assert 'INPUT = "test.xlsx"' in settings


def test_branches_golden_covers_the_uncovered_paths() -> None:
    """亚组 / 外验 / 生存 / Cox / 读者这几条路径曾经完全没有回归覆盖。"""
    payload = json.loads((SCENARIO_DIRS["branches"] / "expected" / "golden.json").read_text(encoding="utf-8"))
    missing = COVERAGE_TABLES - set(payload["tables"])
    assert not missing, f"branches golden lost coverage tables: {sorted(missing)}"


def test_fallback_golden_stays_structural() -> None:
    """无联合模型回退本就不出表；golden 守的是「不崩 + 不出表」这一形态。"""
    payload = json.loads((SCENARIO_DIRS["fallback"] / "expected" / "golden.json").read_text(encoding="utf-8"))
    assert payload["tables"] == {}


def test_gitignore_covers_run_products() -> None:
    ignored = (TEST_DIR / ".gitignore").read_text(encoding="utf-8").splitlines()
    for pattern in ("Group/", "ref/cache/", "*.png", "false_classification.xlsx"):
        assert pattern in ignored


@pytest.mark.parametrize("tid", sorted(EXPECTED_TABLES))
def test_table_rows_are_strings(tid: str) -> None:
    payload = json.loads(GOLDEN.read_text(encoding="utf-8"))
    for row in payload["tables"][tid]["rows"]:
        assert all(isinstance(cell, str) for cell in row)
