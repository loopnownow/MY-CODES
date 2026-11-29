#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
单位混装扫描（数据驱动，不用参考区间）：
在一列数值里找「两个模，且两模之比恰为某个已知换算因子」的结构，这是同一列混用新旧单位
（g/L vs g/dL、μmol/L vs mg/dL、×10^9/L vs /μL）的硬证据。

只报不改。输出 unit-mix-scan.tsv。
"""
import os
import csv
import math
import sqlite3
import collections

from lab_align_paths import database_root
ROOT_DB = str(database_root())
OUT = os.getcwd()
KNOWN = [0.1, 0.01, 0.001, 10.0, 100.0, 1000.0, 17.1, 88.4, 18.0, 54.94, 59.48, 60.0, 1 / 88.4, 1 / 17.1]


def otsu_2(vals):
    """按 log10 值一维二分：返回 (低组, 高组, 分界)"""
    v = sorted(vals)
    n = len(v)
    best = None
    for k in range(3, n - 2):
        lo, hi = v[:k], v[k:]
        ml = sum(lo) / len(lo)
        mh = sum(hi) / len(hi)
        # 组内方差和越小越好（Otsu 等价形式）
        var = sum((x - ml) ** 2 for x in lo) + sum((x - mh) ** 2 for x in hi)
        if best is None or var < best[0]:
            best = (var, k)
    k = best[1]
    return v[:k], v[k:]


def main():
    rows = list(csv.DictReader(open(os.path.join(OUT, 'clin-col-map.tsv'), encoding='utf-8-sig'), delimiter='\t'))
    cand = [r for r in rows if r['canonical_id'] and r['shape'] in ('numeric', 'mixed') and int(r['n_values'] or 0) >= 20]
    out = []
    for r in cand:
        path = os.path.join(ROOT_DB, r['db'])
        try:
            con = sqlite3.connect('file:' + path.replace('\\', '/') + '?mode=ro', uri=True)
            vals = []
            for (v,) in con.execute('select "%s" from clin' % r['column']):
                try:
                    f = float(str(v).strip())
                except Exception:
                    continue
                if f > 0:
                    vals.append(math.log10(f))
            con.close()
        except Exception:
            continue
        if len(vals) < 20:
            continue
        lo, hi = otsu_2(vals)
        if len(lo) < 0.08 * len(vals) or len(hi) < 0.08 * len(vals):
            continue
        ml = sum(lo) / len(lo)
        mh = sum(hi) / len(hi)
        ratio = 10 ** (mh - ml)
        best = None
        for k in KNOWN:
            for cand_ratio in (k, 1 / k):
                if abs(ratio / cand_ratio - 1) <= 0.05:
                    best = cand_ratio
                    break
            if best:
                break
        out.append(dict(family=r['family'], slug=r['slug'], db=r['db'], column=r['column'],
                        canonical_id=r['canonical_id'], n=len(vals),
                        n_low=len(lo), n_high=len(hi),
                        mode_low=round(10 ** ml, 3), mode_high=round(10 ** mh, 3),
                        ratio=round(ratio, 3), known_factor=best or '',
                        verdict='UNIT_MIXED' if best else ('bimodal_other' if ratio >= 1.8 else 'unimodal')))
    out.sort(key=lambda x: (x['verdict'] != 'UNIT_MIXED', x['verdict'], x['db']))
    with open(os.path.join(OUT, 'unit-mix-scan.tsv'), 'w', encoding='utf-8-sig', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0].keys()), delimiter='\t')
        w.writeheader()
        w.writerows(out)
    print('cols scanned', len(out), collections.Counter(o['verdict'] for o in out))
    for o in out:
        if o['verdict'] == 'UNIT_MIXED':
            print('%-24s %-14s %-16s n=%-4d modes %s / %s x%s  %s' %
                  (o['db'].split('/')[-1], o['column'], o['canonical_id'], o['n'],
                   o['mode_low'], o['mode_high'], o['ratio'], o['known_factor']))
    print('--- bimodal but not a known factor (top 10)')
    for o in [x for x in out if x['verdict'] == 'bimodal_other'][:10]:
        print('%-24s %-14s %-16s modes %s / %s x%s' %
              (o['db'].split('/')[-1], o['column'], o['canonical_id'], o['mode_low'], o['mode_high'], o['ratio']))


if __name__ == '__main__':
    main()
