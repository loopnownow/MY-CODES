"""Habitat-pipeline path bootstrap and entrypoint checks (no data needed)."""
from __future__ import annotations

import importlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
GROUP = ROOT / "tools" / "habitat-pipeline"
_ENV = "HABITAT_CORE_ROOT"


class HabitatPipelinePaths(unittest.TestCase):
    def test_no_or_codes_placeholder_remains(self) -> None:
        hits: list[str] = []
        for path in sorted(GROUP.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in (".py", ".md", ".yaml", ".yml", ".html", ".txt", ".ps1"):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            if "{or_codes}" in text:
                hits.append(str(path.relative_to(ROOT)))
        self.assertEqual(hits, [])

    def test_core_root_resolves_group_and_honours_override(self) -> None:
        sys.path.insert(0, str(GROUP))
        self.addCleanup(sys.path.remove, str(GROUP))
        ini_config = importlib.import_module("habitat_core.ini_config")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(_ENV, None)
            self.assertEqual(ini_config.core_root().resolve(), GROUP.resolve())
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {_ENV: tmp}, clear=False):
                self.assertEqual(ini_config.core_root().resolve(), Path(tmp).resolve())

    def test_entry_commands_load_without_core_root_env(self) -> None:
        env = os.environ.copy()
        env.pop(_ENV, None)
        for rel in ("entry/run_pipeline.py", "tools/registry/refresh_g_root_readme.py"):
            result = subprocess.run(
                [sys.executable, "-B", str(GROUP / rel), "--help"],
                capture_output=True,
                text=True,
                env=env,
                cwd=str(ROOT),
            )
            self.assertEqual(result.returncode, 0, f"{rel}: {result.stderr[-500:]}")


if __name__ == "__main__":
    unittest.main()
