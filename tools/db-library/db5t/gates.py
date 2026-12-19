# -*- coding: utf-8 -*-
"""机器门：integrity / FK / CHECK 逐条复验 / PHI 值级对账 / 语义门（§3、§8.4）。
只读库产物。用法: python gates.py [家族] -> 输出打印 + 摘要写 {RAW}\\_lab\\db-runtime\\gates\\gate.log
（派生物落 db-runtime/gates：库根不建 _work；可用 DB5T_CSV_DIR 覆盖）
"""
import os
import datetime
import sqlite3
import hashlib
import pathlib
import json
import csv
import re
import sys
from pathlib import Path
import paths as B  # 路径解析集中在这里；DB5T_ROOT 可指向 _DataBase 验切库后的真库
import d82 as D82  # D82 按表分级与债务基线（cli 与 recorder 共用一份判据）

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

STAGE = pathlib.Path(os.environ.get('DB5T_ROOT') or B.STAGE)


def _csv_out_dir() -> pathlib.Path:
    """派生物默认落 `{RAW}\\_lab\\db-runtime\\gates\\`（可用 DB5T_CSV_DIR 覆盖）。"""
    env = os.environ.get('DB5T_CSV_DIR', '').strip()
    if env:
        return pathlib.Path(env)
    runtime = pathlib.Path(os.environ.get('DB_RUNTIME') or r'D:\MyProjects\_DataBase\_lab\db-runtime')
    return runtime / 'gates'


OUT = _csv_out_dir()
FAM = sys.argv[1] if len(sys.argv) > 1 else 'MCI'      # MCI | LC | SSD
FAM_DB = STAGE / FAM / '_PHI' / f'{FAM}db'
LOG = OUT / 'gate.log'
# 子库清单从家族库 ref_project 读（不再硬编码），保持门禁对新家族通用
PROJ = []
if FAM_DB.exists():
    _c = sqlite3.connect(f'file:{FAM_DB}?mode=ro', uri=True)
    PROJ = [(sl, STAGE / FAM / sl / f'{sl}db') for (sl,) in _c.execute('select slug from ref_project order by slug')]
    _c.close()
SCHEMA = (B.SCHEMA_MD).read_text(encoding='utf-8')


def _dict_ro():
    """全局 dict（契 3）：5t 家族库不再带 dict，所有读 dict 的门都改读 DB5T_DICT / paths.DICT。"""
    p = pathlib.Path(os.environ.get('DB5T_DICT') or B.DICT)
    if not p.exists():
        raise sqlite3.OperationalError(f'缺全局 dict.db：{p}')
    return sqlite3.connect(f'file:{p}?mode=ro', uri=True)


# 结构列：由 SCHEMA 定义、不是源表变量，dict 里不必逐项目登记（family/stage 骨架各一行就够）。
# 2026-11-28 试点 MM：D95 报 126 条「缺 dict 行」，逐条查下来全是这 13+5 个结构列 × 7 个模态，
# 与 D78 早就在豁免的是同一批（那年 MCI 漏登记 device 把 27 家判红，是同一个坑）。
STRUCT_COLS = {
    'family_uid', 'period_month', 'month_ix', 'period_source', 'period_origin',
    'unk_seq', 'observed_on', 'merged_n', 'src_id', 'src_row', 'cohort',
    'exam_uid', 'sequence', 'batch_id', 'lesion_ix', 'specimen_ix',
    'entity', 'feature', 'value', 'unit', 'device', 'site', 'roi_n', 'note',
    # clin 头剩余两列 + 块标识：同样是 SCHEMA 定的，不是源表变量
    'group_v', 'subgroup', 'schema_block',
    # 15 个 path_*：schema 里的病理块列，根目录数据从零建库时必然存在（2026-11-28
    # sw_CI 试点里 dict_cov 把这一整块当「缺 dict」，18 条全是 schema 自己的列）
    'path_kind', 'path_on', 'path_histology', 'path_grade', 'path_mi',
    'path_mi_depth', 'path_lvsi', 'path_csi', 'path_ln_pos', 'path_ln_total',
    'path_lnm', 'path_eu', 'path_figo', 'path_dx', 'path_other',
}


def _is_val_table(t: str) -> bool:
    """值长表识别：新口径 `<mod>_value`（<mod> 见 schema 的 7 个模态）；
    同时兼容退役库的旧名 `<mod>_val`，这样对 old-layout 库跑门禁不会把长表漏掉。"""
    return t.endswith('_value') or t.endswith('_val')


def sha(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()



def d65_origin_unknown(path):
    """D65（只报数不判级）：有日期但 period_origin 未知的行数。"""
    out = []
    try:
        cols = {r[1] for r in sqlite3.connect(f'file:{path}?mode=ro', uri=True).execute('pragma table_info(clin)')}
    except Exception:
        return out
    c = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    if 'period_origin' in cols:
        n_all, n_null = c.execute("select sum(period_month<>'UNK'), "
                                  "sum(period_month<>'UNK' and period_origin is null) from clin").fetchone()
        out.append(f'D65 有日期 {n_all or 0} 行，其中 period_origin 未知 {n_null or 0} 行（只报数，不判级）')
    c.close()
    return out

def checks_of(conn):
    """[(table, expr)] —— 从 sqlite_master 的 DDL 里取 CHECK(...)"""
    out = []
    for name, sql in conn.execute("select name,sql from sqlite_master where type='table'"):
        if not sql:
            continue
        for m in re.finditer(r'CHECK\s*\(', sql, re.I):
            i, depth = m.end(), 1
            while i < len(sql) and depth:
                if sql[i] == '(':
                    depth += 1
                elif sql[i] == ')':
                    depth -= 1
                i += 1
            out.append((name, sql[m.end():i - 1].strip()))
    return out


def check_gate(conn, tag):
    rows = []
    for t, expr in checks_of(conn):
        try:
            n = conn.execute(f'select count(*) from {t} where not ({expr})').fetchone()[0]
            rows.append((tag, t, expr[:90], n))
        except sqlite3.Error as e:
            rows.append((tag, t, expr[:90], f'ERR:{e}'))
    return rows


def phi_values():
    c = sqlite3.connect(f'file:{FAM_DB}?mode=ro', uri=True)
    vals = set()
    for sql in ["select name from id where name is not null",
                "select id_card from id where id_card is not null",
                "select phone from id where phone is not null",
                "select address from id where address is not null"]:
        vals |= {r[0].strip() for r in c.execute(sql) if r[0] and str(r[0]).strip()}
    c.close()
    return vals


# 这些列本身就是「号码列」：号码出现在这里不算泄漏，只算跨命名空间碰撞（ID_COLLISION）。
# subject_label 是 person 的样本名/行标签（flow 行拿标本号当标签），属同类。
KEY_COLS = {'sample_no','flow_id','ct_id','ename','id_number_value','visit_no','path_no','case_id','study_uid','path_real','files','image_id','subject_label'}


def idnum_leak(path, fam_db):
    """院号/病历号/门诊号（id_number.kind ∈ mrn|inpatient|outpatient）不得出现在子库任何 TEXT 列。"""
    f = sqlite3.connect(f'file:{fam_db}?mode=ro', uri=True)
    _rows = list(f.execute(
        "select value, coalesce(issuer,'') from id_number "
        "where kind in ('mrn','inpatient','outpatient') and value is not null"))
    no_issuer = sum(1 for v, iss in _rows if v and len(v.strip()) >= 4 and not iss.strip())
    ids = {v.strip() for v, _ in _rows if v and len(v.strip()) >= 4}
    f.close()
    if not ids:
        return []
    c = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    hits = []
    for (t,) in c.execute("select name from sqlite_master where type='table'"):
        for r in c.execute(f'pragma table_info("{t}")'):
            col = r[1]
            try:
                vals = {x[0].strip() for x in c.execute(f'select distinct "{col}" from "{t}"') if isinstance(x[0], str)}
            except sqlite3.Error:
                continue
            inter = vals & ids
            if inter:
                # 键列（样本号/流式号/CT 号/英文名）与院号字面碰撞属跨命名空间巧合：不掩码、单列写出
                _cl = col.lower()
                kind = ('IDNUM_COLLISION_KEYCOL'
                        if any(k in _cl for k in KEY_COLS) else 'IDNUM_LEAK')
                if kind == 'IDNUM_LEAK' and len(inter) < 2:
                    continue   # 单值巧合（如年龄/分期串恰好等于某个 4 位号）不判泄漏，需 ≥2 个不同值才算
                hits.append((t, col, kind, len(inter)))
    c.close()
    if no_issuer:
        hits.append(('id_number', 'issuer', 'BARE_ID_CANDIDATE', no_issuer))
    return hits


def phi_scan(path, phis):
    """PHI 双判据：①列名形状（姓名/电话/住院号/身份证/地址…）；②值集交集——子库任一列的非空值
    与家族库 id.phone/id_card/address 值集相交 → P0（见 d54_phi_valueset）。只做①会漏掉
    「列名叫 联系电话、里面是手机号」这类：列名不带 name 也照样是 PHI。"""
    c = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    hits = []
    for (t,) in c.execute("select name from sqlite_master where type='table'").fetchall():
        cols = [r[1] for r in c.execute(f'pragma table_info({t})')]
        for col in cols:
            lc = col.lower()
            if lc in ('name', 'cname', 'patient_name', 'person_name') or '姓名' in col:
                hits.append((t, col, 'COLUMN_NAME', None))
            try:
                vals = {r[0].strip() for r in c.execute(f'select distinct "{col}" from "{t}"') if isinstance(r[0], str)}
            except sqlite3.Error:
                continue
            inter = vals & phis
            if inter and t == 'person' and col == 'subject_label':
                # lead 口径：拉丁名可进 person.subject_label（不进 id.name）；只对非 ASCII 值报警
                inter = {v for v in inter if any(ord(ch) > 127 for ch in v)}
            if inter:
                hits.append((t, col, 'VALUE', len(inter)))
    c.close()
    return hits


def dict_cov(path, scope, fam_db):
    c = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    f = _dict_ro()
    # 契 3：dict 全局化后家族库里没有 dict；proj 行 + family 行一起读（结构列登记在 family scope）
    rows = {(r[0], r[1]) for r in f.execute(
        "select table_name,column_name from dict where scope in (?, 'family')", (scope,))}
    # 同名变量跨表共用一行是常态（与 D78 aname / D88 同口径）：`<mod>_value` 的 feature 名往往
    # 就是 clin 里已登记的列名（age/sex/shape…），只按 (表名,列名) 找会整批报缺。
    aname = {r[0] for r in f.execute("select column_name from dict")}
    cols = [r[1] for r in c.execute('pragma table_info(clin)')]
    missing = [x for x in cols if x.lower() not in STRUCT_COLS and ('clin', x) not in rows]
    extra = [x for x in rows if x[0] == 'clin' and x[1] not in cols]
    tabs = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
    # 通用：任一 <mod>_value（裁决 3：按模态成对建表）其 feature 必须逐条 dict
    for t in sorted(tabs):
        if not _is_val_table(t):
            continue
        feats = sorted({r[0] for r in c.execute(f'select distinct feature from "{t}"')})
        miss_f = [x for x in feats if x.lower() not in STRUCT_COLS
                  and (t, x) not in rows and x not in aname]
        extra_f = [x for x in rows if x[0] == t and x[1] not in feats
                   and x[1] not in ('exam_uid', 'entity', 'feature', 'value', 'unit')]
        missing = missing + [f'{t}.feature:{x}' for x in miss_f]
        extra = extra + [f'{t}.feature:{x}' for x in extra_f]
    for t in sorted(tabs):
        if not t.startswith('_modules_'):
            continue
        mcols = [r[1] for r in c.execute(f'pragma table_info("{t}")')]
        missing = missing + [f'{t}.{x}' for x in mcols
                             if x.lower() not in STRUCT_COLS and (t, x) not in rows]
        extra = extra + [f'{t}.{x}' for x in rows
                         if x[0] == t and x[1] not in mcols and x[1].lower() not in STRUCT_COLS]
    if False and 'radiomics_value' in tabs:
        feats = sorted({r[0] for r in c.execute('select distinct feature from radiomics_value')})
        miss_f = [x for x in feats if ('radiomics_value', x) not in rows]
        extra_f = [x for x in rows if x[0] == 'radiomics_value' and x[1] not in feats
                   and x[1] not in ('exam_uid', 'entity', 'feature', 'value', 'unit')]
        missing = missing + [f'radiomics_value.feature:{x}' for x in miss_f]
        extra = extra + [f'radiomics_value.feature:{x}' for x in extra_f]
    if '_modules_radiomics' in tabs:
        mcols = [r[1] for r in c.execute('pragma table_info(_modules_radiomics)')]
        missing = missing + [f'_modules_radiomics.{x}' for x in mcols
                             if x.lower() not in STRUCT_COLS and ('_modules_radiomics', x) not in rows]
        extra = extra + [f'_modules_radiomics.{x}' for x in rows
                         if x[0] == '_modules_radiomics' and x[1] not in mcols
                         and x[1].lower() not in STRUCT_COLS]
    c.close()
    f.close()
    return missing, extra


def parent_gates(path):
    """§2 顺序门：<mod>_value 有行但 _modules_<mod> 里没有对应 exam，说明重建顺序错了
    （典型：先删 _modules_cells 再插 cells_value → 裸 FOREIGN KEY constraint failed）。
    明确报「父表 exam 缺失，按 §2 顺序重建」，不要让人对着 FK 报错猜。"""
    c = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    bad = []
    tabs = {t for (t,) in c.execute("select name from sqlite_master where type='table'")}
    for (t,) in list(c.execute("select name from sqlite_master where type='table'")):
        if not _is_val_table(t):
            continue
        mod = t[:-6] if t.endswith('_value') else t[:-4]
        parent = f'_modules_{mod}'
        if parent not in tabs:
            bad.append(('P0', f'{t} 存在但缺少父表 {parent}（§2 应按模态成对建表）', 1))
            continue
        n = c.execute(f'select count(*) from "{t}"').fetchone()[0]
        if not n:
            continue
        orphan = c.execute(f'select count(*) from "{t}" v where not exists '
                           f'(select 1 from "{parent}" m where m.exam_uid=v.exam_uid)').fetchone()[0]
        if orphan:
            bad.append(('P0', f'{t} 有 {orphan} 行的 exam_uid 在 {parent} 里不存在'
                              f'（父表 exam 缺失，按 §2 顺序重建：先删 *_value 与非 cells modal → '
                              f'build him/proj 重建 _modules_cells → 再跑 omics）', orphan))
    c.close()
    return bad


def semantic_gates(path):
    """§3 / §8.4 语义门：
    - period_unit 只能 {1,3,6} 或 缺失（缺失 = 无时间轴，唯一标记）
    - period_unit 缺失 => clin 必须全 UNK；有 dated 行 => P0
    - qc 的 scope/table/column 不得借位
    """
    c = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    bad = []
    meta = dict(c.execute('select k,v from meta').fetchall())
    unit = meta.get('period_unit')
    dated = c.execute("select count(*) from clin where period_month<>'UNK'").fetchone()[0]
    if 'no_time_axis' in meta:
        bad.append(('P0', '仍有 no_time_axis 键（v1.3.1 已删，唯一标记是 period_unit 缺失）', 1))
    if unit is None and dated > 0:
        bad.append(('P0', 'period_unit 缺失（=无时间轴）但库内有 dated 行', dated))
    if unit is not None and unit not in ('1', '3', '6'):
        bad.append(('P0', f'period_unit={unit!r} 不在 {{1,3,6}}', 1))
    for code, sev, sc, tb, col, detail in c.execute(
            'select code,severity,scope,table_name,column_name,substr(detail,1,40) from qc').fetchall():
        if code in ('ROW_DROPPED', 'ID_MISSING', 'MODAL_ABSENT', 'CROSS_PROJECT_NO_KEY') and col is not None:
            bad.append(('P1', f'{code} 应无 column_name，实际 {col!r}', 1))
        if code == 'CROSS_PROJECT_NO_KEY' and (sc != 'family' or tb is not None):
            bad.append(('P1', f'CROSS_PROJECT_NO_KEY 应为库级(family/NULL/NULL)，实际 {sc}/{tb}', 1))
        if code == 'ROW_DROPPED' and sc != 'clin':
            bad.append(('P1', f'ROW_DROPPED 应 scope=clin，实际 {sc}', 1))
        if code == 'HEADER_LOST' and col is None:
            bad.append(('P1', 'HEADER_LOST 应指向具体列（#n）', 1))
        if code == 'MODAL_ABSENT' and tb is not None:
            bad.append(('P1', f'MODAL_ABSENT 应项目级(table NULL)，实际 {tb}', 1))
        if code in ('ENUM_UNMAPPED', 'GROUP_INFERRED') and col is None:
            bad.append(('P1', f'{code} 应指向具体列', 1))
        if sev not in ('P0', 'P1', 'P2'):
            bad.append(('P1', f'severity={sev!r} 非法', 1))
    c.close()
    return bad


def mirror_gates():
    """家族库 ref_project.period_unit 必须镜像子库 meta.period_unit（不一致 P0）。"""
    bad = []
    f = sqlite3.connect(f'file:{FAM_DB}?mode=ro', uri=True)
    rows = f.execute('select slug,db_rel_path,period_unit,sha256,person_count,clin_person_n,'
                     'longitudinal_n,multi_record_n from ref_project').fetchall()
    f.close()
    for slug, rel, fam_unit, fam_sha, fam_pn, fam_cn, fam_ln, fam_mn in rows:
        p = STAGE / FAM / slug / f'{slug}db'
        if not p.exists():
            bad.append(('P0', f'ref_project.{slug} 指向的子库不存在: {p}', 1))
            continue
        c = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
        sub_unit = dict(c.execute('select k,v from meta').fetchall()).get('period_unit')
        c.close()
        # 数值比较：家族库列是 INTEGER，子库 meta 是 k/v 文本，直接比会 '6' != 6 造成假失败
        def _u(v):
            if v in (None, ''):
                return None
            try:
                return int(float(v))
            except (TypeError, ValueError):
                return 'INVALID:' + str(v)
        fu, su = _u(fam_unit), _u(sub_unit)
        if isinstance(fu, str) or isinstance(su, str):
            bad.append(('P0', f'ref_project.{slug}.period_unit 非整数: fam={fam_unit!r} sub={sub_unit!r}', 1))
        elif fu != su:
            bad.append(('P0', f'ref_project.{slug}.period_unit={fam_unit!r} ≠ 子库 meta.period_unit={sub_unit!r}', 1))
        # D35 的四计数项：家族库镜像值必须与子库现算值逐项相等（登记值只是镜像，真相在子库）
        c2 = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
        try:
            pn = c2.execute('select count(*) from person').fetchone()[0]
            cn, mn = c2.execute(
                'select count(distinct family_uid),'
                ' count(distinct case when nm>1 then family_uid end)'
                ' from (select family_uid, count(*) nm from clin group by 1)').fetchone()
            # 纵向：同一人在 >=2 个不同的非 UNK 月份出现过
            ln = c2.execute("select count(*) from (select family_uid from clin"
                            " where period_month is not null and period_month<>'UNK'"
                            " group by 1 having count(distinct period_month)>1)").fetchone()[0]
        except sqlite3.Error:
            pn = cn = ln = mn = None
        c2.close()
        if pn is not None:
            for label, fam_v, real_v in (('person_count', fam_pn, pn),
                                         ('clin_person_n', fam_cn, cn),
                                         ('longitudinal_n', fam_ln, ln),
                                         ('multi_record_n', fam_mn, mn)):
                if fam_v is None or int(fam_v) != int(real_v):
                    bad.append(('P0', f'ref_project.{slug}.{label}={fam_v!r} ≠ 子库现算 {real_v}', 1))
        # D35 的 sha 项：ref_project.sha256 必须等于子库文件当前 sha256（冻结有据）
        cur = sha(str(p))
        if not fam_sha:
            bad.append(('P0', f'ref_project.{slug}.sha256 为空（冻结无据）', 1))
        elif fam_sha != cur:
            bad.append(('P0', f'ref_project.{slug}.sha256={fam_sha[:12]}… ≠ 子库文件 sha256={cur[:12]}…', 1))
    return bad



def longitudinal_gate():
    """ref_project.longitudinal_n 必须 = 子库 meta.longitudinal_n = 实时重算值（任一不等 P0）。

    定义见 SCHEMA-v1.md:85：有 >=2 个不同 period_month 的人数（不含 UNK）。
    布尔标记会成为第三套真值；计数可复核，所以这里每次都重算。
    """
    bad = []
    f = sqlite3.connect(f'file:{FAM_DB}?mode=ro', uri=True)
    rows = f.execute('select slug,longitudinal_n from ref_project').fetchall()
    f.close()
    for slug, fam_n in rows:
        p = STAGE / FAM / slug / f'{slug}db'
        if not p.exists():
            continue
        c = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
        live = c.execute("select count(*) from (select family_uid from clin where period_month<>'UNK' "
                         "group by family_uid having count(distinct period_month)>1)").fetchone()[0]
        sub_n = dict(c.execute('select k,v from meta').fetchall()).get('longitudinal_n')
        c.close()
        if fam_n != live:
            bad.append(('P0', f'ref_project.{slug}.longitudinal_n={fam_n!r} ≠ 实时重算={live}', 1))
        if sub_n is None or str(sub_n) != str(live):
            bad.append(('P0', f'子库 meta.longitudinal_n={sub_n!r} ≠ 实时重算={live}', 1))
    return bad


def multi_record_gate():
    """multi_record_n（有 >1 条 clin 行的人数，不论有无日期）镜像 + 实时重算（不一致 P0）。

    另外一条语义闸（SCHEMA §8.7 同精神）：某人有多条**全为 UNK**的 clin 行时，必须有一条
    qc(code='UNK_MULTI_RECORD')——「同一人多条无日期记录」既可能是多次就诊，也可能是身份复用，
    事故就是因为没人问这句话而一路过闸。有此情形而无 qc → P1。
    """
    bad = []
    f = sqlite3.connect(f'file:{FAM_DB}?mode=ro', uri=True)
    colnames = [r[1] for r in f.execute('pragma table_info(ref_project)')]
    rows = f.execute('select slug,multi_record_n from ref_project').fetchall() if 'multi_record_n' in colnames else []
    f.close()
    for slug, fam_n in rows:
        p = STAGE / FAM / slug / f'{slug}db'
        if not p.exists():
            continue
        c = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
        live = c.execute('select count(*) from (select family_uid from clin group by family_uid '
                         'having count(*)>1)').fetchone()[0]
        sub_n = dict(c.execute('select k,v from meta').fetchall()).get('multi_record_n')
        unk_multi = c.execute("select count(*) from (select family_uid from clin where period_month='UNK' "
                              "group by family_uid having count(*)>1)").fetchone()[0]
        has_qc = c.execute("select count(*) from qc where code='UNK_MULTI_RECORD'").fetchone()[0]
        c.close()
        if fam_n != live:
            bad.append(('P0', f'ref_project.{slug}.multi_record_n={fam_n!r} ≠ 实时重算={live}', 1))
        if sub_n is None or str(sub_n) != str(live):
            bad.append(('P0', f'子库 meta.multi_record_n={sub_n!r} ≠ 实时重算={live}', 1))
        if unk_multi and not has_qc:
            bad.append(('P1', f'{slug}: {unk_multi} 人有多条全 UNK 的 clin 行，却无 qc(UNK_MULTI_RECORD)', 1))
    return bad


def d48_d49_d50(path):
    """D48 后缀变量族 P0 / D49 一人多行半套变量 P1 / D50 Σmerged_n 守恒 P1。"""
    out = []
    conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    cols = [r[1] for r in conn.execute('pragma table_info(clin)')]
    BASE = {'family_uid', 'period_month', 'month_ix', 'period_source', 'unk_seq', 'observed_on',
            'merged_n', 'src_id', 'src_row', 'cohort'}
    fams = {}
    for c in cols:
        if c in BASE:
            continue
        m = re.match(r'^(.*?)_(\d+)$', c)
        if m:
            fams.setdefault(m.group(1), []).append(c)
    fams = {k: v for k, v in fams.items() if len(v) >= 2}
    if fams:
        out.append(f'D48 后缀变量族 {len(fams)} 个：' + '; '.join(f'{k}×{len(v)}' for k, v in list(fams.items())[:8]) + ' !!')
    else:
        out.append('D48 后缀变量族 0 个 .')
    multi = conn.execute('select count(*) from (select family_uid from clin group by 1 having count(*)>1)').fetchone()[0]
    # 真缺陷 = 同人同月多行（有日期却仍拆行）；纵向项目的多行是设计
    dup_month = conn.execute("select count(*) from (select family_uid, period_month from clin "
                             "where period_month<>'UNK' group by 1,2 having count(*)>1)").fetchone()[0]
    unk_multi = conn.execute("select count(*) from (select family_uid from clin "
                             "where period_month='UNK' group by 1 having count(*)>1)").fetchone()[0]
    # 无时间轴项目（period_unit 未声明）里「同人多次测量、无日期排序」是设计而非缺陷：
    # 需同时满足 ①meta 无 period_unit ②全部行 UNK ③有 qc(UNK_MULTI_RECORD) ④multi_record_n 已登记
    pu = conn.execute("select v from meta where k='period_unit'").fetchone()
    nunk = conn.execute("select count(*) from clin where period_month<>'UNK'").fetchone()[0]
    unk_qc = conn.execute("select count(*) from qc where code='UNK_MULTI_RECORD'").fetchone()[0]
    split_rows = 0
    split_zero = 0
    if multi:
        # 「变量被拆到多行」：任两行非空列集合交集 < 30% 且各自非空列 >= 5
        vcols = [r[1] for r in conn.execute('pragma table_info(clin)')
                 if r[1] not in ('family_uid', 'period_month', 'month_ix', 'period_source',
                                 'unk_seq', 'observed_on', 'merged_n', 'src_id', 'src_row',
                                 'cohort', 'period_origin')]
        if not vcols:
            return []
        sets = {}
        for r in conn.execute('select rowid, family_uid, period_month, ' + ','.join('"'+c+'"' for c in vcols) + ' from clin'):
            nn = {c for c, v in zip(vcols, r[3:]) if v is not None}
            sets.setdefault(r[1], []).append((r[2], nn))
        for uid, ss in sets.items():
            if len(ss) < 2:
                continue
            bad_pair = False
            for i in range(len(ss)):
                for j in range(i + 1, len(ss)):
                    (ma, a), (mb, b) = ss[i], ss[j]
                    # 四条件同时成立才算「半套变量被拆到两行」（D49 第②支）：
                    # ①一有日期一 UNK（EC v2 指纹）②各自非空 >=20（半套变量的前提）
                    # ③交集/较小侧 <30% ④两行不属互不相同的 prefix__ 测量块
                    if not ((ma == 'UNK') != (mb == 'UNK')):
                        continue
                    if len(a) < 20 or len(b) < 20:
                        continue
                    pa = {c.split('__')[0] for c in a if '__' in c}
                    pb = {c.split('__')[0] for c in b if '__' in c}
                    if pa and pb and not (pa & pb):
                        continue
                    inter = len(a & b) / max(min(len(a), len(b)), 1)
                    if inter < 0.3:
                        bad_pair = True
            if bad_pair:
                split_rows += 1
                if all(not (ss[i][1] & ss[j][1]) for i in range(len(ss)) for j in range(i + 1, len(ss))):
                    split_zero += 1
        br3 = max(multi - dup_month - split_rows, 0)
        out.append(f'D49 三支：①同人同月多行 {dup_month} 组 P1；②半套变量拆行 {split_rows} 人 P1'
                   f'（其中交集为 0、属不同测量矩阵 {split_zero} 人）；③其余多行 {br3} 人 P2（须有 '
                   f'meta.multi_record_reason）'
                   + (' !!' if (dup_month or split_rows - split_zero) else ' .'))
    if not multi:
        out.append('D49 一人多行 0 .')
    elif dup_month:
        out.append(f'D49 同人同月多行 {dup_month} 组（应聚成一行） !!')
    elif pu is None and nunk == 0 and unk_qc > 0:
        out.append(f'D49 一人多行 {multi} 人：无时间轴项目（period_unit 未声明、全 UNK、'
                   f'已登 UNK_MULTI_RECORD），按重复测量处理，不计缺陷 .')
    elif unk_multi == 0 or unk_qc > 0:
        out.append(f'D49 一人多行 {multi} 人：均为不同月份（纵向）或已登 UNK_MULTI_RECORD，不判缺陷 .')
    else:
        out.append(f'D49 一人多行 {multi} 人（同月未违规、UNK 多条未登 qc） !!')
    tot = conn.execute('select count(*), coalesce(sum(merged_n),0) from clin').fetchone()
    src_rec = conn.execute("select v from meta where k='src_records_n'").fetchone()
    if src_rec is None:
        out.append('D50 meta.src_records_n 缺失 !!')
    elif int(src_rec[0]) != tot[1]:
        out.append(f'D50 Σmerged_n {tot[1]} ≠ 源记录 {src_rec[0]} !!')
    else:
        out.append(f'D50 Σmerged_n={tot[1]} = 源记录 {src_rec[0]}，clin {tot[0]} 行 .')
    conn.close()
    return out



def _norm_feat(f):
    """特征名归一化：小写、去掉末尾标点、Shape. -> shape_。用于 D51。"""
    g = f.strip().lower().rstrip('.').rstrip('_')
    g = g.replace('shape.', 'shape_')
    return g


def d51_d52(path):
    """D51 特征名大小写/标点折叠后重复 P0；D52 excluded_columns 结构化 + 被排除列不得出现在库里 P1。"""
    out = []
    conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    tabs = [r[0] for r in conn.execute("select name from sqlite_master where type='table'")]
    hits = []
    for t in tabs:
        if not _is_val_table(t):
            continue
        feats = [r[0] for r in conn.execute(f'select distinct feature from "{t}"')]
        groups = {}
        for f in feats:
            groups.setdefault(_norm_feat(f), set()).add(f)
        for k, v in groups.items():
            if len(v) > 1:
                hits.append(f'{t}: ' + ' | '.join(sorted(v)))
    if hits:
        out.append(f'D51 特征名折叠后重复 {len(hits)} 组：' + '; '.join(hits[:5]) + ' !!')
    else:
        out.append('D51 特征名折叠后重复 0 组 .')
    row = conn.execute("select v from meta where k='excluded_columns'").fetchone()
    if row is None:
        out.append('D52 meta.excluded_columns 缺失 !!')
    else:
        try:
            items = json.loads(row[0])
        except Exception:
            items = None
        if not isinstance(items, list):
            out.append('D52 meta.excluded_columns 不是 JSON 数组 !!')
        else:
            bad = [i for i in items if not isinstance(i, dict) or not str(i.get('reason', '')).strip()]
            still = []
            for it in items:
                col = (it or {}).get('column') if isinstance(it, dict) else None
                if not col:
                    continue
                for t in tabs:
                    cols = [r[1] for r in conn.execute(f'pragma table_info("{t}")')]
                    if col in cols:
                        still.append(f'{t}.{col}')
            if bad:
                out.append(f'D52 excluded_columns 有 {len(bad)} 条缺 reason !!')
            if still:
                out.append(f'D52 已排除的列仍在库里：{still} !!')
            if not bad and not still:
                out.append(f'D52 excluded_columns {len(items)} 条结构化且列已不在库 .')
    # 被排除列不得留在 clin：clin 里若还有「自由文本报告」列，靠 D52 的 still 报
    conn.close()
    return out



def d53_placeholder_values(path):
    """D53 占位行（9 段 uid）若带源记录却值列全空 -> P1（静默清空）。"""
    out = []
    conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    cols = [r[1] for r in conn.execute('pragma table_info(clin)')]
    BASE = {'family_uid', 'period_month', 'month_ix', 'period_source', 'unk_seq', 'observed_on',
            'merged_n', 'src_id', 'src_row', 'cohort'}
    vcols = [c for c in cols if c not in BASE]
    ph = "cast(substr(family_uid, instr(family_uid,'-')+1) as integer) >= 900000"
    total = conn.execute(f'select count(*) from clin where {ph}').fetchone()[0]
    if not total:
        out.append('D53 占位行 0 行 .')
        conn.close()
        return out
    wl = set()
    r = conn.execute("select v from meta where k='name_only_uids'").fetchone()
    if r and r[0]:
        try:
            wl = set(json.loads(r[0]))
        except Exception:
            wl = set()
    CH = 200
    withval_ids, cells = set(), 0
    for i in range(0, len(vcols), CH):
        sub = vcols[i:i + CH]
        nn = ' or '.join(f'"{c}" is not null' for c in sub)
        withval_ids.update(r[0] for r in conn.execute(f'select rowid from clin where {ph} and ({nn})'))
        cells += conn.execute('select coalesce(sum(n),0) from (select (' +
                              ' + '.join(f'("{c}" is not null)' for c in sub) +
                              f') as n from clin where {ph})').fetchone()[0] or 0
    withval = len(withval_ids)
    emp_rows = []
    for r in conn.execute(f'select rowid, family_uid from clin where {ph} and merged_n>0'):
        if r[0] not in withval_ids:
            emp_rows.append(r[1])
    empty = len([u for u in emp_rows if u not in wl])
    empty_wl = len(emp_rows) - empty
    msg = (f'D53 占位行 {total} 行，其中带值 {withval} 行（共 {cells} 个值格），'
           f'有源记录却全空 {empty} 行')
    if empty_wl:
        msg += f'（另有 {empty_wl} 行已由 meta.name_only_uids 说明：仅姓名、无临床值）'
    out.append(msg + (' !!' if empty else ' .'))
    if empty:
        uids = [u for u in emp_rows if u not in wl][:8]
        out.append('   !! 样例 uid：' + ', '.join(uids))
    conn.close()
    return out


def d54_phi_valueset(path, fam_db, scope=None):
    """D54（lead 裁决：行级对齐，不是数次数）。
    P0 真泄漏：某格的值 == 该行 family_uid 名下的 id_number.value / id.phone / id_card / address。
    P2 巧合：格值等于**别人**的号码 → 只报计数，不报警。
    键列从 dict.role='key' 读（不写死名单）；结构列 family_uid 恒跳过。
    """
    out = []
    own = {}          # uid -> set(values)
    every = set()     # 全部号码值（用于巧合桶）
    fc = sqlite3.connect(f'file:{fam_db}?mode=ro', uri=True)
    try:
        for uid, col, v in fc.execute(
                "select family_uid, 'id_number', value from id_number where value is not null"):
            v = str(v).strip()
            if len(v) >= 4:
                own.setdefault(uid, set()).add(v)
                every.add(v)
        for col in ('phone', 'id_card', 'address'):
            for uid, v in fc.execute(f'select family_uid, {col} from id where {col} is not null and {col}<>""'):
                v = str(v).strip()
                if len(v) >= 4:
                    own.setdefault(uid, set()).add(v)
                    every.add(v)
    except sqlite3.Error as e:
        fc.close()
        return [f'D54 读家族库失败：{e} !!']
    fc.close()
    # 键列：dict.role='key'
    keycol = set()
    try:
        fc = _dict_ro()
        # 键列：项目 scope + 家族 scope 都要读（id.subject_label 等结构列登记在 family scope）
        if scope:
            keycol = {r[0].lower() for r in fc.execute("select column_name from dict where role='key' and scope in (?, 'family')", (scope,))}
        else:
            keycol = {r[0].lower() for r in fc.execute("select column_name from dict where role='key'")}
        fc.close()
    except sqlite3.Error:
        pass
    conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    p0, coincidence, coin_cols = [], 0, {}
    for (t,) in conn.execute("select name from sqlite_master where type='table'"):
        cols = [(r[1], (r[2] or '').upper()) for r in conn.execute(f'pragma table_info("{t}")')]
        names = {c.lower() for c, _ in cols}
        if 'family_uid' not in names:
            continue
        for c, ty in cols:
            lc = c.lower()
            if lc in ('family_uid',) or lc in keycol:
                continue
            try:
                rows = conn.execute(f'select family_uid, "{c}" from "{t}" where "{c}" is not null').fetchall()
            except sqlite3.Error:
                continue
            n0 = 0
            n2 = 0
            for uid, v in rows:
                if not isinstance(v, str):
                    continue
                v = v.strip()
                if len(v) < 4:
                    continue
                sv = own.get(uid)
                if sv and v in sv:
                    n0 += 1
                elif v in every:
                    n2 += 1
            if n0:
                p0.append((t, c, n0))
            if n2:
                coincidence += n2
                coin_cols[c] = coin_cols.get(c, 0) + n2
    conn.close()
    out.append(f'D54 行级对齐：家族库号码值 {len(every)} 个、一人一名下集合 {len(own)} 人')
    if p0:
        for t, c, n in p0:
            out.append(f'   !! {t}.{c} 有 {n} 格等于**本行自己的**号码 → P0 泄漏')
        out.append('   !! D54 存在 P0 命中')
    else:
        out.append('   P0 行级泄漏 0 .')
    if coincidence:
        top = ', '.join(f'{c}={n}' for c, n in sorted(coin_cols.items(), key=lambda x: -x[1])[:5])
        out.append(f'   P2 巧合 {coincidence} 格（值是别人的号码，不报警）：{top}')
    return out


def d64_header_rows(path):
    """D64：凡**确实丢了表头行**的 sheet（有 header 列且为空 / header 含 #n / __nohdr__ /
    note 写「表头行丢失」「首行即」），meta.header_rows 必须有条目 `src_id=<id>#<sheet>`
    （值 **1 基**行号）；缺条目 → P1。src 无 header 列（老库）时不判，按需存在。"""
    conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    meta = {k: v for k, v in conn.execute('select k, v from meta')}
    try:
        data = json.loads(meta.get('header_rows') or '{}')
    except ValueError:
        conn.close()
        return ['D64 meta.header_rows 不是合法 JSON !!'], 1
    cols = [c[1] for c in conn.execute('pragma table_info(src)')]
    if 'header' not in cols:
        conn.close()
        return ['D64 src 无 header 列（旧库），按需跳过 .'], 0
    miss, n_lost = [], 0
    for sid, rel, note, hdr in conn.execute(
            "select src_id, rel_path, note, coalesce(header,'') from src"):
        rel, note, hdr = rel or '', note or '', hdr or ''
        sheet = rel.split('#', 1)[1] if '#' in rel else ''
        h = hdr.strip()
        lost = (h == '') or ('#n' in h) or ('__nohdr__' in h) or ('nohdr' in note.lower()) \
            or ('表头行丢失' in note) or ('首行即' in note)
        if not lost:
            continue
        n_lost += 1
        if f'src_id={sid}#{sheet}' not in data:
            miss.append(f'src_id={sid}#{sheet}')
    conn.close()
    if miss:
        return [f'D64 表头行丢失 {n_lost} 张、缺 header_rows {len(miss)} 条：'
                + '; '.join(miss[:5]) + (' …' if len(miss) > 5 else '') + ' !!'], len(miss)
    return [f'D64 表头行丢失 {n_lost} 张，header_rows {len(data)} 条 .'], 0


def d55_relative_time(path):
    """D55：相对时间列（postop_day/followup_month/relative_*）dict 必须写 unit 与 time_origin；
    若 meta.date_time_mode 声明 only-relative 而 clin 里有非 UNK 的 period_month → P0（自相矛盾）。"""
    conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    fam = _dict_ro()
    rows, bad = [], 0
    cols = [r[1] for r in conn.execute('pragma table_info(clin)')]
    rel = [c for c in cols if c in ('postop_day', 'followup_month') or c.startswith('relative_')]
    for c in rel:
        d = fam.execute("select unit, description from dict where scope=? and table_name='clin' and column_name=?",
                        (f'proj:{path.parent.name}', c)).fetchone()
        unit = (d[0] if d else None) or ''
        desc = (d[1] if d else '') or ''
        if not unit:
            rows.append(f'!! {c}: dict.unit 为空（相对时间必须写单位）')
            bad += 1
        if 'time_origin' not in desc:
            rows.append(f'!! {c}: dict.description 未写 time_origin（零点未声明）')
            bad += 1
        else:
            n = conn.execute(f'select count("{c}") from clin').fetchone()[0]
            rows.append(f'{c}: 非空 {n} 行，unit={unit or "（空）"}，time_origin 已登记')
    mode = conn.execute("select v from meta where k='date_time_mode'").fetchone()
    if mode and mode[0] == 'relative_only_no_anchor':
        n = conn.execute("select count(*) from clin where period_month<>'UNK'").fetchone()[0]
        if n:
            rows.append(f'!! 声明 only-relative 但有 {n} 行 period_month 非 UNK（相对量被当日期用）')
            bad += 1
    if not rel:
        rows.append('无相对时间列')
    fam.close()
    conn.close()
    return rows, bad


def d68_mtime_period(path):
    """D56：period_month 若等于 meta.ingest_batch 的批次日（YYYY-MM）→ P0（把文件 mtime 当时点）。"""
    conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    rows, bad = [], 0
    b = conn.execute("select v from meta where k='ingest_batch'").fetchone()
    if not b:
        rows.append('meta.ingest_batch 未记录（仅溯源用，可选）')
    else:
        months = set(re.findall(r'(\d{4}-\d{2})', b[0]))
        for m in sorted(months):
            n = conn.execute("select count(*) from clin where period_month=?", (m,)).fetchone()[0]
            if n:
                rows.append(f'!! period_month={m} 有 {n} 行，与 ingest_batch 同日 → 疑似用 mtime 造时点')
                bad += 1
        rows.append(f'ingest_batch={b[0]}；与 period_month 交集 {bad} 条')
    conn.close()
    return rows, bad

_EXP = {}


def d70(path, is_proj):
    """D58：库内表结构与 SCHEMA 的 DDL 逐列比对（缺表/缺列/类型不符 → P0）。"""
    import ddl_drift
    if not _EXP:
        _EXP.update(ddl_drift.expected_sets())
    exp = _EXP['project' if is_proj else 'family']
    probs = ddl_drift.check_db(str(path), exp)
    return [f'{k} {t}.{c} {d}'.strip() for k, t, c, d in probs]



DBROOT = pathlib.Path(os.environ.get('DB5T_DATA_ROOT') or r'D:\MyProjects\_DataBase')

_BLOB_PTR = re.compile(r'^blob:(?P<cont>[^@]+)@(?P<date>[^:]*):src_id=(?P<sid>\d+)#(?P<sheet>.*)$')


def _has_src(db_path):
    """旧容器判据：有 src 表（core-6t）。5t 家族库没有 src。"""
    try:
        with sqlite3.connect(f'file:{db_path}?mode=ro', uri=True) as c:
            return bool(c.execute("select 1 from sqlite_master where type='table' and name='src'").fetchone())
    except sqlite3.Error:
        return False

def _fam_of(path):
    """家族名：stage/<fam>/... 或 _DataBase/<fam>/<slug>/<slug>db 两种根都认。"""
    s = str(path).replace('\\', '/')
    if '/stage/' in s:
        return s.split('/stage/')[1].split('/')[0]
    return pathlib.Path(path).parent.parent.name


def _old_container(fam):
    """切库后旧 core-6t 库叫 <fam>db_6t；未切库时叫 <fam>db。取带 src 表且 src 有 blob 列的那个。"""
    for name in (f'{fam}db_6t', f'{fam}db'):
        p = DBROOT / fam / '_PHI' / name
        if not p.exists():
            continue
        try:
            c = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
            cols = [r[1] for r in c.execute('pragma table_info(src)')]
            c.close()
            if 'blob' in cols:
                return p
        except sqlite3.Error:
            continue
    return None


def d62_blob_ptr(path):
    """D62：blob 指针可解析。
    跨族两段式 `blob:<容器>@<日>:src_id=<n>#<sheet>`：容器存在 / src_id 可查 / sha 一致，任一不符 → P1。
    同族旧式 `blob:<fam>/<slug>/<file>#<sheet>`：
      - 原件存在但 sha 不符 → **P0**（原件可重抽、不等即有人在库里改过值）；
      - 原件不存在 → 解旧库 blob，与 `src.sha256` 比：一致记「快照」，并要求该行有
        `qc(SOURCE_SNAPSHOT_ONLY)`；不一致或旧库查不到 → P1。
    """
    out, bad, p0 = [], 0, 0
    if not path.exists():
        return out, bad, p0
    f = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    rows = f.execute("select src_id,rel_path,sha256 from src where rel_path like 'blob:%'").fetchall()
    try:
        for sid, det in f.execute("select src_id, detail from qc where code='SOURCE_SNAPSHOT_ONLY'"):
            pass
    except sqlite3.OperationalError:
        pass
    qc_rows = [r for r in f.execute("select scope,table_name,column_name,code,detail from qc")
               if r[3] == 'SOURCE_SNAPSHOT_ONLY']
    f.close()
    if not rows:
        return ['无 blob 指针'], 0, 0
    fam = _fam_of(path)
    caches, snap, snap_noqc = {}, 0, 0
    for sid, rel, s_sha in rows:
        m = _BLOB_PTR.match(rel or '')
        if not m:
            if (rel or '').startswith('blob:') and '#' in (rel or '') and '@' not in rel:
                raw = rel[5:].split('#', 1)[0]
                sheet = rel.split('#', 1)[1]
                fp = DBROOT / raw
                if fp.exists():
                    import hashlib
                    h = hashlib.sha256(fp.read_bytes()).hexdigest()
                    if s_sha and h != s_sha:
                        out.append(f'src {sid} 原件 sha 不符（P0）：{raw}')
                        p0 += 1
                    continue
                # 原件不在 → 旧库快照
                odb = _old_container(fam)
                if not odb or not odb.exists():
                    out.append(f'src {sid} 旧库不存在，无法验快照：{odb}')
                    bad += 1
                    continue
                if fam not in caches:
                    oc = sqlite3.connect(f'file:{odb}?mode=ro', uri=True)
                    import hashlib
                    import zlib
                    got = []
                    for r in oc.execute('select src_id, sha256, blob from src'):
                        got.append((r[0], r[1], 0))
                        if r[2]:   # 也认「解压后 TSV 的 sha256」与「压缩 blob 字节的 sha256」
                            got.append((r[0], hashlib.sha256(r[2]).hexdigest(), 0))
                            try:
                                got.append((r[0], hashlib.sha256(zlib.decompress(r[2])).hexdigest(), 0))
                            except Exception:
                                pass
                    try:      # curated 工作簿登记在 doc 表，不在 src 表
                        got += [(0, r[0], 0) for r in oc.execute('select sha256 from doc')]
                    except sqlite3.OperationalError:
                        pass
                    oc.close()
                    caches[fam] = got
                cand = [r for r in caches[fam] if r[1] and r[1] == s_sha]
                if not cand:
                    # 容器整体丢失（被覆盖 / 未保留）：源快照已不可比对。
                    # 允许用 qc(SNAPSHOT_CONTAINER_LOST) 显式记账，代价是这条来源永久失去可复验性；
                    # 所以只报数、报告单列，不许拿它掩盖「容器在盘但 sha 不符」。
                    with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as _c:
                        lost = {int(q[0]) for q in _c.execute(
                            "select column_name from qc where code='SNAPSHOT_CONTAINER_LOST'"
                            " and column_name glob '[0-9]*'")}
                    if sid in lost:
                        out.append(f'~  src {sid} 快照容器已丢失（qc 已记账，不可复验）：{raw}#{sheet}')
                        continue
                    out.append(f'src {sid} 快照 sha 在旧库查不到：{raw}#{sheet}')
                    bad += 1
                    continue
                snap += 1
                if not any(str(sid) in (q[4] or '') for q in qc_rows):
                    snap_noqc += 1
                continue
            out.append(f'src {sid} 指针不合法：{rel[:80]}')
            bad += 1
            continue
        cont, old = m.group('cont'), int(m.group('sid'))
        cfam = cont[:-2] if cont.endswith('db') else cont
        cpath = DBROOT / cfam / '_PHI' / cont
        # 切库后 `<fam>db` 已换成 5t 家族库（无 src 表），旧容器是 `<fam>db_6t`。
        # 两段式指针若指向同名旧容器，必须回落到 _6t，否则「容器在但查不到」会被误判成缺表崩溃。
        if cpath.exists() and not _has_src(cpath):
            alt = cpath.with_name(cont + '_6t')
            if alt.exists() and _has_src(alt):
                cpath = alt
        if not cpath.exists():
            out.append(f'src {sid} 容器缺失：{cpath}')
            bad += 1
            continue
        if cont not in caches:
            c = sqlite3.connect(f'file:{cpath}?mode=ro', uri=True)
            caches[cont] = [r for r in c.execute('select src_id, sha256 from src')]
            c.close()
        hit = [r for r in caches[cont] if r[0] == old]
        if not hit:
            out.append(f'src {sid} 容器 {cont} 无 src_id={old}')
            bad += 1
            continue
        if s_sha and hit[0][1] and s_sha != hit[0][1]:
            out.append(f'src {sid} sha 不一致：本库 {s_sha[:10]}… vs 容器 {hit[0][1][:10]}…')
            bad += 1
    out.append(f'blob 指针 {len(rows)} 条：跨族 {len(rows) - snap - snap_noqc if False else len(rows) - snap}，'
               f'同族快照 {snap}（其中缺 SOURCE_SNAPSHOT_ONLY qc {snap_noqc}）'
               + (f'，不符 {bad}' if bad else '，一致') + (f'，P0 {p0}' if p0 else ' .'))
    if snap_noqc:
        bad += snap_noqc
        out.append(f'D62 快照行缺 qc(SOURCE_SNAPSHOT_ONLY)：{snap_noqc} 行 !!')
    return out, bad, p0


def _registered_id_collisions():
    """读各子库 qc 表里已登记的 ID_COLLISION（scope='id_number'）。

    豁免必须「逐值」登记：写一条泛泛的 qc 就放行全部共享，等于把门禁关掉。
    值有两种写法：
      · `sha256:<16 hex>`（推荐）——登记处不出现原始号码，PHI 值级扫描不会把自己的登记当成泄漏；
      · 原始号码（旧写法，兼容保留）——会被 `idnum_leak` 判 IDNUM_LEAK，因为它确实是一次裸号复制。
    """
    reg = set()
    base = FAM_DB.parent
    if base.name == '_PHI':          # 家族库在 <fam>/_PHI/<fam>db，项目库在 <fam>/<slug>/ 下
        base = base.parent
    if not base.exists():
        return reg
    for d in base.iterdir():
        if not d.is_dir():
            continue
        for db in d.glob('*db'):
            try:
                c = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
                if not c.execute("select 1 from sqlite_master where name='qc'").fetchone():
                    c.close()
                    continue
                for (val,) in c.execute(
                        "select column_name from qc where code='ID_COLLISION'"
                        " and scope='id_number' and column_name is not null"
                        " and (status is null or status in ('open','fixed'))"):
                    reg.add(str(val))
                c.close()
            except sqlite3.Error:
                continue
    return reg


def d75_id_triple_unique():
    """D70：(kind,issuer,value) 在 0/8 段真身份上必须唯一；命中 9 段占位只报数。
    占位共享号码属正常（多个无名行共用同一门诊号/样本号），只写 qc 计数，不判 P0。"""
    out, bad, ph_groups, reg_hit, checked = [], 0, [], [], 0
    REG = _registered_id_collisions()
    with sqlite3.connect(f'file:{FAM_DB}?mode=ro', uri=True) as c:
        rows = c.execute("select kind, issuer, value, family_uid from id_number").fetchall()
    agg = {}
    for kind, iss, val, uid in rows:
        agg.setdefault((kind, iss, val), []).append(uid)
    def ph(u):
        return int(u.split('-')[1][0]) >= 9
    for (kind, iss, val), uids in agg.items():
        uniq = set(uids)
        if len(uniq) <= 1:
            continue
        checked += 1
        real = [u for u in uniq if not ph(u)]
        if real:
            h = 'sha256:' + hashlib.sha256(str(val).strip().encode('utf-8')).hexdigest()[:16]
            if str(val) in REG or h in REG:
                reg_hit.append((kind, iss, val, len(real)))
                continue
            bad += 1
            if len(out) < 8:
                out.append(f"  !! P0 D70 真身份号码被多个人共用 {kind}/{iss}/{val} -> {len(real)} 人")
        else:
            ph_groups.append((kind, iss, val, len(uniq)))
    out.append(f'  D75 (kind,issuer,value)：检查 {checked} 组，违规 {bad} 组（真身份）；占位共享 {len(ph_groups)} 组（只报数）')
    if reg_hit:
        out.append(f'    · 其中 {len(reg_hit)} 组已登记 qc(ID_COLLISION) 逐值豁免（不判 P0）：'
                   + ', '.join(f'{r[2]}→{r[3]}人' for r in reg_hit[:3]))
    if ph_groups:
        worst = max(ph_groups, key=lambda x: x[3])
        out.append(f'    · 占位共享最重 {worst[0]}/{worst[2]} -> {worst[3]} 个占位')
    return out, bad, len(ph_groups)


def d63_uid_segments():
    """D63：uid 段 ↔ (meta.subject_type, id.status) 三元映射，任一不符 P0。

    段 0 = human 真实（keyed_full|keyed_partial）；8 = animal 真实（keyed_animal）；
    9 = 占位（label_only|label_only_omics）。
    """
    out, bad, soft = [], 0, 0
    if not FAM_DB.exists():
        return out, bad
    f = sqlite3.connect(f'file:{FAM_DB}?mode=ro', uri=True)
    mk = dict(f.execute('select k,v from meta').fetchall())
    if mk.get('no_data') == '1':
        # 显式声明「该家族无数据」是第一条真值，不是缺席；不许用冒名 subject_type 顶
        f.close()
        return ['~  无数据家族（meta.no_data=1）：跳过身份类检查'], 0
    idst = {u: (st, nm) for u, st, nm in
            f.execute('select family_uid,id_status,name from id').fetchall()}
    f.close()
    try:
        stype = json.loads(mk.get('subject_types') or '{}')
    except Exception:
        stype = {}
    if not stype:
        # 缺席不等于通过：判不了要判成「判不了」，否则这个键一丢，D63 就静默变成绿灯
        # （LC 就这样带着「0 段 1,173 人 label_only」跑过了一整轮验收）。
        return ['!! P1 meta.subject_types 缺失，D63 无法判定（不等于通过）'], 1
    for slug, p in PROJ:
        if not p.exists():
            continue
        typ = stype.get(slug) or 'unknown'
        c = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
        uids = [r[0] for r in c.execute('select family_uid from person').fetchall()]
        c.close()
        for u in uids:
            seg = (u.split('-')[1][0] if '-' in u and len(u.split('-')[1]) >= 6 else '?')
            st, nm = idst.get(u, (None, None))
            if seg == '0' and typ == 'human' and st == 'label_only':
                # 只有姓名/源标签、没有任何号码的人：段位是判断题，不是结构题。
                # EC 的拉丁 name 串、EGVB 的 short code 都落在这里——判失败等于逼人
                # 去猜「这个标签算不算身份」，那正是 LC 拆行事故的起点。只报数。
                soft += 1
                continue
            if seg == '0':
                okk = typ == 'human' and st in ('keyed_full', 'keyed_partial')
            elif seg == '8':
                okk = (typ == 'animal' and st == 'keyed_animal')
            elif seg == '9':
                okk = st in ('label_only', 'label_only_omics')
            else:
                okk = False
            if not okk:
                out.append(f'{slug} uid={u} 段={seg} subject_type={typ} status={st}')
                bad += 1
    out.append(f"三段映射检查：{'符合' if not bad else f'{bad} 条不符 !!'}"
               + (f'；0 段仅标签身份 {soft} 人（只报数：既无号码，也无姓名/拉丁名之外的标识）' if soft else ''))
    return out, bad



def d34_registry(fam, fam_db):
    """D68 双向登记门：库在账不在 / 账在库不在 → P0。"""
    base = STAGE / fam
    if not base.exists():
        return []
    out, miss = [], []
    reg = {r[0]: r[1] for r in sqlite3.connect(f'file:{fam_db}?mode=ro', uri=True).execute(
        'select slug, db_rel_path from ref_project')}
    on_disk = {}
    for d in sorted(base.iterdir()):
        if not d.is_dir() or d.name == '_PHI':
            continue
        f = d / (d.name + 'db')
        if f.exists():
            on_disk[d.name] = f
    for slug, f in on_disk.items():
        if slug not in reg:
            out.append(f'  !! P0 D68 {fam}/{slug}/{slug}db 存在但 ref_project 无此行（库在账不在） -> 1')
            miss.append(f'- {fam}/{slug}: 库存在、ref_project 缺行')
    for slug, rel in reg.items():
        if slug not in on_disk:
            out.append(f'  !! P0 D68 ref_project 有 {slug} 但 {fam}/{slug}/{slug}db 不存在（账在库不在） -> 1')
            miss.append(f'- {fam}/{slug}: ref_project 有行、库文件缺失')
    if not out:
        out.append(f'  D68 登记一致：磁盘 {len(on_disk)} 个库 / ref_project {len(reg)} 行 .')
    if miss:
        p = OUT / 'ref_project_missing.md'
        p.parent.mkdir(parents=True, exist_ok=True)
        old = p.read_text(encoding='utf-8') if p.exists() else '# ref_project 双向登记缺口\n'
        p.write_text(old.rstrip() + '\n' + '\n'.join(miss) + '\n', encoding='utf-8')
    return out


def d71_seg9_idnum():
    """D71（P2，只报数）：9 段人物持有患者级号码 → 「可提升」候选清单。

    9 段的定义是「没有患者级号码」；一旦 9 段人物在 id_number 里有行，两者必有一错：
    要么段位判错（有号就该进 0 段），要么那个值根本不是跨机构号码（项目内标签、批内序号、
    孔位编号——今天 HZ 的 `Ba##`、SSD 的 `编号` 各撞了一次）。

    这条不替代 D63（D63 查 status↔段位），它查的是「号码表里混进了非号码」。
    修法有两种，按证据选：真号码 → 把人挪进 0 段；项目内标签 → 撤到 clin 的 aux 列。
    """
    out, bad, checked = [], 0, 0
    with sqlite3.connect(f'file:{FAM_DB}?mode=ro', uri=True) as c:
        try:
            rows = c.execute(
                "select n.kind, n.issuer, count(*), count(distinct n.family_uid) "
                "from id_number n where substr(n.family_uid, instr(n.family_uid,'-')+1, 1) = '9' "
                # §8.1 本来就允许 9 段记录带 sample 号（样本级命名空间），所以只查患者级种类：
                # 一个占位人身上挂着住院号，等于「没有患者级键」这句话不成立。
                "and n.kind in ('inpatient','outpatient','mrn','pathology') "
                "group by 1,2 order by 3 desc").fetchall()
        except sqlite3.Error as e:      # 老库没有 id_number 之类
            return [f'  D71 跳过（{e}）'], 0
    checked = sum(r[2] for r in rows)
    if not rows:
        return ['  D71 9 段人物持有患者级号码：检查 0 行，违规 0 行 .'], 0
    for kind, iss, n, nu in rows:
        bad += n
        if len(out) < 8:
            out.append(f'  P2 D71 9 段人物持有患者级号码：kind={kind} issuer={iss} {n} 行 / {nu} 人'
                       f'（§8.1 允许占位带号码；若该号确实唯一指向一人，可提升到 0 段做 keyed）')
    out.append(f'  D71 9 段人物持有患者级号码：检查 {checked} 行，违规 {bad} 行（只报数，不判失败——段位是判断题）')
    return out, 0



def _fam_db_of(proj_db):
    """项目库 -> 同家族 `_PHI/<fam>db`（gates 里两种根都认）。"""
    p = pathlib.Path(proj_db)
    fam = p.parent.parent.name
    return p.parent.parent / '_PHI' / (fam + 'db')


def d72_identity_grain():
    """D72（P1）：段位与「身份粒度」必须相容。

    段位不是「有没有名字」的问题，是「一个身份代表什么」的问题：
      SCC 一个身份 = 一个病理标本（标本行当然带病人姓名）→ 9 段正确；
      PCOS 一个身份 = 一个真人（有名无号）→ 必须在 0 段。
    所以由项目声明 `identity_grain`，门禁只查这条声明与库内事实是否相容：

      person        → 带姓名或有患者级号码的身份必须在 0/8 段；
                      9 段只许「既无姓名也无患者级号码」的占位行
      specimen/label/exam/sample
                    → 身份必须在 9 段；落在 0/8 段只提示（P2 只报数）
      mixed         → 需 grain_note，只报数
    """
    PAT = ('inpatient', 'outpatient', 'mrn', 'pathology')
    out, bad = [], 0
    for slug, p in PROJ:
        if not p.exists():
            continue
        try:
            with sqlite3.connect(f'file:{p}?mode=ro', uri=True) as c:
                mk = dict(c.execute('select k,v from meta').fetchall())
                uids = [r[0] for r in c.execute('select family_uid from person').fetchall()]
        except sqlite3.Error:
            continue
        grain = (mk.get('identity_grain') or '').strip()
        if grain == 'mixed':
            out.append(f'  D72 {slug} grain=mixed（{mk.get("grain_note", "未写 grain_note")}），只报数')
            continue
        if grain not in ('person', 'specimen', 'exam', 'sample', 'label'):
            bad += 1
            out.append(f'  !! P1 D72 {slug} 未声明 meta.identity_grain（person|specimen|exam|sample|label|mixed）')
            continue
        try:
            with sqlite3.connect(f'file:{_fam_db_of(p)}?mode=ro', uri=True) as f:
                named = {r[0] for r in f.execute("select family_uid from id where name is not null and trim(name)<>''")}
                nummed = {r[0] for r in f.execute(
                    "select distinct family_uid from id_number where kind in (%s)" % ','.join('?'*len(PAT)), PAT)}
        except sqlite3.Error:
            continue
        def seg(u):
            return (u.split('-')[1][:1] if '-' in u and len(u.split('-')[1]) >= 6 else '?')
        ppl = [u for u in uids if u in named or u in nummed]
        if grain == 'person':
            wrong = [u for u in ppl if seg(u) in ('9', '?')]
            if wrong:
                bad += len(wrong)
                out.append(f'  !! P1 D72 {slug} grain=person 但 {len(wrong)} 个「有名或有号」的身份在 9 段'
                           f'（例 {wrong[0]}）→ 升 0 段')
            else:
                out.append(f'  D72 {slug} grain=person：检查 {len(ppl)} 个身份，违规 {len(wrong)} 个（0 段违规 0 / 9 段违规 {len(wrong)}）')
        else:
            stray = [u for u in ppl if seg(u) in ('0', '8')]
            if stray:
                out.append(f'  D72 {slug} grain={grain}，{len(stray)} 个有名身份在 0 段（只报数，例 {stray[0]}）')
            else:
                out.append(f'  D72 {slug} grain={grain}，段位相容 .')
    return out, bad


def d73_name_label(path):
    """D73（只报数）：`id.name` 不得是合成标签（Subject12 / sub003 / Case7 / P10 这类）。
    有人名≠有身份，把工具生成的标签写进姓名字段，报告里就会出现「患者 Subject1」这种假人。
    """
    out, n = [], 0
    if not path.exists():
        return out, 0
    try:
        with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as c:
            rows = c.execute("select family_uid, name from id where name is not null").fetchall()
    except sqlite3.Error:
        return out, 0
    pat = re.compile(r'(?i)^(subject|sub|case|sample|patient|pt|p|s|mice|rat|no)[\s_\-]*\d+$')
    bad = [r for r in rows if pat.match((r[1] or '').strip())]
    if bad:
        out.append(f'id.name 为合成标签 {len(bad)} 条（例 {bad[0][0]}:{bad[0][1]}）')
        n = len(bad)
    return out, n


def d74_meta_keys(path):
    """D74（只报数）：家族库 meta 必备键是否齐（schema_version / family / built_at）。

    缺键不脏数据，但会让「这个库按哪版 SCHEMA 建」变成不可知——D70 比的是当前试点
    SCHEMA，旧版建的库若又没自述版本，结构一致也只是巧合。
    """
    if not path.exists():
        return [], 0
    c = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    t = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
    if 'meta' not in t:
        c.close()
        return [], 0
    mk = dict(c.execute('select k,v from meta').fetchall())
    c.close()
    if mk.get('no_data') == '1':
        return [], 0
    miss = [k for k in ('schema_version', 'family', 'built_at') if not mk.get(k)]
    if not miss:
        return [], 0
    return [f'meta 缺必备键：{", ".join(miss)}（补齐后重跑 fix_sha）'], len(miss)



def d76_named_seg0(fam_db):
    """D76（P1）：0 段且 id_status='label_only' 却 id.name 为空 → P1。

    label_only 的字面意思是「身份由姓名承载」。没有姓名还留 0 段，等于让
    「没认出身份」冒充「已识别的匿名者」，报告里就分不清「这 N 例里 m 例身份不明」。
    既无名也无号属 9 段占位（第七轮口径）。
    """
    if not fam_db.exists():
        return [], 0
    f = sqlite3.connect(f'file:{fam_db}?mode=ro', uri=True)
    try:
        mk = dict(f.execute('select k,v from meta').fetchall())
    except sqlite3.OperationalError:
        f.close()
        return [], 0
    if mk.get('no_data') == '1':
        f.close()
        return [], 0
    # 只判「一个身份标签都没有」的：name 空 且 subject_label 空或等于自身 uid。
    # EC 的拉丁名在 subject_label、MHE_PA 的 `ly_HERAD:1` 行标签也都是合法的标签载体，
    # 判它们等于要求把「有标签但没中文名」的人赶进占位段。
    rows = f.execute("""select family_uid, coalesce(subject_label,'') from id
        where cast(substr(family_uid, instr(family_uid,'-')+1) as integer) < 800000
          and id_status = 'label_only' and coalesce(trim(name),'') = ''
          and (coalesce(trim(subject_label),'') = '' or trim(subject_label) = family_uid)""").fetchall()
    f.close()
    out = [f'0 段无名标签身份 {u}（subject_label={sl or "-"}）' for u, sl in rows]
    return out, len(rows)



def d77_orphan_ids(fam_dir, fam_db, write_csv=True):
    """D77（P1，只报数）：家族库里未被任何项目 person/clin/_modules_* 引用的 id 行。

    没有任何门在查「id 里这行到底有没有人」，所以零引用身份可以一直躺着。
    这里只报数并出 csv（默认写 `{DEL}\\gates\\orphan_ids_<FAM>.csv`；只许在 DEL 内新建，
    可用 `--csv-dir` 或环境变量 `DB5T_CSV_DIR` 改落点），留/删由人按两条判据定性：
    数据只在 excluded_sheets 里 -> 留行 + qc(IDENTITY_WITHOUT_DATA)；任何表都找不到 -> 删行。
    """
    if not fam_db.exists():
        return [], 0
    f = sqlite3.connect(f'file:{fam_db}?mode=ro', uri=True)
    try:
        ids = {r[0]: r for r in f.execute(
            'select family_uid, id_status, coalesce(name,\'\'), coalesce(subject_label,\'\'), coalesce(note,\'\') '
            'from id').fetchall()}
    except sqlite3.OperationalError:
        f.close()
        return [], 0
    f.close()
    used = set()
    for sub in sorted(fam_dir.iterdir()) if fam_dir.exists() else []:
        db = sub / (sub.name + 'db')
        if not (sub.is_dir() and db.exists()):
            continue
        try:
            c = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
        except sqlite3.OperationalError:
            continue
        for (t,) in c.execute("select name from sqlite_master where type='table'"):
            if t in ('person', 'clin') or t.startswith('_modules_'):
                try:
                    used.update(r[0] for r in c.execute(f'select distinct family_uid from "{t}" '
                                                        'where family_uid is not null'))
                except sqlite3.OperationalError:
                    pass
        c.close()
    orphans = [u for u in ids if u not in used]
    out = []
    if write_csv and orphans:
        import csv
        p = _csv_out_dir() / f'orphan_ids_{fam_db.parent.parent.name}.csv'
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open('w', encoding='utf-8-sig', newline='') as fh:
            w = csv.writer(fh)
            w.writerow(['family_uid', 'seg', 'id_status', 'name', 'subject_label', 'note'])
            for u in sorted(orphans):
                st, nm, sl, nt = ids[u][1], ids[u][2], ids[u][3], ids[u][4]
                w.writerow([u, u.split('-')[1][0], st, nm, sl, nt])
        out.append(f'明细：{p.name}')
    return out, len(orphans)

def d78_dict_provenance(fam_db):
    """D78（P1）：`clin` / `_modules_<mod>` 的每个值列，在家族库 dict 里必须有行且 `source` 非空。

    这条是被「第五次说了没落盘」逼出来的：OC `llj_OV_2` 把三张表的同名变量并成 45 列，
    报告写「aliases 记了三个源列名」，库里 `select count(*) from dict where aliases<>''` = 0、
    `source` 全 NULL。合并列没有 `source`，下一个读库的人无法回答「这列从哪张表来、覆盖了哪几个
    源列」，只能回去读 build 脚本——而 build 脚本不随库走。
    """
    SYS = STRUCT_COLS
    if not fam_db.exists():
        return [], 0
    try:
        f = _dict_ro()
    except sqlite3.Error:
        return [], 0
    out, bad = [], 0
    try:
        for slug, p in PROJ:
            if not p.exists():
                continue
            reg = {}
            # 按 (表名, 列名) 双键登记：`status`/`note`/`kind` 这类列名在 src/qc/clin 里
            # 同时存在，只按列名登记会让后读到的 `src.status`（无 source）覆盖
            # `clin.status`（有 source），把 1 个值列误判成缺溯源（2026-11-25 MHE_PA 实测）。
            # 没有表名的老 dict 行进 byname 兜底。
            byname = {}
            for tn, cn, src in f.execute(
                    "select coalesce(table_name,''), column_name, coalesce(source,'') "
                    "from dict where scope=?", ('proj:%s' % slug,)):
                reg[(tn, cn)] = src
                if not tn:
                    byname[cn] = src
            # 第三层兜底：同名变量跨表共用一行是常态（D88 同理）。长表 `*_value` 的 feature
            # 名往往就是 clin 里已登记过的变量名（age/size_mm…），只按 (表名,列名) 找会全判缺失
            # ——2026-11-28 试点 MM 的 15 个超声 feature 就是这么整批报红的。
            aname = {cn: src for cn, src in f.execute(
                "select column_name, coalesce(source,'') from dict") if (src or '').strip()}
            try:
                c = sqlite3.connect('file:%s?mode=ro' % p, uri=True)
            except sqlite3.Error:
                continue
            try:
                tables = [r[0] for r in c.execute(
                    "select name from sqlite_master where type='table' and (name='clin' "
                    "or (name glob '_modules_*' and name not glob '*_val' "
                    "and name not glob '*_value'))")]
                for t in tables:
                    cols = [r[1] for r in c.execute('pragma table_info("%s")' % t)]
                    miss = [col for col in cols
                            if col not in SYS
                            and not (reg.get((t, col)) or byname.get(col) or aname.get(col) or '').strip()]
                    if miss:
                        bad += len(miss)
                        out.append('  !! P1 %s.%s：%d 个值列缺 dict.source（例 %s）'
                                   % (slug, t, len(miss), miss[0]))
                # 长表：`<mod>_value` 的每一行是一个 feature，它不是「列」而是「行」，
                # 所以 `pragma table_info` 永远看不到它——但 `feature` 才是真正承载变量的那一维。
                # 不查它，等于「列都有溯源、唯独数值从哪来没人知道」（LC lipid 781 行实测）。
                for (vt,) in c.execute(
                        "select name from sqlite_master where type='table' "
                        "and (name glob '*_val' or name glob '*_value')"):
                    try:
                        feats = {str(x[0]) for x in c.execute('select distinct feature from "%s"' % vt)
                                 if x[0] is not None}
                    except sqlite3.Error:
                        continue
                    miss = [ft for ft in feats
                            if ft not in SYS
                            and not (reg.get((vt, ft)) or byname.get(ft) or aname.get(ft) or '').strip()]
                    if miss:
                        bad += len(miss)
                        out.append('  !! P1 %s.%s：%d 个 feature 行缺 dict.source（例 %s）'
                                   % (slug, vt, len(miss), sorted(miss)[0]))
            finally:
                c.close()
    finally:
        f.close()
    return out, bad


def d82_source_format(fam_db):
    """D82（按表分级 + 债务基线）：`dict.source` 不能是占位词，且不可追形态不得超过已记账基线。

    分级与基线口径见 d82.py：clin/src 只认「可追形态」与 `SCHEMA `；`*_value` 长表另允许
    `派生：`（NMR ppm 分箱、PyRadiomics 特征本就不是源列）；结构列（SYS，同 D78）不参与。
    债务基线存家族库 `meta.d82_debt_rows`（JSON），高了判 P1（新债），低了只提示刷新（待修）。
    因此既有 1.5 万行债不阻塞，但库再长出一行不可追 source 会立刻红——这是 C 路线的目的。
    """
    if not fam_db.exists():
        return [], 0, 0, 'ok'
    try:
        f = sqlite3.connect('file:%s?mode=ro' % fam_db, uri=True)
    except sqlite3.Error:
        return [], 0, 0, 'ok'
    try:
        stats = D82.scan(f)
        base = D82.load_baseline(f)
    finally:
        f.close()
    if not stats['total']:
        return ['  · dict 无数据行'], 0, 0, 'ok'
    new, status, detail = D82.compare(stats, base)
    d = stats['debt']
    out = ['  · 检查 %d 行（结构列除外）：可追 %d / SCHEMA %d / 派生 %d / 债 %d'
           % (stats['total'], stats['trace'], stats['schema'], stats['derived'],
              d.get('total', 0)),
           '  · 债分布：clin %d · src %d · *_value %d · 其它 %d'
           % (d.get('clin', 0), d.get('src', 0), d.get('val', 0), d.get('other', 0))]
    cd = stats.get('clin_derived', 0)
    if cd:
        out.append('  · clin 结构派生 %d 行（句内点名依据，只报数；rules「clin 可追口径」）' % cd)
    co = stats.get('clin_olddb', 0)
    if co:
        out.append('  · clin 旧库迁移 %d 行（家族级快照可追，列级原件未登记，只报数）' % co)
    mo = stats.get('other_derived', 0)
    if mo:
        out.append('  · 模块正文派生 %d 行（句内点名 clin.<列> 或 blob 地址，只报数）' % mo)
    top = sorted(stats['tables'].items(), key=lambda kv: -kv[1])[:3]
    if top:
        out.append('  · 债最多：' + '，'.join('%s %d' % (t, n) for (t, _g), n in top))
    fam = fam_db.parent.parent.name
    if base is None:
        out.append('  ~~ 未登记基线：跑 d82_debt.py %s --go 落 meta.%s（待修）'
                   % (fam, D82.KEY))
        return out, 0, stats['total'], 'no-baseline'
    tag = base.get('recorded_on') or '日期未记'
    base_total = base.get('total') or 0
    if status == 'new':
        parts = ['%s +%d' % (D82.LABEL[g], n) for g, n in detail.items()]
        out.append('  !! P1 新增债 %d 行（%s）：现 %d，基线 %d（%s）'
                   % (new, ' · '.join(parts), d.get('total', 0), base_total, tag))
        for g in D82.GRADES:
            out.extend('      %s' % x for x in stats['examples'].get(g, []))
    elif status == 'stale':
        out.append('  ~~ 债 %d < 基线 %d（已销 %d，%s）：跑 d82_debt.py %s --go 刷新（待修）'
                   % (d.get('total', 0), base_total, base_total - d.get('total', 0), tag, fam))
    else:
        out.append('  · 基线 %d（%s）一致：既有债不阻塞，新债即红' % (base_total, tag))
    return out, new, stats['total'], status


def d79_idnum_registry(fam_db, fam, proj):
    """D79（P1）：家族库某 issuer 的号码行数，必须等于该项目声明的应有行数。

    起因（2026-11-25 OC）：建 `llj_OV_2` 时 `new_db(FAM_DB, force=True)` 把整个 OC 家族库
    重建，`xyy_OEM` 的 195 行号码（139 住院号 + 10 酶标板 + 46 金属样本）被静默清空，
    而 `id` 行与 `person` 行都还在。更糟的是 `llj_OV_2` 从 `OC-000001` 重新起号，
    顶掉了 xyy_OEM 的 0 段 uid，凭空造出 139 个「同一人」（无任何连接键）。
    「行还在、号码没了、号段被复用」这三件事，D63/D75/D76/D78 一条都抓不到。

    期望值来源（二者其一）：
      1. 项目库 `meta.id_number_n`（整数，最准）；
      2. 家族库 `meta.id_number_n_note`（JSON：{"<slug>":{"<kind>":N,...,"issuer":[...]}}，
         用于 issuer 不含 slug 的老命名空间，如 `OC|住院号`）。

    登记与实收不符 → P1。两侧都没登记 → 只报数「未登记」，不判级（不许用缺席冒充通过，
    也不许用「没登记」扣基础设施的帽子）。
    """
    if not fam_db.exists():
        return [], 0, 0
    note = {}
    try:
        f = sqlite3.connect('file:%s?mode=ro' % fam_db, uri=True)
    except sqlite3.Error:
        return [], 0, 0
    try:
        row = f.execute("select v from meta where k='id_number_n_note'").fetchone()
        if row and row[0]:
            try:
                note = json.loads(row[0])
            except (ValueError, TypeError):
                note = {}
        fam_n = dict(f.execute('select issuer, count(*) from id_number group by 1').fetchall())
    except sqlite3.Error:
        return [], 0, 0
    finally:
        f.close()
    out, bad, checked, unreg = [], 0, 0, 0
    for slug, p in proj:
        if not p.exists():
            continue
        exp, issuers = None, None
        try:
            c = sqlite3.connect('file:%s?mode=ro' % p, uri=True)
            try:
                r = c.execute("select v from meta where k='id_number_n'").fetchone()
                if r and str(r[0]).strip().isdigit():
                    exp = int(str(r[0]).strip())
            finally:
                c.close()
        except sqlite3.Error:
            pass
        ent = note.get(slug) if isinstance(note, dict) else None
        if isinstance(ent, dict):
            if exp is None:
                exp = sum(v for k, v in ent.items() if k != 'issuer' and isinstance(v, int))
            if isinstance(ent.get('issuer'), list):
                issuers = [str(x) for x in ent['issuer']]
        if issuers:
            actual = sum(fam_n.get(i, 0) for i in issuers)
        else:
            actual = sum(v for i, v in fam_n.items() if i and i.split('|')[0] == fam
                         and (len(i.split('|')) > 1 and i.split('|')[1] == slug))
        if exp is None:
            unreg += 1
            continue
        checked += 1
        if actual != exp:
            bad += 1
            out.append('  !! P1 %s：id_number 实收 %d 行 ≠ 声明 %d 行（差 %+d，issuer=%s）'
                       % (slug, actual, exp, actual - exp,
                          ','.join(issuers) if issuers else '%s|%s|*' % (fam, slug)))
    return out, bad, checked, unreg


_PHI_COMPOSITE = re.compile(
    r'^\s*(?P<lab>[^\d\s()（）]{2,24})\s*[（(]\s*(?P<num>\d{4,})\s*[)）]\s*$')


def d80_phi_composite(path):
    """D80（P1）：值列里出现「姓名(号码)」这种拼接串。

    起因（2026-11-25 MHE_PA）：`lx_MHE_2.clin.id` 有 503 格形如 `姓名(1200…)`，
    姓名与住院号都在里面，而 D54 只做「整格等于某个 id_number 值」的比对，拼接串永远比不中，
    于是 503 格 PHI 在子库里躺了很久没人发现。
    判据只认形态不认值：括号前是 2–24 个非数字字符、括号内 ≥4 位数字、整格 ≤ 60 字。
    形态命中即 P1（这类列一律整列出库、身份回 id 表）；括号内号码能在 id_number 里找到，
    则额外标注「值可比中」，用来区分「真的是 PHI」与「实验室编号写法」。
    """
    if not path.exists():
        return [], 0
    try:
        c = sqlite3.connect('file:%s?mode=ro' % path, uri=True)
    except sqlite3.Error:
        return [], 0
    nums = set()
    out, bad = [], 0
    try:
        for (t,) in c.execute("select name from sqlite_master where type='table'").fetchall():
            if not (t == 'clin' or (t.startswith('_modules_') and not _is_val_table(t))):
                continue
            cols = [(r[1], (r[2] or '').upper()) for r in c.execute('pragma table_info("%s")' % t)]
            for cn, typ in cols:
                if typ and not any(x in typ for x in ('TEXT', 'CHAR', 'CLOB')):
                    continue
                try:
                    rows = c.execute(
                        'select "%s" from "%s" where "%s" like %s and length("%s")<=60'
                        % (cn, t, cn, "'%(%'", cn)).fetchall()
                except sqlite3.Error:
                    continue
                if not rows:
                    continue
                hit, matched_num = 0, 0
                for (v,) in rows:
                    if v is None:
                        continue
                    m = _PHI_COMPOSITE.match(str(v))
                    if not m:
                        continue
                    lab = m.group('lab').strip()
                    if not lab or lab.isdigit():
                        continue
                    hit += 1
                    if m.group('num') in nums:
                        matched_num += 1
                if hit:
                    bad += hit
                    out.append('  !! P1 %s.%s：%d 格是「姓名(号码)」拼接串%s'
                               % (t, cn, hit,
                                  '（其中 %d 格号码能在 id_number 找到）' % matched_num
                                  if matched_num else ''))
    finally:
        c.close()
    return out, bad


def d81_empty_modals(projs):
    """D81（只报数）：`_modules_<mod>` 存在但 0 行，且没有 `qc(MODAL_ABSENT)`。

    空表本身可以是对的（「这家没做这种影像」），但**空与没记在库里长得一样**：
    下游 `select count(*) from _modules_radi` 得到 0，无法区分「没有影像」和「建库时漏了」。
    这条不判红，只把「该记账而没记」的点出来——与 D73/D74 同属「先让它可见」那一类。
    """
    out = []
    for slug, p in projs:
        if not p.exists():
            continue
        try:
            c = sqlite3.connect('file:%s?mode=ro' % p, uri=True)
        except sqlite3.Error:
            continue
        try:
            tabs = [r[0] for r in c.execute(
                "select name from sqlite_master where type='table' and name glob '_modules_*'")]
            if not tabs:
                continue
            codes = {r[0] for r in c.execute('select code from qc')}
        except sqlite3.Error:
            c.close()
            continue
        for t in tabs:
            try:
                n = c.execute('select count(*) from "%s"' % t).fetchone()[0]
            except sqlite3.Error:
                continue
            if n == 0:
                mark = '已记 qc(MODAL_ABSENT)' if 'MODAL_ABSENT' in codes else '未记 MODAL_ABSENT'
                out.append('  · %s.%s 0 行（%s）' % (slug, t, mark))
        c.close()
    return out


# ---------------------------------------------------------------- D87–D92 门禁
# 规则仓 workspace-layout.md「身份表与病理段（`id` v2 · 病理拆分 · 入表前清洗）」的落点。
# 六道门初版一律 **report-only**：只出计数，不进 `all_rows`、不写 `!!`，
# 所以既不改 ok 也不改 rc（`ok` 靠 `all_rows` 与 `'!!' in out` 两条判，两处都不碰）。
# 跑满一个批次无新债后再按规则表转 P1。

ID_V2 = ('family_uid', 'patient_id', 'subject_label', 'name', 'name_pinyin', 'sex',
         'birth_date', 'id_card', 'phone', 'address', 'inpatient_no', 'outpatient_no',
         'mrn', 'imaging_no', 'pathology_no', 'sample_no', 'study_uid', 'misc_id',
         'id_status', 'identity_state', 'source', 'created_on', 'updated_on', 'note')
CLIN_V2_HEAD = ('family_uid', 'observed_on', 'period_month', 'cohort', 'group_v',
                'subgroup', 'src_id', 'src_row', 'merged_n', 'unk_seq', 'schema_block')
CLIN_V1_HEAD = ('family_uid', 'period_month', 'month_ix', 'period_source', 'period_origin',
                'unk_seq', 'observed_on', 'merged_n', 'src_id', 'src_row', 'cohort')
# 旧 v1 头里 period_origin 是后加的：没有它的 10 列头同属「未迁移」，不是形状事故
CLIN_V1_H10 = tuple(x for x in CLIN_V1_HEAD if x != 'period_origin')
CLIN_HEAD = set(CLIN_V2_HEAD) | set(CLIN_V1_HEAD)
PATH_HINT = ('path_', 'ihc_', '病理', '诊刮', '免疫组化', 'lvsi', 'figo', '肌层浸润')
PATH_TEXT_PAT = re.compile(r'(path|report).*text', re.I)
NAME_RE = re.compile(r'^[a-z][a-z0-9_]{1,30}$')
NUM_RE = re.compile(r'^[-+]?\d+(?:\.\d+)?$')


def _qi(name):
    """SQL 标识符加引号：中文列名（`ct1__ct右髂`）不加引号会被当成表达式。"""
    return '"%s"' % str(name).replace('"', '""')


def _ti(conn, table):
    """[(列名, 声明类型大写)]：pragma 出错（表不存在）返回 []。"""
    try:
        return [(r[1], (r[2] or '').upper()) for r in conn.execute('pragma table_info(%s)' % _qi(table))]
    except sqlite3.Error:
        return []


def _is_text(typ):
    return (not typ) or any(k in typ for k in ('TEXT', 'CHAR', 'CLOB'))


def _is_path_col(name):
    """病理族目标列：`path_*` / `ihc_*` 与中文病理/分期列名。"""
    low = name.lower()
    return any(k in low or k in name for k in PATH_HINT)


def d87_fingerprint(fam_db, projs):
    """D87（report-only）：`id` 24 列、`clin` 头 11 列按名按序；`schema_block` 须为 `clin-v2`。

    指纹是「列名 + 列序」，不是列名集合：`ADD COLUMN` 只能追加到末尾，靠它加出来的库
    列名齐全、列序错位，`select *` 与 `insert ... values` 一律错位——而 D70 只比
    「缺列 / 多列 / 类型」，列序错了它照样绿。
    旧 v1 头（SCHEMA 现口径）与「形状被改坏」分两个计数报：前者是没迁移（warn），后者是事故。
    """
    out, bad = [], 0
    cols = []
    if fam_db.exists():
        c = sqlite3.connect(f'file:{fam_db}?mode=ro', uri=True)
        cols = [r[1] for r in c.execute('pragma table_info(id)')]
        c.close()
    if cols == list(ID_V2):
        out.append('  · id：24 列按名按序通过')
    else:
        bad += 1
        miss = [x for x in ID_V2 if x not in cols]
        extra = [x for x in cols if x not in ID_V2]
        out.append('  > id：%d 列，与定稿 24 列不符（缺 %s；多 %s）'
                   % (len(cols), '、'.join(miss) or '无', '、'.join(extra) or '无'))
        if not miss and not extra:
            out.append('    > 列集合相同、列序不同 → 物理序未重建（`ADD COLUMN` 追出来的库）')
    n_v2 = n_v1 = n_other = n_sb = 0
    v1, other = [], []
    for slug, p in projs:
        if not p.exists():
            continue
        try:
            c = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
        except sqlite3.Error:
            continue
        names = [n for n, _t in _ti(c, 'clin')]
        if not names:
            c.close()
            continue
        head = tuple(names[:11])
        if head == CLIN_V2_HEAD:
            n_v2 += 1
            rows = c.execute("select coalesce(trim(schema_block),'<空>'), count(*) "
                             "from clin group by 1").fetchall()
            for v, n in rows:
                if v != 'clin-v2':
                    n_sb += n
                    out.append('    > %s.clin.schema_block=%s：%d 行（应为 clin-v2）' % (slug, v, n))
        elif head == CLIN_V1_HEAD or tuple(names[:10]) == CLIN_V1_H10:
            n_v1 += 1
            v1.append(slug)
        else:
            n_other += 1
            other.append((slug, head))
        c.close()
    out.append('  · clin 表 %d 个：v2 指纹 %d；旧 v1 头 %d（未迁移，warn）；其他形状 %d'
               % (n_v2 + n_v1 + n_other, n_v2, n_v1, n_other))
    if v1:
        out.append('    warn 未迁移 %d 个：%s%s'
                   % (len(v1), '、'.join(v1[:8]), ' 等' if len(v1) > 8 else ''))
    for slug, head in other[:6]:
        out.append('    > %s 头 11 列 = %s' % (slug, '、'.join(head)))
    bad += n_v1 + n_other + n_sb
    return out, bad


def d88_dict_coverage(fam_db, projs):
    """D88（report-only）：`clin` 变量列（去 v1/v2 头列）每列须在全局 `dict` 有对应记录。

    按列名匹配（`dict.column_name`），不按 `scope` 分片：同名变量在多个项目里共用一行是常态，
    按 scope 卡会把已登记的列重复报成缺口。
    另报 `dict.description` 为空的行：行在、全称没写，等于「登记了但没人知道这列是什么」。
    """
    try:
        c = _dict_ro()
        known, nodesc = set(), 0
        for cn, desc in c.execute("select column_name, coalesce(trim(description),'') from dict"):
            if cn:
                known.add(cn)
                if not desc:
                    nodesc += 1
        c.close()
    except sqlite3.Error:
        return ['  · dict 不可读，跳过'], 0
    miss, ncol = [], 0
    for slug, p in projs:
        if not p.exists():
            continue
        try:
            c = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
        except sqlite3.Error:
            continue
        for cn, _t in _ti(c, 'clin'):
            if cn in CLIN_HEAD:
                continue
            ncol += 1
            if cn not in known:
                miss.append('%s.%s' % (slug, cn))
        c.close()
    out = ['  · clin 变量列 %d 个：缺 dict 记录 %d 个（dict 已登记 %d 个列名）'
           % (ncol, len(miss), len(known))]
    for x in miss[:10]:
        out.append('    > %s' % x)
    if nodesc:
        out.append('  · dict 行 description 为空：%d 行（登记了但没写全称）' % nodesc)
    return out, len(miss)


def d89_colname(projs):
    """D89（report-only）：`clin` 变量列名须匹配 `^[a-z][a-z0-9_]{1,30}$`。

    中文列名（`q16__您是否…`）、大写与空格（`FIGO stage`）、超长都计数；
    `_数字` 后缀（D48）与 SQL 保留字各有专码，这里只报形态。
    """
    out, bad = [], 0
    reason = {'中文': 0, '大写': 0, '空格/标点': 0, '超长': 0, '其他': 0}
    samples = []
    for slug, p in projs:
        if not p.exists():
            continue
        try:
            c = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
        except sqlite3.Error:
            continue
        for cn, _t in _ti(c, 'clin'):
            if cn in CLIN_HEAD or NAME_RE.match(cn):
                continue
            bad += 1
            if any('\u4e00' <= ch <= '\u9fff' for ch in cn):
                reason['中文'] += 1
            elif cn != cn.lower():
                reason['大写'] += 1
            elif re.search(r'[^a-z0-9_]', cn):
                reason['空格/标点'] += 1
            elif len(cn) > 31:
                reason['超长'] += 1
            else:
                reason['其他'] += 1
            if len(samples) < 8:
                samples.append('%s.%s' % (slug, cn))
        c.close()
    out.append('  · clin 变量列名违规 %d 个（%s）'
               % (bad, '；'.join('%s %d' % (k, v) for k, v in reason.items() if v) or '无'))
    for s in samples:
        out.append('    > %s' % s)
    return out, bad


def d90_empty_shift(fam_db):
    """D90（report-only）：`subject_label` 只许原样保留；空标签却有姓名而状态仍是旧口径 → 计数。

    `subject_label` 是兼容列不是键空间：v2 起不再写新值，姓名 / 号码一律进 `name` / `patient_id`。
    「标签空 + name/name_pinyin 有值 + id_status=label_only」三件同时成立，说明状态没随 v2 升级，
    下游按 label_only 过滤就会把这批人当「只有姓名」处理。**只报数**，判级留 P1 化时再定。
    """
    if not fam_db.exists():
        return ['  · 家族库不存在，跳过'], 0
    c = sqlite3.connect(f'file:{fam_db}?mode=ro', uri=True)
    cols = [r[1] for r in c.execute('pragma table_info(id)')]
    if 'subject_label' not in cols:
        c.close()
        return ['  · id 无 subject_label 列（v2 之前），跳过'], 0
    n_all = c.execute('select count(*) from id').fetchone()[0]
    n = c.execute("select count(*) from id where coalesce(trim(subject_label),'')='' "
                  "and (coalesce(trim(name),'')<>'' or coalesce(trim(name_pinyin),'')<>'') "
                  "and id_status='label_only'").fetchone()[0]
    # 形似手机号 / 证件号的标签：v2 起不该再出现（只报数，不列举值）
    phone = card = 0
    for (v,) in c.execute("select subject_label from id where coalesce(trim(subject_label),'')<>''"):
        s = str(v).strip()
        if re.fullmatch(r'1\d{10}', s):
            phone += 1
        elif re.fullmatch(r'\d{17}[\dXx]', s):
            card += 1
    c.close()
    out = ['  · id %d 行；空标签 + 有姓名 + id_status=label_only：%d 行' % (n_all, n)]
    if phone or card:
        out.append('  · subject_label 形似手机号 %d / 证件号 %d（v2 起不应再写新值，只报数）'
                   % (phone, card))
    return out, n


def d91_path_long(projs):
    """D91（report-only）：病理族 TEXT 列的长文本报数（>1000 字 / 200–1000 字 / path*text 形）。

    病理结论只许进 `path_dx`（≤1000）与 `path_other`（≤200）；报告原文与扫描件不进库，
    回溯靠 `clin` 头已有的 `src_id` + `src_row`。现库还没有 `path_dx`，所以按「病理族列名」
    定位事实上的落点（`path_*` / `ihc_*` / 病理 / 诊刮 / 免疫组化 / figo / 肌层浸润）：
    先点出长列，再决定拆哪一列——只报数，不动数据。
    规则表另有「clin 非病理 TEXT 列 max>200 即报」，这里只出信息行（列数 + 最长长度），不计入总数。
    """
    out = []
    n1000 = n200 = npat = npath_col = 0
    other_cols, details = 0, []
    for slug, p in projs:
        if not p.exists():
            continue
        try:
            c = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
        except sqlite3.Error:
            continue
        for cn, typ in _ti(c, 'clin'):
            if not _is_text(typ):
                continue
            q = _qi(cn)
            try:
                mx, n1, n2 = c.execute(
                    'select coalesce(max(length(trim(%s))),0), '
                    'coalesce(sum(case when length(trim(%s))>1000 then 1 else 0 end),0), '
                    'coalesce(sum(case when length(trim(%s))>200 then 1 else 0 end),0) from clin'
                    % (q, q, q)).fetchone()
            except sqlite3.Error:
                continue
            if _is_path_col(cn):
                npath_col += 1
                n1000 += n1
                n200 += max(0, n2 - n1)
                if n2:
                    details.append((slug, cn, mx, n1, n2 - n1, 'path'))
            elif PATH_TEXT_PAT.search(cn):
                npat += n2
                if n2:
                    details.append((slug, cn, mx, n1, n2, 'pat'))
            elif mx > 200:
                other_cols += 1
        c.close()
    out.append('  · 病理族 TEXT 列 %d 个：>1000 字 %d 格；200–1000 字 %d 格；path*text/report*text 形 %d 格'
               % (npath_col, n1000, n200, npat))
    for slug, cn, mx, a, b, kind in sorted(details, key=lambda x: -x[2])[:10]:
        if kind == 'pat':
            out.append('    > %s.%s maxlen=%d（path*text/report*text 形 >200 字共 %d 格，其中 >1000 字 %d 格）'
                       % (slug, cn, mx, b, a))
        else:
            out.append('    > %s.%s maxlen=%d（>1000 %d 格 / 200–1000 %d 格）' % (slug, cn, mx, a, b))
    if other_cols:
        out.append('  · 其他 TEXT 列 max>200：%d 列（规则表全表口径，信息行，不计入）' % other_cols)
    return out, n1000 + n200 + npat


def d92_clean_residue(projs):
    """D92（report-only）：病理族目标列的入表清洗残留计数。

    规则：值先归位再入库——空写 NULL，不写 `/` / `无` / `0`；公式残值（`#VALUE!` / `#N/A`）
    与「句子碎片」（>30 字且不含数字，多半是大体 / 镜下描述被塞进定值列）同属未清洗。
    `0` 只在该列同时存在非数字文本时才计（纯 `0` / `1` 枚举列的 0 是值不是占位）：
    这条判据会点出 `免疫组化` 里 615 个 `0` 与长报告并存的形态，也会漏掉整列全 `0` 的脏列，
    所以它是「待看清单」不是「已定罪的错」。
    """
    PLACE = {'/', '无', '-', 'NA', 'N/A', '?', '空', 'NULL', 'null'}
    FORMULA = {'#VALUE!', '#N/A', '####', '#REF!', '#DIV/0!', '#NAME?'}
    nplace = nform = nzero = nsent = ncol = 0
    details = []
    for slug, p in projs:
        if not p.exists():
            continue
        try:
            c = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
        except sqlite3.Error:
            continue
        for cn, typ in _ti(c, 'clin'):
            if not _is_text(typ) or not _is_path_col(cn):
                continue
            q = _qi(cn)
            try:
                rows = c.execute('select trim(%s), count(*) from clin where %s is not null group by 1'
                                 % (q, q)).fetchall()
            except sqlite3.Error:
                continue
            if not rows:
                continue
            ncol += 1
            mixed = any((v or '').strip() and not NUM_RE.match(str(v).strip()) for v, _n in rows)
            a = b = z = s = 0
            for v, cnt in rows:
                t = ('' if v is None else str(v)).strip()
                if not t:
                    continue
                if t in FORMULA:
                    b += cnt
                elif t in PLACE:
                    a += cnt
                elif t == '0' and mixed:
                    z += cnt
                elif len(t) > 30 and not re.search(r'\d', t):
                    s += cnt
            if a or b or z or s:
                details.append((slug, cn, a, z, b, s))
            nplace += a
            nzero += z
            nform += b
            nsent += s
        c.close()
    out = ['  · 病理族目标列 %d 个：占位词 %d 格；`0` 占位 %d 格；公式残值 %d 格；句子碎片 %d 格'
           % (ncol, nplace, nzero, nform, nsent)]
    for slug, cn, a, z, b, s in sorted(details, key=lambda x: -(x[2] + x[3] + x[4] + x[5]))[:10]:
        out.append('    > %s.%s 占位 %d / 0 %d / 公式 %d / 句 %d 格' % (slug, cn, a, z, b, s))
    return out, nplace + nzero + nform + nsent


# ---- D93–D99（规则仓 db-gates.md / db-build-contract.md）----
# D95 / D96 / D98：机器化，但**默认 report-only**；只有 `--strict` 或 DB5T_GATES_STRICT=1
#   才写 '!! P1' 并计入 all_rows（改 ok）。理由：存量盘面当时还没有 Family\dict.db（已退役路径，今 {RAW}\dict.db；D95 必红）、
#   56/80 库 Σmerged_n≠Σsrc.rows（D96）、18 万格业务值非 ASCII（D98）——这三条是历史事实，
#   不靠改数据清得掉。翻牌时机见规则仓 db-gates.md「过渡期」。
# D93 / D94 / D97 / D99：任何模式都 report-only——只出说明或计数，不写 '!!'、不进 all_rows。
# 判据只按规则表与契 3 / 律 1 / 契 6 落地，不另发明。
STRICT = ('--strict' in sys.argv) or (
    os.environ.get('DB5T_GATES_STRICT', '').strip() not in ('', '0', 'false', 'False'))
_P1 = '!! P1' if STRICT else '· 待修(report-only)'

def _dict_db_path():
    """运行时读 DB5T_DICT，避免 import 时绑死默认值。"""
    env = os.environ.get('DB5T_DICT')
    if env:
        return pathlib.Path(env)
    return getattr(B, 'DICT', None)


def _is_ascii(s):
    return s is None or str(s).isascii()


def _skip_table(name):
    return name.startswith('sqlite_') or name in ('meta', 'dict')


def _business_table(name):
    if name in ('clin', 'person', 'qc'):
        return True
    if name.startswith('_modules_') or _is_val_table(name):
        return True
    return False


# 列名中的单位段：完整的下划线分段或括号内标记。不用单字母（d / l / g / m），以免误伤。
_UNIT_SEGS = frozenset({
    'mm', 'cm', 'kg', 'mg', 'ug', 'ng', 'ml', 'ul',
    'mmol', 'umol', 'iu', 'hu', 'bpm', 'mmhg', 'kpa',
    'pct', 'percent', 'yr', 'mo', 'wk', 'hr', 'min', 'sec',
    'mg_l', 'g_l', 'mg_dl', 'mmol_l',
})
_COL_UNIT_MARK = re.compile(r'[%]|(\d+(mm|cm|kg|mg|ml))$', re.I)
_VALUE_UNIT = re.compile(
    r'^\s*[<>≤≥]?\s*\d+(?:\.\d+)?\s*(mm|cm|kg|mg|ug|ng|ml|ul|mmol|d|w|h|wk|mo|yr|%|周)\s*$',
    re.I,
)


def _col_embeds_unit(name):
    if not name:
        return False
    if '%' in name or _COL_UNIT_MARK.search(name):
        return True
    segs = [s.lower() for s in re.split(r'[_\W]+', name) if s]
    if any(s in _UNIT_SEGS for s in segs):
        return True
    # 复合单位段：mg_l 作为连续两段
    for a, b in zip(segs, segs[1:]):
        if f'{a}_{b}' in _UNIT_SEGS:
            return True
    return False


def _dtype_domain(dtype):
    d = (dtype or '').strip().upper()
    if d in ('REAL', 'INTEGER', 'INT', 'NUMERIC', 'FLOAT', 'DOUBLE'):
        return 'num'
    if d in ('DATE', 'ENUM', 'TEXT', 'CHAR', 'CLOB', ''):
        return 'text'
    return 'text'


def _decl_domain(typ):
    t = (typ or '').strip().upper()
    if not t:
        return None  # 未声明类型：不判矛盾
    if any(k in t for k in ('INT', 'REAL', 'FLOA', 'DOUB', 'NUM')):
        return 'num'
    return 'text'


def _iter_user_tables(conn):
    return [n for (n,) in conn.execute(
        "select name from sqlite_master where type='table' and name not like 'sqlite_%'")]


def _resolve_dict(index, table, column, slug):
    """scope 优先级：proj:<slug> → family → stage（契 3）。"""
    order = []
    if slug:
        order.append(f'proj:{slug}')
    order.extend(('family', 'stage'))
    for scope in order:
        row = index.get((scope, table, column))
        if row is not None:
            return row
    return None


def _load_dict_index(dict_db):
    c = sqlite3.connect(f'file:{dict_db}?mode=ro', uri=True)
    idx = {}
    try:
        for scope, table, col, dtype in c.execute(
                'select scope, table_name, column_name, dtype from dict'):
            idx[(scope, table, col)] = dtype
    finally:
        c.close()
    return idx



_TEXT_ROLE_CACHE = {}


def _text_role(scope_table_col):
    """dict 里 role=text 的列 = 自由文本（病理描述/备注），允许中文；不进 D98 的业务串检查。"""
    key = scope_table_col
    if key in _TEXT_ROLE_CACHE:
        return _TEXT_ROLE_CACHE[key]
    val = False
    try:
        p = _dict_db_path()
        if p is None:
            return False
        c = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
        try:
            scopes = key[0]
            row = c.execute(
                'select role from dict where scope in (%s) and table_name=? and column_name=?' %
                ','.join('?' * len(scopes)), (*scopes, key[1], key[2])).fetchone()
            val = bool(row and row[0] == 'text')
        finally:
            c.close()
    except sqlite3.Error:
        pass
    _TEXT_ROLE_CACHE[key] = val
    return val

def d93_ri_soft(*_a, **_k):
    """D93（report-only）：参考区间软门。基线不是失败阈值；本批不实现判据。"""
    return ['  · 本批 report-only，不判级（规则：对 ri_normal 软判 OUT_OF_RI / UNIT_SUSPECT / IMPLAUSIBLE；单侧区间不得判单位）'], 0


QC_CODES = Path(__file__).resolve().parent / 'qc_codes.tsv'


def _qc_registry():
    """读本目录 qc_codes.tsv（code/severity/meaning/since）。缺文件返回 None，不判。"""
    try:
        with QC_CODES.open(encoding='utf-8', newline='') as f:
            return {row['code'].strip(): row for row in csv.DictReader(f, delimiter='\t') if row.get('code')}
    except OSError:
        return None


def d94_qc_codes(*_a, **_k):
    """D94（report-only）：qc.code 须在 qc_codes.tsv 登记。只报未登记码，不判级。"""
    reg = _qc_registry()
    if reg is None:
        return [f'  · 未找到词表 {QC_CODES.name}，本门跳过'], 0
    unreg = {}
    for p in [FAM_DB] + [q for _s, q in PROJ]:
        if not Path(p).exists():
            continue
        try:
            c = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
            try:
                for code, n in c.execute('select code, count(*) from qc group by 1'):
                    if code not in reg:
                        unreg[code] = unreg.get(code, 0) + n
            finally:
                c.close()
        except sqlite3.Error:
            continue
    if not unreg:
        return [f'  · 词表 {len(reg)} 码；本家族 qc.code 全部已登记'], 0
    out = [f'  · 词表 {len(reg)} 码；未登记 {len(unreg)} 个码（qc 行数：{sum(unreg.values())}）']
    for code, n in sorted(unreg.items(), key=lambda kv: -kv[1])[:10]:
        out.append(f'  · 未登记 qc.code={code}（{n} 行）')
    return out, len(unreg)


def d95_dict_contract(dict_db, fam_db, projs):
    """D95（默认 report-only；--strict 转 P1）：物理列（除 meta / dict）须在全局 dict.db 有行；dtype 与存储域不矛盾。

    读 `{RAW}\\dict.db`（路径由 DB5T_DICT / paths.DICT 解析）。
    scope 解析顺序 proj:<slug> → family → stage（契 3）。缺全局库不回退家族 dict。
    """
    out, n = [], 0
    if dict_db is None or not Path(dict_db).exists():
        out.append(f'  {_P1} 缺全局 dict.db（DB5T_DICT），无法核覆盖')
        return out, 1
    try:
        idx = _load_dict_index(dict_db)
    except sqlite3.Error as e:
        out.append(f'  {_P1} 全局 dict.db 不可读：{e}')
        return out, 1
    miss, conflict = [], []

    def _scan(db_path, slug):
        if db_path is None or not Path(db_path).exists():
            return
        try:
            c = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
        except sqlite3.Error:
            return
        try:
            for table in _iter_user_tables(c):
                if _skip_table(table):
                    continue
                for col, typ in _ti(c, table):
                    if col.lower() in STRUCT_COLS:
                        continue
                    rec = _resolve_dict(idx, table, col, slug)
                    tag = f'{slug + "." if slug else ""}{table}.{col}'
                    if rec is None:
                        miss.append(tag)
                        continue
                    want, have = _dtype_domain(rec), _decl_domain(typ)
                    if have and want != have:
                        conflict.append('%s dict.dtype=%s 存储=%s' % (tag, rec or '<空>', typ or '<空>'))
        finally:
            c.close()

    _scan(fam_db, None)
    for slug, p in projs:
        _scan(p, slug)
    n = len(miss) + len(conflict)
    out.append('  · 缺 dict 行 %d 个；dtype 与存储域矛盾 %d 个' % (len(miss), len(conflict)))
    for x in miss[:10]:
        out.append('    %s 缺行 %s' % (_P1, x))
    for x in conflict[:10]:
        out.append('    %s 矛盾 %s' % (_P1, x))
    return out, n


def d96_count_conservation(projs):
    """D96（默认 report-only；--strict 转 P1）：Σ clin.merged_n = Σ src.rows（src.status='active'）。"""
    out, n = [], 0
    for slug, p in projs:
        if p is None or not Path(p).exists():
            continue
        try:
            c = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
        except sqlite3.Error:
            continue
        try:
            tabs = {r[0] for r in c.execute(
                "select name from sqlite_master where type='table'")}
            if 'clin' not in tabs or 'src' not in tabs:
                n += 1
                out.append(f'    {_P1} {slug} 缺 clin 或 src，无法核计数守恒')
                continue
            clin_cols = {r[1] for r in c.execute('pragma table_info(clin)')}
            src_cols = {r[1] for r in c.execute('pragma table_info(src)')}
            if 'merged_n' not in clin_cols or 'rows' not in src_cols:
                n += 1
                out.append(f'    {_P1} {slug} 缺 clin.merged_n 或 src.rows')
                continue
            left = c.execute('select coalesce(sum(merged_n),0) from clin').fetchone()[0]
            if 'status' in src_cols:
                right = c.execute(
                    "select coalesce(sum(rows),0) from src where status='active'").fetchone()[0]
            else:
                n += 1
                out.append(f'    {_P1} {slug} 缺 src.status，无法按 active 过滤')
                continue
            if left != right:
                n += 1
                out.append(f'    {_P1} {slug} Σ clin.merged_n={left} ≠ Σ src.rows(active)={right}')
        finally:
            c.close()
    out.insert(0, f'  · 计数不守恒 {n} 个库')
    return out, n


def d97_col_purity(projs=None, *_a, **_k):
    """D97（report-only）：按域判混合（律 2）。INTEGER+REAL 合规；不用 typeof 四类占比。本批不改判级。"""
    projs = projs or []
    mixed, nchk = [], 0
    for slug, p in projs:
        if p is None or not Path(p).exists():
            continue
        try:
            c = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
        except sqlite3.Error:
            continue
        try:
            for table in _iter_user_tables(c):
                if not _business_table(table):
                    continue
                for col, typ in _ti(c, table):
                    nchk += 1
                    q = _qi(col)
                    try:
                        vals = [v for (v,) in c.execute(
                            f'select {q} from { _qi(table) } where {q} is not null')]
                    except sqlite3.Error:
                        continue
                    num = non = False
                    for v in vals:
                        s = str(v).strip()
                        if not s:
                            continue
                        if NUM_RE.match(s):
                            num = True
                        else:
                            non = True
                    if num and non:
                        mixed.append(f'{slug}.{table}.{col}')
        finally:
            c.close()
    out = [f'  · 本批 report-only，不判级；已扫描 {nchk} 列，真混合 {len(mixed)} 列（INTEGER+REAL 不计）']
    for x in mixed[:8]:
        out.append('    > %s' % x)
    return out, 0  # report-only：不把混合数当作失败计数


def d98_ascii_units(fam_db, projs):
    """D98（默认 report-only；--strict 转 P1）：标识与业务字符串须 ASCII（律 1）；列名不得内嵌单位。"""
    n_ident = n_unitcol = n_biz = n_smear = 0
    samples = []

    def _note(kind, msg):
        samples.append((kind, msg))

    def _scan_ident(db_path, slug):
        nonlocal n_ident, n_unitcol
        if db_path is None or not Path(db_path).exists():
            return
        try:
            c = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
        except sqlite3.Error:
            return
        try:
            prefix = (slug + '.') if slug else ''
            for table in _iter_user_tables(c):
                if not _is_ascii(table) or not NAME_RE.match(table):
                    # sqlite 业务表名通常是合法 snake；meta/dict 已在列扫描外。表名非 ASCII 也报。
                    if table not in ('meta', 'dict') and (not _is_ascii(table) or table != table.lower()):
                        n_ident += 1
                        _note('ident', f'{prefix}表名 {table}')
                for col, typ in _ti(c, table):
                    if table in ('meta', 'dict'):
                        continue
                    if not _is_ascii(col):
                        n_ident += 1
                        _note('ident', f'{prefix}{table}.{col}')
                    elif not NAME_RE.match(col) and col != col.lower():
                        # 大写 / 空格等：律 1 要求 ASCII snake_case
                        n_ident += 1
                        _note('ident', f'{prefix}{table}.{col}')
                    if _col_embeds_unit(col) and col not in STRUCT_COLS:
                        # 结构列（period_month / month_ix 等）由 schema 定义，不是变量名
                        n_unitcol += 1
                        _note('unitcol', f'{prefix}{table}.{col}')
            if 'qc' in {r[0] for r in c.execute("select name from sqlite_master where type='table'")}:
                qcols = {r[1] for r in c.execute('pragma table_info(qc)')}
                if 'code' in qcols:
                    for (code,) in c.execute('select code from qc where code is not null'):
                        if not _is_ascii(code):
                            n_ident += 1
                            _note('ident', f'{prefix}qc.code={code}')
            if 'meta' in {r[0] for r in c.execute("select name from sqlite_master where type='table'")}:
                for k, v in c.execute('select k, v from meta'):
                    # 键必须 ASCII；值是给人看的说明（no_data_reason / 口径备注），允许中文
                    if not _is_ascii(k):
                        n_ident += 1
                        _note('ident', f'{prefix}meta key {k}')
        finally:
            c.close()

    def _scan_values(db_path, slug):
        nonlocal n_biz, n_smear
        if db_path is None or not Path(db_path).exists():
            return
        try:
            c = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
        except sqlite3.Error:
            return
        try:
            prefix = (slug + '.') if slug else ''
            for table in _iter_user_tables(c):
                if not _business_table(table):
                    continue
                for col, typ in _ti(c, table):
                    if _text_role(((f'proj:{slug}', 'family', 'stage'), table, col)):
                        continue   # 自由文本（role=text）允许中文
                    q = _qi(col)
                    tq = _qi(table)
                    try:
                        rows = c.execute(
                            f'select {q}, count(*) from {tq} where {q} is not null group by 1'
                        ).fetchall()
                    except sqlite3.Error:
                        continue
                    for v, cnt in rows:
                        s = '' if v is None else str(v)
                        if not s:
                            continue
                        if not _is_ascii(s):
                            n_biz += cnt
                            _note('biz', f'{prefix}{table}.{col}={s[:40]}')
                        if _VALUE_UNIT.match(s.strip()):
                            n_smear += cnt
                            _note('smear', f'{prefix}{table}.{col}={s}')
        finally:
            c.close()

    _scan_ident(fam_db, None)
    _scan_values(fam_db, None)
    for slug, p in projs:
        _scan_ident(p, slug)
        _scan_values(p, slug)

    n = n_ident + n_unitcol + n_biz + n_smear
    out = ['  · 非 ASCII 标识 %d；列名内嵌单位 %d；业务字符串非 ASCII %d 格；值内糊单位 %d 格'
           % (n_ident, n_unitcol, n_biz, n_smear)]
    seen = set()
    for kind, msg in samples:
        if msg in seen:
            continue
        seen.add(msg)
        out.append('    %s %s' % (_P1, msg))
        if len(out) > 16:
            break
    return out, n


def d99_enum_domain(*_a, **_k):
    """D99（report-only）：取值须落在 dict.enum_values。本批不判级。"""
    return ['  · 本批 report-only，不判级（取值须落在 dict enum_values；id.sex 口径 Male/Female/Missing，旧 M/F/U 经 meta 映射保留）'], 0



# Official contract (MY-RULES db-schema.md): same table <= 5 workbook
# shards. This is not a workbook-wide sheet cap.
MAX_TABLE_SHARDS = 5
_SHARD_SUFFIX = re.compile(r'(?:__|#|_|-|\s|\()(\d+)\)?$')
_SKIP_SHARD_TABLES = {'meta', 'src', 'sqlite_sequence'}


def _leaf_user_tables(db_path):
    c = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    try:
        names = [r[0] for r in c.execute(
            "select name from sqlite_master where type='table' and name not like 'sqlite_%'")]
    finally:
        c.close()
    return {n for n in names if n not in _SKIP_SHARD_TABLES}


def _sheet_target_table(sheet: str, tables: set) -> str | None:
    """Map a workbook sheet name to the sub-db table it shards.

    Exact table names win. A trailing shard index (`clin_2`, `clin#2`,
    `clin (2)`) still counts toward that table, so renaming the index
    form does not invent a new table. `analysis` is a workbook-only
    ledger and is not a sub-db table.
    """
    if not sheet or sheet == 'analysis':
        return None
    if sheet in tables:
        return sheet
    m = _SHARD_SUFFIX.search(sheet)
    if m:
        base = sheet[:m.start()]
        if base in tables:
            return base
        for t in tables:
            if len(t) > 31 and base == t[:31]:
                return t
    for t in tables:
        if len(t) > 31 and sheet == t[:31]:
            return t
    return None


def _map_csv_shards(map_path: pathlib.Path) -> dict:
    """(src_file, target_table) -> set of src_sheet from official map.csv."""
    found: dict = {}
    with map_path.open(encoding='utf-8-sig', newline='') as fh:
        rows = csv.DictReader(fh)
        for row in rows:
            table = (row.get('target_table') or '').strip()
            sheet = (row.get('src_sheet') or '').strip()
            src = (row.get('src_file') or '').strip()
            if not table or not sheet or table == 'analysis':
                continue
            found.setdefault((src, table), set()).add(sheet)
    return found


def _xlsx_shards(xlsx_path: pathlib.Path, tables: set) -> dict:
    """table -> set of sheet names, using the official sheet-to-table map."""
    from openpyxl import load_workbook
    wb = load_workbook(xlsx_path, read_only=True, data_only=True)
    try:
        names = list(wb.sheetnames)
    finally:
        wb.close()
    found: dict = {}
    for sheet in names:
        table = _sheet_target_table(sheet, tables)
        if not table:
            continue
        found.setdefault(table, set()).add(sheet)
    return found


def d106_table_shards(projs):
    """D106: at most MAX_TABLE_SHARDS workbook sheets per target table.

    Counts from map.csv (authoritative target_table, so a renamed sheet
    still counts) and from the current source workbook (sheet names
    mapped back to tables). A leaf with many sheets is fine when each
    table has at most five shards.
    """
    out = []
    n_bad = 0
    for slug, db in projs:
        dbp = pathlib.Path(db)
        if not dbp.exists():
            continue
        leaf = dbp.parent
        tables = _leaf_user_tables(dbp)
        per_table: dict = {}
        mapcsv = leaf / 'map.csv'
        if mapcsv.exists():
            for (_src, table), sheets in _map_csv_shards(mapcsv).items():
                per_table.setdefault(table, set()).update(sheets)
        xlsx = leaf / f'{slug}.xlsx'
        if xlsx.exists():
            try:
                for table, sheets in _xlsx_shards(xlsx, tables).items():
                    per_table.setdefault(table, set()).update(sheets)
            except Exception as e:
                out.append(f'  · {slug} 现行源工作簿无法读取：{e}')
        for table, sheets in sorted(per_table.items()):
            if len(sheets) > MAX_TABLE_SHARDS:
                n_bad += 1
                listed = ', '.join(sorted(sheets))
                out.append(
                    f'  !! P1 {slug} 表 {table} 有 {len(sheets)} 个工作单'
                    f'（分片上限 {MAX_TABLE_SHARDS}）：{listed}'
                )
    if n_bad == 0 and not out:
        out.append('  · 无同表分片超限')
    return out, n_bad


# ``d100_table_shards`` was the old shard gate code; keep the name available
# for callers while D100 now means the standard v1 7-sheet contract.
d100_table_shards = d106_table_shards


# ---- D107（规则仓 db-gates-data.md）：入库行序冻结（report-only；--strict 转 P1）----
ROW_ORDER_PREFIX = 'row_order.'
ROW_ORDER_DEFAULT_TABLES = ('clin', 'person')


def _row_order_key_cols(con, table):
    """按 pragma 的 pk 序号取主键列；无主键返回 []。"""
    info = con.execute(f'pragma table_info("{table}")').fetchall()
    return [r[1] for r in sorted((r for r in info if r[5]), key=lambda r: r[5])]


def _row_order_seq(con, table, cols):
    """当前 rowid 序的主键序列（None 归一成空串，与基线 JSON 可比）。"""
    q = 'SELECT ' + ', '.join('"' + c.replace('"', '""') + '"' for c in cols)
    q += f' FROM "{table}" ORDER BY rowid'
    return [['' if v is None else str(v) for v in row] for row in con.execute(q)]


def d107_row_order(projs):
    """D107: ingest row order is frozen; only a preserved prefix + tail append is allowed.

    Baseline: meta key `row_order.<table>` = JSON {"keys": [...], "n": int,
    "seq": [[...], ...]}, recorded by row_order.py at ingest or after an
    owner-named re-sort. A sub-library with no baseline for a default table
    (clin / person) is reported as unregistered (info only, not a violation).
    """
    out = []
    n_bad = 0
    n_unreg = 0
    for slug, db in projs:
        dbp = pathlib.Path(db)
        if not dbp.exists():
            continue
        c = sqlite3.connect(f'file:{dbp}?mode=ro', uri=True)
        try:
            tables = {r[0] for r in c.execute(
                "select name from sqlite_master where type='table'")}
            try:
                meta = dict(c.execute('select k, v from meta'))
            except sqlite3.Error:
                meta = {}
            baselines = {k[len(ROW_ORDER_PREFIX):]: v for k, v in meta.items()
                         if k.startswith(ROW_ORDER_PREFIX)}
            for t in ROW_ORDER_DEFAULT_TABLES:
                if t in tables and t not in baselines:
                    n_unreg += 1
                    out.append(f'  · {slug}.{t} 未登记入库行序基线（不判级；'
                               f'入库/重排后用 row_order.py 记 meta.{ROW_ORDER_PREFIX}{t}）')
            for table, raw in sorted(baselines.items()):
                if table not in tables:
                    n_bad += 1
                    out.append(f'  {_P1} {slug}: 基线 {ROW_ORDER_PREFIX}{table} 指向的表不存在')
                    continue
                try:
                    base = json.loads(raw)
                    bkeys = [str(x) for x in base['keys']]
                    bseq = [[('' if v is None else str(v)) for v in row]
                            for row in base['seq']]
                except (ValueError, TypeError, KeyError) as e:
                    n_bad += 1
                    out.append(f'  {_P1} {slug}.{table}: 行序基线不可读（{e}）')
                    continue
                keys = _row_order_key_cols(c, table)
                if not keys:
                    n_bad += 1
                    out.append(f'  {_P1} {slug}.{table}: 行序基线存在但表无主键列，无法比对')
                    continue
                if keys != bkeys:
                    n_bad += 1
                    out.append(f'  {_P1} {slug}.{table}: 主键列与基线不一致（现 {keys} / 基线 {bkeys}）')
                    continue
                if not bseq:
                    n_unreg += 1
                    out.append(f'  · {slug}.{table} 行序基线为空（n=0），不设防')
                    continue
                if base.get('n') != len(bseq):
                    n_bad += 1
                    out.append(f'  {_P1} {slug}.{table}: 行序基线自相矛盾（n={base.get("n")} vs seq {len(bseq)}）')
                    continue
                cur = _row_order_seq(c, table, keys)
                if cur[:len(bseq)] == bseq:
                    out.append(f'  · {slug}.{table} 行序：基线 {len(bseq)} 行 / 当前 {len(cur)} 行，'
                               '前缀保持（只允许尾部追加）')
                else:
                    n_bad += 1
                    i = next((i for i, (a, b) in enumerate(zip(cur, bseq)) if a != b),
                             min(len(cur), len(bseq)))
                    out.append(f'  {_P1} {slug}.{table}: 入库行序被改动（基线 {len(bseq)} 行 / '
                               f'当前 {len(cur)} 行，前缀在位置 {i} 不一致）；'
                               '只允许「同前缀 + 尾部追加」')
        finally:
            c.close()
    if n_bad == 0 and n_unreg == 0:
        out.append('  · 已登记基线均满足前缀保持（同前缀 + 尾部追加）')
    return out, n_bad, n_unreg


def _gate_iter_pairs(items):
    """Normalise one path / a list of paths / (label, path) pairs."""
    if items is None:
        return
    if isinstance(items, (str, pathlib.Path)):
        yield pathlib.Path(items).stem, pathlib.Path(items)
        return
    for item in items:
        if isinstance(item, (str, pathlib.Path)):
            yield pathlib.Path(item).stem, pathlib.Path(item)
        else:
            label, path = item
            yield str(label), pathlib.Path(path)


def _gate_sheetnames(path):
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        return list(wb.sheetnames)
    finally:
        wb.close()


def _gate_read_ini(path):
    """Parse the project's simple key=JSON ini (section headers are ignored)."""
    if path is None:
        return {}
    p = pathlib.Path(path)
    if not p.exists():
        return {}
    vals = {}
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith(('#', ';', '[')):
            continue
        if '=' not in line:
            continue
        k, v = line.split('=', 1)
        k = k.strip()
        v = v.strip()
        try:
            vals[k] = json.loads(v)
        except Exception:
            vals[k] = v.strip('"').strip("'")
    return vals


def _gate_ini_path(project_dir, ini=None):
    if ini is not None:
        return pathlib.Path(ini)
    p = pathlib.Path(project_dir)
    for cand in (p / 'ref' / 'settings.ini', p / 'settings.ini'):
        if cand.exists():
            return cand
    return p / 'ref' / 'settings.ini'


def _gate_workbook_path(project_dir, workbook=None, ini_vals=None):
    if workbook is not None:
        return pathlib.Path(workbook)
    p = pathlib.Path(project_dir)
    inp = (ini_vals or {}).get('INPUT')
    if isinstance(inp, str) and inp.strip():
        cand = p / inp.strip()
        if cand.exists():
            return cand
    for cand in (p / f'{p.name}.xlsx',):
        if cand.exists():
            return cand
    xs = sorted(x for x in p.glob('*.xlsx') if not x.name.startswith('~$'))
    return xs[0] if xs else p / f'{p.name}.xlsx'


def d100_seven_sheets(workbooks):
    """D100: v1 newer workbooks use exactly cln/rad/qc/icc/meta/phi/changelog."""
    expected = {'cln', 'rad', 'qc', 'icc', 'meta', 'phi', 'changelog'}
    out, n = [], 0
    for label, path in _gate_iter_pairs(workbooks):
        if not path.exists():
            out.append(f'  {_P1} {label}: workbook missing: {path.name}')
            n += 1
            continue
        try:
            names = _gate_sheetnames(path)
        except Exception as e:
            out.append(f'  {_P1} {label}: cannot read workbook: {e}')
            n += 1
            continue
        missing = sorted(expected - set(names))
        extra = sorted(set(names) - expected)
        if missing or extra:
            n += 1
            out.append(
                f'  {_P1} {label}: sheet contract != 7-set (missing={missing}, extra={extra})'
            )
        else:
            out.append(f'  · {label}: 7-sheet set OK')
    if not out:
        out.append('  · no workbook supplied')
    return out, n


d100_workbook_sheets = d100_seven_sheets


_PHI_HEADERS = frozenset({
    'name', 'name_suffix', 'patientname', 'patient_name', 'birthdate',
    'birth_date', 'studydate', 'study_date', 'phone', 'tel', 'telephone',
    'id_card', 'idcard', 'address', 'mrn', 'inpatient', 'outpatient',
    'pathology', 'imaging', 'sample', 'physical', 'physical_exam',
    'outpatient_no', 'inpatient_no', 'pathology_no', 'imaging_no',
    'sample_no', 'physical_exam_no', '住院号', '门诊号', '病理号',
    '影像号', '样本编号', '体检号', '姓名', '出生日期', '检查日期',
    '电话', '身份证', '地址',
})


def _gate_phi_header(name):
    return str(name or '').strip().lower() in _PHI_HEADERS


def d101_phi_guard(project_dir, *, workbook=None, ini=None):
    """D101: phi is never referenced by config / analysis / output receipts."""
    p = pathlib.Path(project_dir)
    ini_path = _gate_ini_path(p, ini)
    ini_vals = _gate_read_ini(ini_path)
    out, n = [], 0
    # 1) settings.ini must not name phi as a sheet / input.
    for key, val in sorted(ini_vals.items()):
        vals = val if isinstance(val, (list, tuple)) else [val]
        for x in vals:
            if isinstance(x, str) and x.strip().lower() == 'phi':
                out.append(f'  !! P0 ini {key} references phi')
                n += 1
    wb = _gate_workbook_path(p, workbook, ini_vals)
    phi_values: set[str] = set()
    if wb.exists():
        try:
            names = _gate_sheetnames(wb)
        except Exception as e:
            out.append(f'  {_P1} cannot read workbook: {e}')
            names = []
        # analysis entry sheets must not carry sensitive identity headers.
        try:
            from openpyxl import load_workbook
            wb_obj = load_workbook(wb, read_only=True, data_only=True)
            try:
                for sname in names:
                    low = sname.strip().lower()
                    ws = wb_obj[sname]
                    header = next(ws.iter_rows(min_row=1, max_row=1, values_only=True), ())
                    if low in ('cln', 'rad', 'qc', 'icc'):
                        for h in header:
                            if h is None:
                                continue
                            hlow = str(h).strip().lower()
                            if hlow in ('patient_id', 'uid'):
                                continue
                            if _gate_phi_header(h):
                                out.append(f'  !! P0 analysis sheet {sname} has PHI-like column {h}')
                                n += 1
                    elif low == 'phi':
                        for row in ws.iter_rows(min_row=1, values_only=True):
                            if row == header:
                                continue
                            for idx, h in enumerate(header):
                                if idx >= len(row):
                                    continue
                                hlow = str(h or '').strip().lower()
                                if hlow in ('patient_id', 'uid'):
                                    continue
                                if not _gate_phi_header(h):
                                    continue
                                v = row[idx]
                                if isinstance(v, str) and len(v.strip()) >= 2:
                                    phi_values.add(v.strip())
            finally:
                wb_obj.close()
        except Exception as e:
            out.append(f'  {_P1} cannot inspect workbook sheets: {e}')
    else:
        out.append(f'  · no workbook found at {wb.name}')

    # 2) console / preview / export outputs and JSON receipts must not carry
    #    a phi value.  Only counts are reported, never the values.
    targets = []
    for x in p.glob('*.html'):
        targets.append(x)
    ref = p / 'ref'
    if ref.exists():
        for pat in ('*.html', '*.json', '**/*.html', '**/*.json'):
            for x in ref.glob(pat):
                low = x.as_posix().lower()
                if '/tmp/' in low or '/data/' in low or '/code-gates/' in low:
                    continue
                if x not in targets:
                    targets.append(x)
    for x in targets:
        try:
            txt = x.read_text(encoding='utf-8', errors='ignore')
        except Exception:
            continue
        hits = sum(1 for v in phi_values if v and v in txt)
        if hits:
            out.append(f'  !! P0 output {x.name} contains phi value(s): count={hits}')
            n += hits
    if n == 0:
        out.append('  · phi guard OK (ini / analysis headers / output receipts)')
    return out, n


def d102_meta_outcomes(project_dir, *, workbook=None, ini=None, outcome_cols=None):
    """D102: every selected OUTCOME_COLS is a v1 meta scope=column outcome_candidate."""
    p = pathlib.Path(project_dir)
    ini_vals = _gate_read_ini(_gate_ini_path(p, ini))
    if outcome_cols is None:
        raw = ini_vals.get('OUTCOME_COLS')
        outcome_cols = raw if isinstance(raw, (list, tuple)) else []
    outcome_cols = [str(x) for x in (outcome_cols or []) if str(x).strip()]
    if not outcome_cols:
        return ['  · D102 exempt: no OUTCOME_COLS selected'], 0
    wb = _gate_workbook_path(p, workbook, ini_vals)
    if not wb.exists():
        return ['  · D102 exempt: no workbook'], 0
    try:
        from modules.utils.u_meta import read_meta_workbook, validate_outcomes
    except Exception as e:
        return [f'  {_P1} D102 cannot import meta reader: {e}'], 1
    meta = read_meta_workbook(wb)
    if meta is None:
        return ['  · D102 exempt: no v1 meta sheet'], 0
    issues = validate_outcomes(meta, outcome_cols)
    out = [f'  {_P1} {msg}' for msg in issues]
    if not issues:
        out.append('  · D102 OK: every selected outcome is meta-marked')
    return out, len(issues)


def d103_extract_staging(project_dbs, dict_db):
    """D103: staging only, review before promote, and active-rule fixtures."""
    out, n = [], 0
    # fixture coverage in the global dictionary
    try:
        dc = sqlite3.connect(f'file:{pathlib.Path(dict_db).resolve().as_posix()}?mode=ro', uri=True)
    except sqlite3.Error as e:
        out.append(f'  {_P1} D103 cannot open dict DB: {e}')
        return out, 1
    try:
        if not _table_names_for_gate(dc, 'extract_rule'):
            out.append(f'  {_P1} D103 dict DB has no extract_rule table')
            n += 1
        else:
            rules = dc.execute(
                "SELECT rule_id, version FROM extract_rule WHERE status='active'"
            ).fetchall()
            fixtures = set()
            if _table_names_for_gate(dc, 'extract_fixture'):
                fixtures = {
                    (str(r[0]), int(r[1]), str(r[2]))
                    for r in dc.execute(
                        'SELECT rule_id, rule_version, polarity FROM extract_fixture'
                    )
                }
            missing = []
            for rid, ver in rules:
                pols = {p for r, v, p in fixtures if r == str(rid) and v == int(ver)}
                if 'pos' not in pols or 'neg' not in pols:
                    missing.append(f'{rid} v{ver}')
            if missing:
                n += len(missing)
                out.append(f'  {_P1} D103 active rules missing pos/neg fixture: {len(missing)}')
                for m in missing[:12]:
                    out.append(f'    · {m}')
            else:
                out.append(f'  · D103 fixture coverage OK ({len(rules)} active rules)')
    finally:
        dc.close()
    for label, path in _gate_iter_pairs(project_dbs):
        if not path.exists():
            out.append(f'  {_P1} D103 {label}: project DB missing')
            n += 1
            continue
        try:
            c = sqlite3.connect(f'file:{path.resolve().as_posix()}?mode=ro', uri=True)
        except sqlite3.Error as e:
            out.append(f'  {_P1} D103 {label}: cannot open DB: {e}')
            n += 1
            continue
        try:
            tabs = {r[0] for r in c.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )}
            missing_tabs = [t for t in ('extract_run', 'extract_hit', 'extract_review', 'extract_apply')
                            if t not in tabs]
            if missing_tabs:
                n += len(missing_tabs)
                out.append(f'  {_P1} D103 {label}: missing staging tables {missing_tabs}')
                continue
            bad_apply = c.execute(
                "SELECT COUNT(*) FROM extract_apply a LEFT JOIN extract_hit h ON h.hit_id=a.hit_id "
                "WHERE h.hit_id IS NULL OR h.status<>'promoted'"
            ).fetchone()[0]
            missing_apply = c.execute(
                "SELECT COUNT(*) FROM extract_hit h LEFT JOIN extract_apply a ON a.hit_id=h.hit_id "
                "WHERE h.status='promoted' AND a.hit_id IS NULL"
            ).fetchone()[0]
            open_promoted = c.execute(
                "SELECT COUNT(*) FROM extract_hit h JOIN extract_review r ON r.hit_id=h.hit_id "
                "WHERE h.status='promoted' AND r.status='open'"
            ).fetchone()[0]
            bad = bad_apply + missing_apply + open_promoted
            if bad:
                n += bad
                out.append(
                    f'  {_P1} D103 {label}: apply/status violations={bad} '
                    f'(bad_apply={bad_apply}, promoted_without_apply={missing_apply}, '
                    f'promoted_with_open_review={open_promoted})'
                )
            else:
                out.append(f'  · D103 {label}: staging/promotion state OK')
        finally:
            c.close()
    return out, n


def _table_names_for_gate(conn, table):
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
    ).fetchone() is not None


def d104_missingness_drop(project_dir, *, workbook=None, ini=None, receipt=None):
    """D104: analysis-entry >50% drop has a receipt, mirror and protected cols."""
    p = pathlib.Path(project_dir)
    ini_vals = _gate_read_ini(_gate_ini_path(p, ini))
    wb = _gate_workbook_path(p, workbook, ini_vals)
    receipt_path = pathlib.Path(receipt) if receipt is not None else p / 'ref' / 'qc_missingness_drop.json'
    out, n = [], 0
    if not wb.exists():
        return ['  · D104 exempt: no workbook'], 0
    try:
        import pandas as pd
        from modules.utils.u_meta import read_meta_workbook
    except Exception as e:
        return [f'  {_P1} D104 cannot import reader: {e}'], 1
    try:
        names = _gate_sheetnames(wb)
    except Exception as e:
        return [f'  {_P1} D104 cannot read workbook: {e}'], 1
    sheets = []
    for s in (
        ini_vals.get('CLIN_SHEET') or 'cln',
        ini_vals.get('RAD_SHEET') or 'rad',
    ):
        if isinstance(s, str) and s.strip() and s not in sheets and s in names:
            sheets.append(s)
    protected = {
        'Patient_ID', 'patient_id', 'Split', 'Group', 'group',
        'Time_to_Event', 'time_to_event', 'Time', 'time',
        'SURVIVAL_TIME', 'ipcw_time',
    }
    for key in (
        'CLIN_ID_COL', 'RAD_ID_COL', 'SPLIT_COL', 'SURVIVAL_TIME_COL',
        'TD_IPCW_TIME_COL', 'GROUP_SOURCE_COL', 'SUBGROUP_COL', 'GROUP_COL_KEYWORD',
    ):
        v = ini_vals.get(key)
        if isinstance(v, str) and v.strip():
            protected.add(v.strip())
    for key in ('OUTCOME_COLS', 'RAD_ID_COLS'):
        v = ini_vals.get(key)
        if isinstance(v, (list, tuple)):
            protected.update(str(x).strip() for x in v if str(x).strip())
    high: dict[str, float] = {}
    basis_label = 'whole analysis cohort'
    for sheet in sheets:
        try:
            df = pd.read_excel(wb, sheet_name=sheet)
        except Exception as e:
            out.append(f'  {_P1} D104 cannot read sheet {sheet}: {e}')
            n += 1
            continue
        split_col = ini_vals.get('SPLIT_COL') or ('Split' if 'Split' in df.columns else '')
        if isinstance(split_col, str) and split_col and split_col in df.columns:
            train_mask = df[split_col].map(
                lambda x: isinstance(x, str) and x.strip().lower() == 'train'
            )
            basis = df[train_mask] if bool(train_mask.any()) else df
            basis_label = 'train' if bool(train_mask.any()) else 'whole analysis cohort'
        else:
            basis = df
        for col in df.columns:
            name = str(col)
            if name in protected:
                continue
            low = name.lower()
            if (low in {'time', 'time_to_event', 'survival_time', 'ipcw_time'}
                    or low.startswith('time_') or low.endswith('_time')
                    or 'time_to_event' in low):
                continue
            s = basis[col]
            miss = s.isna() | s.map(
                lambda x: isinstance(x, str) and x.strip().lower() == 'missing'
            )
            rate = float(miss.mean()) if len(basis) else 0.0
            if rate > 0.5:
                high[name] = max(high.get(name, 0.0), rate)
    receipt_cols: dict[str, float] = {}
    if receipt_path.exists():
        try:
            data = json.loads(receipt_path.read_text(encoding='utf-8'))
            entries = data.get('dropped', [])
            if not isinstance(entries, list):
                raise ValueError('dropped is not a list')
            for e in entries:
                c = str(e.get('column'))
                rate = float(e.get('missing_rate'))
                receipt_cols[c] = rate
        except Exception as e:
            out.append(f'  {_P1} D104 in valid missingness receipt: {e}')
            n += 1
    if high and not receipt_path.exists():
        n += 1
        out.append(
            f'  {_P1} D104 high-missing columns lack receipt ({basis_label}): '
            + ', '.join(f'{k}={v:.1%}' for k, v in sorted(high.items())[:12])
        )
    if receipt_path.exists():
        missing_from_receipt = sorted(set(high) - set(receipt_cols))
        if missing_from_receipt:
            n += len(missing_from_receipt)
            out.append(
                '  ' + _P1 + ' D104 receipt misses high-missing columns: '
                + ', '.join(missing_from_receipt)
            )
        for c, rate in receipt_cols.items():
            if c in protected:
                n += 1
                out.append(f'  {_P1} D104 protected column dropped in receipt: {c}')
            if not (rate > 0.5):
                n += 1
                out.append(f'  {_P1} D104 receipt rate is not >50%: {c}={rate}')
        # workbook mirror: meta.dropped_columns or a qc row/cell naming the column
        meta = read_meta_workbook(wb)
        meta_dropped = None
        if meta:
            meta_dropped = meta.get('workbook', {}).get('dropped_columns')
        qc_cells: set[str] = set()
        if 'qc' in names:
            try:
                qdf = pd.read_excel(wb, sheet_name='qc')
                for v in qdf.to_numpy().ravel():
                    if v is not None and not pd.isna(v):
                        qc_cells.add(str(v).strip())
            except Exception:
                pass
        meta_text = str(meta_dropped or '')
        for c in receipt_cols:
            if c in meta_text or c in qc_cells:
                continue
            n += 1
            out.append(f'  {_P1} D104 missing meta/qc mirror for dropped column: {c}')
    if n == 0:
        out.append('  · D104 OK: missingness receipt / protected columns / meta-qc mirror')
    return out, n


def d105_cjk_scope(dict_db, project_dbs=()):
    """D105: CJK only in extract tables (alias/pattern/enum source/fixture text)."""
    import re as _re
    cjk = _re.compile(r'[\u3400-\u9fff]')
    allowed_dict = {
        'item_alias', 'enum_map', 'extract_rule', 'extract_fixture',
        'enum_set', 'extract_override',
    }
    out, n = [], 0

    def scan(db_path, label, allowed_tables):
        nonlocal n
        try:
            c = sqlite3.connect(f'file:{pathlib.Path(db_path).resolve().as_posix()}?mode=ro', uri=True)
        except sqlite3.Error as e:
            out.append(f'  {_P1} D105 {label}: cannot open DB: {e}')
            n += 1
            return
        try:
            for table in _iter_user_tables(c):
                low = table.lower()
                if table in allowed_tables or low.startswith('extract_') or table in ('meta',):
                    continue
                for col, typ in _ti(c, table):
                    if not _is_text(typ) and typ:
                        continue
                    try:
                        vals = c.execute(
                            f'SELECT {_qi(col)} FROM {_qi(table)} WHERE {_qi(col)} IS NOT NULL'
                        ).fetchall()
                    except sqlite3.Error:
                        continue
                    hits = sum(1 for (v,) in vals if v is not None and cjk.search(str(v)))
                    if hits:
                        out.append(
                            f'  {_P1} D105 {label}.{table}.{col}: CJK cells={hits}'
                        )
                        n += hits
        finally:
            c.close()

    if dict_db and pathlib.Path(dict_db).exists():
        scan(dict_db, 'dict', allowed_dict)
    for label, path in _gate_iter_pairs(project_dbs):
        if path.exists():
            scan(path, label, set())
    if n == 0:
        out.append('  · D105 CJK scope OK')
    return out, n


def main():
    if not FAM_DB.exists():
        # 家族库不在 = 桶名没切或库没搬。直接说清楚，别让 sqlite 抛 traceback 掩盖原因。
        print(f'FAIL {FAM}：缺家族库 {FAM_DB}')
        print('     家族库桶只认 _PHI，子工程库在 <family>/<slug>/<slug>db；先跑迁移再验。')
        sys.exit(2)
    out = [f'# gate.log  built={datetime.datetime.now():%Y-%m-%d %H:%M:%S}  python={sys.version.split()[0]}']
    phis = phi_values()
    out.append(f'PHI 值集合（家族库 id 的 name/id_card/phone/address）= {len(phis)} 个')
    all_rows = []
    _pending = []
    d68 = d34_registry(FAM, FAM_DB)
    out.append('')
    out.append('== D68 双向登记门（库在账不在 / 账在库不在）')
    for ln in d68:
        out.append(ln)
    n68 = len([1 for x in d68 if '!!' in x])
    if n68:
        all_rows.append((f'family:{FAM}', 'ref_project', 'D34', n68))
    for tag, p in [(f'family:{FAM}', FAM_DB)] + [(f'proj:{s}', p) for s, p in PROJ]:
        if not p.exists():
            out.append(f'{tag}: 缺失 {p}')
            all_rows.append((tag, '-', 'MISSING', 'ERR'))
            continue
        c = sqlite3.connect(f'file:{p}?mode=ro', uri=True)
        integ = c.execute('pragma integrity_check').fetchone()[0]
        fk = c.execute('pragma foreign_key_check').fetchall()
        tabs = [(t, c.execute(f'select count(*) from "{t}"').fetchone()[0])
                for (t,) in c.execute("select name from sqlite_master where type='table'").fetchall()]
        out.append(f'\n== {tag}  {p}')
        out.append(f'bytes={p.stat().st_size} sha256={sha(p)}')
        out.append(f'integrity_check={integ}  foreign_key_check={len(fk)} 违规')
        out.append('tables: ' + ', '.join(f'{t}={n}' for t, n in tabs))
        drift = d70(p, tag.startswith('proj:'))
        out.append('D70 结构漂移：' + ('0 项 .' if not drift else f'{len(drift)} 项 !!'))
        for ln in drift[:10]:
            out.append('  !! ' + ln)
        if drift:
            all_rows.append((tag, '-', 'D58', len(drift)))
        rows = check_gate(c, tag)
        bad = [r for r in rows if (isinstance(r[3], int) and r[3] > 0) or isinstance(r[3], str)]
        out.append(f'CHECK 复验：共 {len(rows)} 条，违反 {len(bad)} 条')
        for r in bad:
            out.append(f'  !! {r[1]} :: {r[2]} -> {r[3]}')
        all_rows += rows
        if tag.startswith('proj'):
            d62, b62, p0_62 = d62_blob_ptr(p)
            out.append('D62 跨族 blob 指针：')
            for ln in d62:
                out.append('  ' + ln)
            if b62:
                all_rows.append((tag, 'src', 'D62', b62))
            if p0_62:
                all_rows.append((tag, 'src', 'D62_P0', p0_62))
            sem = semantic_gates(p) + parent_gates(p)
            d48 = d48_d49_d50(p)
            out.append('D48/D49/D50：')
            for ln in d48:
                out.append('  ' + ln)
            d54 = d54_phi_valueset(p, FAM_DB, scope=f'proj:{tag.split(":",1)[1]}')
            out.append('D54：')
            for ln in d54:
                out.append('  ' + ln)
            if any(ln.rstrip().endswith('!!') for ln in d54):
                all_rows.append((tag, '-', 'D54', sum(1 for ln in d54 if ln.rstrip().endswith('!!'))))
            d53 = d53_placeholder_values(p)
            out.append('D53：')
            for ln in d53:
                out.append('  ' + ln)
            if any(ln.rstrip().endswith('!!') for ln in d53):
                all_rows.append((tag, '-', 'D53', sum(1 for ln in d53 if ln.rstrip().endswith('!!'))))
            d55, b55 = d55_relative_time(p)
            out.append('D55：')
            for ln in d55:
                out.append('  ' + ln)
            if b55:
                all_rows.append((tag, '-', 'D55', b55))
            d56, b56 = d68_mtime_period(p)
            out.append('D56：')
            for ln in d56:
                out.append('  ' + ln)
            if b56:
                all_rows.append((tag, '-', 'D56', b56))
            d64, b64 = d64_header_rows(p)
            out.append('D64：')
            for ln in d64:
                out.append('  ' + ln)
            if b64:
                all_rows.append((tag, 'src', 'D64', b64))
                d65 = d65_origin_unknown(p)
                for ln in d65:
                    print('    ' + ln)
                all_rows.append((tag, 'clin', 'D65', 0))
            d67 = d67_value_conflict(p)
            out.append('D67：')
            for ln in d67:
                out.append('  ' + ln)
            if any('[待修]' in ln for ln in d67):
                out.append('  ==> 计入「待修」（P2/换库前必修），不进家级违规')
                _pending.append((tag, 'meta', 'D67'))
            d5152 = d51_d52(p)
            out.append('D51/D52：')
            for ln in d5152:
                out.append('  ' + ln)
            if any(ln.rstrip().endswith('!!') for ln in d5152):
                all_rows.append((tag, '-', 'D51_52', sum(1 for ln in d5152 if ln.rstrip().endswith('!!'))))
            if any(ln.rstrip().endswith('!!') for ln in d48):
                all_rows.append((tag, '-', 'D48_50', sum(1 for ln in d48 if ln.rstrip().endswith('!!'))))
            out.append(f'语义门（§3 period_unit / §8.4 qc 落点 / §8.3 混编码）：{len(sem)} 条')
            for sev, msg, n in sem:
                out.append(f'  !! {sev} {msg} -> {n}')
            raw_hits = phi_scan(p, phis) + idnum_leak(p, FAM_DB)
            hits = [h for h in raw_hits if h[2] in ('COLUMN_NAME', 'VALUE', 'IDNUM_LEAK')]
            soft = [h for h in raw_hits if h[2] == 'IDNUM_COLLISION_KEYCOL']
            out.append(f'PHI 值级扫描：命中 {len(hits)}  -> {hits if hits else "无"}')
            if soft:
                out.append(f'  ~~ 键列与院号字面碰撞（非泄漏，已单列 qc ID_COLLISION/P2）：{soft}')
            slug = tag.split(':')[1]
            miss, extra = dict_cov(p, f'proj:{slug}', FAM_DB)
            out.append(f'dict 覆盖：clin 列 {len([r for r in c.execute("pragma table_info(clin)")])} 个，缺 dict {len(miss)} {miss}，多余 {len(extra)} {extra}')
            hard = [h for h in hits if h[2] != 'IDNUM_COLLISION_KEYCOL']
            if os.environ.get('GATE_DEBUG'):
                out.append(f'  DEBUG miss={miss} extra={extra} hard={hard} sem={sem}')
            if miss or extra or hard or sem:
                all_rows.append((tag, '-', 'SEM/PHI/DICT', len(miss) + len(extra) + len(hard) + len(sem)))
        c.close()
    d75, b75, n75 = d75_id_triple_unique()
    out.append('\n== D75 号码三元唯一性（占位共享只报数；检查/违规见下行）')
    out.extend(d75)
    if b75:
        all_rows.append((f'family:{FAM}', 'id_number', 'D75', b75))
    d71, b71 = d71_seg9_idnum()
    out.append('\n== D71 号码表纯度（9 段不得持号码；检查/违规见下行）')
    out.extend(d71)
    if b71:
        all_rows.append((f'family:{FAM}', 'id_number', 'D71', b71))
    d72, b72 = d72_identity_grain()
    out.append('\n== D72 身份粒度 ↔ 段位（检查/违规见下行）')
    out.extend(d72)
    if b72:
        all_rows.append((f'family:{FAM}', 'person', 'D72', b72))
    # D73 只报数（不进 all_rows）：合成标签进姓名会让报告写出「患者 Subject1」
    _l73, _n73 = d73_name_label(FAM_DB)
    try:
        with sqlite3.connect(f'file:{FAM_DB}?mode=ro', uri=True) as _c73:
            _n73_checked = _c73.execute(
                "select count(*) from id where coalesce(trim(name),'')<>''").fetchone()[0]
    except sqlite3.Error:
        _n73_checked = 0
    out.append(f'\n== D73 姓名是否合成标签：检查 {_n73_checked} 个 id.name，违规 0 个（命中 {_n73} 条，只报数）')
    out.extend('  ' + x for x in _l73)
    _l76, _n76 = d76_named_seg0(FAM_DB)
    out.append(f'\n== D76 0 段无名标签身份（P1）：检查 {_n76} 条')
    out.extend('  !! P1 ' + x for x in _l76[:20])
    all_rows.append((f'family:{FAM}', 'id', 'D76', _n76))
    _l77, _n77 = d77_orphan_ids(STAGE / FAM, FAM_DB)
    out.append(f'\n== D77 零引用身份行（P1，只报数）：检查 {_n77} 行')
    out.extend('  ' + x for x in _l77)
    _l78, _n78 = d78_dict_provenance(FAM_DB)
    _l82, _n82, _t82, _s82 = d82_source_format(FAM_DB)
    out.append(f'\n== D82 dict.source 按表分级（clin/src 需可追；*_value 允许派生；基线 meta.d82_debt_rows）：'
               f'检查 {_t82} 行，新债 {_n82} 行')
    out.extend(_l82)
    if _n82:
        all_rows.append((f'family:{FAM}', 'dict', 'D82', _n82))
    if _s82 == 'no-baseline':
        _pending.append((f'family:{FAM}', 'meta', 'D82-BASELINE'))
    elif _s82 == 'stale':
        _pending.append((f'family:{FAM}', 'meta', 'D82-BASELINE-STALE'))
    out.append(f'\n== D78 值列溯源（dict.source）：{_n78} 个值列缺 source（P1）')
    out.extend(_l78[:20])
    if _n78:
        all_rows.append((f'family:{FAM}', 'dict', 'D78', _n78))
    _l80, _n80 = d80_phi_composite(FAM_DB)
    for _slug, _p in PROJ:
        _a, _b = d80_phi_composite(_p)
        _l80.extend(_a)
        _n80 += _b
    out.append(f'\n== D80 「姓名(号码)」拼接串（P1）：{_n80} 格')
    out.extend(_l80[:20])
    if _n80:
        all_rows.append((f'family:{FAM}', 'clin', 'D80', _n80))
    _l79, _n79, _c79, _u79 = d79_idnum_registry(FAM_DB, FAM, PROJ)
    out.append(f'\n== D79 号码表账实相符（P1）：检查 {_c79} 个项目，违规 {_n79} 个'
               + (f'；另有 {_u79} 个项目未登记 id_number_n（只报数）' if _u79 else ''))
    out.extend(_l79[:20])
    if _n79:
        all_rows.append((f'family:{FAM}', 'id_number', 'D79', _n79))
    # D81 只报数：空模态表可能是「这家本来没有这种影像」的正常留痕，
    # 但空表必须留下 `qc(MODAL_ABSENT)`——空与「没记」在库里长得一样。
    _l81 = d81_empty_modals(PROJ)
    out.append(f'\n== D81 空模态表是否记账（只报数）：{len(_l81)} 处')
    out.extend(_l81[:20])
    # ---- D87–D92（规则仓「身份表与病理段」节）：初版一律 report-only ----
    # 只出计数：不进 all_rows、不写 '!!'，所以不改 ok、不改 rc；转 P1 时再挂到 all_rows。
    _l87, _n87 = d87_fingerprint(FAM_DB, PROJ)
    out.append(f'\n== D87 结构指纹（id 24 列 / clin 头 11 列按名按序；report-only）：{_n87} 项不符')
    out.extend(_l87)
    _l88, _n88 = d88_dict_coverage(FAM_DB, PROJ)
    out.append(f'\n== D88 dict 覆盖（clin 变量列按名匹配；report-only）：{_n88} 列缺 dict 记录')
    out.extend(_l88)
    _l89, _n89 = d89_colname(PROJ)
    out.append(f'\n== D89 列名缩写合规（^[a-z][a-z0-9_]{{1,30}}$；report-only）：{_n89} 个违规')
    out.extend(_l89)
    _l90, _n90 = d90_empty_shift(FAM_DB)
    out.append(f'\n== D90 空值不挪位（subject_label 兼容列；report-only）：{_n90} 行')
    out.extend(_l90)
    _l91, _n91 = d91_path_long(PROJ)
    out.append(f'\n== D91 病理长文本（>1000 / 200–1000 字；report-only）：{_n91} 格')
    out.extend(_l91)
    _l92, _n92 = d92_clean_residue(PROJ)
    out.append(f'\n== D92 入表清洗残留（病理族目标列；report-only）：{_n92} 格')
    out.extend(_l92)
    # ---- D93–D99：D95 / D96 / D98 机器化但默认 report-only（--strict 才转 P1）；D93 / D94 / D97 / D99 恒 report-only ----
    _mode = 'P1' if STRICT else 'report-only'
    _l93, _n93 = d93_ri_soft()
    out.append('\n== D93 参考区间软门（report-only，不判级）')
    out.extend(_l93)
    _l94, _n94 = d94_qc_codes()
    out.append(f'\n== D94 qc.code 受控（词表 qc_codes.tsv；report-only）：{_n94} 个未登记码')
    out.extend(_l94)
    _l95, _n95 = d95_dict_contract(_dict_db_path(), FAM_DB, PROJ)
    out.append(f'\n== D95 dict 覆盖契约（全局 dict.db / DB5T_DICT；{_mode}）：{_n95} 项')
    out.extend(_l95)
    if STRICT and _n95:
        all_rows.append((f'family:{FAM}', 'dict', 'D95', _n95))
    _l96, _n96 = d96_count_conservation(PROJ)
    out.append(f'\n== D96 计数守恒（Σ clin.merged_n = Σ src.rows active；{_mode}）：{_n96} 个库')
    out.extend(_l96)
    if STRICT and _n96:
        all_rows.append((f'family:{FAM}', 'clin', 'D96', _n96))
    _l97, _n97 = d97_col_purity(PROJ)
    out.append('\n== D97 列格式纯度（按域判混合；report-only，不判级）')
    out.extend(_l97)
    _l98, _n98 = d98_ascii_units(FAM_DB, PROJ)
    out.append(f'\n== D98 命名与外置单位（律 1 ASCII；列名不得内嵌单位；{_mode}）：{_n98} 项')
    out.extend(_l98)
    if STRICT and _n98:
        all_rows.append((f'family:{FAM}', 'clin', 'D98', _n98))
    _l99, _n99 = d99_enum_domain()
    out.append('\n== D99 枚举值域（report-only，不判级）')
    out.extend(_l99)
    _l100, _n100 = d106_table_shards(PROJ)
    out.append(f'\n== D106 同表工作单分片（同一张表最多 {MAX_TABLE_SHARDS} 单；整簿不设上限）：{_n100} 项')
    out.extend(_l100)
    if _n100:
        all_rows.append((f'family:{FAM}', 'src', 'D106', _n100))
    _l107, _n107, _u107 = d107_row_order(PROJ)
    out.append(f'\n== D107 入库行序冻结（{_mode}）：{_n107} 项违规；未登记基线 {_u107} 表')
    out.extend(_l107)
    if STRICT and _n107:
        all_rows.append((f'family:{FAM}', 'clin', 'D107', _n107))
    # 只报数：零引用行可能是「数据只在 excluded_sheets 里」的正常留痕，判级交人工定性。
    d63, b63 = d63_uid_segments()
    out.append(f'\n== D63 三段 uid 映射（0 human / 8 animal / 9 占位）：{b63} 条')
    for ln in d63:
        out.append('  ' + ln)
    if b63:
        all_rows.append((f'family:{FAM}', 'id', 'D63', b63))
    _l74, _n74 = d74_meta_keys(FAM_DB)
    out.append(f'\n== D74 meta 必备键：{_n74} 项缺失（只报数）')
    out.extend('  ' + x for x in _l74)
    mir = mirror_gates()
    out.append(f'\n== 家族库镜像门（ref_project.period_unit vs 子库 meta.period_unit）：{len(mir)} 条')
    for sev, msg, n in mir:
        out.append(f'  !! {sev} {msg} -> {n}')
    if mir:
        all_rows.append((f'family:{FAM}', 'ref_project', 'MIRROR', len(mir)))
    lon = longitudinal_gate()
    mr = multi_record_gate()
    out.append(f'\n== 多重记录门（multi_record_n 镜像 + 实时重算 / UNK 多条需 qc）：{len(mr)} 条')
    for sev, msg, n in mr:
        out.append(f'  !! {sev} {msg} -> {n}')
    if mr:
        all_rows.append((f'family:{FAM}', 'ref_project', 'MULTI_RECORD', len(mr)))
    out.append(f'\n== 纵向门（ref_project.longitudinal_n = 子库 meta = 实时重算）：{len(lon)} 条')
    for sev, msg, n in lon:
        out.append(f'  !! {sev} {msg} -> {n}')
    if lon:
        all_rows.append((f'family:{FAM}', 'ref_project', 'LONGITUDINAL', len(lon)))
    ok = all((isinstance(r[3], int) and r[3] == 0) for r in all_rows) and '!!' not in '\n'.join(out)
    if not ok:
        # 汇总说「存在违反」就要点名：只写一句话等于让人回去逐行找（2026-11-28 试点 MM 踩过一次，
        # 输出里一个 `!!` 都没有却报违规，查了半小时才发现是账本行非零）。
        bad_rows = [f'{a}.{b}:{c}={d}' for a, b, c, d in all_rows
                    if isinstance(d, int) and d != 0]
        out.append('\n违规账本行：' + ('; '.join(bad_rows) if bad_rows else '（无账本行，见正文 !! 行）'))
    _pt = f'（待修 {len(_pending)}）' if _pending else ''
    if _pending:
        out.append('\n待修（P2/换库前必修，不计家级违规）：' +
                   '; '.join(f'{a}:{b}.{c}' for a, b, c in _pending))
    out.append(f'\nCHECK 全库汇总：{"全部通过" if ok else "存在违反，见上"}{_pt}')
    if '--cutover' in sys.argv:
        # 换库前一次性判定：现算「违反 + 待修」，不落任何库存字段（能算出来的不落盘）
        v = [r for r in all_rows if not (isinstance(r[3], int) and r[3] == 0)]
        lines = [f'# cutover blockers — {FAM}', '',
                 f'- 生成时间：{datetime.datetime.now().isoformat(timespec="seconds")}',
                 f'- 违反（P0/P1）：{len(v)}', f'- 待修（换库前必修）：{len(_pending)}', '']
        lines += ['## 违反'] + ([f'- {a} | {b}.{c}' for a, b, c in v] or ['- 无'])
        lines += ['', '## 待修'] + ([f'- {a} | {b}.{c}' for a, b, c in _pending] or ['- 无'])
        cb = OUT / 'cutover_blockers.md'
        cb.parent.mkdir(parents=True, exist_ok=True)
        # 按家族分段维护：只替换本家族段，其它家族段原样保留（旧实现用 split[0] 会把后面全丢）
        prev = cb.read_text(encoding='utf-8') if cb.exists() else ''
        secs = {}
        for chunk in re.split(r'(?m)^# cutover blockers — ', prev):
            chunk = chunk.strip()
            if not chunk:
                continue
            name, _, body = chunk.partition('\n')
            if name.strip():
                secs[name.strip()] = body.strip()
        secs[FAM] = '\n'.join(lines[1:]).strip()
        order = [f for f in ('MCI', 'LC', 'EC', 'SSD', 'EGVB', 'OTHERS', 'ACN', 'CID', 'MM', 'SCH', 'SCC', 'WML')
                 if f in secs] + sorted(f for f in secs if f not in
                                        ('MCI', 'LC', 'EC', 'SSD', 'EGVB', 'OTHERS', 'ACN', 'CID', 'MM', 'SCH', 'SCC', 'WML'))
        cb.write_text('\n\n'.join(f'# cutover blockers — {f}\n\n' + secs[f] for f in order) + '\n',
                      encoding='utf-8')
        out.append(f'CUTOVER: 违反 {len(v)} / 待修 {len(_pending)} → {cb}')
    # 自检：门禁必须真的产出检查段。2026-11-25 我把一个函数插进 main() 体内，
    # 整段检查被吞、打印为空、退出码仍 0——「空输出 = 通过」是这类工具最危险的失败模式。
    _secs = sum(1 for ln in '\n'.join(out).split('\n') if ln.startswith('== '))
    if _secs < 5:
        out.append(f'!! P0 GATE_SILENT 门禁只产出 {_secs} 个检查段（应 ≥5）：'
                   f'判据脚本可能被改坏，本次结果不可采信')
        all_rows.append((f'family:{FAM}', 'meta', 'GATE_SILENT', 1))
        ok = False
    if not ok and os.environ.get('GATE_DEBUG'):
        out.append('DEBUG all_rows=' + repr([r for r in all_rows if not (isinstance(r[3], int) and r[3] == 0)]))
    # 每个家族一段，原位替换而不是截断：重跑 ACN 不得让 ACY..WML 的段消失
    # （旧实现 prev.split(marker)[0] 会丢弃该家族之后的所有段，2026-11-28 修）
    head = f'##### family={FAM} #####'
    prev = LOG.read_text(encoding='utf-8') if LOG.exists() else ''
    body = '\n'.join(out)
    marker = f'\n{head}\n'
    if marker in prev:
        pre, rest = prev.split(marker, 1)
        cut = rest.find('\n##### family=')
        post = rest[cut:] if cut >= 0 else ''
    else:
        pre, post = prev.rstrip('\n'), ''
    lead = pre.rstrip('\n')
    new = (lead + '\n\n' if lead.strip() else '\n') + f'{head}\n' + body + '\n'
    if post:
        new += post.lstrip('\n') + '\n'
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text(new, encoding='utf-8')
    print('\n'.join(out))


def d67_value_conflict(path):
    """D67：meta.value_conflict_state 表示「冲突未持久化」时，报告标红、换库前必修。"""
    c = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    r = c.execute("select v from meta where k='value_conflict_state'").fetchone()
    c.close()
    if r and r[0] and 'not_persisted' in str(r[0]):
        return [f'D67 VALUE_CONFLICT 未持久化（meta.value_conflict_state={r[0]}）：'
                f'零冲突与「没记」同形，换库前必修 [待修]']
    return ['D67 VALUE_CONFLICT 状态已持久化 .']

if __name__ == '__main__':
    main()
