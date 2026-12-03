#!/usr/bin/env python
"""Group table report: two-sample t, BH FDR within each table, Cohen's d.

Seeds, networks and graph metrics are separate families: pass each table as its
own ``--table name=file.csv`` and each is adjusted independently.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _bootstrap import ensure_repo_root  # noqa: E402

ensure_repo_root()

from modules.imaging.config import TableInferenceConfig, load_config  # noqa: E402
from modules.imaging.inference import apply_fdr, table_inference_label, two_sample_table  # noqa: E402
from modules.imaging.report import render_table_report, write_report  # noqa: E402


def _parse_table(spec: str) -> tuple[str, Path]:
    if "=" not in spec:
        raise argparse.ArgumentTypeError("--table must be name=path.csv")
    name, path = spec.split("=", 1)
    if not name.strip() or not path.strip():
        raise argparse.ArgumentTypeError("--table must be name=path.csv")
    return name.strip(), Path(path.strip())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--table", action="append", type=_parse_table, required=True, help="name=path.csv")
    parser.add_argument("--group-col", required=True)
    parser.add_argument("--group-a", required=True)
    parser.add_argument("--group-b", required=True)
    parser.add_argument("--value-cols", help="comma-separated; default: all numeric columns")
    parser.add_argument("--config", help="unified config for the table inference block")
    parser.add_argument("--out-dir")
    parser.add_argument("--title", default="Group statistics")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    table_cfg = TableInferenceConfig()
    if args.config:
        table_cfg = load_config(args.config).group_stats.table
    try:
        table_cfg.validate()
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    results: dict[str, pd.DataFrame] = {}
    for name, path in args.table:
        try:
            frame = pd.read_csv(path)
        except (OSError, pd.errors.ParserError) as exc:
            print(f"error: cannot read {path}: {exc}", file=sys.stderr)
            return 2
        if args.value_cols:
            columns = [c.strip() for c in args.value_cols.split(",") if c.strip()]
        else:
            columns = [
                column
                for column in frame.columns
                if column != args.group_col and pd.api.types.is_numeric_dtype(frame[column])
            ]
        if not columns:
            print(f"error: no numeric value columns in {path}", file=sys.stderr)
            return 2
        try:
            stats_table = two_sample_table(frame, columns, args.group_col, args.group_a, args.group_b)
        except (KeyError, ValueError) as exc:
            print(f"error: {name}: {exc}", file=sys.stderr)
            return 2
        results[name] = apply_fdr(stats_table)

    inference = table_inference_label(table_cfg)
    summary = {
        name: {
            "n_metrics": int(len(table)),
            "n_q_below_threshold": int((table["q"] < table_cfg.q).sum()),
            "path": str(Path(args.out_dir) / f"{name}_stats.csv") if args.out_dir else None,
        }
        for name, table in results.items()
    }
    if args.out_dir:
        out = Path(args.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        for name, table in results.items():
            table.to_csv(out / f"{name}_stats.csv", index=False)
        write_report(
            render_table_report(args.title, results, inference=inference, note="BH FDR is applied within each table."),
            out / "stats_report.html",
        )
    else:
        for name, table in results.items():
            print(f"# {name}")
            print(table.to_csv(index=False), end="")
    print(json.dumps(summary, indent=2) if args.json else f"tables: {', '.join(results)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
