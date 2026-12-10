"""One command to re-run a bundled test project and diff it against its golden snapshot.

场景
----
main     : 主夹具 `test/`（默认，行为与旧命令一致）
fallback : 覆盖 `_combined_fallback`（无联合模型回退）
branches : 覆盖 `_combined_validate` 的亚组 / 外验分支，以及 survival / cox / reader 相路径

配置
----
SCENARIOS      场景表：夹具目录、要复制进工作区的件、expected、结果 HTML、夹具生成器
RUN_FILES      复制到临时工作区后才会写盘的输入件
RESULT_HTML    期望产出的报告相对路径（相对工作区）
WORKDIR_NAME   临时工作区目录名（main 沿用旧名；其余按场景后缀）

运行
----
    python -B test/run_golden.py                       # main
    python -B test/run_golden.py --scenario branches   # 覆盖场景
    python -B test/run_golden.py --scenario branches --refresh
    python -B test/run_golden.py --no-run
    python -B test/run_golden.py --workdir <TEMP>\\golden-run

产物（Group/、ref/cache/、PNG 等）只落在临时工作区，本仓 `test/` 保持干净。
覆盖场景的工作簿由 `test/oos_fixtures.py` 按固定种子生成，仓内不存二进制副本。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
REPO_ROOT = PROJECT_DIR.parent
DEFAULT_WORKDIR_NAME = "mycodes-golden-run"
RESULT_HTML = Path("Group") / "ResultsGroup.html"
PYTHON_BIN = sys.executable

SCENARIOS = {
    "main": {
        "fixture": PROJECT_DIR,
        "run_files": ("test.xlsx", "ref/settings.ini", "ref/.rad_console_overlay.json"),
        "expected": PROJECT_DIR / "expected" / "golden.json",
        "builder": None,
        "workdir_name": DEFAULT_WORKDIR_NAME,
    },
    "fallback": {
        "fixture": PROJECT_DIR / "oos-fallback",
        "run_files": ("ref/settings.ini",),
        "expected": PROJECT_DIR / "oos-fallback" / "expected" / "golden.json",
        "builder": "fallback",
        "workdir_name": "mycodes-golden-fallback",
    },
    "branches": {
        "fixture": PROJECT_DIR / "oos-branches",
        "run_files": ("ref/settings.ini",),
        "expected": PROJECT_DIR / "oos-branches" / "expected" / "golden.json",
        "builder": "branches",
        "workdir_name": "mycodes-golden-branches",
    },
}


def _prepare_workdir(workdir: Path, spec: dict) -> Path:
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    for rel in spec["run_files"]:
        target = workdir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(spec["fixture"] / rel, target)
    builder = spec["builder"]
    if builder:
        sys.path.insert(0, str(PROJECT_DIR))
        import oos_fixtures

        oos_fixtures.build(builder, workdir)
    return workdir


def _run_pipeline(workdir: Path) -> None:
    env = dict(os.environ)
    env["RAD_PROJECT"] = str(workdir)
    env["PYTHONPATH"] = str(REPO_ROOT)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    proc = subprocess.run(
        [PYTHON_BIN, "-B", "-m", "modules.pipeline"],
        cwd=str(workdir),
        env=env,
    )
    if proc.returncode != 0:
        raise SystemExit(f"pipeline failed with exit {proc.returncode}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run a bundled test project and diff against its golden.json")
    ap.add_argument("--scenario", default="main", choices=sorted(SCENARIOS),
                    help="main（默认）| fallback | branches")
    ap.add_argument("--refresh", action="store_true", help="rewrite this scenario's golden.json")
    ap.add_argument("--no-run", action="store_true", help="reuse the existing workdir output")
    ap.add_argument("--workdir", default=None,
                    help="scratch dir (default: TEMP/<scenario workdir name>)")
    args = ap.parse_args(argv)

    sys.path.insert(0, str(REPO_ROOT))
    from modules.tests import golden_tools as gt

    spec = SCENARIOS[args.scenario]
    expected = Path(spec["expected"])
    if args.workdir:
        workdir = Path(args.workdir)
    else:
        workdir = Path(tempfile.gettempdir()) / spec["workdir_name"]

    if not args.no_run:
        _prepare_workdir(workdir, spec)
        _run_pipeline(workdir)

    html = workdir / RESULT_HTML
    if not html.is_file():
        raise SystemExit(f"missing result html: {html} (run without --no-run first)")

    current = gt.extract(html)
    if args.refresh:
        expected.parent.mkdir(parents=True, exist_ok=True)
        expected.write_text(
            json.dumps(current, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        print(f"golden refreshed [{args.scenario}]: {expected} tables={len(current['tables'])}")
        return 0

    if not expected.is_file():
        raise SystemExit(f"missing golden: {expected} (run with --refresh first)")

    golden = json.loads(expected.read_text(encoding="utf-8"))
    report = gt.render_report(gt.compare(golden, current), expected, html)
    print(report)
    return 1 if "FAIL: **0**" not in report else 0


if __name__ == "__main__":
    raise SystemExit(main())
