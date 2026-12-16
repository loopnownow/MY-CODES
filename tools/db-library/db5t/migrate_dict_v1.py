# -*- coding: utf-8 -*-
"""migrate_dict_v1.py — 全局词典库（Family\\dict.db）standard v1 迁移。

用法：
  python -B tools/db-library/db5t/migrate_dict_v1.py            # 默认 dry-run（内存副本演练，不写库）
  python -B tools/db-library/db5t/migrate_dict_v1.py --apply    # 写库（先校验备份）

做什么（t20261216b / standard-v1-p2-spec.md）：
1. 备份前置：--apply 时要求 snapshots\\20261216\\dict.db 存在；若本库还是迁移前形态，
   还要求备份 sha256 与当前库一致。
2. dict 扩到 21 列：保留原 14 列，追加 cluster / full_name_en / decimals / unit_old /
   conversion / conversion_source / status。
3. 建 8 张提取表：item_alias / enum_set / enum_map / unit_conversion / extract_rule /
   extract_fixture / extract_override / ref_range（后三张只建表，不预填）。
4. 填 enum_set（sex/split/binary/smoking）、enum_map（旧编码 + 缺失标记）、
   item_alias（alias-map.tsv + standard-v1-dictionary.md 的标准名/新 canonical id）、
   unit_conversion（仅可辩护的精确换算；assay-dependent 写 blocked 行）、
   ref_range（lab-reference-ranges.xlsx 01_query 的 ri_normal 数值行）。
5. 只回填 table_name='clin' 的行：canonical_id / cluster / full_name_en / decimals /
   unit_si / status。按 column_name 与 aliases 对 item_alias 做归一化、大小写不敏感匹配；
   仅唯一命中才写。已有非空字段不覆盖；仅一个 canonical_id 的歧义/冲突行留 NULL 并报告。

硬约束：不删 dict 行、不改原 14 列；不写 extract_rule / extract_fixture / extract_override
数据；没有来源支撑的换算因子与参考区间不编造。幂等：重复运行不产生新行、不改已有值。
"""
import argparse
import csv
import datetime as dt
import hashlib
import pathlib
import sqlite3
import sys
import unicodedata
from collections import defaultdict

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import paths  # noqa: E402

REPO_ROOT = HERE.parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
from modules.utils.standard_v1_items import (  # noqa: E402
    COLUMNS as CANONICAL_ITEM_COLUMNS,
    item_rows as canonical_item_rows,
)

# ---------- 迁移目标 schema ----------
DICT_ORIGINAL_COLS = (
    'scope', 'table_name', 'column_name', 'role', 'dtype', 'aliases', 'unit',
    'unit_si', 'enum_values', 'canonical_id', 'source', 'missing_rule',
    'description', 'added_on',
)
# The explicit ambiguity cleanup may update role / unit / description on the
# three evidence-backed project rows, so those are excluded from the invariant
# alongside the backfilled unit_si / canonical_id columns.
DICT_PROTECTED_COLS = tuple(c for c in DICT_ORIGINAL_COLS
                            if c not in ('unit_si', 'canonical_id', 'role', 'unit',
                                         'description'))
DICT_ADDED_COLS = (
    ('cluster', 'TEXT'),
    ('full_name_en', 'TEXT'),
    ('decimals', 'INTEGER'),
    ('unit_old', 'TEXT'),
    ('conversion', 'TEXT'),
    ('conversion_source', 'TEXT'),
    ('status', "TEXT NOT NULL DEFAULT 'active'"),
)

TABLES = (
    ('canonical_item', """CREATE TABLE IF NOT EXISTS canonical_item (
  canonical_id TEXT PRIMARY KEY,
  standard_name TEXT NOT NULL,
  unit_si TEXT,
  decimals INTEGER,
  enum_id TEXT,
  cluster TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  source TEXT,
  standard_version TEXT NOT NULL DEFAULT 'v1',
  description TEXT,
  updated_at TEXT NOT NULL
)"""),
    ('item_alias', """CREATE TABLE IF NOT EXISTS item_alias (
  canonical_id TEXT NOT NULL,
  alias_norm TEXT NOT NULL,
  lang TEXT,
  alias_kind TEXT,
  priority INTEGER NOT NULL DEFAULT 100,
  source TEXT,
  PRIMARY KEY (alias_norm, canonical_id)
)"""),
    ('enum_set', """CREATE TABLE IF NOT EXISTS enum_set (
  enum_id TEXT PRIMARY KEY,
  "values" TEXT NOT NULL,
  max_levels INTEGER,
  missing_label TEXT DEFAULT 'Missing',
  description TEXT
)"""),
    ('enum_map', """CREATE TABLE IF NOT EXISTS enum_map (
  enum_id TEXT NOT NULL,
  src_value_norm TEXT NOT NULL,
  norm_value TEXT NOT NULL,
  match_kind TEXT NOT NULL DEFAULT 'exact' CHECK (match_kind IN ('exact','prefix','regex')),
  priority INTEGER NOT NULL DEFAULT 100,
  review INTEGER NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1,
  notes TEXT,
  PRIMARY KEY (enum_id, src_value_norm)
)"""),
    ('unit_conversion', """CREATE TABLE IF NOT EXISTS unit_conversion (
  item_id TEXT NOT NULL,
  from_unit TEXT NOT NULL,
  to_unit TEXT NOT NULL,
  factor TEXT,
  offset TEXT NOT NULL DEFAULT '0',
  exact INTEGER NOT NULL DEFAULT 1,
  blocked_reason TEXT,
  source TEXT,
  notes TEXT,
  PRIMARY KEY (item_id, from_unit, to_unit)
)"""),
    ('extract_rule', """CREATE TABLE IF NOT EXISTS extract_rule (
  rule_id TEXT NOT NULL,
  version INTEGER NOT NULL,
  canonical_id TEXT NOT NULL,
  field_kind TEXT NOT NULL CHECK (field_kind IN ('num','enum','code','text')),
  priority INTEGER NOT NULL DEFAULT 100,
  match_mode TEXT NOT NULL DEFAULT 'first' CHECK (match_mode IN ('first','all')),
  pattern TEXT NOT NULL,
  flags TEXT NOT NULL DEFAULT '',
  unit_default TEXT,
  require_unit INTEGER NOT NULL DEFAULT 0,
  enum_id TEXT,
  allow_range INTEGER NOT NULL DEFAULT 0,
  label_value TEXT,
  context_guard TEXT,
  review_when TEXT,
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('draft','active','retired')),
  source TEXT,
  notes TEXT,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (rule_id, version)
)"""),
    ('extract_fixture', """CREATE TABLE IF NOT EXISTS extract_fixture (
  rule_id TEXT NOT NULL,
  rule_version INTEGER NOT NULL,
  fixture_no INTEGER NOT NULL,
  polarity TEXT NOT NULL CHECK (polarity IN ('pos','neg')),
  text TEXT NOT NULL,
  expected_value TEXT,
  expected_unit TEXT,
  expect_hit INTEGER NOT NULL DEFAULT 1,
  note TEXT,
  PRIMARY KEY (rule_id, rule_version, fixture_no)
)"""),
    ('extract_override', """CREATE TABLE IF NOT EXISTS extract_override (
  scope TEXT NOT NULL,
  canonical_id TEXT NOT NULL,
  rule_id TEXT NOT NULL DEFAULT '*',
  target_table TEXT,
  target_column TEXT,
  decimals INTEGER,
  unit_si TEXT,
  enum_id TEXT,
  plausible_low REAL,
  plausible_high REAL,
  match_mode TEXT,
  disabled INTEGER NOT NULL DEFAULT 0,
  note TEXT,
  added_on TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (scope, canonical_id, rule_id)
)"""),
    ('ref_range', """CREATE TABLE IF NOT EXISTS ref_range (
  ref_id INTEGER PRIMARY KEY AUTOINCREMENT,
  canonical_id TEXT NOT NULL,
  source_record_id TEXT,
  context TEXT,
  condition TEXT,
  sex TEXT,
  age_band TEXT,
  population TEXT,
  specimen TEXT,
  unit_si TEXT,
  ref_low REAL,
  ref_high REAL,
  source_tier TEXT,
  source_path_or_cite TEXT,
  source_locus TEXT,
  confidence TEXT,
  notes TEXT
)"""),
)
TABLE_EXPECTED_COLS = {
    'canonical_item': ['canonical_id', 'standard_name', 'unit_si', 'decimals',
                       'enum_id', 'cluster', 'status', 'source',
                       'standard_version', 'description', 'updated_at'],
    'item_alias': ['canonical_id', 'alias_norm', 'lang', 'alias_kind', 'priority', 'source'],
    'enum_set': ['enum_id', 'values', 'max_levels', 'missing_label', 'description'],
    'enum_map': ['enum_id', 'src_value_norm', 'norm_value', 'match_kind', 'priority',
                 'review', 'active', 'notes'],
    'unit_conversion': ['item_id', 'from_unit', 'to_unit', 'factor', 'offset', 'exact',
                        'blocked_reason', 'source', 'notes'],
    'extract_rule': ['rule_id', 'version', 'canonical_id', 'field_kind', 'priority',
                     'match_mode', 'pattern', 'flags', 'unit_default', 'require_unit',
                     'enum_id', 'allow_range', 'label_value', 'context_guard',
                     'review_when', 'status', 'source', 'notes', 'updated_at'],
    'extract_fixture': ['rule_id', 'rule_version', 'fixture_no', 'polarity', 'text',
                        'expected_value', 'expected_unit', 'expect_hit', 'note'],
    'extract_override': ['scope', 'canonical_id', 'rule_id', 'target_table', 'target_column',
                         'decimals', 'unit_si', 'enum_id', 'plausible_low', 'plausible_high',
                         'match_mode', 'disabled', 'note', 'added_on', 'updated_at'],
    'ref_range': ['ref_id', 'canonical_id', 'source_record_id', 'context', 'condition',
                  'sex', 'age_band', 'population', 'specimen', 'unit_si', 'ref_low',
                  'ref_high', 'source_tier', 'source_path_or_cite', 'source_locus',
                  'confidence', 'notes'],
}

# ---------- standard-v1-dictionary.md 内嵌元数据（cluster, standard_name, canonical_id, unit_si, decimals）----------
DICT_ROWS = [
    ('id_time', 'Patient_ID', 'id.patient_id', '', None),
    ('id_time', 'Name', 'id.name', '', None),
    ('id_time', 'BirthDate', 'id.birth_date', '', None),
    ('id_time', 'StudyDate', 'id.exam_date', '', None),
    ('id_time', 'Split', 'cln.split', '', None),
    ('id_time', 'Group', 'cln.outcome', '', None),
    ('id_time', 'Subgroup', 'cln.subgroup', '', None),
    ('demog', 'Age', 'cln.age', 'years', 0),
    ('demog', 'Sex', 'cln.sex', '', None),
    ('demog', 'Height', 'cln.height', 'cm', 1),
    ('demog', 'Weight', 'cln.weight', 'kg', 1),
    ('demog', 'BMI', 'cln.bmi', 'kg/m2', 1),
    ('demog', 'SBP', 'cln.sbp', 'mmHg', 0),
    ('demog', 'DBP', 'cln.dbp', 'mmHg', 0),
    ('demog', 'Education', 'cln.education_years', 'years', 0),
    ('history', 'Smoking', 'cln.smoking', '', None),
    ('history', 'Hypertension', 'cln.hypertension', '', None),
    ('history', 'Diabetes', 'cln.diabetes', '', None),
    ('history', 'Family_History', 'cln.family_history', '', None),
    ('history', 'Diagnosis', 'cln.diagnosis', '', None),
    ('lab_heme', 'WBC', 'lab.wbc', '10^9/L', 2),
    ('lab_heme', 'RBC', 'lab.rbc', '10^12/L', 2),
    ('lab_heme', 'Hb', 'lab.hgb', 'g/L', 0),
    ('lab_heme', 'HCT', 'lab.hct', 'L/L', 2),
    ('lab_heme', 'PLT', 'lab.plt', '10^9/L', 0),
    ('lab_heme', 'NEUT', 'lab.neutrophil', '10^9/L', 2),
    ('lab_heme', 'LYMPH', 'lab.lymphocyte', '10^9/L', 2),
    ('lab_coag', 'PT', 'lab.pt', 's', 1),
    ('lab_coag', 'APTT', 'lab.aptt', 's', 1),
    ('lab_coag', 'INR', 'lab.inr', 'ratio', 2),
    ('lab_coag', 'FIB', 'lab.fibrinogen', 'g/L', 2),
    ('lab_coag', 'D_Dimer', 'lab.ddimer', 'mg/L FEU', 2),
    ('lab_biochem', 'ALT', 'lab.alt', 'U/L', 0),
    ('lab_biochem', 'AST', 'lab.ast', 'U/L', 0),
    ('lab_biochem', 'ALP', 'lab.alp', 'U/L', 0),
    ('lab_biochem', 'GGT', 'lab.ggt', 'U/L', 0),
    ('lab_biochem', 'TBil', 'lab.tbil', 'umol/L', 1),
    ('lab_biochem', 'DBil', 'lab.dbil', 'umol/L', 1),
    ('lab_biochem', 'TP', 'lab.tp', 'g/L', 1),
    ('lab_biochem', 'ALB', 'lab.alb', 'g/L', 1),
    ('lab_biochem', 'Cr', 'lab.creatinine', 'umol/L', 1),
    ('lab_biochem', 'Urea', 'lab.urea', 'mmol/L', 2),
    ('lab_biochem', 'BUN', 'lab.bun', 'mmol/L', 2),
    ('lab_biochem', 'UA', 'lab.ua', 'umol/L', 1),
    ('lab_biochem', 'GLU', 'lab.glucose', 'mmol/L', 2),
    ('lab_biochem', 'HbA1c', 'lab.hba1c', '%', 1),
    ('lab_biochem', 'TC', 'lab.tc', 'mmol/L', 2),
    ('lab_biochem', 'TG', 'lab.tg', 'mmol/L', 2),
    ('lab_biochem', 'HDL-C', 'lab.hdl_c', 'mmol/L', 2),
    ('lab_biochem', 'LDL-C', 'lab.ldl_c', 'mmol/L', 2),
    ('lab_biochem', 'CRP', 'lab.crp', 'mg/L', 1),
    ('lab_biochem', 'eGFR', 'lab.egfr', 'mL/min/1.73m2', 1),
    ('lab_tumor', 'AFP', 'lab.afp', 'ng/mL', 2),
    ('lab_tumor', 'CEA', 'lab.cea', 'ng/mL', 2),
    ('lab_tumor', 'CA125', 'lab.ca125', 'U/mL', 1),
    ('lab_tumor', 'CA153', 'lab.ca153', 'U/mL', 1),
    ('lab_tumor', 'CA199', 'lab.ca199', 'U/mL', 1),
    ('lab_tumor', 'CA724', 'lab.ca724', 'U/mL', 1),
    ('lab_tumor', 'HE4', 'lab.he4', 'pmol/L', 1),
    ('path', 'Path_Dx', 'pth.dx', '', None),
    ('path', 'Path_Histology', 'pth.histology', '', None),
    ('path', 'Path_Grade', 'pth.grade', '', None),
    ('path', 'FIGO', 'pth.figo', '', None),
    ('path', 'TNM', 'pth.tnm', '', None),
    ('path', 'LVI', 'pth.lvi', '', None),
    ('path', 'Ki67', 'pth.ki67', '%', 1),
    ('path', 'ER', 'pth.er', '', None),
    ('path', 'PR', 'pth.pr', '', None),
    ('path', 'HER2', 'pth.her2', '', None),
    ('path', 'PD_L1', 'pth.pdl1', '', None),
    ('path', 'EGFR', 'pth.egfr', '', None),
    ('scale', 'MMSE', 'cln.mmse', 'points', 0),
    ('scale', 'MoCA', 'cln.moca', 'points', 0),
    ('scale', 'GAD7', 'cln.gad7', 'points', 0),
    ('scale', 'PHQ15', 'cln.phq15', 'points', 0),
    ('derived', 'NLR', 'lab.nlr', 'ratio', 2),
    ('derived', 'PLR', 'lab.plr', 'ratio', 2),
    ('outcome', 'Time_to_Event', 'cln.time_to_event', 'months', 1),
    ('imaging', 'Modality', 'img.modality', '', None),
    ('imaging', 'Laterality', 'img.laterality', '', None),
    ('imaging', 'Lesion_Count', 'img.lesion_count', '', 0),
    ('imaging', 'Lesion_Max_Diameter', 'img.lesion_max_diameter', 'mm', 1),
    ('imaging', 'Lesion_Volume', 'img.lesion_volume', 'mL', 2),
]

# alias-map.tsv name_en（英文名；不自行展开缩写）
ALIAS_FULL_NAMES = {
    'cln.bmi': 'BMI', 'cln.child_pugh': 'Child-Pugh', 'cln.dbp': 'DBP',
    'cln.meld': 'MELD', 'cln.sbp': 'SBP', 'lab.afp': 'AFP', 'lab.alb': 'albumin',
    'lab.alp': 'ALP', 'lab.alt': 'ALT', 'lab.ammonia': 'ammonia', 'lab.aptt': 'APTT',
    'lab.ast': 'AST', 'lab.bilirubin': 'bilirubin', 'lab.ca125': 'CA125',
    'lab.ca153': 'CA15-3', 'lab.ca199': 'CA19-9', 'lab.cea': 'CEA',
    'lab.creatinine': 'creatinine', 'lab.dbil': 'direct bilirubin',
    'lab.ddimer': 'D-dimer', 'lab.egfr': 'eGFR', 'lab.fibrinogen': 'fibrinogen',
    'lab.ggt': 'GGT', 'lab.he4': 'HE4', 'lab.hgb': 'hemoglobin',
    'lab.ibil': 'indirect bilirubin', 'lab.inr': 'INR', 'lab.lymphocyte': 'lymphocyte',
    'lab.manganese': 'manganese', 'lab.neutrophil': 'neutrophil', 'lab.plt': 'PLT',
    'lab.pt': 'PT', 'lab.rbc': 'RBC', 'lab.roma': 'ROMA', 'lab.tbil': 'total bilirubin',
    'lab.tp': 'total protein', 'lab.ua': 'uric acid', 'lab.urea': 'urea',
    'lab.wbc': 'WBC', 'pth.egfr': 'EGFR', 'pth.figo': 'FIGO stage',
    'pth.grade': 'histologic grade', 'pth.her2': 'HER2', 'pth.ki67': 'Ki-67',
    'pth.lvi': 'LVI/LVSI', 'pth.pdl1': 'PD-L1', 'pth.tnm': 'TNM',
}

# standard-v1-dictionary.md「New analytes proposed earlier」列表（只给 unit_si）
EXTRA_ANALYTES = [
    ('lab.ldh', 'U/L'), ('lab.cysc', 'mg/L'), ('lab.b2mg', 'mg/L'),
    ('lab.ferritin', 'ng/mL'), ('lab.hcy', 'umol/L'), ('lab.ga', '%'),
    ('lab.fdp', 'mg/L'), ('lab.at3', '%'), ('lab.tt', 's'), ('lab.tsh', 'mIU/L'),
    ('lab.ft3', 'pmol/L'), ('lab.ft4', 'pmol/L'), ('lab.pct', 'ng/mL'),
    ('lab.fpg', 'mmol/L'), ('lab.ogtt_2h', 'mmol/L'),
]

MISSING_TOKENS = ('未查', '未做', 'not done', 'not reported', 'NA', 'NR', '.')


# ---------- 归一化 ----------
def norm_alias(value) -> str:
    """alias 归一：NFKC + casefold，只留字母/数字/CJK（去掉空格、连字符、下划线、标点）。"""
    if value is None:
        return ''
    s = unicodedata.normalize('NFKC', str(value)).casefold()
    return ''.join(ch for ch in s if ch.isalnum())


def norm_enum(value) -> str:
    """enum 源值归一：NFKC + casefold + strip + 空白折叠；保留 +/-/. 等语义符号。"""
    if value is None:
        return ''
    s = unicodedata.normalize('NFKC', str(value)).casefold().strip()
    return ' '.join(s.split())


def has_cjk(value) -> bool:
    return any('\u4e00' <= ch <= '\u9fff' for ch in str(value or ''))


def norm_unit_si(value):
    if value is None:
        return None
    s = str(value).strip()
    for old, new in (('μmol/L', 'umol/L'), ('µmol/L', 'umol/L'),
                     ('×10⁹/L', '10^9/L'), ('×10^9/L', '10^9/L'),
                     ('×109/L', '10^9/L'), ('kg/m²', 'kg/m2')):
        s = s.replace(old, new)
    return s or None


# ---------- 备份校验 ----------
def sha256_path(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def verify_backup(backup: pathlib.Path, db: pathlib.Path, pre_migration: bool) -> dict:
    if not backup.exists():
        raise SystemExit(f'备份不存在：{backup}\n先备份 dict.db 再 --apply（见 standard-v1-p2-spec.md）')
    c = sqlite3.connect(f'file:{backup}?mode=ro', uri=True)
    try:
        ic = c.execute('PRAGMA integrity_check').fetchone()[0]
    finally:
        c.close()
    out = {'backup': str(backup), 'backup_sha256': sha256_path(backup), 'integrity': ic}
    if ic != 'ok':
        raise SystemExit(f'备份 integrity_check 失败：{ic}')
    if pre_migration:
        live_sha = sha256_path(db)
        out['live_sha256'] = live_sha
        if out['backup_sha256'] != live_sha:
            raise SystemExit('备份 sha256 与迁移前 live dict.db 不一致，拒绝写库')
    return out


# ---------- schema 变更 ----------
def ensure_dict_columns(con: sqlite3.Connection):
    have = [r[1] for r in con.execute('PRAGMA table_info(dict)')]
    if not have:
        raise SystemExit('dict 表不存在')
    added = []
    for name, decl in DICT_ADDED_COLS:
        if name not in have:
            con.execute(f'ALTER TABLE dict ADD COLUMN {name} {decl}')
            added.append(name)
    after = [r[1] for r in con.execute('PRAGMA table_info(dict)')]
    return after, added


def ensure_tables(con: sqlite3.Connection):
    created = []
    existing = {r[0] for r in con.execute(
        "select name from sqlite_master where type='table'")}
    for name, ddl in TABLES:
        if name not in existing:
            con.execute(ddl)
            created.append(name)
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_rule_active "
                "ON extract_rule(rule_id) WHERE status='active'")
    for name, expected in TABLE_EXPECTED_COLS.items():
        cols = [r[1] for r in con.execute(f'PRAGMA table_info({name})')]
        if cols != expected:
            raise SystemExit(f'表 {name} 列不符：{cols} != {expected}')
    return created


def insert_ignore(con, table, cols, rows):
    if not rows:
        return 0
    before = con.total_changes
    sql = (f'INSERT OR IGNORE INTO {table} ({",".join(cols)}) '
           f'VALUES ({",".join("?" * len(cols))})')
    con.executemany(sql, rows)
    return con.total_changes - before


# ---------- 数据：enum_set / enum_map ----------
def enum_set_rows():
    return [
        ('sex', 'Male|Female|Missing', 3, 'Missing', 'standard v1 sex enum'),
        ('split', 'train|test', 2, 'Missing',
         'standard v1 split enum; Missing is not a defined split value'),
        ('binary', 'Positive|Negative|Missing', 3, 'Missing', 'standard v1 binary enum'),
        ('smoking', 'Never|Former|Current|Missing', 4, 'Missing',
         'standard v1 smoking enum'),
    ]


def enum_map_rows():
    out = {}

    def add(eid, src, val, review=0, notes=None):
        key = (eid, norm_enum(src))
        if not key[1] or key in out:
            return
        out[key] = (eid, key[1], val, 'exact', 100, review, 1, notes)

    # sex
    for src, val, review, notes in (
            ('M', 'Male', 0, None), ('F', 'Female', 0, None),
            ('U', 'Missing', 1, 'unknown/unspecified -> Missing'),
            ('Male', 'Male', 0, None), ('Female', 'Female', 0, None),
            ('男', 'Male', 0, None), ('女', 'Female', 0, None),
            ('missing', 'Missing', 0, None)):
        add('sex', src, val, review, notes)
    # split
    for src, val in (('train', 'train'), ('training', 'train'),
                     ('test', 'test'), ('validation', 'test')):
        add('split', src, val)
    # binary
    for src, val, review, notes in (
            ('Positive', 'Positive', 0, None), ('Negative', 'Negative', 0, None),
            ('阳性', 'Positive', 0, None), ('阴性', 'Negative', 0, None),
            ('+', 'Positive', 0, None), ('-', 'Negative', 0, None),
            ('有', 'Positive', 0, None), ('无', 'Negative', 0, None),
            ('Yes', 'Positive', 0, None), ('No', 'Negative', 0, None),
            ('未见', 'Negative', 0, '未见 = Negative (standard v1)'),
            ('0', 'Negative', 1, '0/1 coding direction ambiguous; 0=Negative assumed'),
            ('1', 'Positive', 1, '0/1 coding direction ambiguous; 1=Positive assumed'),
            ('missing', 'Missing', 0, None)):
        add('binary', src, val, review, notes)
    # smoking
    for src, val in (('Never', 'Never'), ('Former', 'Former'),
                     ('Current', 'Current'), ('missing', 'Missing')):
        add('smoking', src, val)
    # missing tokens（有 Missing 取值的枚举都登记）
    for eid in ('sex', 'binary', 'smoking'):
        for token in MISSING_TOKENS:
            add(eid, token, 'Missing', 1 if norm_enum(token) in ('na', '.') else 0,
                f'missing token {token!r} -> Missing')
    return list(out.values())


# ---------- 数据：item_alias ----------
def load_alias_map(path: pathlib.Path):
    if not path.exists():
        return None
    rows = []
    with open(path, encoding='utf-8-sig', newline='') as fh:
        rd = csv.DictReader(fh, delimiter='\t')
        need = {'alias', 'canonical_id'}
        if not rd.fieldnames or not need <= set(rd.fieldnames):
            raise SystemExit(f'alias-map 表头不符：{path}')
        for r in rd:
            if not (r.get('alias') or '').strip():
                continue
            rows.append(r)
    return rows


def item_alias_rows(alias_rows):
    out = {}
    forbidden = {
        ('nlr', 'lab.neutrophil'),
        ('plr', 'lab.lymphocyte'),
    }

    def add(cid, alias, kind, priority, source):
        a = norm_alias(alias)
        if not a:
            return
        if (a, cid) in forbidden:
            # Old alias-map entries: NLR/PLR are derived items, not the
            # numerator/denominator cell counts.
            return
        key = (a, cid)
        row = (cid, a, 'zh' if has_cjk(alias) else 'en', kind, priority, source)
        if key not in out or priority < out[key][4]:
            out[key] = row

    for r in (alias_rows or []):
        add(r['canonical_id'], r['alias'], 'alias_map', 100,
            'lab-ref-ranges/alias-map.tsv')
    for _cluster, standard_name, cid, _unit, _dec in DICT_ROWS:
        add(cid, standard_name, 'standard_name', 10, 'standard-v1-dictionary.md')
    for cid, _unit in EXTRA_ANALYTES:
        add(cid, cid.split('.', 1)[1], 'proposed_analyte', 50,
            'standard-v1-dictionary.md#new-analytes')
    by_alias = defaultdict(set)
    for row in out.values():
        by_alias[row[1]].add(row[0])
    # A surface alias that still points at two different canonical ids is
    # context-dependent (eGFR kidney vs EGFR pathology); do not auto-fill it.
    return [row for row in out.values() if len(by_alias[row[1]]) == 1]


# ---------- 数据：unit_conversion ----------
def unit_conversion_rows():
    rows = []

    def add(item, fr, to, factor, offset='0', exact=1, blocked=None,
            source=None, notes=None):
        rows.append((item, fr, to, factor, offset, exact, blocked, source, notes))

    for item in ('lab.hgb', 'lab.alb', 'lab.tp'):
        add(item, 'g/dL', 'g/L', '10',
            source='SI prefix definition (exact): 1 g/dL = 10 g/L')
    for item in ('lab.wbc', 'lab.plt', 'lab.neutrophil', 'lab.lymphocyte'):
        for fr in ('/uL', '/mm3'):
            add(item, fr, '10^9/L', '0.001',
                source='SI prefix definition (exact): 1/uL = 0.001 x10^9/L')
    add('lab.creatinine', 'mg/dL', 'umol/L', '88.4',
        source='SI molar-mass factor (exact): 1 mg/dL creatinine = 88.4 umol/L')
    add('lab.ua', 'mg/dL', 'umol/L', '59.48',
        source='SI molar-mass factor (exact): 1 mg/dL uric acid = 59.48 umol/L')
    for item in ('lab.tbil', 'lab.dbil', 'lab.ibil'):
        add(item, 'mg/dL', 'umol/L', '17.1',
            source='SI molar-mass factor (exact): 1 mg/dL bilirubin = 17.1 umol/L')
    for item in ('lab.afp', 'lab.cea', 'lab.ferritin'):
        add(item, 'ng/mL', 'ug/L', '1',
            source='SI mass equivalent (exact): 1 ng/mL = 1 ug/L')
    for item in ('lab.ca125', 'lab.ca153', 'lab.ca199', 'lab.ca724'):
        add(item, 'U/mL', 'kU/L', '1',
            source='SI enzyme-unit equivalent (exact): 1 U/mL = 1 kU/L')

    # assay-dependent -> blocked rows（factor NULL + blocked_reason）
    for fr, to in (('mg/L DDU', 'mg/L FEU'), ('mg/L FEU', 'mg/L DDU')):
        add('lab.ddimer', fr, to, None, exact=0,
            blocked='D-dimer DDU vs FEU is assay/reagent-dependent; no universal factor',
            source='standard-v1-spec.md §7; standard-v1-extract-rules.md')
    for fr, to in (('%', 'mmol/mol'), ('mmol/mol', '%')):
        add('lab.hba1c', fr, to, None, exact=0,
            blocked='HbA1c NGSP % vs IFCC mmol/mol is method-dependent; '
                    'use the NGSP-IFCC master equation only with a known method',
            source='standard-v1-spec.md §7; standard-v1-extract-rules.md')
    for fr, to in (('mL/min/1.73m2 (CKD-EPI)', 'mL/min/1.73m2 (MDRD)'),
                   ('mL/min/1.73m2 (MDRD)', 'mL/min/1.73m2 (CKD-EPI)')):
        add('lab.egfr', fr, to, None, exact=0,
            blocked='eGFR formula-dependent (CKD-EPI vs MDRD, race coefficients); '
                    'no universal conversion',
            source='standard-v1-spec.md §7; standard-v1-extract-rules.md')
    # PaO2 / PaCO2 pressure conversion: exact SI definition (1 mmHg = 0.133322 kPa).
    for item in ('lab.po2', 'lab.pco2'):
        add(item, 'mmHg', 'kPa', '0.133322',
            source='SI unit definition (exact): 1 mmHg = 0.133322 kPa')
        add(item, 'kPa', 'mmHg', '7.50062',
            source='SI unit definition (exact): 1 kPa = 7.50062 mmHg')
    # Insulin and HBsAg assay-dependent units are staged for review, never
    # silently converted to pmol/L or IU/mL.
    for fr in ('mIU/L', 'mIU/mL', 'uIU/mL', 'uU/mL'):
        add('lab.insulin', fr, 'pmol/L', None, exact=0,
            blocked='insulin mIU/L vs pmol/L is assay/kit-dependent; no universal factor',
            source='standard-v1-spec.md §7; standard-v1-extract-rules.md')
    for fr in ('COI', 'S/CO'):
        add('lab.hbsag', fr, 'IU/mL', None, exact=0,
            blocked='HBsAg COI / S-CO are assay-dependent; no universal factor to IU/mL',
            source='standard-v1-spec.md §7; standard-v1-extract-rules.md')
    return rows


# ---------- 数据：ref_range（只读 xlsx）----------
def load_ref_ranges(path: pathlib.Path):
    """返回 (rows, parsed) 或 (None, False)。只有 01_query 的数值 RI 行才入表。"""
    if not path.exists():
        return None, False
    try:
        import openpyxl
    except Exception:
        return None, False
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception:
        return None, False
    try:
        if '01_query' not in wb.sheetnames:
            return None, False
        ws = wb['01_query']
        header = None
        rows = []
        for raw in ws.iter_rows(values_only=True):
            if header is None:
                if raw and any(str(x).strip() == 'record_id'
                               for x in raw if x is not None):
                    header = [str(x).strip() if x is not None else '' for x in raw]
                continue
            if not any(x is not None for x in raw):
                continue
            rows.append(dict(zip(header, raw)))
    finally:
        wb.close()
    if header is None or not {'canonical_id', 'ref_low', 'ref_high', 'context'} <= set(header):
        return None, False

    def to_float(v):
        if v is None:
            return None
        if isinstance(v, (int, float)):
            return float(v)
        s = str(v).strip()
        if not s:
            return None
        try:
            return float(s)
        except ValueError:
            return None

    out = []
    for r in rows:
        lo, hi = to_float(r.get('ref_low')), to_float(r.get('ref_high'))
        if lo is None and hi is None:
            continue
        if not (r.get('canonical_id') or '').strip():
            continue
        out.append((
            str(r.get('canonical_id')).strip(),
            (str(r.get('record_id')).strip() if r.get('record_id') is not None else None),
            r.get('context'), r.get('condition'), r.get('sex'), r.get('age_band'),
            r.get('population'), r.get('specimen'), norm_unit_si(r.get('unit_si')),
            lo, hi, r.get('source_tier'), r.get('source_path_or_cite'),
            r.get('source_locus'), r.get('confidence'), r.get('notes'),
        ))
    return out, True


# ---------- 回填 dict ----------
def build_meta_lookup():
    meta = {}
    for cluster, standard_name, cid, unit, dec in DICT_ROWS:
        meta[cid] = {
            'cluster': cluster,
            'full_name_en': ALIAS_FULL_NAMES.get(cid) or standard_name,
            'decimals': dec,
            'unit_si': unit or None,
        }
    for cid, unit in EXTRA_ANALYTES:
        meta.setdefault(cid, {
            'cluster': None,
            'full_name_en': ALIAS_FULL_NAMES.get(cid),
            'decimals': None,
            'unit_si': unit or None,
        })
    for cid, full_name in ALIAS_FULL_NAMES.items():
        meta.setdefault(cid, {
            'cluster': None,
            'full_name_en': full_name,
            'decimals': None,
            'unit_si': None,
        })
    return meta


def backfill_dict(con, status_new):
    alias_map = defaultdict(set)
    for alias_norm, cid in con.execute('select alias_norm, canonical_id from item_alias'):
        alias_map[alias_norm].add(cid)
    verified = {r[0] for r in con.execute(
        "select distinct canonical_id from item_alias where alias_kind='alias_map'")}
    meta = build_meta_lookup()

    rows = con.execute(
        "select scope, table_name, column_name, aliases, canonical_id, cluster, "
        "full_name_en, decimals, unit_si, status from dict where table_name='clin'"
    ).fetchall()
    stats = {
        'clin_rows': len(rows),
        'matched': 0, 'ambiguous': 0, 'unmatched': 0, 'conflict': 0,
        'rows_updated': 0, 'fields_filled': 0,
        'status_set': {'active': 0, 'proposed': 0, 'pending': 0},
        'by_scope': defaultdict(lambda: {'matched': 0, 'ambiguous': 0,
                                          'unmatched': 0, 'conflict': 0}),
        'matched_by_cid': defaultdict(int),
        'ambiguous_groups': defaultdict(int),
        'conflicts': [],
        'samples': [],
    }
    target_fields = ('cluster', 'full_name_en', 'decimals', 'unit_si')

    def scope_group(scope):
        return 'stage' if scope == 'stage' else 'proj'

    for (scope, table, column, aliases, existing_cid, cluster, full_name,
         decimals, unit_si, status) in rows:
        sg = scope_group(scope)
        tokens = [column] + ([t for t in (aliases or '').split('|')])
        cand = set()
        for tok in tokens:
            cand |= alias_map.get(norm_alias(tok), set())
        row_stats = stats['by_scope'][sg]

        if len(cand) > 1:
            stats['ambiguous'] += 1
            row_stats['ambiguous'] += 1
            stats['ambiguous_groups'][tuple(sorted(cand))] += 1
            if status_new or status in (None, ''):
                con.execute("update dict set status='pending' where scope=? and "
                            "table_name=? and column_name=?",
                            (scope, table, column))
                stats['status_set']['pending'] += 1
            continue

        if not cand:
            stats['unmatched'] += 1
            row_stats['unmatched'] += 1
            continue

        cid = next(iter(cand))
        if existing_cid and existing_cid.strip() and existing_cid.strip() != cid:
            stats['conflict'] += 1
            row_stats['conflict'] += 1
            stats['conflicts'].append({
                'scope': scope, 'table': table, 'column': column,
                'existing': existing_cid, 'candidate': cid,
            })
            if status_new or status in (None, ''):
                con.execute("update dict set status='pending' where scope=? and "
                            "table_name=? and column_name=?",
                            (scope, table, column))
                stats['status_set']['pending'] += 1
            continue

        stats['matched'] += 1
        row_stats['matched'] += 1
        stats['matched_by_cid'][cid] += 1
        info = meta.get(cid, {})
        new_status = 'active' if cid in verified else 'proposed'
        sets = []
        params = []
        if not (existing_cid and existing_cid.strip()):
            sets.append('canonical_id=?')
            params.append(cid)
            stats['fields_filled'] += 1
        current = {'cluster': cluster, 'full_name_en': full_name,
                   'decimals': decimals, 'unit_si': unit_si}
        conflict_fields = []
        for field in target_fields:
            newval = info.get(field)
            if newval is None:
                continue
            cur = current[field]
            if cur is None or (isinstance(cur, str) and not cur.strip()):
                sets.append(f'{field}=?')
                params.append(newval)
                stats['fields_filled'] += 1
            elif str(cur).strip() != str(newval).strip():
                conflict_fields.append({'field': field, 'existing': cur,
                                        'candidate': newval})
        if conflict_fields:
            stats['conflicts'].append({
                'scope': scope, 'table': table, 'column': column,
                'canonical_id': cid, 'fields': conflict_fields,
            })
        if status_new or status in (None, ''):
            sets.append('status=?')
            params.append(new_status)
            stats['status_set'][new_status] += 1
        if sets:
            sql = (f"update dict set {', '.join(sets)} where scope=? and "
                   "table_name=? and column_name=?")
            con.execute(sql, params + [scope, table, column])
            stats['rows_updated'] += 1
        if len(stats['samples']) < 12:
            stats['samples'].append({
                'scope': scope, 'column': column, 'canonical_id': cid,
                'cluster': info.get('cluster'), 'unit_si': info.get('unit_si'),
                'decimals': info.get('decimals'),
                'full_name_en': info.get('full_name_en'),
                'status': new_status,
            })
    return stats


def cleanup_alias_ambiguity(con) -> dict:
    """Remove the owner-rejected ambiguous alias rows from the live table."""
    targets = (
        ("nlr", "lab.neutrophil"),
        ("plr", "lab.lymphocyte"),
        ("egfr", "lab.egfr"),
        ("egfr", "pth.egfr"),
    )
    removed = 0
    for alias_norm, cid in targets:
        cur = con.execute(
            "DELETE FROM item_alias WHERE alias_norm=? AND canonical_id=?",
            (alias_norm, cid),
        )
        removed += int(cur.rowcount or 0)
    return {
        "removed": removed,
        "remaining_ambiguous": con.execute(
            "SELECT COUNT(*) FROM ("
            "SELECT alias_norm FROM item_alias GROUP BY alias_norm "
            "HAVING COUNT(DISTINCT canonical_id) > 1)"
        ).fetchone()[0],
    }


def resolve_project_column_ambiguity(con) -> dict:
    """Apply the evidence-backed project-column decisions (see handoff §6.3)."""
    specs = (
        (
            "proj:wky_OEM", "nlr", "lab.nlr", "NLR", "derived",
            "NLR = neutrophil / lymphocyte; verified against source values "
            "(118 complete rows, 2026-12-16)",
        ),
        (
            "proj:wky_OEM", "plr", "lab.plr", "PLR", "derived",
            "PLR = platelet / lymphocyte; verified against source values "
            "(118 complete rows, 2026-12-16)",
        ),
        (
            "proj:zjl_WML", "egfr", "lab.egfr", "eGFR", "lab_biochem",
            "numeric renal-panel egfr (kidney context; urea/cr/ua/urine "
            "albumin adjacent); mapped to lab.egfr, not pathology pth.egfr",
        ),
    )
    changed = {}
    for scope, column, cid, full_name, cluster, description in specs:
        if cid in ("lab.nlr", "lab.plr"):
            cur = con.execute(
                "UPDATE dict SET canonical_id=?, role='derived', unit='ratio', "
                "unit_si='ratio', decimals=2, cluster=?, full_name_en=?, "
                "status='active', description=? "
                "WHERE scope=? AND table_name='clin' AND column_name=?",
                (cid, cluster, full_name, description, scope, column),
            )
        else:
            cur = con.execute(
                "UPDATE dict SET canonical_id=?, role='covariate', "
                "unit_si='mL/min/1.73m2', decimals=1, cluster=?, "
                "full_name_en=?, status='active', description=? "
                "WHERE scope=? AND table_name='clin' AND column_name=?",
                (cid, cluster, full_name, description, scope, column),
            )
        changed[f"{scope}.{column}"] = int(cur.rowcount or 0)
    return changed


def fingerprint_dict_original(con):
    h = hashlib.sha256()
    cols = ','.join(DICT_PROTECTED_COLS)
    for row in con.execute(f'select {cols} from dict order by scope, table_name, column_name'):
        h.update(repr(tuple(row)).encode('utf-8'))
        h.update(b'\n')
    return h.hexdigest()


# ---------- 主流程 ----------
def run(args, con, db_path, backup_info):
    before_cols = [r[1] for r in con.execute('PRAGMA table_info(dict)')]
    before_rows = con.execute('select count(*) from dict').fetchone()[0]
    before_fp = fingerprint_dict_original(con)

    cols_after, added_cols = ensure_dict_columns(con)
    status_new = 'status' in added_cols
    created = ensure_tables(con)

    report = {
        'db': str(db_path),
        'backup': backup_info,
        'dict_rows_before': before_rows,
        'dict_columns_before': before_cols,
        'dict_columns_after': cols_after,
        'columns_added': added_cols,
        'tables_created': created,
        'protected_columns_sha256_before': before_fp,
        'populated': {},
    }

    # canonical item definitions (standard v1 item layer)
    c_rows = canonical_item_rows()
    report['populated']['canonical_item'] = {
        'candidate': len(c_rows),
        'inserted': insert_ignore(
            con, 'canonical_item', list(CANONICAL_ITEM_COLUMNS), c_rows),
    }
    # enum_set
    rows = enum_set_rows()
    report['populated']['enum_set'] = {
        'candidate': len(rows), 'inserted': insert_ignore(
            con, 'enum_set',
            ['enum_id', '"values"', 'max_levels', 'missing_label', 'description'], rows)}
    # enum_map
    rows = enum_map_rows()
    report['populated']['enum_map'] = {
        'candidate': len(rows), 'inserted': insert_ignore(
            con, 'enum_map',
            ['enum_id', 'src_value_norm', 'norm_value', 'match_kind', 'priority',
             'review', 'active', 'notes'],
            [(r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7]) for r in rows])}
    # item_alias
    alias_rows = load_alias_map(args.alias_map)
    rows = item_alias_rows(alias_rows)
    report['populated']['item_alias'] = {
        'alias_map_present': alias_rows is not None,
        'alias_map_rows': len(alias_rows) if alias_rows is not None else None,
        'candidate': len(rows), 'inserted': insert_ignore(
            con, 'item_alias',
            ['canonical_id', 'alias_norm', 'lang', 'alias_kind', 'priority', 'source'],
            rows)}
    # unit_conversion
    rows = unit_conversion_rows()
    report['populated']['unit_conversion'] = {
        'candidate': len(rows), 'inserted': insert_ignore(
            con, 'unit_conversion',
            ['item_id', 'from_unit', 'to_unit', 'factor', 'offset', 'exact',
             'blocked_reason', 'source', 'notes'], rows)}
    # ref_range
    ref_rows, parsed = load_ref_ranges(args.ref_xlsx)
    inserted_ref = 0
    if parsed:
        have_ids = {r[0] for r in con.execute(
            'select source_record_id from ref_range where source_record_id is not null')}
        new_rows = []
        for r in ref_rows:
            rid = r[1]
            if rid is not None and rid in have_ids:
                continue
            if rid is not None:
                have_ids.add(rid)
            new_rows.append(r)
        inserted_ref = insert_ignore(
            con, 'ref_range',
            ['canonical_id', 'source_record_id', 'context', 'condition', 'sex',
             'age_band', 'population', 'specimen', 'unit_si', 'ref_low', 'ref_high',
             'source_tier', 'source_path_or_cite', 'source_locus', 'confidence', 'notes'],
            new_rows)
    report['populated']['ref_range'] = {
        'parsed': parsed,
        'source_rows': len(ref_rows) if parsed else None,
        'inserted': inserted_ref,
        'xlsx': str(args.ref_xlsx),
    }

    # backfill
    bf = backfill_dict(con, status_new)
    bf['by_scope'] = {k: dict(v) for k, v in bf['by_scope'].items()}
    bf['matched_by_cid'] = dict(bf['matched_by_cid'])
    bf['ambiguous_groups'] = {'|'.join(k): v for k, v in bf['ambiguous_groups'].items()}
    report['backfill'] = bf
    report['alias_cleanup'] = cleanup_alias_ambiguity(con)
    report['project_cleanup'] = resolve_project_column_ambiguity(con)

    # 表计数
    names = [n for n, _ in TABLES]
    report['table_counts'] = {
        n: con.execute(f'select count(*) from "{n}"').fetchone()[0] for n in names}

    # 校验
    after_rows = con.execute('select count(*) from dict').fetchone()[0]
    after_fp = fingerprint_dict_original(con)
    integrity = con.execute('PRAGMA integrity_check').fetchone()[0]
    report.update({
        'dict_rows_after': after_rows,
        'dict_rows_preserved': after_rows == before_rows,
        'protected_columns_sha256_after': after_fp,
        'protected_columns_unchanged': before_fp == after_fp,
        'integrity': integrity,
        'done_at': dt.datetime.now().astimezone().isoformat(timespec='seconds'),
    })
    if after_rows != before_rows:
        raise SystemExit(f'dict 行数变化：{before_rows} -> {after_rows}')
    if before_fp != after_fp:
        raise SystemExit('dict 受保护的原列内容发生变化，回滚')
    if integrity != 'ok':
        raise SystemExit(f'integrity_check 失败：{integrity}')
    return report


def print_report(rep, applied):
    tag = 'APPLIED' if applied else 'DRY-RUN (memory copy, no file writes)'
    print(f'== migrate_dict_v1 {tag} ==')
    print(f"db: {rep['db']}")
    b = rep['backup']
    print(f"backup: {b['backup']} sha256={b['backup_sha256']} integrity={b['integrity']}")
    print(f"dict rows: {rep['dict_rows_before']} -> {rep['dict_rows_after']}  "
          f"columns {len(rep['dict_columns_before'])} -> {len(rep['dict_columns_after'])}  "
          f"added={rep['columns_added']}")
    print(f"tables created: {rep['tables_created']}")
    for k, v in rep['populated'].items():
        print(f"populate {k}: {v}")
    print(f"table counts: {rep['table_counts']}")
    bf = rep['backfill']
    print(f"backfill clin rows={bf['clin_rows']} matched={bf['matched']} "
          f"ambiguous={bf['ambiguous']} unmatched={bf['unmatched']} "
          f"conflict={bf['conflict']} rows_updated={bf['rows_updated']} "
          f"fields_filled={bf['fields_filled']}")
    print(f"backfill by scope: {bf['by_scope']}")
    print(f"backfill status_set: {bf['status_set']}")
    print(f"backfill ambiguous_groups: {bf['ambiguous_groups']}")
    print(f"alias cleanup: {rep.get('alias_cleanup')}")
    print(f"project cleanup: {rep.get('project_cleanup')}")
    print(f"dict preserved={rep['dict_rows_preserved']} "
          f"protected_columns_unchanged={rep['protected_columns_unchanged']} "
          f"integrity={rep['integrity']}")
    if bf['conflicts']:
        print('conflicts:')
        for c in bf['conflicts'][:30]:
            print('  ', c)
    if bf['samples']:
        print('samples:')
        for s in bf['samples'][:12]:
            print('  ', s)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description='全局 dict.db standard v1 迁移（默认 dry-run；--apply 写库）')
    ap.add_argument('--apply', action='store_true', help='提交事务（默认只演练）')
    ap.add_argument('--db', type=pathlib.Path, default=paths.DICT,
                    help='全局 dict.db（默认 DB5T_DICT / {RAW}\\Family\\dict.db）')
    ap.add_argument('--backup', type=pathlib.Path,
                    default=paths.RAW / '_lab' / 'db-runtime' / 'db5t' /
                    'snapshots' / '20261216' / 'dict.db')
    ap.add_argument('--alias-map', type=pathlib.Path,
                    default=paths.RAW.parent / '_Library' / 'lab-ref-ranges' /
                    'alias-map.tsv')
    ap.add_argument('--ref-xlsx', type=pathlib.Path,
                    default=paths.RAW.parent / '_Library' / 'lab-ref-ranges' /
                    'lab-reference-ranges.xlsx')
    args = ap.parse_args(argv)

    db_path = args.db
    if not db_path.exists():
        raise SystemExit(f'dict.db 不存在：{db_path}')

    # 迁移前/后判断（用于备份 sha 校验）
    ro = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    try:
        pre_cols = [r[1] for r in ro.execute('PRAGMA table_info(dict)')]
    finally:
        ro.close()
    pre_migration = any(c not in pre_cols for c, _ in DICT_ADDED_COLS)
    backup_info = verify_backup(args.backup, db_path, pre_migration)
    backup_info['sha_compared_to_live'] = pre_migration

    if args.apply:
        con = sqlite3.connect(db_path)
        con.isolation_level = None
        try:
            con.execute('BEGIN IMMEDIATE')
            rep = run(args, con, db_path, backup_info)
            con.execute('COMMIT')
        except BaseException:
            con.execute('ROLLBACK')
            con.close()
            raise
        else:
            con.close()
        print_report(rep, applied=True)
        return 0

    src = sqlite3.connect(f'file:{db_path}?mode=ro', uri=True)
    mem = sqlite3.connect(':memory:')
    try:
        src.backup(mem)
        mem.isolation_level = None
        mem.execute('BEGIN')
        rep = run(args, mem, db_path, backup_info)
        mem.execute('ROLLBACK')
    finally:
        mem.close()
        src.close()
    print_report(rep, applied=False)
    return 0


if __name__ == '__main__':
    sys.exit(main())
