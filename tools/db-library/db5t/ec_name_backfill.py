"""EC 家族库 `id.name` → `id.name_pinyin` 回填 + 患者映射草案 CSV（缺省 dry-run）。

口径（workspace-layout.md「身份表与病理段」+ 主人 2026-11-27 追加）
- 只填空值：`name_pinyin IS NULL OR trim(name_pinyin)=''` 且 `name` 有值；已有拼音一律不动。
- 中文名：姓在前名在后，逐字大写拼音、单空格分隔（`lazy_pinyin` + `Style.NORMAL` → upper）。
- `1-CAO-YAN` 类「序号-姓名」串：序号进 `patient_id`（仅当该列空），拼音进 `name_pinyin`。
- 非中文形态不猜：留空 + 计数（`hold_other`）。
- `subject_label` 是兼容列：一个字节都不动（写前写后摘要比对）。
- `id_status` 本轮不动；`identity_state` 按追加口径：`id_status='keyed_partial'`（508）
  与「有 name」（178）共 686 行在 `--apply` 时置 `resolved`（交集 0），其余 963 行保持
  `unresolved`；库级 `meta.identity_state` 不动。改动来源与时间写 `source` / `updated_on`。
- 草案 CSV 只放分类与布尔，不放姓名 / 拼音 / 号码原值。

安全
- 缺省 dry-run：`mode=ro` 只读，输出只有计数与分类，不打印任何原值。
- `--apply` 才写库：先 `shutil.copy2` 备份 + sha256 校验，`PRAGMA foreign_keys=OFF` 在
  `BEGIN IMMEDIATE` 之前，落盘后 integrity_check / foreign_key_check / 逐列摘要比对。
- dry-run 阶段 CSV 只写 `{DEL}\\_work\\` 预览；`--apply` 成功后才写 `_PHI`。

用法
  python -B ec_name_backfill.py                       # dry-run（默认）
  python -B ec_name_backfill.py --selftest            # 合成样例自测（不碰库）
  python -B ec_name_backfill.py --strip-dirty-tail    # 去尾随标点后再转写（默认挂起）
  python -B ec_name_backfill.py --apply --backup-dir <dir>
"""
import argparse
import csv
import hashlib
import re
import shutil
import sqlite3
import sys
from collections import Counter
from datetime import datetime
import os
from pathlib import Path

DB_DEFAULT = os.environ.get('DB5T_EC_FAM') or r'D:\MyProjects\_DataBase\EC\_PHI\ECdb'
WORK = Path(os.environ.get('DB5T_BATCH') or r'D:\MyProjects\.Del\_by-function\db5t-pilot-20261124') / '_work'
REPORT_DEFAULT = WORK / 'ec_name_dryrun_out.txt'
CSV_PREVIEW = WORK / 'EC_patient_map_draft.csv'
# `_PHI\` 目录按规定只放 `<family>db` / `<family>db_6t` / 目录说明（S25），草案 CSV 无 PHI 原值，落 `_work\`。
CSV_PHI = CSV_PREVIEW

CJK = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]')
PURE_CJK = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+')
LATIN_NAME = re.compile(r'[A-Za-z]+(?: +[A-Za-z]+)*')
DIGITS = re.compile(r'\d+')
PINYIN_OK = re.compile(r'[A-Z]+(?: [A-Z]+)*')
SEQ = re.compile(r'^\s*(\d{1,8})\s*[-_]\s*(\S.*)$')
TAIL_PUNCT = ' \t\r\n-－—_·．.,，、;；:：/／'

# 首字多音、pypinyin 默认读音常与姓氏习惯不符的候选（只报数，不改值；口径已定用默认）
POLY_SURNAME = set('单解曾查区仇朴乐尉翟缪秘句员种覃盖长折黑繁祭过华任燕纪召相重')

CSV_HEADER = ['family_uid', 'has_name', 'name_kind', 'pinyin_ready', 'label_kind',
              'name_matches_label', 'planned_action', 'note']


def sha256(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for b in iter(lambda: fh.read(chunk), b''):
            h.update(b)
    return h.hexdigest()


def col_digest(con, col):
    """按 family_uid 排序对一列取值求摘要（仅前后比对，不落原值）。"""
    h = hashlib.sha256()
    for uid, v in con.execute(f'SELECT family_uid, {col} FROM id ORDER BY family_uid'):
        h.update(repr((uid, v)).encode('utf-8'))
    return h.hexdigest()


def label_kind(s):
    """subject_label 分类（只读；不据它写任何列）。"""
    if not s or not s.strip():
        return '空'
    t = s.strip()
    if LATIN_NAME.fullmatch(t):
        return '拼音'
    if DIGITS.fullmatch(t):
        return '纯数字'
    if re.search(r'[A-Za-z]', t) and re.search(r'\d', t):
        return '混装'
    return '其他'


def clean_name(s):
    """去首尾空白与尾随连接符；返回 (cleaned, dirty)。"""
    raw = s or ''
    t = raw.strip().strip(TAIL_PUNCT)
    return t, (t != raw.strip())


def to_pinyin(s):
    """纯中文 → 大写、单空格分隔；任何非字母音节返回 None（不猜）。"""
    from pypinyin import lazy_pinyin, Style
    out = []
    for p in lazy_pinyin(s, style=Style.NORMAL, errors=lambda x: ['']):
        p = (p or '').strip()
        if not p:
            return None
        for tok in p.split():
            if not re.fullmatch(r'[A-Za-z]+', tok):
                return None
            out.append(tok.upper())
    return ' '.join(out) if out else None


def normalize_latin(s):
    toks = [w for w in re.split(r'[\s\-_]+', (s or '').strip()) if w]
    if not toks or not all(re.fullmatch(r'[A-Za-z]+', w) for w in toks):
        return None
    return ' '.join(w.upper() for w in toks)


def plan_row(uid, name, name_pinyin, label, id_status, identity_state, source, patient_id, strip_tail):
    """返回 (CSV 行, 内部计划)。内部计划含待写值，绝不打印。"""
    raw = name or ''
    has_name = bool(raw.strip())
    cleaned, dirty = clean_name(raw)
    lkind = label_kind(label)
    has_py = bool((name_pinyin or '').strip())
    note = []
    seq_id, target = None, cleaned

    if has_name:
        m = SEQ.match(cleaned)
        if m:
            seq_id = m.group(1)
            target = m.group(2).strip()
            note.append('seq_prefix')

    body = target if target else cleaned
    if body and PURE_CJK.fullmatch(body):
        py = to_pinyin(body)
    elif seq_id and body:
        py = normalize_latin(body)          # 序号后已是拉丁名：只归一空格与大小写
    else:
        py = to_pinyin(body) if (body and PURE_CJK.fullmatch(body)) else None

    kind = '空' if not has_name else ('中文' if PURE_CJK.fullmatch(body) else '其他')

    if not has_name:
        action = 'skip_no_name'
    elif has_py:
        action, py = 'skip_exists', None
    elif py is None or not PINYIN_OK.fullmatch(py):
        action, py = 'hold_other', None
        note.append('non_cjk' if kind == '其他' and not dirty else 'unconvertible')
    elif dirty and not strip_tail and not seq_id:
        action, py = 'hold_other', None
        note.append('dirty_tail')
    else:
        action = 'fill_pinyin'
        if dirty:
            note.append('tail_punct_stripped')
        if seq_id:
            note.append('seq_to_patient_id')

    if action == 'fill_pinyin' and seq_id and (patient_id or '').strip():
        note.append('patient_id_occupied')

    matches = '1' if (action == 'fill_pinyin' and lkind != '空'
                      and py == ' '.join((label or '').split()).upper()) else '0'
    if has_name and lkind == '空':
        note.append('no_pair')

    pinyin_ready = 1 if (has_py or action == 'fill_pinyin') else 0
    row = {
        'family_uid': uid,
        'has_name': 1 if has_name else 0,
        'name_kind': kind,
        'pinyin_ready': pinyin_ready,
        'label_kind': lkind,
        'name_matches_label': matches,
        'planned_action': action,
        'note': ';'.join(dict.fromkeys(note)),
    }
    resolve = (id_status == 'keyed_partial') or has_name
    internal = {'action': action, 'pinyin': py, 'patient_id': seq_id,
                'patient_ok': bool(seq_id) and not (patient_id or '').strip(),
                'resolve': resolve, 'source': source or ''}
    return row, internal


def load(db):
    con = sqlite3.connect(f'file:{Path(db).as_posix()}?mode=ro', uri=True)
    try:
        cols = [r[1] for r in con.execute('PRAGMA table_info(id)')]
        rows = con.execute(
            'SELECT family_uid, name, name_pinyin, subject_label, id_status, identity_state, '
            'source, patient_id FROM id ORDER BY family_uid').fetchall()
        meta = dict(con.execute('SELECT k, v FROM meta').fetchall())
        return cols, rows, meta
    finally:
        con.close()


def write_csv(rows, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'w', newline='', encoding='utf-8-sig') as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_HEADER)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    return path


def selftest():
    """合成样例自测（不读库、不打印任何库内值）。"""
    cases = [
        # name, expected action, expected pinyin
        ('甲乙丙', 'fill_pinyin', 'JIA YI BING'),
        ('1-甲乙丙', 'fill_pinyin', 'JIA YI BING'),
        ('2-甲乙', 'fill_pinyin', 'JIA YI'),
        ('1-ZHANG-WEI', 'fill_pinyin', 'ZHANG WEI'),
        ('甲乙丙-', 'hold_other', None),
        ('ABC', 'hold_other', None),
        ('', 'skip_no_name', None),
    ]
    ok = True
    for nm, exp_act, exp_py in cases:
        r, i = plan_row('EC-000000', nm, '', '', 'label_only', 'unresolved', '', '', False)
        good = (i['action'] == exp_act and (exp_py is None or i['pinyin'] == exp_py))
        ok = ok and good
        print('  %-4s %-14s %-12s py=%s' % ('PASS' if good else 'FAIL', exp_act, i['action'],
                                            'OK' if (exp_py and i['pinyin'] == exp_py) else '-'))
    r, i = plan_row('EC-000000', '1-甲乙丙', '', '', 'label_only', 'unresolved', '',
                    'A-1', False)
    print('  %-4s patient_id 已占用时不覆盖（seq 行）' % ('PASS' if i['patient_ok'] is False else 'FAIL'))
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description='EC id.name → name_pinyin 回填（缺省 dry-run）')
    ap.add_argument('--db', default=DB_DEFAULT)
    ap.add_argument('--apply', action='store_true', help='真的写库；缺省 dry-run')
    ap.add_argument('--strip-dirty-tail', action='store_true',
                    help='允许去掉尾随标点后转写（缺省该类挂起）')
    ap.add_argument('--backup-dir', default=None)
    ap.add_argument('--report', default=None, help='dry-run 报告落点（默认 _work/ec_name_dryrun_out.txt）')
    ap.add_argument('--csv', default=None, help='草案 CSV 预览落点（默认 _work/）')
    ap.add_argument('--selftest', action='store_true', help='只跑合成样例自测')
    a = ap.parse_args(argv)

    if a.selftest:
        return selftest()

    db = Path(a.db)
    if not db.is_file():
        print('找不到库：%s' % db)
        return 2
    cols, raw, meta = load(db)
    if 'name_pinyin' not in cols:
        print('id 表没有 name_pinyin 列，先做 id v2 迁移')
        return 2

    rows, internals = [], []
    for uid, name, npy, label, st, ist, src, pid in raw:
        r, i = plan_row(uid, name, npy, label, st, ist, src, pid, a.strip_dirty_tail)
        rows.append(r)
        internals.append(i)

    cnt = Counter(r['planned_action'] for r in rows)
    nk = Counter(r['name_kind'] for r in rows)
    lk = Counter(r['label_kind'] for r in rows)
    cross = Counter((r['name_kind'], r['label_kind'], r['planned_action']) for r in rows)
    n = len(rows)
    n_fill, n_exist, n_hold, n_no = cnt['fill_pinyin'], cnt['skip_exists'], cnt['hold_other'], cnt['skip_no_name']
    n_name = n_fill + n_exist + n_hold
    n_seq = sum(1 for r in rows if 'seq_prefix' in r['note'])
    n_seq_pid = sum(1 for i in internals if i['action'] == 'fill_pinyin' and i['patient_ok'])
    n_dirty = sum(1 for r in rows if 'dirty_tail' in r['note'])
    n_noncn = sum(1 for r in rows if 'non_cjk' in r['note'])
    n_unc = sum(1 for r in rows if 'unconvertible' in r['note'])
    comparable = [(r, i) for r, i in zip(rows, internals)
                  if r['has_name'] and r['label_kind'] != '空' and i['action'] in ('fill_pinyin', 'skip_exists')]
    n_match = sum(1 for r, _ in comparable if r['name_matches_label'] == '1')
    label_nonempty = n - lk['空']
    st_count = Counter(x[4] for x in raw)
    ist_before = Counter(x[5] for x in raw)
    resolve_set = [i for i, x in zip(internals, raw) if i['resolve']]
    n_resolve = len(resolve_set)
    n_kp = sum(1 for x in raw if x[4] == 'keyed_partial')
    n_hn = sum(1 for x in raw if x[1] and x[1].strip())
    n_inter = sum(1 for x in raw if x[4] == 'keyed_partial' and x[1] and x[1].strip())
    n_src_nonempty = sum(1 for i in resolve_set if i['source'].strip())
    poly = sum(1 for x in raw if x[1] and x[1].strip() and clean_name(x[1])[0][:1] in POLY_SURNAME)
    debt = Counter(x[4] for x in raw if x[1] and x[1].strip())
    tag = 'ec_name_backfill@' + datetime.now().strftime('%Y-%m-%d')
    csv_path = Path(a.csv) if a.csv else (CSV_PHI if a.apply else CSV_PREVIEW)

    try:
        import pypinyin
        pv = pypinyin.__version__
    except Exception:  # pragma: no cover
        pv = 'N/A'

    L = []
    add = L.append
    add('== EC id.name → id.name_pinyin 回填（%s）==' % ('APPLY' if a.apply else 'dry-run'))
    add('库：%s' % db)
    add('时间：%s' % datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
    add('表：id（%d 列 / %d 行）；schema=%s；id_schema=%s' % (len(cols), n, meta.get('schema'), meta.get('id_schema')))
    add('pypinyin=%s；lazy_pinyin(Style.NORMAL).upper()；单空格；只填空值' % pv)
    add('')
    add('-- 1. 派单前提核对 --')
    add('  name 有值              : %d' % n_name)
    add('  name_pinyin 已有值     : %d   ← 派单前提写「747 行」，实测 0；747 个拼音在 subject_label' % n_exist)
    add('  待填（name 有值·拼音空）: %d' % (n_name - n_exist))
    add('  name 空                : %d' % n_no)
    add('  subject_label 非空     : %d（空 %d）' % (label_nonempty, lk['空']))
    add('')
    add('-- 2. dry-run 计数 --')
    add('  将填 name_pinyin 行数  : %d' % n_fill)
    add('  已有拼音跳过行数       : %d' % n_exist)
    add('  非中文/脏形态挂起行数  : %d（尾随标点 %d / 真非中文 %d / 不可转写 %d）'
        % (n_hold, n_dirty, n_noncn, n_unc))
    add('  序号前缀可拆行数       : %d（将写 patient_id 的行 %d）' % (n_seq, n_seq_pid))
    add('  无 name 跳过行数       : %d' % n_no)
    add('  合计                   : %d = 填 %d + 跳(已有/无name) %d + 挂起 %d'
        % (n, n_fill, n_exist + n_no, n_hold))
    add('  name 类别              : 中文 %d / 其他 %d / 空 %d' % (nk['中文'], nk['其他'], nk['空']))
    add('  subject_label 类别     : 拼音 %d / 混装 %d / 纯数字 %d / 其他 %d / 空 %d'
        % (lk['拼音'], lk['混装'], lk['纯数字'], lk['其他'], lk['空']))
    add('  name vs subject_label  : 可比 %d 行，一致 %d 行' % (len(comparable), n_match))
    if comparable:
        add('  一致率                 : %.1f%%（%d/%d）' % (100.0 * n_match / len(comparable), n_match, len(comparable)))
    else:
        add('  一致率                 : N/A（%d 个有 name 的行 subject_label 全空，无可比行）' % n_name)
    add('  多音姓氏候选（首字）   : %d 行（按口径用默认读音，不改值、不猜）' % poly)
    add('')
    add('-- 3. 交叉（name_kind × label_kind × action）--')
    for (k1, k2, act), v in sorted(cross.items()):
        add('  %-4s %-6s %-12s %6d' % (k1, k2, act, v))
    add('')
    add('-- 4. identity_state 口径（主人 2026-11-27 追加）--')
    add('  id_status=keyed_partial : %d' % n_kp)
    add('  有 name                 : %d' % n_hn)
    add('  交集（必须为 0）        : %d' % n_inter)
    add('  将置 resolved            : %d  （%d + %d = %d）' % (n_resolve, n_kp, n_hn, n_kp + n_hn))
    add('  保持 unresolved          : %d' % (n - n_resolve))
    add('  现库 resolved / unresolved: %d / %d' % (ist_before.get('resolved', 0), ist_before.get('unresolved', 0)))
    add('  库级 meta.identity_state : %s（不动）' % meta.get('identity_state'))
    add('  id_status 本轮不改       : %s' % dict(st_count))
    add('')
    add('-- 5. --apply 将改的表 / 列 / 行数 --')
    add('  id.name_pinyin  : %d 行（全为空值行；已有值 %d 行不动）' % (n_fill, n_exist))
    add('  id.patient_id   : %d 行（序号前缀且原值空）' % n_seq_pid)
    add('  id.identity_state: %d 行（unresolved → resolved）' % n_resolve)
    add('  id.source       : %d 行（现库 source 非空 %d 行；写 %s）' % (n_resolve, n_src_nonempty, tag))
    add('  id.updated_on   : %d 行（同一时间戳）' % n_resolve)
    add('  不动：subject_label（前后摘要比对）/ id_status / name / meta')
    add('  落盘：copy2 + sha256 备份；foreign_keys=OFF 在 BEGIN IMMEDIATE 之前；'
        'integrity_check / foreign_key_check / 摘要比对')
    add('')
    add('-- 6. D90 口径债（只报数）--')
    add('  有 name 但 id_status 仍是 label_only：%d 行' % debt.get('label_only', 0))
    for k, v in sorted(debt.items()):
        add('    id_status=%-14s %d' % (k, v))
    add('')
    add('-- 7. 草案 CSV --')
    add('  %s（%d 行 + 表头；只含分类/布尔，无姓名/拼音/号码原值）' % (csv_path, n))
    add('')
    add('-- 8. 需主人定的项 --')
    add('  a) 派单前提「name_pinyin 已有 747 行」与实测 0 行不符：747 是 subject_label 的拼音；')
    add('     按「只填空值」不回填，也不把 subject_label 反写 name_pinyin（禁止据此 join/回填）。')
    add('  b) 178 个 name 全部可判为中文（无真非中文）；其中 1 行是 3 个汉字 + 尾随 "-"，')
    add('     去标点即中文名，默认挂起（hold_other），可用 --strip-dirty-tail 转写；是否转写请主人定。')
    add('  c) subject_label 里 326 个「混装」含影像号（1 字母+8 数字）与 12 个「姓名+号码」串，')
    add('     因该列冻结，本轮一字节不动，其姓名/号码不拆。')
    add('  d) 178 行 name 与 747 行拼音标签属两队列（meta.identity_note），无共同号码键，')
    add('     一致率无法计算；是否另立人工核对表待定。')
    add('  e) 178 行 name 无任何号码（id_number 0 行），identity_state 置 resolved 后仍无键可 join，')
    add('     跨库引用只能靠 family_uid。')

    text = '\n'.join(L) + '\n'
    sys.stdout.write(text)

    if not a.apply:
        rp = Path(a.report) if a.report else REPORT_DEFAULT
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(text, encoding='utf-8')
        write_csv(rows, csv_path)
        print('草案预览 → %s' % csv_path)
        print('报告     → %s' % rp)
        print('（未写库：dry-run）')
        return 0

    return apply_changes(db, rows, internals, csv_path, a, tag, n_resolve)


def apply_changes(db, rows, internals, csv_path, a, tag, n_resolve):
    """写库：备份 → BEGIN IMMEDIATE → UPDATE → 摘要/计数比对 → COMMIT。"""
    print('\n== 写盘 ==  %s' % db)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    bdir = Path(a.backup_dir) if a.backup_dir else WORK / ('ec_name_backup_' + stamp)
    bdir.mkdir(parents=True, exist_ok=True)
    bak = bdir / db.name
    if not bak.exists():
        shutil.copy2(db, bak)
    bak_sha = sha256(bak)
    if bak_sha != sha256(db):
        raise RuntimeError('备份与库不一致：%s' % bak)
    print('备份 → %s  sha256=%s' % (bak, bak_sha[:12]))

    con = sqlite3.connect(str(db), isolation_level=None)
    con.execute('PRAGMA busy_timeout=5000')
    before = {c: col_digest(con, c) for c in
              ('name', 'name_pinyin', 'subject_label', 'id_status', 'identity_state')}
    n_rows = con.execute('SELECT count(*) FROM id').fetchone()[0]
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    n_py = n_pid = n_ist = 0
    try:
        con.execute('PRAGMA foreign_keys=OFF')
        con.execute('BEGIN IMMEDIATE')
        for r, i in zip(rows, internals):
            if i['action'] == 'fill_pinyin' and i['pinyin']:
                cur = con.execute(
                    'UPDATE id SET name_pinyin=?, updated_on=? WHERE family_uid=? AND '
                    "(name_pinyin IS NULL OR trim(name_pinyin)='') AND trim(coalesce(name,''))<>''",
                    (i['pinyin'], now, r['family_uid']))
                if cur.rowcount != 1:
                    raise RuntimeError('name_pinyin 行数异常 %s' % r['family_uid'])
                n_py += 1
                if i['patient_ok'] and i['patient_id']:
                    cur = con.execute(
                        "UPDATE id SET patient_id=? WHERE family_uid=? "
                        "AND (patient_id IS NULL OR trim(patient_id)='')",
                        (i['patient_id'], r['family_uid']))
                    if cur.rowcount != 1:
                        raise RuntimeError('patient_id 行数异常 %s' % r['family_uid'])
                    n_pid += 1
            if i['resolve']:
                cur = con.execute(
                    "UPDATE id SET identity_state='resolved', source=?, updated_on=? "
                    "WHERE family_uid=? AND (identity_state IS NULL OR identity_state<>'resolved')",
                    (tag, now, r['family_uid']))
                if cur.rowcount != 1:
                    raise RuntimeError('identity_state 行数异常 %s' % r['family_uid'])
                n_ist += 1
        after = {c: col_digest(con, c) for c in before}
        for c in ('name', 'subject_label', 'id_status'):
            if after[c] != before[c]:
                raise RuntimeError('%s 被改动，回滚' % c)
        if con.execute('SELECT count(*) FROM id').fetchone()[0] != n_rows:
            raise RuntimeError('行数变化，回滚')
        n_res = con.execute("SELECT count(*) FROM id WHERE identity_state='resolved'").fetchone()[0]
        if n_res != n_resolve:
            raise RuntimeError('resolved 行数 %d != 计划 %d，回滚' % (n_res, n_resolve))
        n_hold = sum(1 for i in internals if i['action'] == 'hold_other')
        still_empty = con.execute(
            "SELECT count(*) FROM id WHERE trim(coalesce(name,''))<>'' "
            "AND (name_pinyin IS NULL OR trim(name_pinyin)='')").fetchone()[0]
        if still_empty != n_hold:
            raise RuntimeError('name 行拼音空 %d != 挂起 %d，回滚' % (still_empty, n_hold))
        con.execute('COMMIT')
    except Exception as e:
        try:
            con.execute('ROLLBACK')
        except sqlite3.Error:
            pass
        print('!! 失败已回滚：%s' % e)
        con.close()
        return 1

    integ = con.execute('PRAGMA integrity_check').fetchone()[0]
    fk = con.execute('PRAGMA foreign_key_check').fetchall()
    meta_ist = con.execute("SELECT v FROM meta WHERE k='identity_state'").fetchone()
    con.execute('PRAGMA foreign_keys=ON')
    con.close()
    print('改 name_pinyin %d / patient_id %d / identity_state %d 行；integrity=%s；'
          'fk_violation=%d；meta.identity_state=%s'
          % (n_py, n_pid, n_ist, integ, len(fk), meta_ist[0] if meta_ist else None))
    if integ != 'ok' or fk:
        return 1
    write_csv(rows, csv_path)
    print('草案 CSV → %s（sha256=%s）' % (csv_path, sha256(csv_path)[:12]))
    return 0


if __name__ == '__main__':
    sys.exit(main())
