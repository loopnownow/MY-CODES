"""Live code-repo prose must not record change history."""
from __future__ import annotations

import re
import unittest
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[2]
T_ID_RE = re.compile(r"(?<![A-Za-z0-9])t\d{3,4}[a-z]?(?![A-Za-z0-9])")
HISTORY_RE = re.compile(
    r"此前|曾用|更名|formerly|原\s*My rule|原\s*§|旧\s*§"
    r"|已瘦身|已退休|已卸|已并入|已拆出",
    re.I,
)


def _skip(rel: str) -> bool:
    path = PurePosixPath(rel)
    return (
        rel.startswith(("tests/", "modules/tests/"))
        or path.name.startswith(("CHANGELOG", "INTAKE"))
        or path.name == "THIRD_PARTY_NOTICES.md"
        or path.name == "NOTICE"
        or path.name.startswith("LICENSE")
        or rel == "tools/habitat-pipeline/README-or-codes.md"
        or rel.startswith("modules/console/_design_comments_harvest")
        or rel.startswith("tools/habitat-pipeline/tools/audit/")
    )


class LiveHistoryPolicy(unittest.TestCase):
    def test_live_prose_has_no_history_words_or_ticket_ids(self) -> None:
        bad: list[str] = []
        for path in sorted(ROOT.rglob("*")):
            if path.suffix.lower() not in (".md", ".yaml", ".yml") or not path.is_file():
                continue
            rel = path.relative_to(ROOT).as_posix()
            if _skip(rel):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for i, line in enumerate(text.splitlines(), 1):
                for pattern in (T_ID_RE, HISTORY_RE):
                    match = pattern.search(line)
                    if match:
                        bad.append(f"{rel}:{i}: {match.group(0)!r}")
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
