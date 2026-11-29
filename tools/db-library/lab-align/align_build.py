#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
L1/L2 对齐：_DataBase 各子库 clin 列 -> lab-ref-ranges canonical_id + 单位。
只读：不改任何数据库，只写本目录下的 tsv。

用法：python -B align_build.py
输出：
  clin-col-map.tsv   每列一行（含未命中的检验候选列）
  unit-seen.tsv      每个 (canonical_id, 观测单位) 一行，供人工定换算
  naming-gaps.tsv    像检验但 KB 没有 canonical_id 的列
"""
import os
import re
import csv
import glob
import sqlite3
import collections
import openpyxl

from lab_align_paths import database_root, lab_ref_ranges
ROOT_DB = str(database_root())
KB = str(lab_ref_ranges())
OUT = os.getcwd()

# ---------------------------------------------------------------- KB 读取
def load_kb():
    alias = collections.defaultdict(set)          # alias_lower -> {cid}
    meta = {}                                     # cid -> dict(name_en,name_zh,category)
    for r in csv.DictReader(open(os.path.join(KB, 'alias-map.tsv'), encoding='utf-8-sig'), delimiter='\t'):
        a = r['alias'].strip().lower()
        cid = r['canonical_id'].strip()
        alias[a].add(cid)
        meta.setdefault(cid, {'en': r.get('name_en', ''), 'zh': r.get('name_zh', ''), 'cat': r.get('category', '')})

    wb = openpyxl.load_workbook(os.path.join(KB, 'lab-reference-ranges.xlsx'), read_only=True, data_only=True)
    ws = wb['01_query']
    it = ws.iter_rows(min_row=2, values_only=True)
    hdr = list(next(it))
    unit_si = collections.defaultdict(collections.Counter)
    intervals = collections.defaultdict(list)
    rows = []
    for r in it:
        if not r or not r[0]:
            continue
        d = dict(zip(hdr, r))
        cid = (d.get('canonical_id') or '').strip()
        if not cid:
            continue
        rows.append(d)
        if (d.get('context') or '') == 'ri_normal' and d.get('unit_si'):
            unit_si[cid][str(d['unit_si']).strip()] += 1
        if (d.get('context') or '') == 'ri_normal' and (d.get('ref_low') is not None or d.get('ref_high') is not None):
            intervals[cid].append((d.get('ref_low'), d.get('ref_high')))
        # 01_query 的 aliases 列比 alias-map 富，补进来
        for a in re.split(r'[;；]', str(d.get('aliases') or '')):
            a = a.strip().lower()
            if a:
                alias[a].add(cid)
        for k in ('name_en', 'name_zh'):
            v = str(d.get(k) or '').strip().lower()
            if v:
                alias[v].add(cid)
    env = {}
    def _f(x):
        try:
            return float(str(x).strip())
        except Exception:
            return None
    for cid, bnds in intervals.items():
        los = [b[0] for b in bnds if _f(b[0]) is not None]
        his = [b[1] for b in bnds if _f(b[1]) is not None]
        env[cid] = (min(_f(x) for x in los) if los else None,
                    max(_f(x) for x in his) if his else None)
    return alias, meta, {k: v.most_common(1)[0][0] for k, v in unit_si.items()}, env

# ---------------------------------------------------------------- 词表
UNIT_SUFFIX = [
    ('_umol_l_b1', 'μmol/L'), ('_umol_l_b2', 'μmol/L'), ('_umol_l', 'μmol/L'),
    ('__10_9_l', '×10^9/L'), ('_10_9_l', '×10^9/L'),
    ('_iu_l', 'U/L'), ('__u_l', 'U/L'), ('_u_l', 'U/L'),
    ('_mg_dl', 'mg/dL'), ('_ng_ml', 'ng/mL'), ('_pmol_l', 'pmol/L'),
    ('_mmol_l', 'mmol/L'), ('_g_l', 'g/L'), ('_ml_min', 'mL/min'),
    ('_mm_h', 'mm/h'), ('_pg_ml', 'pg/mL'), ('_ug_l', 'μg/L'),
]
PREFIX = [('pre_', '术前'), ('post_', '术后'), ('baseline_', '基线'),
          ('new_', 'new'), ('old_', 'old'), ('current_', 'current'), ('former_', 'former')]

CN_MAP = [
    ('活化部分凝血活酶时间', 'lab.aptt'), ('活化部分凝血酶原时间', 'lab.aptt'),
    ('丙氨酸氨基转移酶', 'lab.alt'), ('天门冬氨酸氨基转移酶', 'lab.ast'),
    ('谷氨酰转肽酶', 'lab.ggt'), ('碱性磷酸酶', 'lab.alp'),
    ('总胆红素', 'lab.tbil'), ('直接胆红素', 'lab.dbil'), ('间接胆红素', 'lab.ibil'),
    ('血红蛋白', 'lab.hgb'), ('中性粒细胞', 'lab.neutrophil'), ('淋巴细胞', 'lab.lymphocyte'),
    ('凝血酶原时间', 'lab.pt'), ('国际标准化比值', 'lab.inr'), ('纤维蛋白原', 'lab.fibrinogen'),
    ('糖类抗原125', 'lab.ca125'), ('糖类抗原199', 'lab.ca199'), ('糖类抗原153', 'lab.ca153'),
    ('人附睾蛋白4', 'lab.he4'), ('甲胎蛋白', 'lab.afp'), ('癌胚抗原', 'lab.cea'),
    ('谷丙转氨酶', 'lab.alt'), ('谷草转氨酶', 'lab.ast'),
    ('白蛋白', 'lab.alb'), ('总蛋白', 'lab.tp'), ('肌酐', 'lab.creatinine'),
    ('尿酸', 'lab.ua'), ('尿素', 'lab.urea'), ('白细胞', 'lab.wbc'), ('血小板', 'lab.plt'),
    ('D-二聚体', 'lab.ddimer'), ('D二聚体', 'lab.ddimer'), ('血氨', 'lab.ammonia'),
    ('锰', 'lab.manganese'), ('体质指数', 'cln.bmi'), ('收缩压', 'cln.sbp'), ('舒张压', 'cln.dbp'),
]
CN_MAP.sort(key=lambda x: -len(x[0]))

# 只认具体检验指标名，不用「血/蛋白/细胞」这类泛词，否则会吸进高血压/血常规/胃冠状静脉
LAB_HINT = re.compile(
    r'(alt|ast|ggt|alp|tbil|dbil|ibil|bilirubin|albumin|\balb\b|\btp\b|creatinine|\bcr\b|urea|\bua\b'
    r'|\bwbc\b|\bplt\b|platelet|hgb|\bhb\b|\brbc\b|neutrophil|\blymph|lymphocyte|\bnlr\b|\bplr\b'
    r'|\bpt\b|aptt|\binr\b|fibrinogen|\bfib\b|\bfbg\b|ddimer|d-?dimer|ca125|ca199|ca153|\bcea\b'
    r'|\bafp\b|\bhe4\b|ammonia|\bmn\b|crp|\besr\b|hba1c|\bghb\b|amh|\bfsh\b|\blh\b|testosterone'
    r'|ferritin|\bscc\b|\bnse\b|cyfra|progrp|\btt\b|antithrombin|胆红素|转氨酶|肌酐|尿酸|尿素|白细胞'
    r'|血小板|血红蛋白|凝血|纤维蛋白|甲胎蛋白|癌胚抗原|糖类抗原|血氨|锰|白蛋白|总蛋白)', re.I)

# KB alias-map 没收录、但 clin 里常见的英文缩写
ABBREV = {
    'tbil': 'lab.tbil', 'tb': 'lab.tbil', 'stb': 'lab.tbil',
    'dbil': 'lab.dbil', 'ibil': 'lab.ibil',
    'scr': 'lab.creatinine', 'cr': 'lab.creatinine',
    'bun': 'lab.urea', 'fbg': 'lab.fibrinogen', 'fib': 'lab.fibrinogen',
    'plts': 'lab.plt', 'hgb': 'lab.hgb', 'hb': 'lab.hgb',
}

CENSOR = re.compile(r'^[<>≤≥＜＞]\s*-?\d+(\.\d+)?$')
NUM = re.compile(r'^-?\d+(\.\d+)?$')


def norm_variants(col):
    """返回 [(key, how)]，按优先级：原名 / 去括号 / 去单位后缀 / 去时点前缀"""
    s = col.strip().lower()
    s = s.replace('（', '(').replace('）', ')').replace('：', ':').replace('μ', 'u').replace('µ', 'u')
    out = [(''.join(s.split()), 'exact')]
    bare = re.sub(r'\([^)]*\)', '', s).strip()
    out.append((''.join(bare.split()), 'no_paren'))
    base, unit = bare, None
    for suf, u in UNIT_SUFFIX:
        if base.endswith(suf):
            unit = u
            base = base[:-len(suf)]
            break
    pre = None
    for p, label in PREFIX:
        if base.startswith(p):
            pre = label
            base = base[len(p):]
            break
    base = base.strip('_ ').replace('__', '_')
    if base:
        out.append((''.join(base.split()), 'norm'))
        out.append((base.replace('_', ''), 'norm'))
    return out, unit, pre


def classify(con, col):
    """值形态：numeric / censored / mixed / text，并给出分位数"""
    vals = [r[0] for r in con.execute('select "%s" from clin where "%s" is not null' % (col, col))]
    n = len(vals)
    if n == 0:
        return dict(n=0, ratio=0.0, shape='empty', tok={}, nums=[])
    num = cen = 0
    tok = collections.Counter()
    nums = []
    for v in vals:
        if isinstance(v, (int, float)):
            num += 1
            nums.append(float(v))
            continue
        sv = str(v).strip()
        if NUM.match(sv):
            num += 1
            nums.append(float(sv))
        elif CENSOR.match(sv):
            cen += 1
            tok[sv[:1]] += 1
        else:
            tok[sv[:12]] += 1
    ratio = num / n
    shape = 'numeric' if ratio >= 0.95 else ('censored' if (num + cen) / n >= 0.95 and cen else
                                             ('mixed' if ratio >= 0.5 else 'text'))
    return dict(n=n, ratio=round(ratio, 3), shape=shape, tok=tok.most_common(3), nums=nums)


# 常规「新旧单位」换算常数：只用于「声明单位」比对与诊断，绝不用于改值
FACTORS = [('×10', 10.0), ('×17.1', 17.1), ('×88.4', 88.4), ('×18.0', 18.0),
           ('×1000', 1000.0), ('×0.0555', 0.0555), ('×0.1665', 0.1665),
           ('×2', 2.0), ('×0.5', 0.5), ('×54.94', 54.94)]

# 同指标在一份列里出现两套单位（旧/新）的检测：要求两侧各占 >=15%，且中间有 >=8 倍的断层
def bimodal(nums):
    if len(nums) < 30:
        return ''
    s = sorted(v for v in nums if v > 0)
    if len(s) < 30:
        return ''
    best = None
    for i in range(int(len(s) * 0.15), int(len(s) * 0.85)):
        a, b = s[i], s[i + 1]
        if a <= 0:
            continue
        ratio = b / a
        if ratio >= 8:
            share = i / len(s)
            if best is None or ratio > best[1]:
                best = (share, ratio, a, b)
    if not best:
        return ''
    return 'UNIT_MIXED_SUSPECT: 低段/高段各 %.0f%%/%.0f%%，断层 %g→%g（%.1f×）' % (
        best[0] * 100, (1 - best[0]) * 100, best[2], best[3], best[1])



def main():
    alias, meta, unit_si, env = load_kb()
    print('KB alias keys', len(alias), 'canonical', len(meta), 'with intervals', len(env))

    maps, units_seen, gaps = [], collections.Counter(), []
    for path in sorted(glob.glob(os.path.join(ROOT_DB, '*', '*', '*db'))):
        con = sqlite3.connect('file:' + path.replace('\\', '/') + '?mode=ro', uri=True)
        if not con.execute("select 1 from sqlite_master where name='clin'").fetchone():
            con.close()
            continue
        rel = path.replace('\\', '/').split('_DataBase/')[1]
        fam, slug = rel.split('/')[0], rel.split('/')[1]
        cols = [r[1] for r in con.execute('pragma table_info(clin)')]
        dictrow = {}
        try:
            for tn, cn, aliases, unit in con.execute(
                    "select table_name,column_name,aliases,unit from dict where table_name='clin'"):
                dictrow[cn] = (aliases, unit)
        except Exception:
            pass
        for col in cols:
            vs, unit_from_name, pre = norm_variants(col)
            cid, basis = None, None
            for key, how in vs:
                if key in alias and len(alias[key]) == 1:
                    cid, basis = next(iter(alias[key])), 'alias_' + how
                    break
            if not cid:
                base = col.strip().lower()
                if base in ABBREV:
                    cid, basis = ABBREV[base], 'abbrev'
            if not cid:
                for zh, c in CN_MAP:
                    if zh in col:
                        cid, basis = c, 'manual_cn'
                        break
            if not cid and re.match(r'^(nlr|plr)$', col.strip().lower()):
                cid, basis = 'derived.' + col.strip().lower(), 'derived_ratio'
            if not cid and not LAB_HINT.search(col):
                continue
            st = classify(con, col)
            n, ratio, shape, tok = st['n'], st['ratio'], st['shape'], st['tok']
            aliases, dunit = dictrow.get(col, (None, None))
            risk = []
            if aliases and '|' in str(aliases):
                risk.append('merged_variants:' + str(aliases)[:60])
            if unit_from_name and dunit and unit_from_name.lower() != str(dunit).lower():
                risk.append('unit_name_vs_dict:%s/%s' % (unit_from_name, dunit))
            if shape in ('mixed', 'censored'):
                risk.append('shape:' + shape)
            status = 'not_in_kb'
            if cid:
                if cid.startswith('derived.'):
                    status = 'derived_not_in_kb'
                elif shape == 'numeric':
                    status = 'ok' if basis in ('alias_exact',) else 'variant'
                elif shape == 'censored':
                    status = 'censored'
                else:
                    status = 'reject_shape'
            sflag, snote = '', ''  # noqa: F841
            bm = bimodal(st['nums'])
            if bm:
                risk.append(bm)
                sflag = 'UNIT_MIXED_SUSPECT'
            nums = sorted(st['nums'])
            p = lambda q: nums[min(len(nums) - 1, int(len(nums) * q))] if nums else ''  # noqa: E731
            row = dict(family=fam, slug=slug, db=rel, table='clin', column=col,
                       canonical_id=cid or '', kb_name=(meta.get(cid, {}) or {}).get('en', ''),
                       basis=basis or '', status=status, n_values=n, numeric_ratio=ratio,
                       shape=shape, p10=p(0.10), p50=p(0.50), p90=p(0.90),
                       vmin=(nums[0] if nums else ''), vmax=(nums[-1] if nums else ''),
                       unit_from_name=unit_from_name or '', unit_dict=dunit or '',
                       unit_si_expected=unit_si.get(cid, ''), timepoint_prefix=pre or '',
                       unit_flag=sflag, risk='; '.join(risk),
                       top_tokens=str(tok) if shape != 'numeric' else '')
            maps.append(row)
            if cid and (unit_from_name or dunit):
                units_seen[(cid, unit_from_name or str(dunit))] += 1
            if status == 'not_in_kb':
                gaps.append((fam, slug, col, n, shape, ratio,
                             nums[len(nums) // 2] if nums else ''))
        con.close()

    f1 = os.path.join(OUT, 'clin-col-map.tsv')
    cols = ['family', 'slug', 'db', 'table', 'column', 'canonical_id', 'kb_name', 'basis', 'status',
            'n_values', 'numeric_ratio', 'shape', 'p10', 'p50', 'p90', 'vmin', 'vmax',
            'unit_from_name', 'unit_dict', 'unit_si_expected', 'timepoint_prefix', 'unit_flag',
            'risk', 'top_tokens']
    with open(f1, 'w', encoding='utf-8-sig', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=cols, delimiter='\t')
        w.writeheader()
        w.writerows(maps)

    f2 = os.path.join(OUT, 'unit-seen.tsv')
    with open(f2, 'w', encoding='utf-8-sig', newline='') as fh:
        w = csv.writer(fh, delimiter='\t')
        w.writerow(['canonical_id', 'unit_seen', 'unit_si_expected', 'columns'])
        for (cid, u), n in sorted(units_seen.items()):
            w.writerow([cid, u, unit_si.get(cid, ''), n])

    f3 = os.path.join(OUT, 'naming-gaps.tsv')
    with open(f3, 'w', encoding='utf-8-sig', newline='') as fh:
        w = csv.writer(fh, delimiter='\t')
        w.writerow(['family', 'slug', 'column', 'n_values', 'shape', 'numeric_ratio', 'p50'])
        for r in sorted(gaps, key=lambda x: -x[3]):
            w.writerow(r)

    st = collections.Counter(r['status'] for r in maps)
    uf = collections.Counter(r['unit_flag'] for r in maps if r['unit_flag'])
    print('rows', len(maps), dict(st))
    print('unit flags', dict(uf))
    print('gaps', len(gaps), 'units_seen', len(units_seen))


if __name__ == '__main__':
    main()
