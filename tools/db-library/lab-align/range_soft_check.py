#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
L3 软门：用 lab-ref-ranges 的 ri_normal 区间对 clin 检验列做「只报不改」的合理性检查。
绝不写数据库；输出 range-soft-check.tsv（按列汇总）+ range-hits.tsv（逐值，截断）。

设计要点（v2，修正 v1 的假阳性）
- 只用 context=ri_normal 的区间；cohort_* / study_cutoff / path_category 一律不用。
- 同一 cid+sex+age_band+population 出现两套边界 -> 判区间冲突，整条不用（送审）。
- 单位：declared（列名/dict 声明）优先，可换算才换算；无声明则按国内报告惯例假设 unit_si 并标 assumed。
- 性别/年龄缺失不猜：性别特异的区间只比已知性别的行；年龄带外的行跳过并计数。
- **出区间 ≠ 脏数据**：疾病队列对健康区间本就系统性偏离，因此「出区间」只记 OUT_OF_RI 供参考，
  不做 FLAG。真正报警的是三类：IMPLAUSIBLE（生理硬上限）、NEGATIVE、UNIT_SUSPECT。
- UNIT_SUSPECT 只在「双侧区间 + 已知换算因子 + 该列 ≥20% 且 ≥3 个值经同一因子移动后落回区间」时成立
  （v1 用任意 value/lo 反算，单侧区间下必然命中，已改）。
- 截尾 token（<5 / >1000 / ≤ / ≥）单独计数并排除出区间比较，避免「低于检出限」被当成偏低。
"""
import os
import re
import csv
import sqlite3
import collections
import openpyxl

from lab_align_paths import database_root, lab_ref_ranges
ROOT_DB = str(database_root())
KB = str(lab_ref_ranges())
OUT = os.getcwd()

# 已知换算因子（观测值 × f = SI）；只用于「单位可疑」诊断，不改值
FACTORS = [0.01, 0.1, 0.5, 1.0, 2.0, 10.0, 17.1, 18.0, 54.94, 59.48, 60.0, 88.4, 100.0, 1000.0]
HARD = {
    'lab.alt': (0, 10000), 'lab.ast': (0, 10000), 'lab.ggt': (0, 20000), 'lab.alp': (0, 20000),
    'lab.hgb': (0, 250), 'lab.wbc': (0, 500), 'lab.plt': (0, 3000),
    'lab.creatinine': (0, 3000), 'lab.tbil': (0, 1000), 'lab.ibil': (0, 1000), 'lab.dbil': (0, 1000),
    'lab.alb': (0, 80), 'lab.tp': (0, 130), 'lab.urea': (0, 100), 'lab.ua': (0, 2000),
    'lab.pt': (0, 200), 'lab.aptt': (0, 300), 'lab.inr': (0, 20),
    'lab.fibrinogen': (0, 20), 'lab.afp': (0, 1e7), 'lab.cea': (0, 1e7),
    'cln.bmi': (10, 80), 'pth.ki67': (0, 100),
}


def _f(x):
    try:
        return float(str(x).strip())
    except Exception:
        return None


CENS = re.compile(r'^\s*(<|<=|≤|>|>=|≥|＜|＞)\s*(-?[\d.]+)\s*$')


def num(v):
    """返回 (值, 是否截尾, 方向)；方向 -1 表示 '<x'，+1 表示 '>x'"""
    f = _f(v)
    if f is not None:
        return f, False, 0
    m = CENS.match(str(v) if v is not None else '')
    if m:
        sym, val = m.group(1), _f(m.group(2))
        if val is None:
            return None, False, 0
        return val, True, (-1 if sym in ('<', '<=', '≤', '＜') else 1)
    return None, False, 0


def parse_band(s):
    s = (s or '').replace('≥', '>=').replace('–', '-').replace('—', '-').strip()
    if not s:
        return None, None
    if 'adult' in s.lower():
        m = re.search(r'>=\s*(\d+)', s)
        return (int(m.group(1)) if m else 18), None
    m = re.match(r'^>=\s*(\d+)$', s)
    if m:
        return int(m.group(1)), None
    m = re.match(r'^(\d+)\s*-\s*(\d+)$', s)
    if m:
        return int(m.group(1)), int(m.group(2))
    return None, None


def norm_sex(v):
    if v is None:
        return None
    s = str(v).strip().lower()
    if s in ('1', 'm', 'male', '男', '男性'):
        return 'male'
    if s in ('2', 'f', 'female', '女', '女性'):
        return 'female'
    return None


def load_intervals():
    wb = openpyxl.load_workbook(os.path.join(KB, 'lab-reference-ranges.xlsx'), read_only=True, data_only=True)
    ws = wb['01_query']
    it = ws.iter_rows(min_row=2, values_only=True)
    hdr = list(next(it))
    rows = []
    for r in it:
        if not r or not r[0]:
            continue
        d = dict(zip(hdr, r))
        if (d.get('context') or '') != 'ri_normal':
            continue
        lo, hi = _f(d.get('ref_low')), _f(d.get('ref_high'))
        if lo is None and hi is None:
            continue
        rows.append(dict(rid=d['record_id'], cid=d['canonical_id'], lo=lo, hi=hi,
                         sex=(d.get('sex') or 'any'), age=(d.get('age_band') or ''),
                         pop=(d.get('population') or ''), unit=(d.get('unit_si') or ''),
                         role=(d.get('check_role') or '')))
    grp = collections.defaultdict(set)
    for x in rows:
        grp[(x['cid'], x['sex'], x['age'], x['pop'])].add((x['lo'], x['hi']))
    conflicted = {k for k, v in grp.items() if len(v) > 1}
    return rows, grp, conflicted


def load_unit_rules():
    rules = collections.defaultdict(dict)
    p = os.path.join(OUT, 'unit-rules.tsv')
    for r in csv.DictReader(open(p, encoding='utf-8-sig'), delimiter='\t'):
        rules[r['canonical_id']][r['unit_label'].strip().lower()] = (_f(r['factor_to_si']), r['basis'])
    return rules


def pick_unit(cid, declared, rules, unit_si):
    d = (declared or '').strip()
    if d:
        f, basis = rules.get(cid, {}).get(d.lower(), (None, None))
        if f is not None and abs(f - 1) < 1e-9:
            return 1.0, 'declared', d
        if f is not None:
            return f, 'converted', '%s(%s)×%g' % (d, basis, f)
        return None, 'unconvertible', d
    return 1.0, 'assumed', '按 %s 假设' % (unit_si or 'SI')


def main():
    intervals, grp, conflicted = load_intervals()
    rules = load_unit_rules()
    bycid = collections.defaultdict(list)
    for x in intervals:
        if (x['cid'], x['sex'], x['age'], x['pop']) in conflicted:
            continue
        bycid[x['cid']].append(x)

    rows = list(csv.DictReader(open(os.path.join(OUT, 'clin-col-map.tsv'), encoding='utf-8-sig'), delimiter='\t'))
    cand = [r for r in rows if r['canonical_id'] in bycid and int(r['n_values'] or 0) >= 5
            and r['shape'] in ('numeric', 'censored', 'mixed')]

    agg, hits, errors = [], [], []
    for r in cand:
        path = os.path.join(ROOT_DB, r['db'])
        col, cid = r['column'], r['canonical_id']
        try:
            con = sqlite3.connect('file:' + path.replace('\\', '/') + '?mode=ro', uri=True)
            vals = con.execute('select "%s" from clin' % col).fetchall()
        except Exception as e:
            errors.append((r['db'] + '/' + col, str(e)))
            continue
        cols = {c[1].lower(): c[1] for c in con.execute('pragma table_info(clin)')}
        sexs = ages = None
        sex_src = age_src = ''
        for name in ('sex', 'gender'):
            if name in cols:
                sexs = [norm_sex(x[0]) for x in con.execute('select "%s" from clin' % cols[name])]
                sex_src = cols[name]
                break
        for name in ('age', 'age_y', '年龄'):
            if name in cols:
                ages = [_f(x[0]) for x in con.execute('select "%s" from clin' % cols[name])]
                age_src = cols[name]
                break
        con.close()

        declared = r['unit_dict'] or r['unit_from_name']
        factor, mode, unote = pick_unit(cid, declared, rules, r['unit_si_expected'])

        parsed = []
        stat = collections.Counter()
        for i, (v,) in enumerate(vals):
            f, cens, direction = num(v)
            if f is None:
                continue
            if cens:
                stat['censored'] += 1
                continue
            parsed.append((i, f, f * factor if factor else f))

        per_iv = []
        for iv in bycid[cid]:
            lo_min, hi_max = parse_band(iv['age'])
            lo, hi = iv['lo'], iv['hi']
            n_cmp = 0
            outs = []
            for i, raw, sv in parsed:
                if iv['sex'] in ('male', 'female'):
                    if sexs is None or i >= len(sexs) or sexs[i] is None:
                        stat['skip_sex'] += 1
                        continue
                    if sexs[i] != iv['sex']:
                        continue
                if lo_min is not None or hi_max is not None:
                    a = ages[i] if ages is not None and i < len(ages) else None
                    if a is None:
                        stat['skip_age'] += 1
                        continue
                    if lo_min is not None and a < lo_min:
                        continue
                    if hi_max is not None and a > hi_max:
                        continue
                n_cmp += 1
                out_lo = lo is not None and sv < lo
                out_hi = hi is not None and sv > hi
                if out_lo or out_hi:
                    outs.append((i, raw, sv, 'low' if out_lo else 'high'))
            stat['compared'] += n_cmp
            per_iv.append((iv, n_cmp, outs))
            # 单位嫌疑：仅双侧区间 + 已知因子 + 列级占比
            if lo is not None and hi is not None and factor:
                for cand_f in FACTORS:
                    if cand_f == 1.0:
                        continue
                    for f_use, tag in ((cand_f, 'x%g' % cand_f), (1 / cand_f, '/%g' % cand_f)):
                        moved = [(i, raw, sv * f_use) for i, raw, sv, d in outs
                                 if lo <= sv * f_use <= hi]
                        if len(moved) >= 3 and len(moved) >= 0.2 * max(n_cmp, 1):
                            stat['unit_likely'] += len(moved)
                            stat['unit_factor'] = tag
                            for i, raw, sv2 in moved:
                                if len(hits) < 20000:
                                    hits.append(dict(db=r['db'], column=col, canonical_id=cid, row_index=i,
                                                     value=raw, value_si=round(sv2, 4), unit=iv['unit'],
                                                     interval='[%s,%s]' % (lo, hi), rid=iv['rid'],
                                                     sex=iv['sex'], age_band=iv['age'],
                                                     kind='SHIFT_FITS', factor=tag, unit_mode=mode))
                            for i, raw, sv, d in outs:
                                stat['out_' + d] += 1
                                if len(hits) < 20000:
                                    hits.append(dict(db=r['db'], column=col, canonical_id=cid, row_index=i,
                                                     value=raw, value_si=round(sv, 4), unit=iv['unit'],
                                                     interval='[%s,%s]' % (lo, hi), rid=iv['rid'],
                                                     sex=iv['sex'], age_band=iv['age'],
                                                     kind='OUT_OF_RI', factor='', unit_mode=mode))
                            break
                    else:
                        continue
                    break
                else:
                    for i, raw, sv, d in outs:
                        stat['out_' + d] += 1
                        if len(hits) < 20000:
                            hits.append(dict(db=r['db'], column=col, canonical_id=cid, row_index=i,
                                             value=raw, value_si=round(sv, 4), unit=iv['unit'],
                                             interval='[%s,%s]' % (lo, hi), rid=iv['rid'],
                                             sex=iv['sex'], age_band=iv['age'],
                                             kind='OUT_OF_RI', factor='', unit_mode=mode))
            else:
                for i, raw, sv, d in outs:
                    stat['out_' + d] += 1
                    if len(hits) < 20000:
                        hits.append(dict(db=r['db'], column=col, canonical_id=cid, row_index=i,
                                         value=raw, value_si=round(sv, 4), unit=iv['unit'],
                                         interval='[%s,%s]' % (lo, hi), rid=iv['rid'],
                                         sex=iv['sex'], age_band=iv['age'],
                                         kind='OUT_OF_RI', factor='', unit_mode=mode))

        hard = HARD.get(cid)
        for i, raw, sv in parsed:
            if sv < 0:
                stat['neg'] += 1
            if hard and (sv < hard[0] or sv > hard[1]):
                stat['implausible'] += 1
                if len(hits) < 20000:
                    hits.append(dict(db=r['db'], column=col, canonical_id=cid, row_index=i,
                                     value=raw, value_si=round(sv, 4), unit=r['unit_si_expected'],
                                     interval='hard[%s,%s]' % hard, rid='QCR', sex='', age_band='',
                                     kind='IMPLAUSIBLE', factor='', unit_mode=mode))

        if stat['implausible'] or stat['neg']:
            status = 'IMPLAUSIBLE'
        elif stat['unit_likely']:
            status = 'OUT_OF_RI_HINT'
        elif stat['out_low'] or stat['out_high']:
            status = 'OUT_OF_RI'
        else:
            status = 'pass'
        agg.append(dict(family=r['family'], slug=r['slug'], db=r['db'], column=col, canonical_id=cid,
                        shape=r['shape'], n_values=r['n_values'], unit_mode=mode, unit_note=unote,
                        sex_src=sex_src, age_src=age_src, p50=r['p50'], vmax=r['vmax'],
                        compared=stat['compared'], censored=stat['censored'],
                        out_low=stat['out_low'], out_high=stat['out_high'],
                        unit_likely=stat['unit_likely'],
                        unit_factor=stat.get('unit_factor', ''),
                        implausible=stat['implausible'], neg=stat['neg'],
                        skip_sex=stat['skip_sex'], skip_age=stat['skip_age'], status=status))

    agg.sort(key=lambda x: (['IMPLAUSIBLE', 'OUT_OF_RI_HINT', 'OUT_OF_RI', 'pass'].index(x['status']), x['db']))
    with open(os.path.join(OUT, 'range-soft-check.tsv'), 'w', encoding='utf-8-sig', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=list(agg[0].keys()), delimiter='\t')
        w.writeheader()
        w.writerows(agg)
    if hits:
        with open(os.path.join(OUT, 'range-hits.tsv'), 'w', encoding='utf-8-sig', newline='') as fh:
            w = csv.DictWriter(fh, fieldnames=list(hits[0].keys()), delimiter='\t')
            w.writeheader()
            w.writerows(hits)
    with open(os.path.join(OUT, 'interval-conflicts.tsv'), 'w', encoding='utf-8-sig', newline='') as fh:
        w = csv.writer(fh, delimiter='\t')
        w.writerow(['canonical_id', 'sex', 'age_band', 'population', 'bounds'])
        for k, v in sorted(grp.items()):
            if len(v) > 1:
                w.writerow([k[0], k[1], k[2], k[3], ' | '.join('[%s,%s]' % x for x in sorted(v, key=str))])

    print('intervals', len(intervals), 'conflicted', sorted({k[0] for k in conflicted}), 'cids', len(bycid))
    print('cand', len(cand), 'agg', len(agg), 'hits', len(hits), 'errors', len(errors))
    print(collections.Counter(a['status'] for a in agg))
    print('implausible', sum(int(a['implausible']) for a in agg), '| unit_likely',
          sum(int(a['unit_likely']) for a in agg), '| out_of_ri',
          sum(int(a['out_low']) + int(a['out_high']) for a in agg), '| censored',
          sum(int(a['censored']) for a in agg))
    for e in errors[:5]:
        print('ERR', e)


if __name__ == '__main__':
    main()
