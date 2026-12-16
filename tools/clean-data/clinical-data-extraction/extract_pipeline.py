#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Standard v1 extraction CLI: extract -> review -> promote.

Dry-run is the default for every write path; pass ``--apply`` explicitly.

    # 1) extract documents into extract_run / extract_hit / extract_review
    python extract_pipeline.py extract --db <slug>db --dict-db <dict.db> \\
        --input <txt/docx/pdf dir> --apply

    # 2) review: accept/reject hits, resolve review rows
    python extract_pipeline.py review --db <slug>db --list
    python extract_pipeline.py review --db <slug>db --accept 12 13 --apply
    python extract_pipeline.py review --db <slug>db --resolve-review 4 --resolution accepted --apply

    # 3) promote accepted + review-resolved hits into ``clin``
    python extract_pipeline.py promote --db <slug>db --dict-db <dict.db> --run-id <run> --apply

Extraction never writes ``clin``.  Promotion writes ``clin`` and records
``extract_apply``; PHI targets and censored/comparator values are refused.
The CLI prints ids/counts only (no patient values) by default.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from modules.utils.u_extract import (  # noqa: E402
    ExtractionError,
    connect_project,
    list_hits,
    list_reviews,
    promote,
    review_actions,
    run_extraction,
)

_DICT_DEFAULT = os.environ.get("CLN_DICT_DB", "dict.db")


def _print_hits(hits: list[dict]) -> None:
    if not hits:
        print("  (no hits)")
        return
    print(f"  {'hit_id':>7}  {'canonical_id':<24} {'rule_id':<28} {'status':<10} reason")
    for hit in hits:
        print(
            f"  {str(hit.get('hit_id')):>7}  {str(hit.get('canonical_id')):<24} "
            f"{str(hit.get('rule_id')):<28} {str(hit.get('status')):<10} "
            f"{hit.get('review_reason') or ''}"
        )


def _print_reviews(reviews: list[dict]) -> None:
    if not reviews:
        print("  (no reviews)")
        return
    print(f"  {'review_id':>9}  {'hit_id':>7}  {'canonical_id':<24} {'severity':<8} {'status':<9} reason")
    for row in reviews:
        print(
            f"  {str(row.get('review_id')):>9}  {str(row.get('hit_id')):>7}  "
            f"{str(row.get('canonical_id')):<24} {str(row.get('severity')):<8} "
            f"{str(row.get('status')):<9} {row.get('reason') or ''}"
        )


def _cmd_extract(args) -> int:
    result = run_extraction(
        args.db,
        args.dict_db,
        args.input,
        scope=args.scope,
        family=args.family,
        reader=args.reader,
        allow_censored=args.allow_censored,
        apply=args.apply,
        run_id=args.run_id,
        operator=args.operator,
        note=args.note,
        family_uid=args.family_uid,
    )
    counts: dict[str, int] = {}
    for hit in result["hits"]:
        counts[hit["canonical_id"]] = counts.get(hit["canonical_id"], 0) + 1
    print(f"run_id: {result['run_id']}")
    print(f"scope: {result['scope']}  family: {result['family']}")
    print(f"snapshot_sha256: {result['snapshot_sha']}")
    print(f"files: {len(result['files'])}  hits: {result['n_hits']}  reviews: {result['n_reviews']}")
    if args.apply:
        print("applied: staged into extract_run / extract_hit / extract_review")
    else:
        print("DRY-RUN: nothing written (use --apply to stage)")
    if counts:
        print("hits by canonical_id:")
        for cid in sorted(counts):
            print(f"  {cid}: {counts[cid]}")
    return 0


def _cmd_review(args) -> int:
    conn = connect_project(args.db, readonly=True)
    try:
        hits = list_hits(conn, run_id=args.run_id)
        reviews = list_reviews(conn, run_id=args.run_id)
    finally:
        conn.close()
    actions_requested = bool(args.accept or args.reject or args.resolve_review)
    if args.list or not actions_requested:
        print("hits:")
        _print_hits(hits)
        print("reviews:")
        _print_reviews(reviews)
        if not actions_requested:
            return 0
    actions = review_actions(
        args.db,
        accept=args.accept or (),
        reject=args.reject or (),
        resolve=args.resolve_review or (),
        resolution=args.resolution,
        operator=args.operator,
        apply=args.apply,
        run_id=args.run_id,
    )
    print("actions:")
    for action in actions:
        print(f"  {action}")
    if not args.apply:
        print("DRY-RUN: nothing written (use --apply to commit)")
    return 0


def _cmd_promote(args) -> int:
    result = promote(
        args.db,
        args.dict_db,
        run_id=args.run_id,
        scope=args.scope,
        family=args.family,
        apply=args.apply,
        allow_censored=args.allow_censored,
        operator=args.operator,
    )
    print(
        f"promoted: {result['promoted']}  blocked: {result['blocked']}  "
        f"already_same: {result.get('already_same', 0)}"
    )
    for action in result["actions"]:
        print(f"  {action}")
    if args.apply:
        print("applied: clin updated, extract_apply recorded")
    else:
        print("DRY-RUN: nothing written (use --apply to promote)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="standard v1 clinical extraction pipeline")
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("extract", help="extract documents into staging")
    p.add_argument("--db", required=True, help="project library DB (<slug>db)")
    p.add_argument("--dict-db", default=_DICT_DEFAULT, help="global dict.db (read-only)")
    p.add_argument("--input", nargs="+", required=True, help="txt/docx/pdf files or directories")
    p.add_argument("--scope", default=None, help="override scope (default proj:<slug> from DB meta)")
    p.add_argument("--family", default=None, help="family code (default from DB meta)")
    p.add_argument("--reader", default="doctor", help="reader recorded on hits (default doctor)")
    p.add_argument("--family-uid", default=None, help="assign one family_uid to all inputs")
    p.add_argument("--run-id", default=None)
    p.add_argument("--operator", default=os.environ.get("USERNAME") or os.environ.get("USER"))
    p.add_argument("--note", default=None)
    p.add_argument("--apply", action="store_true", help="write staging tables (default dry-run)")
    p.add_argument("--allow-censored", action="store_true", help="allow comparator values")
    p.set_defaults(func=_cmd_extract)

    p = sub.add_parser("review", help="list / accept / reject hits and resolve reviews")
    p.add_argument("--db", required=True)
    p.add_argument("--run-id", default=None)
    p.add_argument("--list", action="store_true")
    p.add_argument("--accept", nargs="*", type=int, default=[])
    p.add_argument("--reject", nargs="*", type=int, default=[])
    p.add_argument("--resolve-review", nargs="*", type=int, default=[])
    p.add_argument("--resolution", default="accepted",
                   help="review resolution text; 'reject' also rejects the hit")
    p.add_argument("--operator", default=os.environ.get("USERNAME") or os.environ.get("USER"))
    p.add_argument("--apply", action="store_true", help="commit review actions (default dry-run)")
    p.set_defaults(func=_cmd_review)

    p = sub.add_parser("promote", help="promote accepted + resolved hits into clin")
    p.add_argument("--db", required=True)
    p.add_argument("--dict-db", default=_DICT_DEFAULT)
    p.add_argument("--run-id", default=None)
    p.add_argument("--scope", default=None)
    p.add_argument("--family", default=None)
    p.add_argument("--operator", default=os.environ.get("USERNAME") or os.environ.get("USER"))
    p.add_argument("--allow-censored", action="store_true")
    p.add_argument("--apply", action="store_true", help="write clin + extract_apply (default dry-run)")
    p.set_defaults(func=_cmd_promote)
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if getattr(args, "dict_db", None) and not Path(args.dict_db).exists():
        raise SystemExit(f"dict DB not found: {args.dict_db}")
    try:
        return args.func(args)
    except ExtractionError as exc:
        raise SystemExit(f"extraction error: {exc}") from exc
    except sqlite3.Error as exc:
        raise SystemExit(f"sqlite error: {exc}") from exc


if __name__ == "__main__":
    raise SystemExit(main())
