"""Lab-STE spec generator: output has no history section/date."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REL = Path("05_manuscript") / "advanced" / "lab-ste"


def _skills_root() -> Path | None:
    for key in ("SKILLS_ROOT", "MY_SKILLS"):
        raw = (os.environ.get(key) or "").strip()
        if raw:
            path = Path(raw)
            if (path / REL / "Lab-STE-SPEC.md").is_file():
                return path
    sibling = ROOT.parent / "MY-SKILLS"
    if (sibling / REL / "Lab-STE-SPEC.md").is_file():
        return sibling
    return None


class LabSteSpecGenerator(unittest.TestCase):
    def test_generated_spec_has_no_history_section_or_date(self) -> None:
        skills = _skills_root()
        if skills is None:
            self.skipTest("MY-SKILLS checkout with lab-ste spec data is not available")
        source = skills / REL
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / REL
            target.mkdir(parents=True)
            shutil.copy2(source / "Lab-STE-SPEC.md", target / "Lab-STE-SPEC.md")
            shutil.copy2(source / "config.yaml", target / "config.yaml")
            env = os.environ.copy()
            env["SKILLS_ROOT"] = tmp
            result = subprocess.run(
                [sys.executable, "-B", str(ROOT / "tools" / "lab-ste" / "build_spec_html.py")],
                capture_output=True,
                text=True,
                env=env,
                cwd=str(ROOT),
            )
            self.assertEqual(result.returncode, 0, result.stderr[-800:])
            page = (target / "spec.html").read_text(encoding="utf-8")
            self.assertNotIn('<section id="log">', page)
            self.assertNotIn("Changes in this version", page)
            self.assertNotRegex(page, r'<div class="sub">Version [^<]*· 20\d{2}-')


if __name__ == "__main__":
    unittest.main()
