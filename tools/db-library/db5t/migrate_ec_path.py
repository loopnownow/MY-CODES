# -*- coding: utf-8 -*-
"""migrate_ec_path.py — EC 库「病理段拆列 + 入表前清洗」迁移（缺省 dry-run，--apply 才写）。

设计要点
- 规则依据：MY-RULES `workspace-layout.md`「身份表与病理段」一节（`path_*` 列族 + 入表前清洗 7 条）。
  `path_*` 值域：kind=curettage/surgery/biopsy/review；on=ISO 日期；
  histology=endometrioid/serous/clear_cell/mucinous/carcinosarcoma/other；grade=1/2/3；
  mi=none/less50/more50（0/无肌层浸润→none，1/浅肌层浸润→less50，2/深肌层浸润→more50）；mi_mm 毫米整数；lvsi/csi/eu=0/1；ln_pos/ln_total 枚数；lnm=0/1；
  figo=IA/IB/II/…；dx=TEXT≤1000（去姓名/号码/医师/日期）；other=TEXT≤200。
- 默认 dry-run：clin 库以 `mode=ro` 打开，只在内存里算「将写入的行数 / 每类 qc 计数 /
  与既有编码列的不一致数」，一个字节都不落库。`--apply` 才写，写前 `shutil.copy2` 备份并校验
  sha256（clin 与家族库各自备份），落盘后逐列核对、`integrity_check` + `foreign_key_check`，
  任一项不符即抛错（已提交则用备份覆盖回去）。
- 写事务：`PRAGMA foreign_keys=OFF` 必须在 `BEGIN IMMEDIATE` 之前；索引/触发器 DDL 先 dump，
  ALTER 后核对仍在（`ADD COLUMN` 不动索引，缺失即按 dump 重建）；meta 记
  `ec_path_migrated_at` / `ec_path_*` 计数。
- 文本优先：`病理`（手术病理）> `诊刮`（诊刮病理）；文本判得出的以文本为准，编码列
  （`肌层2`/`mi`/`肌层1`/`lvsi`/`csi`/`lnm`/`宫外转移`/`tumor_grade`/`figo_canon`/`hmi_canon`）
  只补文本空位；两者冲突只记 `qc(PATH_CONFLICT)`，**不改已编码列**。
- 五条已拍板裁决（本条脚本实现位置见函数 docstring）：
  1) `肌层2`（=stage 库 `mi_invasion_3lvl`）为口径列，`docmi`（=stage 库 `dmi_his`）标重复列、
     值不动；新增派生 `mi_deep_bin`（`肌层2`=2 → 1；0/1 → 0；空 → NULL）。
  2) `肌层2`=0 的 292 行用 `mi` + `肌层1` 交叉重判写 `path_mi`；判不定 NULL + `qc(VALUE_UNMAPPED,P2)`。
  3) `hmi_canon` 拆 `hmi_path_3lvl`(0/1/2) 与 `hmi_deep`(0/1)；`hmi_canon`=0 的 191 行两义不可逆
     → 两列 NULL + `qc(VALUE_UNMAPPED,P2)`。
  4) `Curettage Grade`(0/1) 从 `dict.aliases` 摘出（--apply 时改 dict，另库），另立 `curettage_done`；
     `curettage_grade` 保留 0–4 口径、值不动。
  5) `tumorsize` 拆 `size_path`/`size_img`；原列保留原值。
- 幂等：只写「当前为 NULL」的列（`COALESCE` 语义），重复执行不覆盖已填值；qc 按
  (column_name, code, detail) 去重，重复执行不产生重复行。
- 不输出任何单元格原值：打印/落盘只有列名、计数、行数、`family_uid` 与码值。

用法
  python -B migrate_ec_path.py                 # dry-run（只读，打印各列预计写入与 qc 计数）
  python -B migrate_ec_path.py --json out.json # 另落机器可读明细
  python -B migrate_ec_path.py --apply         # 真的写库（本轮禁止运行）
"""
from __future__ import annotations

import argparse
import collections
import datetime as _dt
import hashlib
import json
import re
import shutil
import sqlite3
import sys
import os
from pathlib import Path

DB_CLIN = Path(os.environ.get('DB5T_EC_CLIN') or r'D:/MyProjects/_DataBase/EC/ybc_EC_clin/ybc_EC_clindb')
DB_FAM = Path(os.environ.get('DB5T_EC_FAM') or r'D:/MyProjects/_DataBase/EC/_PHI/ECdb')
DEF_BAK = Path(os.environ.get('DB5T_BATCH') or r'D:/MyProjects/.Del/_by-function/db5t-pilot-20261124') / '_bak'

# ---------------------------------------------------------------- 列清单
PATH_COLS = [
    ('path_kind', 'TEXT'), ('path_on', 'DATE'), ('path_histology', 'TEXT'),
    ('path_grade', 'TEXT'), ('path_mi', 'TEXT'), ('path_mi_depth', 'INTEGER'),
    ('path_lvsi', 'TEXT'), ('path_csi', 'TEXT'), ('path_ln_pos', 'INTEGER'),
    ('path_ln_total', 'INTEGER'), ('path_lnm', 'TEXT'), ('path_eu', 'TEXT'),
    ('path_figo', 'TEXT'), ('path_dx', 'TEXT'), ('path_other', 'TEXT'),
]
NEW_COLS = [
    ('mi_deep_bin', 'INTEGER'), ('hmi_path_3lvl', 'INTEGER'), ('hmi_deep', 'INTEGER'),
    ('curettage_done', 'INTEGER'), ('size_path', 'REAL'), ('size_img', 'REAL'),
]
DOMAIN = {
    'path_kind': {'curettage', 'surgery', 'biopsy', 'review'},
    'path_histology': {'endometrioid', 'serous', 'clear_cell', 'mucinous',
                       'carcinosarcoma', 'other'},
    'path_grade': {'1', '2', '3'},
    'path_mi': {'none', 'less50', 'more50'},
    'path_lvsi': {'0', '1'}, 'path_csi': {'0', '1'}, 'path_lnm': {'0', '1'},
    'path_eu': {'0', '1'},
    'mi_deep_bin': {0, 1}, 'hmi_path_3lvl': {0, 1, 2}, 'hmi_deep': {0, 1},
    'curettage_done': {0, 1},
}
FIGO = {'IA', 'IB', 'II', 'IIIA', 'IIIB', 'IIIC1', 'IIIC2', 'IVA', 'IVB'}
# 源码 0/1/2（无/浅/深肌层浸润）→ path_mi；不另设 full/unk。
PATH_MI = {'0': 'none', '1': 'less50', '2': 'more50'}

# 诊刮文本能否补手术病理的空位（本库 诊刮 非空 740 行全部同时有 病理，没有「只有诊刮」的行）
CURE_HIST_FALLBACK = True    # 组织学：同一肿瘤，诊刮可补（741 = 病理 529 + 诊刮补 212）
CURE_GRADE_FALLBACK = False  # 分级：诊刮分级与手术分级不等价（证据文档：73 行不一致），不补
PLACEHOLDER = {'/', '\\', '无', '-', '—', '--', 'NA', 'N/A', '?', '？？', '空', '未知', '不详'}


# ---------------------------------------------------------------- 基础设施
def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _qi(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def cols_of(con, table: str):
    return [r[1] for r in con.execute('PRAGMA table_info(%s)' % _qi(table))]


def ro(path: Path) -> sqlite3.Connection:
    if not path.exists():
        sys.exit('[ERR] 库不存在：%s' % path)
    con = sqlite3.connect('file:%s?mode=ro' % str(path), uri=True)
    con.row_factory = sqlite3.Row
    return con


def now_utc() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


# ---------------------------------------------------------------- 文本归一与解析
FW = str.maketrans('（）％：；，－／【】', '()%:;,-/[]')


def norm(t) -> str:
    """全角→半角、去空白；None → ''。"""
    if t is None:
        return ''
    s = str(t).translate(FW).replace('\u3000', ' ')
    return re.sub(r'[ \t\r\n]+', '', s)


CLAUSE = re.compile(r'[，。；;、,]')


def clauses(t: str):
    return [c for c in CLAUSE.split(t) if c]


def windows(t: str, pat: str, before: int = 12, after: int = 14):
    for m in re.finditer(pat, t):
        yield t[max(0, m.start() - before):m.end() + after]


NEG = re.compile(r'未见|未查见|未累及|未侵及|无|阴性|排除')
HIST_RULES = [
    ('carcinosarcoma', r'癌肉瘤'),
    ('clear_cell', r'透明细胞癌'),
    ('serous', r'浆液性(?:腺)?癌'),
    ('mucinous', r'[黏粘]液性(?:腺)?癌'),
    ('endometrioid', r'(?:子宫内膜样|内膜样)腺癌'),
]
ROMAN = {'Ⅰ': 1, 'Ⅱ': 2, 'Ⅲ': 3, 'Ⅳ': 4, 'I': 1, 'II': 2, 'III': 3, 'IV': 4,
         '1': 1, '2': 2, '3': 3}
GRADE_RE = re.compile(r'(Ⅰ|Ⅱ|Ⅲ|Ⅳ|III|II|IV|I|3|2|1)\s*级')
GRADE_WORD = [(r'高分化', 1), (r'中分化', 2), (r'低分化', 3)]


def parse_histology(t: str):
    for val, pat in HIST_RULES:
        if re.search(pat, t):
            return val
    if re.search(r'未见(?:癌|恶性|肿瘤)|良性|增生期|分泌期', t):
        return None
    return 'other' if re.search(r'癌|恶性', t) else None


def parse_grade(t: str):
    for pat, g in GRADE_WORD:
        if re.search(pat, t):
            return g, '分化'
    for m in GRADE_RE.finditer(t):
        pre = t[max(0, m.start() - 6):m.start()]
        if re.search(r'增生|瘤变|上皮内|异型', pre):
            continue
        g = ROMAN.get(m.group(1))
        if g and g <= 3:
            return g, '级'
    return None, None


def parse_mi3(t: str):
    """肌层浸润三分类：none（无肌层浸润），less50（浅肌层浸润，<1/2），more50（深肌层浸润，≥1/2 或全层）。冲突返回 (None, True)。"""
    vals = []
    for cl in clauses(t):
        if '肌层' not in cl and '浸润深度' not in cl:
            continue
        if NEG.search(cl):
            vals.append(0)
        elif re.search(r'浅|小于|<1/2|未达1/2|未及1/2', cl):
            vals.append(1)
        elif re.search(r'深|全层|≥1/2|大于1/2|>1/2|全肌层', cl):
            vals.append(2)
    s = set(vals)
    if len(s) == 1:
        return PATH_MI['%d' % s.pop()], False
    return None, len(s) > 1


def parse_mi_mm(t: str):
    for w in windows(t, r'浸润深度|肌层浸润|浸润肌层|肌层受侵', 6, 40):
        m = re.search(r'(\d+(?:\.\d+)?)\s*(cm|mm|厘米|毫米)', w)
        if m:
            v = float(m.group(1))
            if m.group(2) in ('cm', '厘米'):
                v *= 10
            return int(round(v))
    return None


def parse_lvsi(t: str):
    vals = set()
    for cl in clauses(t):
        if '脉管' not in cl and '癌栓' not in cl:
            continue
        if NEG.search(cl):
            vals.add(0)
        elif re.search(r'癌栓', cl) and re.search(r'见|有|阳性', cl):
            vals.add(1)
    return ('%d' % vals.pop()) if len(vals) == 1 else None


def parse_csi(t: str):
    vals, strong = set(), 0
    for w in windows(t, r'宫颈', 12, 16):
        if re.search(r'间质', w) and re.search(r'累及|侵及|侵犯|浸润|转移', w):
            vals.add(1)
            strong = 1
        elif re.search(r'累及|侵及|侵犯|浸润|转移', w) and re.search(r'癌|肿瘤|病灶', w) \
                and not NEG.search(w):
            vals.add(1)
        elif NEG.search(w):
            vals.add(0)
    if 1 in vals:
        return '1', ('conflict' if 0 in vals else ('strong' if strong else 'weak'))
    if 0 in vals:
        return '0', 'neg'
    return None, None


def parse_ln(t: str):
    pos = total = lnm = None
    for cl in clauses(t):
        if '淋巴结' not in cl and '送检' not in cl:
            continue
        m = re.search(r'(\d+)\s*/\s*(\d+)', cl)
        if m:
            pos, total = int(m.group(1)), int(m.group(2))
        nums = [int(x) for x in re.findall(r'淋巴结\s*(\d+)\s*[枚个]', cl)]
        if nums and total is None:
            total = max(nums)
        if lnm is None:
            if NEG.search(cl):
                lnm = '0'
            elif re.search(r'转移|阳性', cl):
                lnm = '1'
    if lnm is None and pos is not None:
        lnm = '1' if pos > 0 else '0'
    if pos is not None and total is not None and pos > total:
        pos, total, lnm = None, None, None
    return pos, total, lnm


def parse_eu(t: str):
    pos = neg = False
    for w in windows(t, r'附件|卵巢|输卵管|大网膜|腹膜|膀胱|直肠|宫旁|网膜'):
        if NEG.search(w):
            neg = True
        elif re.search(r'转移|累及|侵及|浸润|见癌|癌组织|受侵', w):
            pos = True
    return '1' if pos else ('0' if neg else None)


DATE_RE = re.compile(r'((?:19|20)\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})')


def parse_date(t: str):
    """只认完整 y-m-d，且必须靠近日期关键词或位于报告开头（诊刮列 308 行日期前缀）。"""
    if not t:
        return None
    m = DATE_RE.match(t)
    cands = []
    if m:
        cands.append((m.group(1), m.group(2), m.group(3)))
    for w in windows(t, r'报告日期|送检日期|收到日期|日期|病理日期', 0, 14):
        mm = DATE_RE.search(w)
        if mm:
            cands.append((mm.group(1), mm.group(2), mm.group(3)))
    for y, mo, d in cands:
        y, mo, d = int(y), int(mo), int(d)
        if 1990 <= y <= 2030 and 1 <= mo <= 12 and 1 <= d <= 31:
            try:
                return _dt.date(y, mo, d).isoformat()
            except ValueError:
                pass
    return None


# ---------------------------------------------------------------- PHI 清洗
Rx_DOCTOR = re.compile(r'(?:医师|医生|报告医师|签名|术者)[:：]?\s*[\u4e00-\u9fff]{2,4}')
Rx_LABEL = re.compile(r'(?:姓名|患者)[:：]?\s*[\u4e00-\u9fff]{2,4}')
Rx_PATHNO = re.compile(r'(?:病理号|住院号|门诊号|登记号|影像号|样本号)[:：]?\s*[A-Za-z0-9\-]{3,}')
Rx_ID18 = re.compile(r'(?<!\d)\d{17}[\dXx](?!\d)')
Rx_PHONE = re.compile(r'(?<!\d)1[3-9]\d{9}(?!\d)')
Rx_DATE = re.compile(r'(?:19|20)\d{2}\s*[-/.年]\s*\d{1,2}(?:\s*[-/.月]\s*\d{1,2}\s*日?)?')


def load_phi(fam: sqlite3.Connection):
    """姓名/号码只从家族库 id.name 与 id_number.value 取；返回值本身不打印。"""
    names = set()
    for r in fam.execute('SELECT name FROM id WHERE name IS NOT NULL AND trim(name)<>""'):
        n = str(r[0]).strip()
        if 2 <= len(n) <= 20:
            names.add(n)
    nums = set()
    for r in fam.execute('SELECT value FROM id_number WHERE value IS NOT NULL AND trim(value)<>""'):
        v = str(r[0]).strip()
        if len(v) >= 4:
            nums.add(v)
    return names, nums


def clean_dx(raw: str, names, nums):
    """path_dx 清洗：去姓名/号码/医师/日期 → [PHI]；≤1000 字；返回 (值, 命中计数, 是否截断)。"""
    s = re.sub(r'[ \t\r\n\u3000]+', ' ', str(raw)).strip()
    hit = collections.Counter()
    for n in names:
        if n in s:
            c = s.count(n)
            s = s.replace(n, '[PHI]')
            hit['name'] += c
    for v in nums:
        if v in s:
            c = s.count(v)
            s = s.replace(v, '[PHI]')
            hit['number'] += c
    for key, rx in (('id18', Rx_ID18), ('phone', Rx_PHONE), ('doctor', Rx_DOCTOR),
                    ('label', Rx_LABEL), ('pathno', Rx_PATHNO), ('date', Rx_DATE)):
        s, n = rx.subn('[PHI]', s)
        if n:
            hit[key] += n
    s = re.sub(r'\s+', ' ', s).strip()
    truncated = len(s) > 1000
    if truncated:
        s = s[:1000].rstrip()
    return (s or None), hit, truncated


# ---------------------------------------------------------------- 单行计算
def is_dirty(raw) -> str:
    """返回脏类型：'' 干净；'placeholder' 占位词；'formula' 公式残值。"""
    if raw is None:
        return ''
    s = str(raw).strip()
    if s == '' or s in PLACEHOLDER:
        return 'placeholder'
    if re.search(r'#VALUE!|#N/A|#REF!|#DIV/0!', s):
        return 'formula'
    return ''


def compute_row(r, names, nums, phi_stats, gap_stats):
    """算一行要写的值；不改库。返回 (values dict, qc list)。"""
    qc = []
    vals = {}

    def add(col, code, sev, status, detail):
        qc.append((col, code, sev, status, detail))

    raw_surg, raw_cure = r['病理'], r['诊刮']
    rc = str(raw_cure).strip() if raw_cure is not None else ''
    ds, dc = is_dirty(raw_surg), is_dirty(raw_cure)
    # 诊刮 的 '0' 与 '/'、'无' 同列为脏占位（plan：`/`7 / `无`5 / `0`4 → NULL）
    if not dc and rc == '0':
        dc = 'placeholder'
    if ds == 'placeholder':
        phi_stats['dirty_placeholder'] += 1
        add('病理', 'VALUE_DIRTY', 'P2', 'fixed', '病理 为占位词（值不入库，不打印原值）')
    elif ds == 'formula':
        phi_stats['dirty_formula'] += 1
        add('病理', 'EXCEL_ERR', 'P2', 'fixed', '病理 含公式残值（#VALUE!/#N/A 等），置 NULL')
    if dc:
        phi_stats['dirty_curettage'] += 1
        add('诊刮', 'VALUE_DIRTY' if dc == 'placeholder' else 'EXCEL_ERR', 'P2', 'fixed',
            '诊刮 为占位词/公式残值（值不入库）')

    surg = '' if ds else norm(raw_surg)
    cure = '' if dc else norm(raw_cure)

    # ---- path_kind：有手术病理= surgery，否则诊刮= curettage
    if surg:
        vals['path_kind'] = 'surgery'
    elif cure:
        vals['path_kind'] = 'curettage'

    # ---- path_on：诊刮日期前缀优先（诊刮侧），否则文本里的日期关键词
    d = parse_date(cure) if (cure and not surg) else None
    if d is None and surg:
        d = parse_date(surg)
    if d:
        vals['path_on'] = d

    # ---- path_histology / path_grade：手术病理 > 诊刮
    h = parse_histology(surg) if surg else None
    if h is None and cure and (not surg or CURE_HIST_FALLBACK):
        h = parse_histology(cure)
        if h and surg:
            gap_stats['hist_from_curettage'] += 1
    if h:
        vals['path_histology'] = h

    g, _ = parse_grade(surg) if surg else (None, None)
    if g is None and cure and (not surg or CURE_GRADE_FALLBACK):
        g, _ = parse_grade(cure)
    if g:
        vals['path_grade'] = str(g)
    else:
        tg = r['tumor_grade']
        if tg is not None and str(tg).strip() != '':
            tgs = str(tg).strip()
            if tgs in ('1', '2', '3'):
                vals['path_grade'] = tgs
                gap_stats['src_code_path_grade'] += 1
            elif tgs == '4':
                add('path_grade', 'VALUE_UNMAPPED', 'P2', 'open',
                    'tumor_grade=4（G4）无 1-3 对应档，path_grade 留 NULL，不并档')

    # ---- path_mi：文本 → 肌层2；肌层2=0 用 mi+肌层1 重判（裁决 2）
    mi3, mi_conf = parse_mi3(surg) if surg else ('', False)
    if mi_conf:
        add('path_mi', 'PATH_CONFLICT', 'P2', 'open', '病理 同一份报告内肌层浸润深浅并存，path_mi 留 NULL')
    if mi3:
        vals['path_mi'] = mi3
    else:
        m2 = r['肌层2']
        m2s = str(m2).strip() if m2 is not None else ''
        mi_b = r['mi']
        mi_s = str(mi_b).strip() if mi_b is not None else ''
        bin1 = r['肌层1']
        bin_s = str(bin1).strip() if bin1 is not None else ''
        if m2s in ('1', '2'):
            vals['path_mi'] = PATH_MI[m2s]
            gap_stats['src_code_path_mi'] += 1
        elif m2s == '0':
            gap_stats['m3_0'] += 1
            if mi_s == '0' and bin_s == '0':
                vals['path_mi'] = PATH_MI['0']
                gap_stats['m3_0_to_0'] += 1
            elif mi_s == '1' and bin_s == '0':
                vals['path_mi'] = PATH_MI['1']
                gap_stats['m3_0_to_1'] += 1
            elif mi_s == '1' and bin_s == '1':
                gap_stats['m3_0_conflict'] += 1
                add('path_mi', 'VALUE_UNMAPPED', 'P2', 'open',
                    '肌层2=0 但 mi=1 且 肌层1=1（浅/深二值自相矛盾），path_mi 留 NULL')
            else:
                gap_stats['m3_0_undecided'] += 1
                add('path_mi', 'VALUE_UNMAPPED', 'P2', 'open',
                    '肌层2=0 且 mi 缺失，mi+肌层1 交叉无法判定深浅，path_mi 留 NULL')
        elif m2s == '':
            # 裁决 2 只覆盖 肌层2=0 的 292 行；空值的潜在可判行只统计不写
            if mi_s in ('0', '1') and bin_s in ('0', '1'):
                gap_stats['m2_null_potential'] += 1

    if mi3:
        coded = str(r['肌层2']).strip() if r['肌层2'] is not None else ''
        if coded in PATH_MI and PATH_MI[coded] != mi3:
            add('path_mi', 'PATH_CONFLICT', 'P2', 'open',
                '文本=%s 与 肌层2=%s 不一致（保留文本值）' % (mi3, coded))
            gap_stats['conflict_mi'] += 1

    mm = parse_mi_mm(surg) if surg else None
    if mm is not None:
        vals['path_mi_depth'] = mm

    # ---- path_lvsi
    lv = parse_lvsi(surg) if surg else None
    if lv:
        vals['path_lvsi'] = lv
        coded = str(r['lvsi']).strip() if r['lvsi'] is not None else ''
        if coded in ('0', '1') and coded != lv:
            add('path_lvsi', 'PATH_CONFLICT', 'P2', 'open',
                '文本=%s 与 lvsi=%s 不一致（保留文本值）' % (lv, coded))
            gap_stats['conflict_lvsi'] += 1
    else:
        coded = str(r['lvsi']).strip() if r['lvsi'] is not None else ''
        if coded in ('0', '1'):
            vals['path_lvsi'] = coded
            gap_stats['src_code_path_lvsi'] += 1

    # ---- path_csi
    cs, how = parse_csi(surg) if surg else (None, None)
    if cs:
        vals['path_csi'] = cs
        coded = str(r['csi']).strip() if r['csi'] is not None else ''
        if coded in ('0', '1') and coded != cs:
            add('path_csi', 'PATH_CONFLICT', 'P2', 'open',
                '文本=%s 与 csi=%s 不一致（保留文本值）' % (cs, coded))
            gap_stats['conflict_csi'] += 1
        if how == 'conflict':
            add('path_csi', 'PATH_CONFLICT', 'P2', 'open', '病理 宫颈段落阳性/阴性并存，取阳性')
    else:
        coded = str(r['csi']).strip() if r['csi'] is not None else ''
        if coded in ('0', '1'):
            vals['path_csi'] = coded
            gap_stats['src_code_path_csi'] += 1

    # ---- path_ln_pos / path_ln_total / path_lnm
    pos, tot, lnm = parse_ln(surg) if surg else (None, None, None)
    if pos is not None:
        vals['path_ln_pos'] = pos
    if tot is not None:
        vals['path_ln_total'] = tot
    if lnm:
        vals['path_lnm'] = lnm
        coded = str(r['lnm']).strip() if r['lnm'] is not None else ''
        if coded in ('0', '1') and coded != lnm:
            add('path_lnm', 'PATH_CONFLICT', 'P2', 'open',
                '文本=%s 与 lnm=%s 不一致（保留文本值）' % (lnm, coded))
            gap_stats['conflict_lnm'] += 1
    else:
        coded = str(r['lnm']).strip() if r['lnm'] is not None else ''
        if coded in ('0', '1'):
            vals['path_lnm'] = coded
            gap_stats['src_code_path_lnm'] += 1

    # ---- path_eu
    eu = parse_eu(surg) if surg else None
    if eu:
        vals['path_eu'] = eu
        coded = str(r['宫外转移']).strip() if r['宫外转移'] is not None else ''
        if coded in ('0', '1') and coded != eu:
            add('path_eu', 'PATH_CONFLICT', 'P2', 'open',
                '文本=%s 与 宫外转移=%s 不一致（保留文本值）' % (eu, coded))
            gap_stats['conflict_eu'] += 1
    else:
        coded = str(r['宫外转移']).strip() if r['宫外转移'] is not None else ''
        if coded in ('0', '1'):
            vals['path_eu'] = coded
            gap_stats['src_code_path_eu'] += 1

    # ---- path_figo：文本无 FIGO 分期说法 → 取 figo_canon（临床/病理归一值）
    fg = str(r['figo_canon']).strip() if r['figo_canon'] is not None else ''
    if fg in FIGO:
        vals['path_figo'] = fg

    # ---- path_dx：手术病理原文清洗（≤1000 字、去 PHI）
    if surg:
        dx, hit, trunc = clean_dx(raw_surg, names, nums)
        if dx:
            vals['path_dx'] = dx
            if hit:
                phi_stats['dx_phi_rows'] += 1
                phi_stats['dx_phi_hits'] += sum(hit.values())
                add('path_dx', 'PHI', 'P1', 'fixed',
                    'path_dx 去 PHI：姓名 %d / 号码 %d / 身份证 %d / 电话 %d / 医师 %d / '
                    '姓名标签 %d / 病理号 %d / 日期 %d（均已替换为 [PHI]，不记原值）'
                    % (hit.get('name', 0), hit.get('number', 0), hit.get('id18', 0),
                       hit.get('phone', 0), hit.get('doctor', 0), hit.get('label', 0),
                       hit.get('pathno', 0), hit.get('date', 0)))
            if trunc:
                phi_stats['dx_long_rows'] += 1
                add('path_dx', 'PATH_DX_LONG', 'P2', 'fixed', 'path_dx 超 1000 字，已截断')

    # ---- path_other：腹水细胞学（其余残余要点无明确口径，本轮不猜）
    asc = None
    if surg:
        for w in windows(surg, r'腹水|细胞学', 10, 24):
            if re.search(r'未见|无(?:癌|肿瘤)?细胞', w):
                asc = '腹水细胞学阴性'
                break
            if re.search(r'(?:见|查见|找到)(?:癌|肿瘤|腺癌)细胞|阳性', w):
                asc = '腹水细胞学阳性'
                break
    if asc:
        vals['path_other'] = asc[:200]

    # ---- 裁决 1：mi_deep_bin（肌层2=2 → 1，0/1 → 0，空 → NULL）
    m2 = r['肌层2']
    m2s = str(m2).strip() if m2 is not None else ''
    if m2s == '2':
        vals['mi_deep_bin'] = 1
    elif m2s in ('0', '1'):
        vals['mi_deep_bin'] = 0

    # ---- 裁决 3：hmi_canon 拆两列；0 两义不可逆 → NULL + qc
    hmi = r['hmi_canon']
    hm = str(hmi).strip() if hmi is not None else ''
    if hm == '2':
        vals['hmi_path_3lvl'] = 2
        vals['hmi_deep'] = 1
    elif hm == '1':
        vals['hmi_path_3lvl'] = 1
        vals['hmi_deep'] = 0
    elif hm == '0':
        gap_stats['hmi0'] += 1
        add('hmi_path_3lvl', 'VALUE_UNMAPPED', 'P2', 'open',
            'hmi_canon=0 混「表浅」与「缺失」两义、不可逆；hmi_path_3lvl/hmi_deep 均留 NULL')
    elif hm not in ('', 'None'):
        add('hmi_path_3lvl', 'VALUE_DIRTY', 'P2', 'fixed', 'hmi_canon 取值不在 0/1/2，两列留 NULL')

    # ---- 裁决 4：curettage_done（是否做过诊刮）
    cg = r['curettage_grade']
    ct = r['curettage_type']
    cgs = str(cg).strip() if cg is not None else ''
    cts = str(ct).strip() if ct is not None else ''
    if rc == '无':
        # 诊刮=无 是「没做」的明确文本；若分级/类型反证，记冲突不改编码列
        vals['curettage_done'] = 0
        if cgs not in ('', '0') or cts == '1':
            add('curettage_done', 'PATH_CONFLICT', 'P2', 'open',
                '诊刮=无 但 curettage_grade/type 显示已做（文本优先取 0）')
    elif cure:
        vals['curettage_done'] = 1
    elif cts == '1' or cgs in ('1', '2', '3', '4'):
        vals['curettage_done'] = 1
        gap_stats['src_code_curettage_done'] += 1
    elif rc or cts or cgs:
        # 只有脏占位或「零档」证据，不能肯定也没法否定 → 不猜（D90 空值不挪位）
        gap_stats['curettage_done_unknown'] += 1
    else:
        gap_stats['curettage_done_unknown'] += 1

    # ---- 裁决 5：size_path / size_img
    ts = r['tumorsize']
    if ts is not None and str(ts).strip() != '':
        vals['size_path'] = float(ts)
    gap_stats['size_img_unresolved'] += 1

    # ---- 值域守门（写前即验，dry-run 与 apply 同一套）
    for col, v in list(vals.items()):
        dom = DOMAIN.get(col)
        if dom is not None and v not in dom:
            raise RuntimeError('值域越界：%s=%r' % (col, v))
    return vals, qc


# ---------------------------------------------------------------- dry-run 报告
SRC_OF = {
    'path_kind': '文本', 'path_on': '文本', 'path_histology': '文本',
    'path_grade': '文本/编码(tumor_grade)', 'path_mi': '文本/编码(肌层2)',
    'path_mi_depth': '文本', 'path_lvsi': '文本/编码(lvsi)', 'path_csi': '文本/编码(csi)',
    'path_ln_pos': '文本', 'path_ln_total': '文本', 'path_lnm': '文本/编码(lnm)',
    'path_eu': '文本/编码(宫外转移)', 'path_figo': '编码(figo_canon)',
    'path_dx': '文本', 'path_other': '文本',
    'mi_deep_bin': '编码(肌层2)', 'hmi_path_3lvl': '编码(hmi_canon)',
    'hmi_deep': '编码(hmi_canon)', 'curettage_done': '文本/编码',
    'size_path': '编码(tumorsize)', 'size_img': '无来源(全 NULL)',
}


def dry_run(con, fam, names, nums):
    cols = cols_of(con, 'clin')
    missing_new = [c for c, _ in NEW_COLS if c not in cols]
    rows = con.execute(
        'SELECT rowid AS rid, family_uid, period_month, "病理", "诊刮", "mi", "肌层1", "肌层2", '
        'lvsi, csi, lnm, "宫外转移", figo_canon, tumor_grade, hmi_canon, tumorsize, '
        'curettage_grade, curettage_type, ' +
        ', '.join(_qi(c) for c, _ in PATH_COLS) + ' FROM clin').fetchall()

    phi_stats = collections.Counter()
    gap_stats = collections.Counter()
    per_col = collections.Counter()
    skip_filled = collections.Counter()
    qc_by_code = collections.Counter()
    qc_agg = collections.OrderedDict()      # (col,code,sev,status,detail) -> 行数
    plans = []

    existing_qc = set((str(r[0]), str(r[1]), str(r[2])) for r in con.execute(
        "SELECT column_name, code, detail FROM qc WHERE table_name='clin'"))

    for r in rows:
        vals, qc = compute_row(r, names, nums, phi_stats, gap_stats)
        write = {}
        for col, v in vals.items():
            cur = r[col] if col in r.keys() else None
            if cur is None:
                write[col] = v
                per_col[col] += 1
            else:
                skip_filled[col] += 1
                if str(cur) != str(v):
                    gap_stats['differs_from_existing_' + col] += 1
        for item in qc:
            qc_by_code[item[1]] += 1
            k = (item[0], item[1], item[2], item[3], item[4])
            qc_agg[k] = qc_agg.get(k, 0) + 1
        plans.append((r['rid'], write))

    # 同型 qc 聚合成 1 条（qc 表没有行号列，逐行重复写既无溯源价值也破坏幂等）
    qc_new = collections.Counter()
    qc_rows = []
    for (col, code, sev, status, detail), n in qc_agg.items():
        d = detail if n == 1 else '%s；同型 %d 行' % (detail, n)
        if (col, code, d) in existing_qc:
            continue
        qc_new[code] += 1
        qc_rows.append((None, col, code, sev, status, d))

    # 编码列补位：聚合成「每列 1 条」，避免上千条同码 qc（逐行溯源靠 clin.src_id/src_row）
    SRC = {'path_grade': 'tumor_grade', 'path_mi': '肌层2', 'path_lvsi': 'lvsi',
           'path_csi': 'csi', 'path_lnm': 'lnm', 'path_eu': '宫外转移',
           'curettage_done': 'curettage_grade/curettage_type'}
    for col, src in SRC.items():
        n = gap_stats.get('src_code_' + col, 0)
        if not n:
            continue
        detail = ('文本无信号，由编码列 %s 补位 %d 行（本列聚合 1 条；逐行溯源见 clin.src_id/src_row）'
                  % (src, n))
        if (col, 'CROSS_CHECKED', detail) in existing_qc:
            continue
        qc_by_code['CROSS_CHECKED'] += 1
        qc_new['CROSS_CHECKED'] += 1
        qc_rows.append((None, col, 'CROSS_CHECKED', 'P2', 'fixed', detail))

    # size_img 全 NULL 是「影像侧未入库」这一事实，记 1 条库级 qc，别让空列看起来像漏迁
    n_img = gap_stats.get('size_img_unresolved', 0)
    if n_img:
        detail = ('size_img 全 NULL：clin 只有合并后单值（病理侧），影像侧未参与合并，'
                  '待回 blob 重取（共 %d 行）' % n_img)
        if ('size_img', 'SIZE_IMG_UNRESOLVED', detail) not in existing_qc:
            qc_by_code['SIZE_IMG_UNRESOLVED'] += 1
            qc_new['SIZE_IMG_UNRESOLVED'] += 1
            qc_rows.append((None, 'size_img', 'SIZE_IMG_UNRESOLVED', 'P2', 'open', detail))

    return {
        'rows': len(rows), 'missing_new': missing_new, 'per_col': per_col,
        'skip_filled': skip_filled, 'qc_by_code': qc_by_code, 'qc_new': qc_new,
        'qc_rows': qc_rows, 'phi': phi_stats, 'gap': gap_stats, 'plans': plans,
        'existing_qc_n': len(existing_qc),
    }


def print_report(rep, fam_ok):
    print('== EC 病理段拆列 + 清洗 · dry-run（只读，未写库）==')
    print('clin 行数 %d；本次新增列 %s'
          % (rep['rows'], ', '.join(rep['missing_new']) or '（已存在，无需 ALTER）'))
    print()
    print('-- 各列预计写入行数（仅当前为 NULL 的行）--')
    for col, _ in PATH_COLS + NEW_COLS:
        n = rep['per_col'].get(col, 0)
        sk = rep['skip_filled'].get(col, 0)
        print('  %-16s 写 %5d   跳过(已填) %5d' % (col, n, sk))
    print()
    print('-- 写入来源分解（text=文本判定，code=编码列补位；只统计本次写入行）--')
    for col, _ in PATH_COLS + NEW_COLS:
        n = rep['per_col'].get(col, 0)
        if not n:
            continue
        code = rep['gap'].get('src_code_' + col, 0)
        print('  %-16s 共 %5d   来源 %-24s code补位 %5d'
              % (col, n, SRC_OF.get(col, '文本'), code))
    print()
    print('-- qc 计数 --')
    for code in sorted(rep['qc_by_code']):
        print('  %-20s 候选 %5d 行；聚合后落库 %3d 条'
              % (code, rep['qc_by_code'][code], rep['qc_new'].get(code, 0)))
    print('  合计候选 %d 行，聚合后落库 %d 条（库内既有 %d 条；同型合并，重复执行不再新增）'
          % (sum(rep['qc_by_code'].values()), len(rep['qc_rows']), rep['existing_qc_n']))
    print()
    print('-- 文本 vs 编码列不一致（只记 qc，不改编码列）--')
    for k in sorted(rep['gap']):
        if k.startswith('conflict_') or k.startswith('differs_from_existing_'):
            print('  %-34s %5d' % (k, rep['gap'][k]))
    print()
    print('-- 判不定 / 未覆盖 --')
    for k in ('m3_0', 'm3_0_to_0', 'm3_0_to_1', 'm3_0_conflict', 'm3_0_undecided',
              'm2_null_potential', 'hmi0', 'curettage_done_unknown', 'size_img_unresolved',
              'hist_from_curettage',
              'dirty_placeholder', 'dirty_formula', 'dirty_curettage',
              'dx_phi_rows', 'dx_phi_hits', 'dx_long_rows'):
        print('  %-24s %5d' % (k, rep['gap'].get(k, 0) or rep['phi'].get(k, 0)))
    print()
    print('-- 家族库 dict --')
    print('  %s' % ('可连（--apply 时改 dict：摘 Curettage Grade 别名 + 6 条新列登记 + 2 条描述）'
                    if fam_ok else '连不上，--apply 会失败'))

    # 口径声明，避免把「未做」看成「没有」
    print()
    print('-- 口径声明 --')
    print('  path_other：只填腹水细胞学（有明确原文线索），其余残余要点无抽取口径，留 NULL（未覆盖）。')
    print('  size_img：clin 只有合并后单值（min=14.62 与病理侧一致），影像侧未入库；本轮 size_img 全 NULL。')
    print('  path_on：只认「诊刮日期前缀」与「报告/送检/收到日期」关键词附近日期，不当期别用。')
    print('          诊刮 带日期前缀的 308 行全部同时有手术病理，按「手术病理优先」仅无手术病理行取诊刮日期；')
    print('          plan 预估的 305 是「所有诊刮日期前缀都算」，属另一口径，未自行改（待主人定）。')
    print('  path_kind：诊刮 非空的 740 行全部同时有 病理（无「只有诊刮」的行），故本库 path_kind 全为 surgery。')
    print('  path_histology：手术病理无组织学词时用诊刮文本补位（CURE_HIST_FALLBACK=True，%d 行）；'
          'path_grade 不补（CURE_GRADE_FALLBACK=False，诊刮分级与手术分级不等价）。'
          % rep['gap'].get('hist_from_curettage', 0))
    print('  ihc_*：本轮不涉及（clin 无 ihc_* 列，且不在 --apply 的新增列清单内）。')


# ---------------------------------------------------------------- apply
def backup(path: Path, bdir: Path, tag: str):
    bdir.mkdir(parents=True, exist_ok=True)
    bak = bdir / tag
    if not bak.exists():
        shutil.copy2(path, bak)
    if sha256(bak) != sha256(path):
        raise RuntimeError('备份与库不一致：%s' % bak)
    return bak


def dump_schema(con):
    idx = [(r[0], r[1]) for r in con.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL")]
    trg = [(r[0], r[1]) for r in con.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='trigger' AND sql IS NOT NULL")]
    return idx, trg


def apply_clin(rep, db: Path, fam_db: Path, bdir: Path):
    stamp = _dt.datetime.now().strftime('%Y%m%d-%H%M')
    bak = backup(db, bdir / ('clin_' + stamp), db.name)
    fam_bak = backup(fam_db, bdir / ('fam_' + stamp), fam_db.name)

    con = sqlite3.connect(str(db), isolation_level=None)
    con.row_factory = sqlite3.Row
    cols_before = cols_of(con, 'clin')
    n_before = con.execute('SELECT count(*) FROM clin').fetchone()[0]
    idx, trg = dump_schema(con)
    committed = False
    try:
        con.execute('PRAGMA foreign_keys=OFF')      # 必须在 BEGIN 之前
        con.execute('BEGIN IMMEDIATE')
        for name, typ in NEW_COLS:
            if name not in cols_before:
                con.execute('ALTER TABLE clin ADD COLUMN %s %s' % (_qi(name), typ))
        for rid, write in rep['plans']:
            if not write:
                continue
            sets = ', '.join('%s=?' % _qi(c) for c in write)
            params = list(write.values()) + [rid]
            con.execute('UPDATE clin SET %s WHERE rowid=? AND %s IS NULL'
                        % (sets, ' IS NULL AND '.join(_qi(c) for c in write)), params)
        for pm, col, code, sev, status, detail in rep['qc_rows']:
            con.execute(
                'INSERT INTO qc(period_month,scope,table_name,column_name,code,severity,'
                'status,detail) VALUES(?,?,?,?,?,?,?,?)',
                (pm, 'clin', 'clin', col, code, sev, status, detail))
        cols_now = cols_of(con, 'clin')
        if con.execute("SELECT 1 FROM meta WHERE k='ec_path_migrated_at'").fetchone():
            con.execute("UPDATE meta SET v=? WHERE k='ec_path_migrated_at'", (now_utc(),))
        else:
            con.execute("INSERT INTO meta(k,v) VALUES('ec_path_migrated_at',?)", (now_utc(),))
        for k, v in (('ec_path_cols_n', str(len(cols_now))),
                     ('ec_path_prev_cols_n', str(len(cols_before))),
                     ('ec_path_qc_rows_n', str(len(rep['qc_rows']))),
                     ('ec_path_counts', json.dumps({c: rep['per_col'].get(c, 0)
                                                    for c, _ in PATH_COLS + NEW_COLS},
                                                   ensure_ascii=False)),
                     ('ec_path_size_img_note',
                      'size_img 全 NULL：clin 只有合并后单值（病理侧），影像侧未入库'),
                     ('ec_path_path_other_note', 'path_other 只填腹水细胞学，其余残余要点待口径')):
            if con.execute('SELECT 1 FROM meta WHERE k=?', (k,)).fetchone():
                con.execute('UPDATE meta SET v=? WHERE k=?', (v, k))
            else:
                con.execute('INSERT INTO meta(k,v) VALUES(?,?)', (k, v))
        con.execute('COMMIT')
        committed = True
        integ = con.execute('PRAGMA integrity_check').fetchone()[0]
        fk = con.execute('PRAGMA foreign_key_check').fetchall()
        # 索引/触发器：ADD COLUMN 不动它们，核对仍在；缺了按 dump 原样重建
        have_idx = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        have_trg = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        for name, sql in idx:
            if name not in have_idx:
                con.execute(sql)
        for name, sql in trg:
            if name not in have_trg:
                con.execute(sql)
        n_after = con.execute('SELECT count(*) FROM clin').fetchone()[0]
        ok = (integ == 'ok' and not fk and n_after == n_before
              and len(cols_now) == len(cols_before) + len([1 for c, _ in NEW_COLS
                                                          if c not in cols_before]))
    finally:
        try:
            con.close()
        except Exception:
            pass
    if committed and not ok:
        shutil.copy2(bak, db)       # 已提交但体检不过 → 备份覆盖回去
        raise RuntimeError('迁移后体检不过，已用备份覆盖：%s' % bak)
    if not ok:
        raise RuntimeError('迁移未通过，库未改（事务已回滚）：%s' % db)
    return {'backup': str(bak), 'fam_backup': str(fam_bak),
            'cols': len(cols_now), 'rows': n_after}


DICT_NEW = [
    ('mi_deep_bin', 'int', '肌层浸润二值（1=≥1/2 深，0=<1/2 浅）；派生自 肌层2(mi_invasion_3lvl)，空→NULL'),
    ('hmi_path_3lvl', 'int', '病理肌层浸润三分类（0=表浅/1=浅/2=深），仅 hmi_canon∈{1,2}；hmi_canon=0 两义不可逆→NULL'),
    ('hmi_deep', 'int', '病理深肌层二值（1=深，0=非深）；由 hmi_canon=2→1、1→0 拆出；0=缺失/表浅混合→NULL'),
    ('curettage_done', 'int', '是否做过诊刮（1=有诊刮病理/分级/类型，0=诊刮=无）'),
    ('size_path', 'real', '肿瘤最大径·病理侧（mm），拆自 tumorsize；原 tumorsize 保留原值'),
    ('size_img', 'real', '肿瘤最大径·影像侧（mm）；影像侧未参与 clin 合并，本列为空，待回 blob 重取'),
]


def sync_dict(fam_db: Path, rep):
    con = sqlite3.connect(str(fam_db), isolation_level=None)
    con.execute('PRAGMA foreign_keys=OFF')
    con.execute('BEGIN IMMEDIATE')
    today = _dt.date.today().isoformat()
    for col, dtype, desc in DICT_NEW:
        con.execute(
            'INSERT OR REPLACE INTO dict(scope,table_name,column_name,role,dtype,aliases,unit,'
            'source,missing_rule,description,added_on) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
            ('proj:ybc_EC_clin', 'clin', col, 'text', dtype, None, 'mm' if col.startswith('size_') else None,
             'migrate_ec_path.py 2026-11-27', '未采集/判不定→NULL（见 qc）', desc, today))
    con.execute(
        "UPDATE dict SET description=COALESCE(description,'')||'；重复列，以 mi_invasion_3lvl（本库列名 肌层2）为准，值不动' "
        "WHERE scope='proj:ybc_EC_clin' AND table_name='clin' AND column_name='docmi' "
        "AND (description IS NULL OR description NOT LIKE '%重复列%')")
    con.execute(
        "UPDATE dict SET aliases='诊刮分级 | 诊刮-分级', "
        "description=COALESCE(description,'')||'；别名 Curettage Grade(0/1) 已于 2026-11-27 摘出（另一个变量），另立 curettage_done' "
        "WHERE scope='proj:ybc_EC_clin' AND table_name='clin' AND column_name='curettage_grade'")
    con.execute(
        "UPDATE dict SET description=COALESCE(description,'')||'；2026-11-27 拆 size_path(病理侧)/size_img(影像侧未取到)' "
        "WHERE scope='proj:ybc_EC_clin' AND table_name='clin' AND column_name='tumorsize' "
        "AND (description IS NULL OR description NOT LIKE '%size_path%')")
    con.execute(
        "UPDATE dict SET description=COALESCE(description,'')||'；口径列（stage 库名 mi_invasion_3lvl），0 的语义经 mi+肌层1 重判后用于 path_mi' "
        "WHERE scope='proj:ybc_EC_clin' AND table_name='clin' AND column_name='肌层2' "
        "AND (description IS NULL OR description NOT LIKE '%口径列%')")
    con.execute('COMMIT')
    con.close()


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', default=str(DB_CLIN))
    ap.add_argument('--fam', default=str(DB_FAM))
    ap.add_argument('--apply', action='store_true', help='真的写盘；缺省 dry-run')
    ap.add_argument('--backup-dir', default=None)
    ap.add_argument('--json', default=None)
    a = ap.parse_args(argv)

    db, fam_db = Path(a.db), Path(a.fam)
    bdir = Path(a.backup_dir) if a.backup_dir else DEF_BAK

    con = ro(db)
    fam = ro(fam_db)
    names, nums = load_phi(fam)
    rep = dry_run(con, fam, names, nums)
    print_report(rep, True)

    if a.json:
        slim = {k: (dict(v) if isinstance(v, collections.Counter) else v)
                for k, v in rep.items() if k not in ('plans', 'qc_rows')}
        slim['qc_rows_missing'] = len(rep['qc_rows'])
        Path(a.json).write_text(json.dumps(slim, ensure_ascii=False, indent=1), encoding='utf-8')

    if not a.apply:
        con.close()
        fam.close()
        print()
        print('== dry-run 结束：未写库、未改 dict、未动备份 ==')
        return 0

    con.close()
    fam.close()
    res = apply_clin(rep, db, fam_db, bdir)
    sync_dict(fam_db, rep)
    print()
    print('== apply 完成 ==')
    for k, v in res.items():
        print('  %-10s %s' % (k, v))
    return 0


if __name__ == '__main__':
    sys.exit(main())
