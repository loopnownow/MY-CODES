# -*- coding: utf-8 -*-
"""row_order.py — 记录入库行序基线（meta.row_order.<table>）到 5t 子库。

口径（{RULES}/database/db-gates-data.md D107；技能 db-library）：入库时按「姓名」排一次，
行序随即冻结；此后只允许「同前缀 + 尾部追加」。本工具在入库 / 回填完成，或 owner 点名的
重排（先留前后快照 + changelog + 下游重跑清单）之后，把当前 rowid 序的主键序列写成基线，
供 gates.py D107 比对。绝不改行本身，只写 meta。

用法（缺省 dry-run，只打印不写）：
  python -B tools/db-library/db5t/row_order.py --db "<...>/slugdb" [--tables clin,person] --apply
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

DEFAULT_TABLES = ('clin', 'person')
PREFIX = 'row_order.'


def _q(name):
    return '"' + str(name).replace('"', '""') + '"'


def key_cols(con, table):
    """主键列（按 pragma pk 序号）；无主键返回 []。"""
    info = con.execute(f'PRAGMA table_info({_q(table)})').fetchall()
    return [r[1] for r in sorted((r for r in info if r[5]), key=lambda r: r[5])]


def row_seq(con, table, cols):
    sql = 'SELECT ' + ', '.join(_q(c) for c in cols) + f' FROM {_q(table)} ORDER BY rowid'
    return [['' if v is None else str(v) for v in row] for row in con.execute(sql)]


def build_baseline(con, table):
    cols = key_cols(con, table)
    if not cols:
        raise ValueError(f'{table} 无主键列，无法记录行序基线')
    seq = row_seq(con, table, cols)
    return {'table': table, 'keys': cols, 'n': len(seq), 'seq': seq}


def write_baseline(con, table, baseline):
    con.execute('INSERT OR REPLACE INTO meta(k, v) VALUES (?, ?)',
                (PREFIX + table, json.dumps(baseline, ensure_ascii=False,
                                            separators=(',', ':'))))


def apply(db_path, tables):
    con = sqlite3.connect(str(db_path))
    try:
        existing = {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        out = []
        for t in tables:
            if t not in existing:
                out.append(f'skip {t}: 表不存在')
                continue
            b = build_baseline(con, t)
            write_baseline(con, t, b)
            out.append(f'{t}: {PREFIX}{t} n={b["n"]} keys={b["keys"]}')
        con.commit()
        return out
    finally:
        con.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description='记录 5t 子库入库行序基线（meta.row_order.<table>）')
    ap.add_argument('--db', required=True, type=Path, help='子库库文件，如 .../slugdb')
    ap.add_argument('--tables', default=','.join(DEFAULT_TABLES),
                    help='要记录的表清单（逗号分隔；缺省 clin,person）')
    ap.add_argument('--apply', action='store_true', help='真写 meta；缺省只打印（dry-run）')
    a = ap.parse_args(argv)
    if not a.db.is_file():
        print(f'FAIL 库不存在: {a.db}', file=sys.stderr)
        return 1
    tables = [t.strip() for t in a.tables.split(',') if t.strip()]
    if not a.apply:
        con = sqlite3.connect(f'file:{a.db.resolve().as_posix()}?mode=ro', uri=True)
        try:
            for t in tables:
                if not con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone():
                    print(f'skip {t}: 表不存在')
                    continue
                b = build_baseline(con, t)
                print(f'dry-run {t}: {PREFIX}{t} n={b["n"]} keys={b["keys"]}（加 --apply 才写）')
        finally:
            con.close()
        return 0
    for ln in apply(a.db, tables):
        print(ln)
    return 0


if __name__ == '__main__':
    sys.exit(main())