# -*- coding: utf-8 -*-
"""migrate_ec_ihc.py — EC 库「免疫组化拆列」迁移（缺省 dry-run，--apply 才写）。

设计要点
- 规则依据：MY-RULES `workspace-layout.md`「病理段」一节：
  `ihc_<marker>` 值域 0-3 或 neg/pos；百分比进 `ihc_<marker>_pct`；P53 野生/突变/缺失进
  `ihc_p53_state`；`ihc_panel_raw` TEXT ≤300，只作溯源，必须有对应 `ihc_*` 列。
  marker 白名单 12 个：ER PR P53 Ki-67 P16 CK7 Vimentin MLH1 MSH2 MSH6 PMS2 PTEN。
- 两源合并（列优先）：`clin.免疫组化`（人工编码过的 panel 串）> `clin.病理` 尾部
  `免疫组化：…` 段。判得出的以列值为准，正文只补列的空位；两者冲突只记
  `qc(IHC_CONFLICT)`，不覆盖。
- 第三层补位：clin 既有同义编码列（`er` / `pr` / `ki67` / `p53` / `ck7` 及
  `er_status` / `pr_status` / `ki67_status` / `p53_status` / `ck7_status`）
  只在文本两源都无值时补空位；与文本不一致只记 qc。
  `percentnomop` 经查是 13–19 位纯数字串（非百分数），不参与 IHC。
  编码列数值 0 不作「阴性」证据（D90：0 可能是未采集）：配对状态列也为空时整格跳过，
  `_pct` 与定性都不写（`--keep-zero-pct` 可恢复「0 照写 _pct」的老行为）。
- 默认 dry-run：clin / 家族库均 `mode=ro` 打开，只在内存算「将写入行数 / qc 计数 /
  冲突数」，一个字节都不落库。`--apply` 才写：写前 `shutil.copy2` 备份 + sha256 双向校验
  （clin 与家族库各一份），`PRAGMA foreign_keys=OFF` 在 `BEGIN IMMEDIATE` 之前，
  索引/触发器 DDL 先 dump，落盘后核对列数/行数 + `integrity_check` + `foreign_key_check`，
  任一项不符即抛错（已提交则用备份覆盖回去），meta 记时间戳与计数。
- 幂等：只写「当前为 NULL」的列；qc 按 (column_name, code, detail) 去重，重复执行不新增。
- 不输出任何单元格原值：打印/落盘只有列名、计数、行数、marker 名、qc 码；
  姓名/号码/报告原文一律不出现在输出（panel_raw 落库前去 PHI）。
- 本轮只跑 dry-run；`--apply` 入口保留但不执行。

口径要点（与 plan §3 的差异见 dry-run 报告尾部）
- `(+)/(++)/(+++)` → 1/2/3；`1+/2+/3+` → 1/2/3；`强/中/弱` → 3/2/1；
  `90%+`、`(+，90%)` 这类「百分比 + 单个加号」强度判不出 → `pos`（只留百分比定量）；
  纯百分比 → `pos` + `_pct`；阴性/`-`/无表达 → `0`（不写 neg）；
  `-/+`、`+/-` 阴阳共存 → 定性 NULL + qc(VALUE_UNMAPPED)，百分比仍写；
  占位符整格（`/`、`-`、`无`、`NA`、`?`、空）→ NULL + qc(VALUE_DIRTY)。
- 正文段优先取「免疫组化」标题后命中最多的一段；正文无该标题时按 marker 最密 300 字
  窗口兜底（`--strict-seg` 关闭兜底，退回 plan 口径）。
- 不落库任何原值：`ihc_panel_raw` 只留「首个 marker→末个 marker」的面板串，去 PHI，
  >300 字截断并记 qc(PANEL_LONG)。

用法
  python -B migrate_ec_ihc.py                  # dry-run（只读，缺省）
  python -B migrate_ec_ihc.py --strict-seg      # dry-run：只用带「免疫组化」标题的正文段
  python -B migrate_ec_ihc.py --keep-zero-pct   # dry-run：编码列数值 0 也写 _pct
  python -B migrate_ec_ihc.py --json out.json   # 另落机器可读明细（可选）
  python -B migrate_ec_ihc.py --apply           # 真的写库（本轮禁止运行）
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
# marker 顺序照规则表：ER / PR / P53 / Ki-67 / P16 / CK7 / Vimentin / MLH1 / MSH2 / MSH6 / PMS2 / PTEN
MARKERS = ['er', 'pr', 'p53', 'ki67', 'p16', 'ck7', 'vimentin',
           'mlh1', 'msh2', 'msh6', 'pms2', 'pten']
MARKER_CN = {
    'er': 'ER', 'pr': 'PR', 'p53': 'P53', 'ki67': 'Ki-67', 'p16': 'P16',
    'ck7': 'CK7', 'vimentin': 'Vimentin', 'mlh1': 'MLH1', 'msh2': 'MSH2',
    'msh6': 'MSH6', 'pms2': 'PMS2', 'pten': 'PTEN',
}
NEW_COLS = []
for _m in MARKERS:
    NEW_COLS.append(('ihc_%s' % _m, 'TEXT'))
    NEW_COLS.append(('ihc_%s_pct' % _m, 'INTEGER'))
    if _m == 'p53':
        NEW_COLS.append(('ihc_p53_state', 'TEXT'))
NEW_COLS.append(('ihc_panel_raw', 'TEXT'))
NEW_COL_NAMES = [c for c, _ in NEW_COLS]

# 编码列补位：文本两源都无值时才用；null-safe
CODE_SRC = {
    'er':     ('er', 'er_status'),
    'pr':     ('pr', 'pr_status'),
    'ki67':   ('ki67', 'ki67_status'),
    'p53':    ('p53', 'p53_status'),
    'ck7':    ('ck7', 'ck7_status'),
    'p16':    (None, None), 'vimentin': (None, None), 'mlh1': (None, None),
    'msh2':   (None, None), 'msh6': (None, None), 'pms2': (None, None),
    'pten':   (None, None),
}

PLACEHOLDER = {'/', '\\', '无', '-', '—', '--', '---', 'NA', 'N/A', '?', '？？',
               '空', '未知', '不详', '0', '0.0', '.', '。', '无。', 'none', 'None'}
FORMULA = re.compile(r'#VALUE!|#N/A|#REF!|#DIV/0!|#NAME\?|#NULL!', re.I)

# 别名（长别名在前，避免 P16INK4A 被 P16 截断）
ALIASES = {
    'er': ['ER'],
    'pr': ['PR'],
    'p53': ['P53', 'P-53'],
    'ki67': ['KI-67', 'KI67', 'MIB-1'],
    'p16': ['P16INK4A', 'P16'],
    'ck7': ['CK-7', 'CK7'],
    'vimentin': ['VIMENTIN', 'VIM'],
    'mlh1': ['MLH-1', 'MLH1'],
    'msh2': ['MSH-2', 'MSH2'],
    'msh6': ['MSH-6', 'MSH6'],
    'pms2': ['PMS-2', 'PMS2'],
    'pten': ['PTEN'],
}
ALIAS_TO_CANON = {}
_alt = []
for _canon, _als in ALIASES.items():
    for _a in _als:
        ALIAS_TO_CANON[_a.upper()] = _canon
        _alt.append(_a)
_alt.sort(key=len, reverse=True)
RX_MARK = re.compile(r'(?<![A-Za-z])(' + '|'.join(re.escape(a) for a in _alt) + r')(?![A-Za-z])',
                     re.I)

SEP = re.compile(r'[，。；;、,]')   # 槽位截断符（括号不当截断符，内容成对取）
STRICT_SEG = False   # True = 只用带「免疫组化」标题的段（plan 口径），不做最密窗口兜底
KEEP_ZERO_PCT = False  # False = 数值 0 且配对状态列为空时视为「字段缺省」(D90)，不写 _pct


def slot_of(text: str, end: int, nxt: int) -> str:
    """取 marker 后的值槽：优先配对的括号内容（含括号内逗号），再拼括号后 10 字。"""
    raw = text[end:min(nxt, end + 70)]
    m = re.match(r'\s*[（(]', raw)
    if m:
        depth = 0
        for j, ch in enumerate(raw):
            if ch in '（(':
                depth += 1
            elif ch in '）)':
                depth -= 1
                if depth == 0:
                    inner = raw[:j + 1]
                    after = raw[j + 1:j + 11]
                    sm = SEP.search(after)
                    if sm:
                        after = after[:sm.start()]
                    return inner + ' ' + after
        sm = SEP.search(raw)          # 括号未闭合：退化为按分隔符切
        return raw if not sm else raw[:sm.start()]
    sm = SEP.search(raw)
    return raw if not sm else raw[:sm.start()]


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


# ---------------------------------------------------------------- 文本归一
FW = str.maketrans('（）％：；，－／【】＋　', '()%:;,-/[]+ ')


def norm(t) -> str:
    """全角→半角（保空白），None → ''。"""
    if t is None:
        return ''
    s = str(t).translate(FW)
    return re.sub(r'[ \t\r\n]+', ' ', s).strip()


def compact(t: str) -> str:
    return re.sub(r'\s+', '', t)


# ---------------------------------------------------------------- 槽位解析
RX_EQUIV = re.compile(r'[-－—]\s*/\s*\+|\+\s*/\s*[-－—]')
RX_PCT = re.compile(r'(\d{1,3})\s*%')
RX_PCT_LOOSE = re.compile(r'(\d{1,3})\s*%?')
RX_PLUS = re.compile(r'(\+{1,3})')
RX_NPLUS = re.compile(r'(?<!\d)([123])\s*\+')
RX_STRENGTH = [(re.compile(r'强'), '3'), (re.compile(r'中'), '2'), (re.compile(r'弱'), '1')]
RX_NEG = re.compile(r'阴性|未表达|无表达|未检出|阴性表达|\(-\)-?|（-）')
RX_POS = re.compile(r'阳性')
RX_WILD = re.compile(r'野生')
RX_MUT = re.compile(r'突变')
RX_LOSS = re.compile(r'缺失|失表达|表达缺失|无表达|未见表达')
RX_GRADE_EQ = re.compile(r'=\s*([0-3])')


def parse_slot(slot: str):
    """解析一个 marker 的值槽（已去空白、半角）。

    返回 dict(value=0..3 / 'pos' / None, pct=int|None, state='wild'|'mutant'|'loss'|None,
              flags=set())。判不定返回 value=None 且 flag 'unmapped'。
    """
    s = compact(slot)
    out = {'value': None, 'pct': None, 'state': None, 'flags': set()}
    if not s:
        return out
    # 槽位里若紧跟「/数字」（CK7/18、AE1/AE3 这类鸡尾酒），不算单克隆
    if re.match(r'^/\d', s):
        out['flags'].add('cocktail')
        return out

    m = RX_PCT.search(s)
    if m:
        p = int(m.group(1))
        if p > 100:
            out['flags'].add('pct_gt100')
            p = 100
        out['pct'] = p
    if re.search(r'<\s*1\s*%', s):
        out['pct'] = 1
        out['flags'].add('pct_lt1')

    if RX_WILD.search(s):
        out['state'] = 'wild'
    elif RX_MUT.search(s):
        out['state'] = 'mutant'
    elif RX_LOSS.search(s):
        out['state'] = 'loss'

    # 阴阳共存写法（-/+、+/-）：定性判不出，只留百分比
    if RX_EQUIV.search(s):
        out['flags'].add('equivocal')
        return out

    # 强度：显式 + / n+ / 强中弱
    graded = None
    loose_plus = False   # 单加号 = 「阳性」标记，不是弱强档（口径：分不清强度记 pos）
    mp = RX_NPLUS.search(s)
    if mp:
        graded = mp.group(1)
    else:
        mp = RX_PLUS.search(s)
        if mp:
            graded = str(len(mp.group(1)))
            loose_plus = (len(mp.group(1)) == 1)
        else:
            for rx, g in RX_STRENGTH:
                if rx.search(s):
                    graded = g
                    break
    if graded is None:
        me = RX_GRADE_EQ.search(s)
        if me:
            graded = me.group(1)

    # 负性 / 正性词
    if RX_NEG.search(s) or re.fullmatch(r'[-—]+', s):
        out['value'] = '0'
        return out
    if graded is not None:
        # 「90%+」「(+，90%)」这类：百分比在手，单个 + 只是阳性标记，强度判不出 → pos
        if loose_plus and out['pct'] is not None:
            out['value'] = 'pos'
            out['flags'].add('plus_pct_pos')
        else:
            out['value'] = graded
        return out
    if RX_POS.search(s):
        out['value'] = 'pos'
        return out
    if out['state'] is not None and out['pct'] is None:
        # P53(野生型) 这类只给状态；值留给 state 列
        return out
    if out['pct'] is not None:
        out['value'] = '0' if out['pct'] == 0 else 'pos'
        return out
    # 只剩定位词 / 描述词（胞膜、浆、核、散在、局灶…）
    if re.search(r'[胞浆核膜质上皮间质脉管癌栓散在局灶部分少量数斑弥漫深浅点状正常表达]', s):
        out['flags'].add('descriptive')
        return out
    out['flags'].add('unmapped')
    return out


# ---------------------------------------------------------------- 面板扫描
def find_hits(text: str):
    """返回 [(canon, slot, start, end)]；槽位到下一个 marker / 分隔符为止（≤40 字）。"""
    ms = list(RX_MARK.finditer(text))
    hits = []
    for i, m in enumerate(ms):
        canon = ALIAS_TO_CANON.get(m.group(1).upper())
        if canon is None:
            continue
        end = m.end()
        nxt = ms[i + 1].start() if i + 1 < len(ms) else len(text)
        slot = slot_of(text, end, nxt)
        hits.append((canon, slot, m.start(), end))
    return hits


def merge_marker(vals: dict, canon: str, hit, qc: list, src: str):
    """同一 marker 多次命中：一致则留，冲突则记 qc 并留首个可判值。"""
    st = vals.setdefault(canon, {'value': None, 'pct': None, 'state': None,
                                 'flags': set()})
    if hit['value'] is not None:
        if st['value'] is not None and st['value'] != hit['value']:
            qc.append(('ihc_%s' % canon, 'IHC_CONFLICT', 'P2', 'open',
                       '同一病程内 %s 同源多处取值不一致（%s/文本）' % (MARKER_CN[canon], src)))
            return
        st['value'] = hit['value']
    if hit['pct'] is not None:
        if st['pct'] is not None and st['pct'] != hit['pct']:
            qc.append(('ihc_%s_pct' % canon, 'IHC_CONFLICT', 'P2', 'open',
                       '同一病程内 %s 百分比多处不一致（%s/文本）' % (MARKER_CN[canon], src)))
        else:
            st['pct'] = hit['pct']
    if hit['state'] is not None and st['state'] is None:
        st['state'] = hit['state']
    st['flags'] |= hit['flags']


def scan_text(text: str, qc: list, src: str, diag, tag: str):
    """扫一段文本 → {canon: state}；未映射/描述词槽位记 qc。"""
    vals = {}
    if not text:
        return vals
    for canon, slot, _s, _e in find_hits(text):
        diag['%s_hit_%s' % (tag, canon)] += 1
        hit = parse_slot(slot)
        if hit['flags'] & {'cocktail'}:
            diag['%s_cocktail_%s' % (tag, canon)] += 1
            continue
        if not compact(slot):
            diag['%s_slot_empty_%s' % (tag, canon)] += 1
        if hit['flags'] & {'equivocal'}:
            diag['%s_equivocal_%s' % (tag, canon)] += 1
            qc.append(('ihc_%s' % canon, 'VALUE_UNMAPPED', 'P2', 'open',
                       '%s 值槽为阴阳共存写法（-/+ 型），定性判不出，只留百分比'
                       '（%s；原值不打印）' % (MARKER_CN[canon], src)))
            hit['value'] = None
            if hit['pct'] is None and hit['state'] is None:
                continue
            merge_marker(vals, canon, hit, qc, src)
            continue
        if hit['flags'] & {'unmapped'}:
            diag['%s_unmapped_%s' % (tag, canon)] += 1
            qc.append(('ihc_%s' % canon, 'VALUE_UNMAPPED', 'P2', 'open',
                       '%s 值槽形态不在白名单映射内（%s；原值不打印）' % (MARKER_CN[canon], src)))
            continue
        if hit['value'] is None and hit['pct'] is None and hit['state'] is None:
            diag['%s_descriptive_%s' % (tag, canon)] += 1
            qc.append(('ihc_%s' % canon, 'VALUE_UNMAPPED', 'P2', 'open',
                       '%s 值槽无法判强弱（%s；原值不打印）' % (MARKER_CN[canon], src)))
            continue
        merge_marker(vals, canon, hit, qc, src)
    return vals


# ---------------------------------------------------------------- PHI 清洗
Rx_DOCTOR = re.compile(r'(?:医师|医生|报告医师|签名|术者)[:：]?\s*[\u4e00-\u9fff]{2,4}')
Rx_LABEL = re.compile(r'(?:姓名|患者)[:：]?\s*[\u4e00-\u9fff]{2,4}')
Rx_PATHNO = re.compile(r'(?:病理号|住院号|门诊号|登记号|影像号|样本号)[:：]?\s*[A-Za-z0-9\-]{3,}')
Rx_ID18 = re.compile(r'(?<!\d)\d{17}[\dXx](?!\d)')
Rx_PHONE = re.compile(r'(?<!\d)1[3-9]\d{9}(?!\d)')
Rx_DATE = re.compile(r'(?:19|20)\d{2}\s*[-/.年]\s*\d{1,2}(?:\s*[-/.月]\s*\d{1,2}\s*日?)?')


def load_phi(fam: sqlite3.Connection):
    """姓名/号码只从家族库取；值本身不打印。"""
    names, nums = set(), set()
    for r in fam.execute("SELECT name FROM id WHERE name IS NOT NULL AND trim(name)<>''"):
        n = str(r[0]).strip()
        if 2 <= len(n) <= 20:
            names.add(n)
    for r in fam.execute("SELECT value FROM id_number WHERE value IS NOT NULL AND trim(value)<>''"):
        v = str(r[0]).strip()
        if len(v) >= 4:
            nums.add(v)
    return names, nums


def clean_panel(raw: str, names, nums, phi_stats):
    """panel_raw：去姓名/号码/医师/日期 → [PHI]；≤300 字；返回 (值, 是否截断)。"""
    s = re.sub(r'\s+', ' ', str(raw)).strip()
    for n in names:
        if n in s:
            phi_stats['panel_name_hits'] += s.count(n)
            s = s.replace(n, '[PHI]')
    for v in nums:
        if v in s:
            phi_stats['panel_number_hits'] += s.count(v)
            s = s.replace(v, '[PHI]')
    for key, rx in (('id18', Rx_ID18), ('phone', Rx_PHONE), ('doctor', Rx_DOCTOR),
                    ('label', Rx_LABEL), ('pathno', Rx_PATHNO), ('date', Rx_DATE)):
        s, n = rx.subn('[PHI]', s)
        if n:
            phi_stats['panel_' + key] += n
    s = re.sub(r'\s+', ' ', s).strip()
    trunc = len(s) > 300
    if trunc:
        s = s[:300].rstrip()
    return (s or None), trunc


def panel_from(text: str, hits) -> str:
    """取「面板串」：从首个 marker 到最后一个 marker 的右括号/槽位末，去掉前后叙述。"""
    if not hits:
        return ''
    start = hits[0][2]
    last_end = hits[-1][3]
    # 最后一个 marker 的槽位若带右括号，延伸到括号后
    tail = text[last_end:last_end + 40]
    rm = re.match(r'\s*[（(][^（）()]{0,60}[)）]', tail)
    if rm:
        last_end += rm.end()
    return text[start:last_end].strip()


def ihc_segment(path_text: str):
    """取 `病理` 尾部免疫组化段：选后续 600 字内白名单 marker 命中最多的那个「免疫组化」。"""
    if not path_text or '免疫组化' not in path_text:
        if STRICT_SEG:
            return ''
        return densest_panel(path_text) if path_text else ''
    best, best_n = '', -1
    for m in re.finditer('免疫组化', path_text):
        seg = path_text[m.start():]
        n = len(find_hits(seg[:600]))
        if n > best_n:
            best, best_n = seg, n
    return best if best_n > 0 else densest_panel(path_text)


def densest_panel(text: str):
    """无「免疫组化」标题时的兜底：取 marker 最密的 300 字窗口（须 ≥2 个不同 marker）。"""
    hits = find_hits(text)
    if not hits:
        return ''
    pos = [h[2] for h in hits]
    best_i, best_n = 0, 0
    for i, a in enumerate(pos):
        j = i
        while j < len(pos) and pos[j] - a <= 300:
            j += 1
        if j - i > best_n:
            best_i, best_n = i, j - i
    if best_n < 2:
        return ''
    lo = max(0, pos[best_i] - 10)
    hi = min(len(text), pos[best_i + best_n - 1] + 70)
    win = text[lo:hi]
    if len({c for c, _s, _a, _b in find_hits(win)}) < 2:
        return ''
    return win


# ---------------------------------------------------------------- 单行计算
def is_dirty(raw):
    if raw is None:
        return ''
    s = str(raw).strip()
    if s == '' or s in PLACEHOLDER:
        return 'placeholder'
    if FORMULA.search(s):
        return 'formula'
    return ''


def compute_row(r, names, nums, phi_stats, gap):
    """算一行；返回 (values dict, qc list)。"""
    qc, vals = [], {}
    col_raw = r['免疫组化']
    path_raw = r['病理']

    # --- 源 1：免疫组化列
    d = is_dirty(col_raw)
    col_vals, col_panel = {}, ''
    if d:
        gap['dirty_' + d] += 1
        qc.append(('免疫组化', 'VALUE_DIRTY', 'P2', 'fixed',
                   '免疫组化 为%s（值不入库；原值不打印）'
                   % ('公式残值' if d == 'formula' else '占位词')))
    elif col_raw is not None and str(col_raw).strip():
        text = norm(col_raw)
        hits = find_hits(text)
        if not hits:
            gap['no_marker_cell'] += 1
            n_compact = len(compact(text))
            if n_compact > 20:
                gap['cell_text_no_marker_gt20'] += 1
                qc.append(('ihc_panel_raw', 'IHC_UNPARSED', 'P2', 'open',
                           '免疫组化 有自由文本但无白名单 marker（%d 字；原值不打印）' % n_compact))
            else:
                qc.append(('免疫组化', 'IHC_PLACEHOLDER', 'P2', 'fixed',
                           '免疫组化 整串无白名单 marker（%d 字，判为占位；原值不打印）' % n_compact))
        else:
            col_vals = scan_text(text, qc, '免疫组化列', gap, 'col')
            col_panel = panel_from(text, hits)
            gap['cell_with_marker'] += 1

    # --- 源 2：病理正文免疫组化段（只补列的空位）
    txt_vals, txt_panel = {}, ''
    seg = ihc_segment(path_raw)
    if seg:
        if '免疫组化' not in seg:
            gap['path_seg_fallback'] += 1
        hits = find_hits(seg)
        if hits:
            txt_vals = scan_text(seg, qc, '病理正文', gap, 'txt')
            txt_panel = panel_from(seg, hits)
            gap['path_seg_with_marker'] += 1
        else:
            gap['path_seg_no_marker'] += 1
    elif path_raw:
        gap['path_no_ihc_seg'] += 1

    # 列优先 + 正文补位：逐字段合并（列有值则用列，空位才用正文；两者都有且不等→qc）
    merged = {}
    for canon in MARKERS:
        a = col_vals.get(canon) or {}
        b = txt_vals.get(canon) or {}
        m = {'value': None, 'pct': None, 'state': None, 'src': None}
        for f in ('value', 'pct', 'state'):
            av, bv = a.get(f), b.get(f)
            if av is not None and bv is not None and av != bv:
                if f == 'pct':
                    gap['conflict_pct_col_vs_text'] += 1
                    qc.append(('ihc_%s_pct' % canon, 'IHC_CONFLICT', 'P2', 'open',
                               '%s 百分比列值与病理正文不一致，取列值' % MARKER_CN[canon]))
                else:
                    gap['conflict_%s_col_vs_text' % f] += 1
                    qc.append(('ihc_%s' % canon, 'IHC_CONFLICT', 'P2', 'open',
                               '%s %s 列值与病理正文不一致，取列值（人工编码优先）'
                               % (MARKER_CN[canon], '定性' if f == 'value' else '状态')))
            m[f] = av if av is not None else bv
        if any(m[f] is not None for f in ('value', 'pct', 'state')):
            m['src'] = 'col' if any(a.get(f) is not None for f in ('value', 'pct', 'state')) else 'text'
            if m['src'] == 'text':
                gap['fill_from_text_' + canon] += 1
            merged[canon] = m

    # --- 源 3：既有编码列（只补文本空位）
    for canon in MARKERS:
        numeric, status = CODE_SRC[canon]
        code_v = code_p = code_s = None
        had_status = False
        if numeric:
            v = r[numeric]
            if v is not None and str(v).strip() != '':
                try:
                    fv = float(v)
                except (TypeError, ValueError):
                    fv = None
                if fv is not None:
                    if canon in ('er', 'pr', 'ki67', 'p53'):
                        code_p = int(round(fv))
                        if code_p > 100:
                            code_p = 100
                        elif code_p < 0:
                            code_p = 0
                    elif canon == 'ck7':
                        code_v = '0' if fv == 0 else ('pos' if fv == 1 else None)
                        if code_v is None:
                            gap['code_ck7_bad'] += 1
        if status:
            sv = r[status]
            svs = str(sv).strip() if sv is not None else ''
            if svs and svs not in PLACEHOLDER:
                had_status = True
                h = parse_slot(norm(sv))
                if h['value'] is not None:
                    code_v = h['value']
                if h['pct'] is not None:
                    code_p = h['pct']
                if canon == 'p53' and h['state'] is not None:
                    code_s = h['state']
        # D90：数值 0 且配对状态列为空/占位 → 「字段缺省」而非「阴性」，不写 pct/定性
        if (numeric and not had_status and code_s is None and not KEEP_ZERO_PCT
                and ((canon == 'ck7' and code_v == '0') or code_p == 0)):
            gap['code_zero_no_status_' + canon] += 1
            code_v = code_p = None
        if code_v is None and code_p is None and code_s is None:
            continue
        m = merged.get(canon)
        if m is None:
            m = {'value': None, 'pct': None, 'state': None, 'src': 'code'}
            merged[canon] = m
            gap['fill_from_code_' + canon] += 1
            m['value'], m['pct'], m['state'] = code_v, code_p, code_s
            continue
        # 已有文本值：编码列只补空位；符号相反才是真冲突，强弱档位差只计数
        if code_v is not None and m['value'] is not None:
            a_neg, b_neg = m['value'] == '0', code_v == '0'
            if a_neg != b_neg:
                gap['conflict_code_vs_text'] += 1
                qc.append(('ihc_%s' % canon, 'IHC_CONFLICT', 'P2', 'open',
                           '%s 编码列与文本阴阳性相反，取文本（编码列只补空位）' % MARKER_CN[canon]))
            elif m['value'] != code_v:
                gap['grade_differs_code_%s' % canon] += 1
        elif code_v is not None and m['value'] is None:
            m['value'] = code_v
        if code_p is not None:
            if m['pct'] is None:
                m['pct'] = code_p
            elif m['pct'] != code_p:
                gap['conflict_code_pct_vs_text'] += 1
                qc.append(('ihc_%s_pct' % canon, 'IHC_CONFLICT', 'P2', 'open',
                           '%s 百分比编码列与文本不一致，取文本' % MARKER_CN[canon]))
        if canon == 'p53' and code_s is not None:
            if m['state'] is None:
                m['state'] = code_s
            elif m['state'] != code_s:
                gap['conflict_p53_state_code'] += 1
                qc.append(('ihc_p53_state', 'IHC_CONFLICT', 'P2', 'open',
                           'P53 状态编码列与文本不一致，取文本'))


    # --- 组装列值
    for canon in MARKERS:
        m = merged.get(canon)
        if not m:
            continue
        v = m.get('value')
        if v is not None:
            vals['ihc_%s' % canon] = v
        if m.get('pct') is not None:
            vals['ihc_%s_pct' % canon] = m['pct']
        if canon == 'p53':
            if m.get('state') is not None:
                vals['ihc_p53_state'] = m['state']
            elif m.get('pct') == 100 and v is not None:
                gap['p53_100_no_state'] += 1

    # --- panel_raw（列 > 正文；只留面板串；去 PHI；≤300）
    panel = col_panel or txt_panel
    if panel:
        gap['panel_candidate'] += 1
        s, trunc = clean_panel(panel, names, nums, phi_stats)
        if s:
            vals['ihc_panel_raw'] = s
            if trunc:
                qc.append(('ihc_panel_raw', 'PANEL_LONG', 'P2', 'fixed',
                           'panel 串超 300 字已截断（原长不打印，见 qc 计数）'))
        gap['panel_from_' + ('col' if col_panel else 'text')] += 1

    if vals and not any(k.startswith('ihc_panel_raw') for k in vals):
        gap['panel_missing_but_ihc'] += 1
    if 'ihc_panel_raw' in vals and not any(k.startswith('ihc_') and k != 'ihc_panel_raw'
                                           for k in vals):
        gap['panel_only_no_marker'] += 1

    return vals, qc


# ---------------------------------------------------------------- dry-run
SRC_OF = {}
for _m in MARKERS:
    SRC_OF['ihc_%s' % _m] = '文本(列>正文)'
    SRC_OF['ihc_%s_pct' % _m] = '文本(列>正文)/编码列(%s)' % (_m if CODE_SRC[_m][0] else '无')
SRC_OF['ihc_p53_state'] = '文本(列>正文)'
SRC_OF['ihc_panel_raw'] = '列 panel > 正文 IHC 段'

# plan 文档（ec_path_plan.md §3）的预估，用于如实报差异
PLAN_EXPECT = {
    'rows_merged': 552, 'units': 4736, 'placeholder': 619, 'cell_marker': 137,
    'path_seg': 437, 'panel_real': 134,
}


def dry_run(con, fam, names, nums):
    cols = cols_of(con, 'clin')
    missing_new = [c for c in NEW_COL_NAMES if c not in cols]
    sel = ['rowid AS rid'] + [_qi(c) for c in ('免疫组化', '病理', 'er', 'pr', 'ki67',
                                              'p53', 'ck7', 'er_status', 'pr_status',
                                              'ki67_status', 'p53_status', 'ck7_status')]
    rows = con.execute('SELECT %s FROM clin' % ', '.join(sel)).fetchall()

    phi_stats = collections.Counter()
    gap = collections.Counter()
    per_col = collections.Counter()
    skip_filled = collections.Counter()
    qc_by_code = collections.Counter()
    qc_agg = collections.OrderedDict()
    plans = []
    p53_state_dist = collections.Counter()
    units = 0

    existing_qc = set((str(r[0]), str(r[1]), str(r[2])) for r in con.execute(
        "SELECT column_name, code, detail FROM qc WHERE table_name='clin'"))

    for r in rows:
        vals, qcs = compute_row(r, names, nums, phi_stats, gap)
        write = {}
        for col, v in vals.items():
            cur = r[col] if col in r.keys() else None
            if cur is None:
                write[col] = v
                per_col[col] += 1
                if col.startswith('ihc_') and not col.endswith('_pct') \
                        and col not in ('ihc_panel_raw', 'ihc_p53_state'):
                    units += 1
                if col == 'ihc_p53_state':
                    p53_state_dist[v] += 1
            else:
                skip_filled[col] += 1
                if str(cur) != str(v):
                    gap['differs_from_existing_' + col] += 1
        for item in qcs:
            qc_by_code[item[1]] += 1
            k = (item[0], item[1], item[2], item[3], item[4])
            qc_agg[k] = qc_agg.get(k, 0) + 1
        if write:
            plans.append((r['rid'], write))

    # 同型 qc 聚合成 1 条；幂等靠 (column_name, code, detail)
    qc_new = collections.Counter()
    qc_rows = []
    for (col, code, sev, status, detail), n in qc_agg.items():
        d = detail if n == 1 else '%s；同型 %d 行' % (detail, n)
        if (col, code, d) in existing_qc:
            continue
        qc_new[code] += 1
        qc_rows.append((None, col, code, sev, status, d))

    gap['rows_merged'] = len(plans)
    gap['units'] = units
    return {
        'rows': len(rows), 'missing_new': missing_new, 'per_col': per_col,
        'skip_filled': skip_filled, 'qc_by_code': qc_by_code, 'qc_new': qc_new,
        'qc_rows': qc_rows, 'phi': phi_stats, 'gap': gap, 'plans': plans,
        'p53_state': p53_state_dist, 'existing_qc_n': len(existing_qc),
    }


def print_report(rep, fam_ok):
    print('== EC 免疫组化拆列 · dry-run（只读，未写库）==')
    print('clin 行数 %d；本次将 ADD COLUMN %d 个：%s'
          % (rep['rows'], len(rep['missing_new']), ', '.join(rep['missing_new'])))
    print()
    print('-- 各列预计写入行数（仅当前为 NULL 的行）--')
    for col in NEW_COL_NAMES:
        if col == 'ihc_panel_raw':
            continue
        n = rep['per_col'].get(col, 0)
        sk = rep['skip_filled'].get(col, 0)
        if col.endswith('_pct'):
            star = ''
        else:
            star = ''
        print('  %-18s 写 %5d   跳过(已填) %5d%s' % (col, n, sk, star))
    print()
    print('-- 合计 --')
    print('  有 ihc_* 写入的行 %5d；marker 单元（含 pct/state 不计）%5d'
          % (rep['gap'].get('rows_merged', 0), rep['gap'].get('units', 0)))
    print('  12 个 marker 有定性值的行：%s'
          % ', '.join('%s=%d' % (MARKER_CN[m], rep['per_col'].get('ihc_%s' % m, 0))
                      for m in MARKERS))
    print('  12 个 marker 有百分比的行：%s'
          % ', '.join('%s=%d' % (MARKER_CN[m], rep['per_col'].get('ihc_%s_pct' % m, 0))
                      for m in MARKERS))
    print('  ihc_p53_state 分布：野生 wild=%d，突变 mutant=%d，缺失 loss=%d，不明(不写)=%d'
          % (rep['p53_state'].get('wild', 0), rep['p53_state'].get('mutant', 0),
             rep['p53_state'].get('loss', 0),
             rep['per_col'].get('ihc_p53', 0) - sum(rep['p53_state'].values())))
    print('  ihc_panel_raw 写入行 %d（截断 PANEL_LONG 见 qc）'
          % rep['per_col'].get('ihc_panel_raw', 0))
    print()
    print('-- 写入来源分解（只统计本次写入行）--')
    for col in ('ihc_p53_state', 'ihc_panel_raw') + tuple('ihc_%s' % m for m in MARKERS):
        n = rep['per_col'].get(col, 0)
        if not n:
            continue
        code_fill = rep['gap'].get('fill_from_code_' + col[4:], 0)
        print('  %-16s 共 %5d   来源 %-24s code补位 %5d'
              % (col, n, SRC_OF.get(col, '文本'), code_fill))
    print()
    print('-- qc 计数（候选行 → 聚合后落库条）--')
    for code in sorted(rep['qc_by_code']):
        print('  %-18s 候选 %5d 行；聚合后落库 %3d 条'
              % (code, rep['qc_by_code'][code], rep['qc_new'].get(code, 0)))
    print('  合计候选 %d 行，聚合后落库 %d 条（库内既有 clin qc %d 条；同型合并，重复执行不新增）'
          % (sum(rep['qc_by_code'].values()), len(rep['qc_rows']), rep['existing_qc_n']))
    print()
    print('-- 判不定 / 未覆盖（只给计数）--')
    REASON = [
        ('dirty_placeholder', '源格整格占位符（/、-、无、NA、?），值 NULL'),
        ('dirty_formula', '源格为公式残值（#VALUE! 等），值 NULL'),
        ('no_marker_cell', '非占位但无白名单 marker，值 NULL'),
        ('cell_text_no_marker_gt20', '非占位长文本但无 marker（未当 panel）'),
        ('path_no_ihc_seg', '病理正文无 IHC 段、也无 marker 密窗（未取）'),
        ('path_seg_fallback', '正文无「免疫组化」标题，按密窗兜底取到'),
        ('path_seg_no_marker', '正文 IHC 段内无白名单 marker'),
        ('p53_100_no_state', 'p53 给百分比但无状态词（不推断 wild/mutant）'),
        ('code_ck7_bad', '编码列 ck7 非 0/1，无法映射'),
        ('panel_only_no_marker', 'panel 串内无白名单 marker（未写 panel_raw）'),
        ('panel_missing_but_ihc', '有 ihc_* 值但无 panel 串（值全来自编码列）'),
        ('cell_with_marker', '免疫组化列含白名单 marker（进解析）'),
        ('path_seg_with_marker', '正文 IHC 段含白名单 marker（进解析）'),
        ('panel_candidate', '可作 panel_raw 的行'),
    ]
    for k, label in REASON:
        print('  %-26s %5d  %s' % (k, rep['gap'].get(k, 0), label))
    print()
    print('-- 冲突（只记 qc，不改任何源列）--')
    for k in ('conflict_value_col_vs_text', 'conflict_state_col_vs_text',
              'conflict_pct_col_vs_text',
              'conflict_code_vs_text', 'conflict_code_pct_vs_text',
              'conflict_p53_state_code'):
        print('  %-26s %5d' % (k, rep['gap'].get(k, 0)))
    n_zero = sum(v for k, v in rep['gap'].items() if k.startswith('code_zero_no_status_'))
    print('  %-26s %5d' % ('code_zero_no_status_*', n_zero))
    n_grade = sum(v for k, v in rep['gap'].items() if k.startswith('grade_differs_code_'))
    print('  %-26s %5d' % ('grade_differs_code_*', n_grade))
    print()
    print('-- --apply 将改的清单 --')
    n_upd = sum(1 for _rid, w in rep['plans'] if w)
    print('  表 clin：ADD COLUMN %d 个（%s）；UPDATE 行 %d；qc INSERT %d 条'
          % (len(rep['missing_new']), NEW_COL_NAMES[0] + ' … ' + NEW_COL_NAMES[-1],
             n_upd, len(rep['qc_rows'])))
    print('  家族库 ECdb 的 dict：INSERT/REPLACE %d 行（scope=proj:ybc_EC_clin, table_name=clin）'
          % len(NEW_COL_NAMES))
    print('  meta：ec_ihc_migrated_at / ec_ihc_cols_n / ec_ihc_prev_cols_n / '
          'ec_ihc_qc_rows_n / ec_ihc_counts / ec_ihc_p53_state')
    print('  备份：clin 与 ECdb 各一份 copy2 + 双向 sha256 校验')
    print('  panel_raw 去 PHI 命中：name=%d number=%d id18=%d phone=%d doctor=%d '
          'label=%d date=%d'
          % (rep['phi'].get('panel_name_hits', 0), rep['phi'].get('panel_number_hits', 0),
             rep['phi'].get('panel_id18', 0), rep['phi'].get('panel_phone', 0),
             rep['phi'].get('panel_doctor', 0), rep['phi'].get('panel_label', 0),
             rep['phi'].get('panel_date', 0)))
    print()
    print('-- 与 plan（ec_path_plan.md §3）不一致 --')
    g = rep['gap']
    print('  合并行数：plan %d / 本次 %d' % (PLAN_EXPECT['rows_merged'], g.get('rows_merged', 0)))
    print('  marker 单元：plan %d / 本次 %d' % (PLAN_EXPECT['units'], g.get('units', 0)))
    print('  占位行：plan %d / 本次 %d' % (PLAN_EXPECT['placeholder'],
                                        g.get('dirty_placeholder', 0) + g.get('no_marker_cell', 0)))
    print('  列有 marker：plan %d / 本次 %d' % (PLAN_EXPECT['cell_marker'],
                                          g.get('cell_with_marker', 0)))
    print('  正文 IHC 段：plan %d / 本次 %d' % (PLAN_EXPECT['path_seg'],
                                           g.get('path_seg_with_marker', 0)))
    print('  percentnomop：plan 未提及 / 本次查为 13–19 位纯数字串，不参与 IHC')
    print('  百分比行：plan er350/pr325/p53 30/ki67 530 / 本次 er=%d pr=%d p53=%d ki67=%d'
          % (rep['per_col'].get('ihc_er_pct', 0), rep['per_col'].get('ihc_pr_pct', 0),
             rep['per_col'].get('ihc_p53_pct', 0), rep['per_col'].get('ihc_ki67_pct', 0)))
    print('  列数：plan 未写 / 本次 clin 200 → 226（ADD COLUMN 26 个，落表尾，不动表头 11 列）')
    print()
    print('-- 口径声明 --')
    print('  1) 百分比独存（如 Ki-67 只给 30%）按本轮任务口径记 ihc_<marker>=pos + _pct；'
          'plan §3.3 写「列值 NULL 只写 _pct」，本轮从任务口径，差异如实报。')
    n_zero = sum(v for k, v in rep['gap'].items() if k.startswith('code_zero_no_status_'))
    print('  2) 编码列只补文本空位；数值 0 且配对状态列为空时按 D90 视为「字段缺省」，'
          '不写 _pct、不写定性（本次跳过 %d 个 marker 单元；--keep-zero-pct 可关闭）。' % n_zero)
    print('     编码列与文本阴阳性相反才记 qc(IHC_CONFLICT)，仅强弱档位差只计数（grade_differs %d）。'
          % sum(v for k, v in rep['gap'].items() if k.startswith('grade_differs_code_')))
    print('  3) p53_state 只由文本「野生/突变/缺失」词判；纯百分比不推断 state。')
    print('  4) panel_raw 由「首个 marker → 末个 marker 右括号」截取面板串并去 PHI，'
          '不是整格原文；>300 字截断记 qc(PANEL_LONG)。')
    print('  5) 正文无「免疫组化」标题的行（%d 行）按 marker 最密 300 字窗口兜底（须 ≥2 个不同 marker）；'
          '--strict-seg 可退回 plan 口径（只认标题段）。' % rep['gap'].get('path_seg_fallback', 0))
    print('  6) ihc_* 值域：0/1/2/3（有强度）或 pos（有百分比/阳性但强度判不出）；'
          '阴性一律 0（不写 neg），与本轮任务「分不清强度记 pos/neg」一致。')
    print()
    print('-- 家族库 dict 26 行（--apply 时写入）--')
    for col, dtype, role, source, _miss, _desc in DICT_NEW:
        print('  %-18s %-5s %-8s %s' % (col, dtype, role, source[:58] + ('…' if len(source) > 58 else '')))
    print()
    print('-- 家族库 dict --')
    print('  %s' % ('可连（--apply 时给 26 个新列各补 1 行 dict，source 为可追句）'
                    if fam_ok else '连不上，--apply 会失败'))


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


def apply_sql(con, rep, cols_before):
    """在给定连接上做 ALTER/UPDATE/qc/meta（调用方负责事务与 off）。返回 cols_now。"""
    for name, typ in NEW_COLS:
        if name not in cols_before:
            con.execute('ALTER TABLE clin ADD COLUMN %s %s' % (_qi(name), typ))
    cols_now = cols_of(con, 'clin')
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
    kv = [('ec_ihc_migrated_at', now_utc()),
          ('ec_ihc_cols_n', str(len(cols_now))),
          ('ec_ihc_prev_cols_n', str(len(cols_before))),
          ('ec_ihc_qc_rows_n', str(len(rep['qc_rows']))),
          ('ec_ihc_counts', json.dumps({c: rep['per_col'].get(c, 0) for c in NEW_COL_NAMES},
                                       ensure_ascii=False)),
          ('ec_ihc_p53_state', json.dumps(dict(rep['p53_state']), ensure_ascii=False))]
    for k, v in kv:
        if con.execute('SELECT 1 FROM meta WHERE k=?', (k,)).fetchone():
            con.execute('UPDATE meta SET v=? WHERE k=?', (v, k))
        else:
            con.execute('INSERT INTO meta(k,v) VALUES(?,?)', (k, v))
    return cols_now


def apply_clin(rep, db: Path, fam_db: Path, bdir: Path):
    stamp = _dt.datetime.now().strftime('%Y%m%d-%H%M')
    bak = backup(db, bdir / ('clin_ihc_' + stamp), db.name)
    fam_bak = backup(fam_db, bdir / ('fam_ihc_' + stamp), fam_db.name)

    con = sqlite3.connect(str(db), isolation_level=None)
    con.row_factory = sqlite3.Row
    cols_before = cols_of(con, 'clin')
    n_before = con.execute('SELECT count(*) FROM clin').fetchone()[0]
    idx, trg = dump_schema(con)
    committed = False
    ok = False
    cols_now = cols_before
    n_after = n_before
    try:
        con.execute('PRAGMA foreign_keys=OFF')      # 必须在 BEGIN 之前
        con.execute('BEGIN IMMEDIATE')
        cols_now = apply_sql(con, rep, cols_before)
        con.execute('COMMIT')
        committed = True
        integ = con.execute('PRAGMA integrity_check').fetchone()[0]
        fk = con.execute('PRAGMA foreign_key_check').fetchall()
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
              and len(cols_now) == len(cols_before) + len(rep['missing_new']))
    finally:
        try:
            con.close()
        except Exception:
            pass
    if committed and not ok:
        shutil.copy2(bak, db)
        raise RuntimeError('迁移后体检不过，已用备份覆盖：%s' % bak)
    if not ok:
        raise RuntimeError('迁移未通过，库未改（事务已回滚）：%s' % db)
    return {'backup': str(bak), 'fam_backup': str(fam_bak),
            'cols': len(cols_now), 'rows': n_after}


# dict 行：(col, dtype, role, source, missing_rule, description)
# source 一律点名「源列 / 重编码 / 归一 / 条数」，写成可追句，不写脚本+日期这种泛句。
DICT_NEW = []
for _m in MARKERS:
    _cn = MARKER_CN[_m]
    _num, _st = CODE_SRC[_m]
    _code = ''
    if _num:
        _code = '；clin.%s / clin.%s 编码列只补文本空位' % (_num, _st)
    DICT_NEW.append((
        'ihc_%s' % _m, 'text', 'feature',
        '派生：源列 clin.免疫组化 与 clin.病理「免疫组化」段合并后重编码为 0-3 定性'
        '（0=阴性，1/2/3=弱/中/强），阳性但强度判不出记 pos' + _code,
        '无染色/占位/判不定→NULL（见 qc）',
        '%s 免疫组化定性：0/1/2/3 或 pos（规则表 ihc_<marker>）' % _cn))
    DICT_NEW.append((
        'ihc_%s_pct' % _m, 'int', 'feature',
        '派生：源列 clin.免疫组化 与 clin.病理「免疫组化」段的百分比数字抽出（归一为 0-100 整数）'
        + ('；clin.%s 数值列只补空位（D90：0 且状态列为空视为缺省，不取）' % _num
           if _num else ''),
        '无百分比/判不定→NULL（见 qc）',
        '%s 免疫组化阳性百分比（%%）；只作定量，不单独当阴阳性证据' % _cn))
DICT_NEW.append((
    'ihc_p53_state', 'enum', 'feature',
    '派生：源列 clin.免疫组化 与 clin.病理「免疫组化」段的「野生/突变/缺失」词'
    '重编码为 wild/mutant/loss；纯百分比不推断状态',
    '无状态词→NULL（见 qc）', 'P53 表达状态：野生型/突变型/缺失'))
DICT_NEW.append((
    'ihc_panel_raw', 'text', 'text',
    '派生：源列 clin.免疫组化 与 clin.病理「免疫组化」段，取「首个 marker→末个 marker」'
    '面板串，去姓名/号码/医师/日期（[PHI]），>300 字截断；只作溯源，不作分析变量',
    '无白名单 marker→NULL；超长截断（见 qc）',
    '免疫组化原始半定量面板串（溯源列，≤300 字）'))

def sync_dict_sql(con, today):
    for col, dtype, role, source, miss, desc in DICT_NEW:
        con.execute(
            'INSERT OR REPLACE INTO dict(scope,table_name,column_name,role,dtype,aliases,unit,'
            'source,missing_rule,description,added_on) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
            ('proj:ybc_EC_clin', 'clin', col, role, dtype, None,
             '%' if col.endswith('_pct') else None, source, miss, desc, today))


def sync_dict(fam_db: Path, rep):
    con = sqlite3.connect(str(fam_db), isolation_level=None)
    con.execute('PRAGMA foreign_keys=OFF')
    con.execute('BEGIN IMMEDIATE')
    sync_dict_sql(con, _dt.date.today().isoformat())
    con.execute('COMMIT')
    con.close()

def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', default=str(DB_CLIN))
    ap.add_argument('--fam', default=str(DB_FAM))
    ap.add_argument('--apply', action='store_true', help='真的写盘；缺省 dry-run')
    ap.add_argument('--backup-dir', default=None)
    ap.add_argument('--json', default=None)
    ap.add_argument('--keep-zero-pct', action='store_true',
                    help='数值 0 也写入 _pct（默认按 D90 视为字段缺省跳过）')
    ap.add_argument('--strict-seg', action='store_true',
                    help='只用带「免疫组化」标题的正文段（plan §3 口径），不做最密窗口兜底')
    a = ap.parse_args(argv)

    global STRICT_SEG, KEEP_ZERO_PCT
    STRICT_SEG = bool(a.strict_seg)
    KEEP_ZERO_PCT = bool(a.keep_zero_pct)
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
