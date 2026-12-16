-- schema.sql — 由 schema-v1.md 反编译生成，不要手改。
-- 生成器：tools/db-library/db5t/mkschema.py
-- source: schema-v1.md
-- source_sha256: ea7d1dff7cb28f9077bc3bd750f97d705725bfa62e8f9daffb42c3460a4944fc
-- staging_source_sha256: fe9e99ade187ab3d84043a3939dc1d4318201a03cdcd3a272285ca18a2fad177
-- 用法：newdb.py 按 @section 标记切分，家族库段落已剔除 dict 表（契 3）；全局词典为可选的 @section dict；提取暂存为可选的 @section staging（v1，newdb --with-staging）。
-- @section dict
CREATE TABLE canonical_item (
  canonical_id   TEXT PRIMARY KEY,
  standard_name  TEXT NOT NULL,
  unit_si        TEXT,
  decimals       INTEGER,
  enum_id        TEXT,
  cluster        TEXT,
  status         TEXT NOT NULL DEFAULT 'active',
  source         TEXT,
  standard_version TEXT NOT NULL DEFAULT 'v1',
  description    TEXT,
  updated_at     TEXT NOT NULL
);

CREATE TABLE dict(
  scope        TEXT NOT NULL,       -- 'family' | 'proj:<slug>' | 'stage'
  table_name   TEXT NOT NULL,
  column_name  TEXT NOT NULL,
  role         TEXT NOT NULL,       -- key|phi|quasi|outcome|feature|covariate|derived|text|aux|skeleton
  dtype        TEXT,                -- int|real|text|date|enum|bool（按值推断）
  aliases      TEXT,                -- 合并进本列的全部源表头，'|' 分隔
  unit         TEXT,
  unit_si      TEXT,                -- standard v1 SI 单位（ASCII）
  enum_values  TEXT,
  canonical_id TEXT,                -- standard v1 canonical id（如 lab.hgb）
  source       TEXT,
  missing_rule TEXT,
  description  TEXT,
  added_on     TEXT NOT NULL,
  cluster      TEXT,                -- id_time|demog|history|lab_heme|lab_coag|lab_biochem|lab_tumor|path|scale|outcome|derived|imaging
  full_name_en TEXT,                -- abbreviation -> English full name（D88/D89 authority）
  decimals     INTEGER,             -- 0-2；整数 analytes/scales 0
  unit_old     TEXT,                -- 换算前源单位
  conversion   TEXT,                -- 换算公式/因子；assay-dependent 走 review，不许静默换算
  conversion_source TEXT,           -- 换算规则来源
  status       TEXT NOT NULL DEFAULT 'active', -- active | proposed | pending
  PRIMARY KEY (scope, table_name, column_name)
);

CREATE TABLE item_alias (
  canonical_id TEXT NOT NULL,
  alias_norm TEXT NOT NULL,
  lang TEXT,
  alias_kind TEXT,
  priority INTEGER NOT NULL DEFAULT 100,
  source TEXT,
  PRIMARY KEY (alias_norm, canonical_id)
);

CREATE TABLE enum_set (
  enum_id TEXT PRIMARY KEY,
  "values" TEXT NOT NULL,          -- e.g. Male|Female|Missing（values 是 SQLite 关键字，必须引号）
  max_levels INTEGER,
  missing_label TEXT DEFAULT 'Missing',
  description TEXT
);

CREATE TABLE enum_map (
  enum_id TEXT NOT NULL,
  src_value_norm TEXT NOT NULL,
  norm_value TEXT NOT NULL,
  match_kind TEXT NOT NULL DEFAULT 'exact' CHECK (match_kind IN ('exact','prefix','regex')),
  priority INTEGER NOT NULL DEFAULT 100,
  review INTEGER NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1,
  notes TEXT,
  PRIMARY KEY (enum_id, src_value_norm)
);

CREATE TABLE unit_conversion (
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
);

CREATE TABLE extract_rule (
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
);
CREATE UNIQUE INDEX ux_rule_active ON extract_rule(rule_id) WHERE status='active';

CREATE TABLE extract_fixture (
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
);

CREATE TABLE extract_override (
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
);

CREATE TABLE ref_range (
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
);

-- @section staging
CREATE TABLE IF NOT EXISTS extract_run (
      run_id TEXT PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT,
      rule_snapshot_sha256 TEXT NOT NULL, src_files TEXT,
      status TEXT NOT NULL CHECK (status IN ('running','done','failed')),
      operator TEXT, note TEXT
    );

CREATE TABLE IF NOT EXISTS extract_hit (
      hit_id INTEGER PRIMARY KEY,
      run_id TEXT NOT NULL REFERENCES extract_run(run_id) ON DELETE CASCADE,
      canonical_id TEXT NOT NULL, rule_id TEXT NOT NULL, rule_version INTEGER NOT NULL,
      field_kind TEXT NOT NULL, family_uid TEXT,
      src_id INTEGER REFERENCES src(src_id), src_file TEXT NOT NULL, src_sha256 TEXT,
      page INTEGER, block_no INTEGER, cell_row INTEGER, cell_col INTEGER,
      line INTEGER, sent_no INTEGER, char_start INTEGER NOT NULL, char_end INTEGER NOT NULL,
      matched_text TEXT NOT NULL, label_text TEXT,
      raw_value TEXT, raw_value2 TEXT, raw_unit TEXT, op TEXT, qualifier TEXT,
      value_num REAL, value_enum TEXT, value_text TEXT,
      unit_raw TEXT, unit_si TEXT, conversion_factor TEXT,
      decimals INTEGER, value_rounded REAL, plausibility TEXT,
      review_reason TEXT,
      status TEXT NOT NULL DEFAULT 'staged'
        CHECK (status IN ('staged','accepted','rejected','promoted')),
      reader TEXT,
      created_at TEXT NOT NULL
    );

CREATE TABLE IF NOT EXISTS extract_review (
      review_id INTEGER PRIMARY KEY,
      run_id TEXT NOT NULL REFERENCES extract_run(run_id) ON DELETE CASCADE,
      hit_id INTEGER REFERENCES extract_hit(hit_id) ON DELETE CASCADE,
      canonical_id TEXT, reason TEXT NOT NULL, severity TEXT NOT NULL DEFAULT 'P2',
      detail TEXT, status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open','resolved','ignored')),
      resolution TEXT, resolved_by TEXT, resolved_at TEXT, created_at TEXT NOT NULL
    );

CREATE TABLE IF NOT EXISTS extract_apply (
      hit_id INTEGER PRIMARY KEY REFERENCES extract_hit(hit_id) ON DELETE CASCADE,
      run_id TEXT NOT NULL REFERENCES extract_run(run_id),
      family_uid TEXT NOT NULL,
      target_table TEXT NOT NULL, target_column TEXT NOT NULL,
      src_id INTEGER NOT NULL REFERENCES src(src_id), src_row INTEGER,
      applied_at TEXT NOT NULL
    );

CREATE INDEX IF NOT EXISTS ix_extract_hit_run_id ON extract_hit(run_id);

CREATE INDEX IF NOT EXISTS ix_extract_hit_canonical_id ON extract_hit(canonical_id);

CREATE INDEX IF NOT EXISTS ix_extract_hit_status ON extract_hit(status);

CREATE INDEX IF NOT EXISTS ix_extract_review_run_id ON extract_review(run_id);

CREATE INDEX IF NOT EXISTS ix_extract_review_hit_id ON extract_review(hit_id);

CREATE INDEX IF NOT EXISTS ix_extract_review_status ON extract_review(status);

CREATE INDEX IF NOT EXISTS ix_extract_apply_run_id ON extract_apply(run_id);

-- @section family
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);
-- schema_version=5t/1, kind=family, family=ACN, built_at, rule=..., source_db=<旧库相对路径>,
-- source_sha256=..., period_units=1,3,6

CREATE TABLE id(
  family_uid TEXT PRIMARY KEY,          -- ACN-000137
  patient_id TEXT,                      -- 项目/流水线编号（如 habitat `1-CAO-YAN`）；缺则 NULL，不含 PHI
  subject_label TEXT,                   -- 【v2 兼容列】迁移时原值原样留档，**不再写新值**；不是键、不保证唯一。
                                        -- 姓名在 name、号码在 id_number / *_no 列，不许只靠本列承载。
  name       TEXT,                      -- 允许 NULL；中文姓名或已脱敏形态
  name_pinyin TEXT,                     -- 大写、单空格分隔；「序号-姓名」串的序号进 patient_id
  sex        TEXT,                      -- canonical Male/Female/Missing (legacy M/F/U kept; mapping in meta)
  birth_date TEXT,                      -- ISO 或 YYYY-MM；与年龄互校
  id_card    TEXT,                      -- 脱敏：前 3 + 11* + 后 4，不存明文
  phone      TEXT,                      -- 脱敏：前 3 + **** + 后 4
  address    TEXT,                      -- 只到区/县
  inpatient_no TEXT,
  outpatient_no TEXT,
  mrn        TEXT,
  imaging_no TEXT,
  pathology_no TEXT,
  sample_no  TEXT,
  study_uid  TEXT,                      -- DICOM StudyInstanceUID 等
  misc_id    TEXT,                      -- 杂号；更多号进 id_number(kind='other')
  id_status  TEXT NOT NULL,             -- keyed_full | keyed_partial | keyed_animal | label_only | label_only_omics
  identity_state TEXT,                  -- resolved | unresolved（逐人；无依据则 NULL）
  source     TEXT,                      -- 本条身份的来源登记（blob: 或表名 + 日期）
  created_on TEXT NOT NULL,
  updated_on TEXT,
  note       TEXT,
  CHECK (family_uid GLOB '[A-Z0-9_]*-[0-9][0-9][0-9][0-9][0-9][0-9]'),
  CHECK (id_status IN ('keyed_full','keyed_partial','keyed_animal','label_only','label_only_omics'))
);
CREATE UNIQUE INDEX ux_id_card  ON id(id_card)  WHERE id_card  IS NOT NULL;
CREATE UNIQUE INDEX ux_id_phone ON id(phone)    WHERE phone    IS NOT NULL;

CREATE TABLE id_number(
  family_uid TEXT NOT NULL REFERENCES id(family_uid) ON DELETE CASCADE,
  kind       TEXT NOT NULL,   -- mrn | inpatient | outpatient | imaging | pathology | sample | study | other
  value      TEXT NOT NULL,
  issuer     TEXT,            -- 医院/科室/系统
  valid_from TEXT, valid_to TEXT,
  note       TEXT,
  PRIMARY KEY (family_uid, kind, value)
);
CREATE INDEX ix_idnum_value ON id_number(value);

-- （dict 表已迁至全局词典库 {RAW}\Family\dict.db；21 列 DDL 见 §10）

CREATE TABLE ref_project(           -- 家族库登记子库，跨库校验的清单来源
  slug        TEXT PRIMARY KEY,
  db_rel_path TEXT NOT NULL,        -- 相对 _DataBase 的路径
  person_count INTEGER,             -- person 表行数（含占位，**不是队列人数**）
  clin_person_n INTEGER,            -- 有 ≥1 条 clin 行的人数 = 队列人数口径（报告只报这个）
  longitudinal_n INTEGER,           -- 镜像自子库：有 ≥2 个不同 period_month 的人数（0 = 纯横断面）
  multi_record_n INTEGER,           -- 镜像自子库：>1 条 clin 行的人数（不论有无日期）
  period_unit INTEGER,              -- 镜像自子库 meta；NULL = 该项目无时间轴；∈{1,3,6}，整数不放文本
  built_at    TEXT,
  sha256      TEXT
);

CREATE TABLE ref_study(             -- 研究目的登记：结局不是数据属性，是研究目的的函数
  study_code   TEXT PRIMARY KEY,    -- 'AITEE-2027-01'
  question     TEXT NOT NULL,       -- 这个研究问什么
  outcome_definition TEXT,          -- 结局定义/起点/时间单位；未定义写 'not_defined'
  outcome_status TEXT NOT NULL DEFAULT 'not_collected',  -- not_collected | collected
  harmonization TEXT,               -- none | combat | zscore_within_batch
  harmonization_fit_on TEXT,        -- train（ComBat 只许在训练队列 fit，验证队列 apply）
  registered_on TEXT NOT NULL,
  note TEXT,
  CHECK (outcome_status IN ('not_collected','collected'))
);

CREATE TABLE ref_batch(             -- 影像批次 = 设备 + 重建参数集（D59–D61）
  batch_id     TEXT PRIMARY KEY,    -- 与子库 slug 同名：aitee_ge_discovery
  vendor       TEXT,
  model        TEXT,
  scanner_software TEXT,            -- 同型号软件大版本变更 = 新批次
  field_strength TEXT,              -- MR：1.5T / 3.0T
  kvp          TEXT,                -- CT
  kernel       TEXT,                -- CT 重建核
  slice_thickness TEXT,
  pixel_spacing TEXT,
  site         TEXT,
  n_series     INTEGER,
  n_patients   INTEGER,
  date_from    TEXT,
  date_to      TEXT,
  extraction_params TEXT,           -- JSON：bin_width / resample_mm / roi_strategy / software+version / binarize
  extraction_sha256 TEXT,           -- Params.yaml（或结果表）的 sha256，D60 逐批比对
  note         TEXT
);

-- @section project
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);
-- schema_version=5t/1, kind=project, family=ACN, slug=lxj_ACN, built_at, rule=...,
-- period_unit=6（整数语义；k/v 里只能落文本，读侧一律 int() 后比较）,
--   无时间轴的项目 **不写该键**（v 是 NOT NULL，写不进 NULL）→ 缺键即 NULL，
--   同时写 period_unit_missing_reason 说明理由，见 §3, dict_owner=..\_PHI\ACNdb, dict_sha256=..., source_db=旧库, source_sha256=...

CREATE TABLE src(                    -- 溯源
  src_id   INTEGER PRIMARY KEY,
  kind     TEXT NOT NULL,            -- old_db_blob | workbook | archive_member | excluded
  status   TEXT NOT NULL DEFAULT 'active',  -- active | excluded | duplicate
                                     -- excluded=病种/范围剔除（如 EC 的骨肿瘤表），duplicate=重复副本
                                     -- 剔除不删行：src 留痕 + note 写理由，下游查询默认 WHERE status='active'
  rel_path TEXT NOT NULL,
  sha256   TEXT,
  rows     INTEGER,
  note     TEXT
);

CREATE TABLE person(                 -- 无 PHI 占位表
  family_uid   TEXT PRIMARY KEY,
  subject_label TEXT,
  id_status    TEXT,
  visit_n      INTEGER,             -- 该子工程内的时点数
  first_month  TEXT,                -- 最早 period_month（UNK 不计）
  last_month   TEXT,
  note         TEXT
);

CREATE TABLE clin(                   -- v2：一人一时点一行；头 11 列按名按序（D87 指纹校验）
  family_uid    TEXT NOT NULL REFERENCES person(family_uid) ON DELETE CASCADE,
  observed_on   TEXT,               -- 精确日期；同月多值取最早，全量留 qc 明细
  period_month  TEXT NOT NULL,      -- 'YYYY-MM' 或 'UNK'
  cohort        TEXT,               -- 多队列项目必填（EC: 'S' 手术/'A' 入院）；单队列留 NULL
                                    -- 枚举必须登记 dict(role='key')，且 meta.cohort_split 同步写人话
  group_v       TEXT,               -- 分组变量：0=对照/1=实验，或 DC/PD 等；枚举登记 dict
  subgroup      TEXT,               -- 亚组；无则 NULL
  src_id        INTEGER REFERENCES src(src_id),
  src_row       INTEGER,            -- 原表行号，溯源/改名/重号回溯用
  merged_n      INTEGER NOT NULL DEFAULT 1,   -- 该行由几条来源记录合并而来
  unk_seq       INTEGER NOT NULL DEFAULT 0,  -- 仅 UNK 行使用：同一人第 2、3 条无日期记录
  schema_block  TEXT DEFAULT 'clin-v2',      -- 块标识：本表恒 'clin-v2'
  -- —— 以下 3 列是 v1 头遗留的时点精度三元组，降为变量列保留（保住 period_origin 这类既有证据）——
  -- —— 新项目不再写这三列；NULL 即「未记录」——
  month_ix      INTEGER,            -- year*12+month-1；UNK 时为 NULL
  period_source TEXT,               -- 精度：exact | approx | unknown（v1 头为 NOT NULL，v2 放开）
  period_origin TEXT,               -- 事件来源：exam_date | surgery_date | admission_date | report_date | derived | unknown
                                    -- 与 period_source 分工：source 答「这个月有多准」，origin 答「这个月是哪件事的」
                                    -- 实例：EC 的 S 队列=surgery_date、A 队列=admission_date；BT/影像项目=exam_date
  -- ……项目变量列（由原表表头生成，逐列登记 dict；变量区小写缩写、按字母序）……
  -- ——病理段（由病理原文拆分而来；原文与扫描件不入库，靠 src_id+src_row 回溯）——
  -- ihc_<marker> 系列（marker 集合动态；EC 已落 12 marker 的 24 列 + 状态/面板 2 列，见 path_other 之后）
  path_kind      TEXT,   -- 病理类型：surgery | curettage | biopsy | consult | other
  path_on        DATE,   -- 病理报告日期
  path_histology TEXT,   -- 组织学类型（清洗后标准词）
  path_grade     TEXT,   -- 病理分级（FIGO grade 1/2/3）
  path_mi        TEXT,   -- 肌层浸润：none | less50 | more50
  path_mi_depth     INTEGER,-- 肌层浸润深度 mm（原文给出数值时）
  path_lvsi      TEXT,   -- 脉管癌栓：0 | 1 | unk
  path_csi       TEXT,   -- 宫颈间质受累：0 | 1 | unk
  path_ln_pos    INTEGER,-- 阳性淋巴结枚数
  path_ln_total  INTEGER,-- 检出淋巴结总枚数
  path_lnm       TEXT,   -- 淋巴结转移：0 | 1 | unk
  path_eu        TEXT,   -- 宫外/附件受累：0 | 1 | unk
  path_figo      TEXT,   -- 病理 FIGO 分期（规范化后）
  path_dx        TEXT,   -- 诊断结论句（≤1000 字；超长截断留 qc）
  path_other     TEXT,   -- 残余病理要点（≤200 字）
  -- —— 免疫组化（marker 集合随队列变化，**不写进 SCHEMA 必填列**：D70 只查缺列，写这里会让其它队列全报 MISSING_COL）——
  -- 命名固定：ihc_<marker> 定性列 + ihc_<marker>_pct 百分比列，按队列 ALTER ADD 到表尾并逐列登记 dict。
  -- 定性 4 档：0=阴性 1=弱 2=中 3=强 pos=有表达但分不清强度；_pct 为 0–100 整数。
  -- 已落：EC（2026-11-27）12 marker = ER PR P53 Ki67 P16 CK7 VIM MLH1 MSH2 MSH6 PMS2 PTEN（24 列）+ ihc_p53_state + ihc_panel_raw。
  PRIMARY KEY (family_uid, period_month, unk_seq),
  CHECK (period_month='UNK' OR period_month GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),
  CHECK (period_source IN ('exact','approx','unknown')),
  CHECK (period_origin IS NULL OR period_origin IN ('exam_date','surgery_date','admission_date','report_date','derived','unknown')),
  CHECK (period_month<>'UNK' OR (month_ix IS NULL AND period_source='unknown')),
  CHECK (period_month='UNK' OR month_ix IS NOT NULL),
  CHECK (period_month<>'UNK' OR unk_seq >= 0),
  CHECK (period_month='UNK' OR unk_seq = 0)
);
CREATE UNIQUE INDEX ux_clin_month ON clin(family_uid, period_month) WHERE period_month<>'UNK';
CREATE INDEX ix_clin_month ON clin(month_ix);

-- ---------- mod: radiomics ----------
CREATE TABLE _modules_radiomics(            -- 检查级：mod = radiomics | us | mri | ct | pet | path | report
  exam_uid     TEXT PRIMARY KEY,     -- <MOD>-<YYYYMMDD>-<n>；无日期时 <MOD>-UNK-<n>
  family_uid   TEXT NOT NULL REFERENCES person(family_uid) ON DELETE CASCADE,
  period_month TEXT, month_ix INTEGER,
  observed_on  TEXT,
  device TEXT, site TEXT, sequence TEXT, roi_n INTEGER,
  batch_id TEXT,                    -- 影像模态必填（D59）：指向家族库 ref_batch；非影像模态留 NULL
  src_id INTEGER REFERENCES src(src_id),
  src_row INTEGER,
  note TEXT
);
CREATE INDEX ix_modal_radiomics_month ON _modules_radiomics(family_uid, month_ix);

CREATE TABLE radiomics_value(              -- 通用组学长表：不建 1300 列宽表
  exam_uid TEXT NOT NULL REFERENCES _modules_radiomics(exam_uid) ON DELETE CASCADE,
  entity   TEXT NOT NULL,            -- 该模态矩阵的分组轴；无分组轴时填 'global'
  feature  TEXT NOT NULL,            -- 该模态的测量项名称
  value    REAL,
  unit     TEXT,
  PRIMARY KEY (exam_uid, entity, feature)
);
-- 实例：
--   radiomics_value  entity=ROI 名（列名 `指标__ROI` 的 `__` 之后）；无 ROI 的全局指标 entity='global'
--   lipid_value      entity='global' 或脂质大类；feature=脂质种名（783 列）
--   metab_value      entity='global'；feature=代谢物名（59 列）
--   radi_value       entity='global'；feature=影像特征名（109 列）
-- 注：exam 级表名与长表名成对（_modules_radiomics ↔ radiomics_value），不重名。

-- entity 的语义与 feature 的含义逐模态写进 dict。
-- 理由：radiomics_value.entity 的取值是 ROI 名，lipid_value.feature 的取值是脂质种名——
-- 两者形状相同但语义不同；硬塞一张表会让「按 ROI 汇总」在脂质数据上静默返回空表，
-- 或更糟：把脂质名当成 ROI 混进统计。禁止把物种名塞进 radiomics_value.feature 了事。


-- ---------- mod: us ----------
CREATE TABLE _modules_us(            -- 检查级：mod = radiomics | us | mri | ct | pet | path | report
  exam_uid     TEXT PRIMARY KEY,     -- <MOD>-<YYYYMMDD>-<n>；无日期时 <MOD>-UNK-<n>
  family_uid   TEXT NOT NULL REFERENCES person(family_uid) ON DELETE CASCADE,
  period_month TEXT, month_ix INTEGER,
  observed_on  TEXT,
  device TEXT, site TEXT, sequence TEXT, roi_n INTEGER,
  batch_id TEXT,                    -- 影像模态必填（D59）：指向家族库 ref_batch；非影像模态留 NULL
  src_id INTEGER REFERENCES src(src_id),
  src_row INTEGER,
  note TEXT
);
CREATE INDEX ix_modal_us_month ON _modules_us(family_uid, month_ix);

CREATE TABLE us_value(              -- 通用组学长表：不建 1300 列宽表
  exam_uid TEXT NOT NULL REFERENCES _modules_us(exam_uid) ON DELETE CASCADE,
  entity   TEXT NOT NULL,            -- 该模态矩阵的分组轴；无分组轴时填 'global'
  feature  TEXT NOT NULL,            -- 该模态的测量项名称
  value    REAL,
  unit     TEXT,
  PRIMARY KEY (exam_uid, entity, feature)
);
-- 实例：
--   radiomics_value  entity=ROI 名（列名 `指标__ROI` 的 `__` 之后）；无 ROI 的全局指标 entity='global'
--   lipid_value      entity='global' 或脂质大类；feature=脂质种名（783 列）
--   metab_value      entity='global'；feature=代谢物名（59 列）
--   radi_value       entity='global'；feature=影像特征名（109 列）
-- 注：exam 级表名与长表名成对（_modules_radiomics ↔ radiomics_value），不重名。

-- entity 的语义与 feature 的含义逐模态写进 dict。
-- 理由：radiomics_value.entity 的取值是 ROI 名，lipid_value.feature 的取值是脂质种名——
-- 两者形状相同但语义不同；硬塞一张表会让「按 ROI 汇总」在脂质数据上静默返回空表，
-- 或更糟：把脂质名当成 ROI 混进统计。禁止把物种名塞进 radiomics_value.feature 了事。


-- ---------- mod: mri ----------
CREATE TABLE _modules_mri(            -- 检查级：mod = radiomics | us | mri | ct | pet | path | report
  exam_uid     TEXT PRIMARY KEY,     -- <MOD>-<YYYYMMDD>-<n>；无日期时 <MOD>-UNK-<n>
  family_uid   TEXT NOT NULL REFERENCES person(family_uid) ON DELETE CASCADE,
  period_month TEXT, month_ix INTEGER,
  observed_on  TEXT,
  device TEXT, site TEXT, sequence TEXT, roi_n INTEGER,
  batch_id TEXT,                    -- 影像模态必填（D59）：指向家族库 ref_batch；非影像模态留 NULL
  src_id INTEGER REFERENCES src(src_id),
  src_row INTEGER,
  note TEXT
);
CREATE INDEX ix_modal_mri_month ON _modules_mri(family_uid, month_ix);

CREATE TABLE mri_value(              -- 通用组学长表：不建 1300 列宽表
  exam_uid TEXT NOT NULL REFERENCES _modules_mri(exam_uid) ON DELETE CASCADE,
  entity   TEXT NOT NULL,            -- 该模态矩阵的分组轴；无分组轴时填 'global'
  feature  TEXT NOT NULL,            -- 该模态的测量项名称
  value    REAL,
  unit     TEXT,
  PRIMARY KEY (exam_uid, entity, feature)
);
-- 实例：
--   radiomics_value  entity=ROI 名（列名 `指标__ROI` 的 `__` 之后）；无 ROI 的全局指标 entity='global'
--   lipid_value      entity='global' 或脂质大类；feature=脂质种名（783 列）
--   metab_value      entity='global'；feature=代谢物名（59 列）
--   radi_value       entity='global'；feature=影像特征名（109 列）
-- 注：exam 级表名与长表名成对（_modules_radiomics ↔ radiomics_value），不重名。

-- entity 的语义与 feature 的含义逐模态写进 dict。
-- 理由：radiomics_value.entity 的取值是 ROI 名，lipid_value.feature 的取值是脂质种名——
-- 两者形状相同但语义不同；硬塞一张表会让「按 ROI 汇总」在脂质数据上静默返回空表，
-- 或更糟：把脂质名当成 ROI 混进统计。禁止把物种名塞进 radiomics_value.feature 了事。


-- ---------- mod: ct ----------
CREATE TABLE _modules_ct(            -- 检查级：mod = radiomics | us | mri | ct | pet | path | report
  exam_uid     TEXT PRIMARY KEY,     -- <MOD>-<YYYYMMDD>-<n>；无日期时 <MOD>-UNK-<n>
  family_uid   TEXT NOT NULL REFERENCES person(family_uid) ON DELETE CASCADE,
  period_month TEXT, month_ix INTEGER,
  observed_on  TEXT,
  device TEXT, site TEXT, sequence TEXT, roi_n INTEGER,
  batch_id TEXT,                    -- 影像模态必填（D59）：指向家族库 ref_batch；非影像模态留 NULL
  src_id INTEGER REFERENCES src(src_id),
  src_row INTEGER,
  note TEXT
);
CREATE INDEX ix_modal_ct_month ON _modules_ct(family_uid, month_ix);

CREATE TABLE ct_value(              -- 通用组学长表：不建 1300 列宽表
  exam_uid TEXT NOT NULL REFERENCES _modules_ct(exam_uid) ON DELETE CASCADE,
  entity   TEXT NOT NULL,            -- 该模态矩阵的分组轴；无分组轴时填 'global'
  feature  TEXT NOT NULL,            -- 该模态的测量项名称
  value    REAL,
  unit     TEXT,
  PRIMARY KEY (exam_uid, entity, feature)
);
-- 实例：
--   radiomics_value  entity=ROI 名（列名 `指标__ROI` 的 `__` 之后）；无 ROI 的全局指标 entity='global'
--   lipid_value      entity='global' 或脂质大类；feature=脂质种名（783 列）
--   metab_value      entity='global'；feature=代谢物名（59 列）
--   radi_value       entity='global'；feature=影像特征名（109 列）
-- 注：exam 级表名与长表名成对（_modules_radiomics ↔ radiomics_value），不重名。

-- entity 的语义与 feature 的含义逐模态写进 dict。
-- 理由：radiomics_value.entity 的取值是 ROI 名，lipid_value.feature 的取值是脂质种名——
-- 两者形状相同但语义不同；硬塞一张表会让「按 ROI 汇总」在脂质数据上静默返回空表，
-- 或更糟：把脂质名当成 ROI 混进统计。禁止把物种名塞进 radiomics_value.feature 了事。


-- ---------- mod: pet ----------
CREATE TABLE _modules_pet(            -- 检查级：mod = radiomics | us | mri | ct | pet | path | report
  exam_uid     TEXT PRIMARY KEY,     -- <MOD>-<YYYYMMDD>-<n>；无日期时 <MOD>-UNK-<n>
  family_uid   TEXT NOT NULL REFERENCES person(family_uid) ON DELETE CASCADE,
  period_month TEXT, month_ix INTEGER,
  observed_on  TEXT,
  device TEXT, site TEXT, sequence TEXT, roi_n INTEGER,
  batch_id TEXT,                    -- 影像模态必填（D59）：指向家族库 ref_batch；非影像模态留 NULL
  src_id INTEGER REFERENCES src(src_id),
  src_row INTEGER,
  note TEXT
);
CREATE INDEX ix_modal_pet_month ON _modules_pet(family_uid, month_ix);

CREATE TABLE pet_value(              -- 通用组学长表：不建 1300 列宽表
  exam_uid TEXT NOT NULL REFERENCES _modules_pet(exam_uid) ON DELETE CASCADE,
  entity   TEXT NOT NULL,            -- 该模态矩阵的分组轴；无分组轴时填 'global'
  feature  TEXT NOT NULL,            -- 该模态的测量项名称
  value    REAL,
  unit     TEXT,
  PRIMARY KEY (exam_uid, entity, feature)
);
-- 实例：
--   radiomics_value  entity=ROI 名（列名 `指标__ROI` 的 `__` 之后）；无 ROI 的全局指标 entity='global'
--   lipid_value      entity='global' 或脂质大类；feature=脂质种名（783 列）
--   metab_value      entity='global'；feature=代谢物名（59 列）
--   radi_value       entity='global'；feature=影像特征名（109 列）
-- 注：exam 级表名与长表名成对（_modules_radiomics ↔ radiomics_value），不重名。

-- entity 的语义与 feature 的含义逐模态写进 dict。
-- 理由：radiomics_value.entity 的取值是 ROI 名，lipid_value.feature 的取值是脂质种名——
-- 两者形状相同但语义不同；硬塞一张表会让「按 ROI 汇总」在脂质数据上静默返回空表，
-- 或更糟：把脂质名当成 ROI 混进统计。禁止把物种名塞进 radiomics_value.feature 了事。


-- ---------- mod: path ----------
CREATE TABLE _modules_path(            -- 检查级：mod = radiomics | us | mri | ct | pet | path | report
  exam_uid     TEXT PRIMARY KEY,     -- <MOD>-<YYYYMMDD>-<n>；无日期时 <MOD>-UNK-<n>
  family_uid   TEXT NOT NULL REFERENCES person(family_uid) ON DELETE CASCADE,
  period_month TEXT, month_ix INTEGER,
  observed_on  TEXT,
  device TEXT, site TEXT, sequence TEXT, roi_n INTEGER,
  batch_id TEXT,                    -- 影像模态必填（D59）：指向家族库 ref_batch；非影像模态留 NULL
  src_id INTEGER REFERENCES src(src_id),
  src_row INTEGER,
  note TEXT
);
CREATE INDEX ix_modal_path_month ON _modules_path(family_uid, month_ix);

CREATE TABLE path_value(              -- 通用组学长表：不建 1300 列宽表
  exam_uid TEXT NOT NULL REFERENCES _modules_path(exam_uid) ON DELETE CASCADE,
  entity   TEXT NOT NULL,            -- 该模态矩阵的分组轴；无分组轴时填 'global'
  feature  TEXT NOT NULL,            -- 该模态的测量项名称
  value    REAL,
  unit     TEXT,
  PRIMARY KEY (exam_uid, entity, feature)
);
-- 实例：
--   radiomics_value  entity=ROI 名（列名 `指标__ROI` 的 `__` 之后）；无 ROI 的全局指标 entity='global'
--   lipid_value      entity='global' 或脂质大类；feature=脂质种名（783 列）
--   metab_value      entity='global'；feature=代谢物名（59 列）
--   radi_value       entity='global'；feature=影像特征名（109 列）
-- 注：exam 级表名与长表名成对（_modules_radiomics ↔ radiomics_value），不重名。

-- entity 的语义与 feature 的含义逐模态写进 dict。
-- 理由：radiomics_value.entity 的取值是 ROI 名，lipid_value.feature 的取值是脂质种名——
-- 两者形状相同但语义不同；硬塞一张表会让「按 ROI 汇总」在脂质数据上静默返回空表，
-- 或更糟：把脂质名当成 ROI 混进统计。禁止把物种名塞进 radiomics_value.feature 了事。


-- ---------- mod: report ----------
CREATE TABLE _modules_report(            -- 检查级：mod = radiomics | us | mri | ct | pet | path | report
  exam_uid     TEXT PRIMARY KEY,     -- <MOD>-<YYYYMMDD>-<n>；无日期时 <MOD>-UNK-<n>
  family_uid   TEXT NOT NULL REFERENCES person(family_uid) ON DELETE CASCADE,
  period_month TEXT, month_ix INTEGER,
  observed_on  TEXT,
  device TEXT, site TEXT, sequence TEXT, roi_n INTEGER,
  batch_id TEXT,                    -- 影像模态必填（D59）：指向家族库 ref_batch；非影像模态留 NULL
  src_id INTEGER REFERENCES src(src_id),
  src_row INTEGER,
  note TEXT
);
CREATE INDEX ix_modal_report_month ON _modules_report(family_uid, month_ix);

CREATE TABLE report_value(              -- 通用组学长表：不建 1300 列宽表
  exam_uid TEXT NOT NULL REFERENCES _modules_report(exam_uid) ON DELETE CASCADE,
  entity   TEXT NOT NULL,            -- 该模态矩阵的分组轴；无分组轴时填 'global'
  feature  TEXT NOT NULL,            -- 该模态的测量项名称
  value    REAL,
  unit     TEXT,
  PRIMARY KEY (exam_uid, entity, feature)
);
-- 实例：
--   radiomics_value  entity=ROI 名（列名 `指标__ROI` 的 `__` 之后）；无 ROI 的全局指标 entity='global'
--   lipid_value      entity='global' 或脂质大类；feature=脂质种名（783 列）
--   metab_value      entity='global'；feature=代谢物名（59 列）
--   radi_value       entity='global'；feature=影像特征名（109 列）
-- 注：exam 级表名与长表名成对（_modules_radiomics ↔ radiomics_value），不重名。

-- entity 的语义与 feature 的含义逐模态写进 dict。
-- 理由：radiomics_value.entity 的取值是 ROI 名，lipid_value.feature 的取值是脂质种名——
-- 两者形状相同但语义不同；硬塞一张表会让「按 ROI 汇总」在脂质数据上静默返回空表，
-- 或更糟：把脂质名当成 ROI 混进统计。禁止把物种名塞进 radiomics_value.feature 了事。

CREATE TABLE qc(
  qc_id        INTEGER PRIMARY KEY,
  period_month TEXT,                -- 空 = 库级/结构级门禁
  scope        TEXT NOT NULL,       -- schema | clin | modal | person
  table_name   TEXT, column_name TEXT,
  code         TEXT NOT NULL,       -- MISSING | OUTLIER | UNIT | DATE_INVALID | DUP | CONFLICT | PHI | FK
                                     -- 结构/溯源：ROW_DROPPED | HEADER_LOST | PHI_COLUMN | SOURCE_BLOB_ONLY
                                     -- 身份：ID_REUSED | NAME_CONFLICT | NAME_LINK | ID_ATTRIB_UNSURE
                                     -- 编码：ENUM_UNMAPPED | ENUM_REMAP | GROUP_INFERRED | VALUE_NORMALIZED
                                     -- 影像：DICOM_NO_DATE | DICOM_ID_CONFLICT | DUP_SERIES | MIXED_MODALITY_IN_STUDY
                                     --      PIXEL_PHI_RISK | ANON_NAME | PRIVATE_TAGS_IGNORED | BATCH_SMALL
                                     --      BATCH_CONFOUNDED | EXTRACTION_PARAM_MISMATCH | ROI_MISSING
  severity     TEXT NOT NULL,       -- P0 | P1 | P2
  status       TEXT NOT NULL,       -- open | fixed | waived
  detail       TEXT,
  decided_by   TEXT, decided_on TEXT,
  CHECK (severity IN ('P0','P1','P2'))
);
