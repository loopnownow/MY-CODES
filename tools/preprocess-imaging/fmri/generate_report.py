#!/usr/bin/env python
"""Render a QC report from a JSON payload produced by the chain."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _bootstrap import ensure_repo_root  # noqa: E402

ensure_repo_root()

from modules.imaging.report import render_qc_report, write_report  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qc", required=True, help="QC payload JSON")
    parser.add_argument("--out", required=True, help="output HTML")
    parser.add_argument("--title", default="rs-fMRI QC")
    args = parser.parse_args(argv)
    try:
        payload = json.loads(Path(args.qc).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: cannot read QC payload: {exc}", file=sys.stderr)
        return 2
    if not isinstance(payload, dict):
        print("error: QC payload must be a JSON object", file=sys.stderr)
        return 2
    target = write_report(render_qc_report(payload, title=args.title), args.out)
    print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
