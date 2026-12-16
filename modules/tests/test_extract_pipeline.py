# -*- coding: utf-8 -*-
"""Standard v1 extraction pipeline: normalize / match / stage / review / promote."""
from __future__ import annotations

import hashlib
import importlib.util
import os
import sqlite3
from pathlib import Path

import pytest

from modules.utils.u_extract import (
    ExtractConfig,
    ensure_staging_tables,
    canonical_definition_problems,
    extract_block,
    fixture_coverage_problems,
    list_hits,
    list_reviews,
    normalize_text,
    normalize_unit,
    parse_number,
    promote,
    review_actions,
    round_value,
    run_extraction,
    verify_fixtures,
)
from modules.utils.standard_v1_items import COLUMNS as CANONICAL_ITEM_COLUMNS
from modules.utils.standard_v1_items import item_rows as canonical_item_rows

ROOT = Path(__file__).resolve().parents[2]
SEED_PATH = ROOT / "tools" / "clean-data" / "clinical-data-extraction" / "extract_rules_seed.py"
LIVE_DICT = Path(os.environ.get("EXTRACT_DICT_DB", r"D:\MyProjects\_DataBase\Family\dict.db"))


def _load_seed():
    spec = importlib.util.spec_from_file_location("extract_rules_seed_test", SEED_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


SEED = _load_seed()


# ---------------------------------------------------------------------------
# Minimal global-dictionary fixture
# ---------------------------------------------------------------------------

DICT_DDL = """
CREATE TABLE dict(
  scope TEXT NOT NULL, table_name TEXT NOT NULL, column_name TEXT NOT NULL,
  role TEXT NOT NULL, dtype TEXT, aliases TEXT, unit TEXT, unit_si TEXT,
  enum_values TEXT, canonical_id TEXT, source TEXT, missing_rule TEXT,
  description TEXT, added_on TEXT NOT NULL, cluster TEXT, full_name_en TEXT,
  decimals INTEGER, unit_old TEXT, conversion TEXT, conversion_source TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  PRIMARY KEY (scope, table_name, column_name)
);
CREATE TABLE canonical_item (
  canonical_id TEXT PRIMARY KEY, standard_name TEXT NOT NULL, unit_si TEXT,
  decimals INTEGER, enum_id TEXT, cluster TEXT, status TEXT NOT NULL DEFAULT 'active',
  source TEXT, standard_version TEXT NOT NULL DEFAULT 'v1', description TEXT,
  updated_at TEXT NOT NULL
);
CREATE TABLE extract_rule (
  rule_id TEXT NOT NULL, version INTEGER NOT NULL, canonical_id TEXT NOT NULL,
  field_kind TEXT NOT NULL CHECK (field_kind IN ('num','enum','code','text')),
  priority INTEGER NOT NULL DEFAULT 100,
  match_mode TEXT NOT NULL DEFAULT 'first' CHECK (match_mode IN ('first','all')),
  pattern TEXT NOT NULL, flags TEXT NOT NULL DEFAULT '', unit_default TEXT,
  require_unit INTEGER NOT NULL DEFAULT 0, enum_id TEXT,
  allow_range INTEGER NOT NULL DEFAULT 0, label_value TEXT, context_guard TEXT,
  review_when TEXT,
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('draft','active','retired')),
  source TEXT, notes TEXT, updated_at TEXT NOT NULL,
  PRIMARY KEY (rule_id, version)
);
CREATE UNIQUE INDEX ux_rule_active ON extract_rule(rule_id) WHERE status='active';
CREATE TABLE extract_fixture (
  rule_id TEXT NOT NULL, rule_version INTEGER NOT NULL, fixture_no INTEGER NOT NULL,
  polarity TEXT NOT NULL CHECK (polarity IN ('pos','neg')), text TEXT NOT NULL,
  expected_value TEXT, expected_unit TEXT, expect_hit INTEGER NOT NULL DEFAULT 1,
  note TEXT, PRIMARY KEY (rule_id, rule_version, fixture_no)
);
CREATE TABLE extract_override (
  scope TEXT NOT NULL, canonical_id TEXT NOT NULL, rule_id TEXT NOT NULL DEFAULT '*',
  target_table TEXT, target_column TEXT, decimals INTEGER, unit_si TEXT,
  enum_id TEXT, plausible_low REAL, plausible_high REAL, match_mode TEXT,
  disabled INTEGER NOT NULL DEFAULT 0, note TEXT, added_on TEXT NOT NULL,
  updated_at TEXT NOT NULL, PRIMARY KEY (scope, canonical_id, rule_id)
);
CREATE TABLE ref_range (
  ref_id INTEGER PRIMARY KEY AUTOINCREMENT, canonical_id TEXT NOT NULL,
  source_record_id TEXT, context TEXT, condition TEXT, sex TEXT, age_band TEXT,
  population TEXT, specimen TEXT, unit_si TEXT, ref_low REAL, ref_high REAL,
  source_tier TEXT, source_path_or_cite TEXT, source_locus TEXT, confidence TEXT,
  notes TEXT
);
CREATE TABLE enum_set (
  enum_id TEXT PRIMARY KEY, "values" TEXT NOT NULL, max_levels INTEGER,
  missing_label TEXT DEFAULT 'Missing', description TEXT
);
CREATE TABLE enum_map (
  enum_id TEXT NOT NULL, src_value_norm TEXT NOT NULL, norm_value TEXT NOT NULL,
  match_kind TEXT NOT NULL DEFAULT 'exact' CHECK (match_kind IN ('exact','prefix','regex')),
  priority INTEGER NOT NULL DEFAULT 100, review INTEGER NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1, notes TEXT,
  PRIMARY KEY (enum_id, src_value_norm)
);
CREATE TABLE unit_conversion (
  item_id TEXT NOT NULL, from_unit TEXT NOT NULL, to_unit TEXT NOT NULL,
  factor TEXT, offset TEXT NOT NULL DEFAULT '0', exact INTEGER NOT NULL DEFAULT 1,
  blocked_reason TEXT, source TEXT, notes TEXT,
  PRIMARY KEY (item_id, from_unit, to_unit)
);
"""

TEST_ITEM_META = {
    "cln.age": (0, "years", "demog"),
    "cln.sbp": (0, "mmHg", "demog"),
    "cln.dbp": (0, "mmHg", "demog"),
    "lab.alt": (0, "U/L", "lab_biochem"),
    "lab.ast": (0, "U/L", "lab_biochem"),
    "lab.alb": (1, "g/L", "lab_biochem"),
    "lab.tbil": (1, "umol/L", "lab_biochem"),
    "lab.dbil": (1, "umol/L", "lab_biochem"),
    "lab.tp": (1, "g/L", "lab_biochem"),
    "lab.alp": (0, "U/L", "lab_biochem"),
    "lab.ggt": (0, "U/L", "lab_biochem"),
    "lab.wbc": (2, "10^9/L", "lab_heme"),
    "lab.hgb": (0, "g/L", "lab_heme"),
    "lab.plt": (0, "10^9/L", "lab_heme"),
    "lab.neutrophil": (2, "10^9/L", "lab_heme"),
    "lab.lymphocyte": (2, "10^9/L", "lab_heme"),
    "lab.crp": (1, "mg/L", "lab_biochem"),
    "lab.urea": (2, "mmol/L", "lab_biochem"),
    "lab.bun": (2, "mmol/L", "lab_biochem"),
    "lab.creatinine": (1, "umol/L", "lab_biochem"),
    "lab.ua": (1, "umol/L", "lab_biochem"),
    "lab.glucose": (2, "mmol/L", "lab_biochem"),
    "lab.hba1c": (1, "%", "lab_biochem"),
    "lab.tc": (2, "mmol/L", "lab_biochem"),
    "lab.tg": (2, "mmol/L", "lab_biochem"),
    "lab.ldl_c": (2, "mmol/L", "lab_biochem"),
    "lab.hdl_c": (2, "mmol/L", "lab_biochem"),
    "lab.afp": (2, "ng/mL", "lab_tumor"),
    "lab.cea": (2, "ng/mL", "lab_tumor"),
    "lab.ca125": (1, "U/mL", "lab_tumor"),
    "lab.ca153": (1, "U/mL", "lab_tumor"),
    "lab.ca199": (1, "U/mL", "lab_tumor"),
    "lab.ca724": (1, "U/mL", "lab_tumor"),
    "lab.he4": (1, "pmol/L", "lab_tumor"),
    "lab.pt": (1, "s", "lab_coag"),
    "lab.aptt": (1, "s", "lab_coag"),
    "lab.inr": (2, "ratio", "lab_coag"),
    "lab.fibrinogen": (2, "g/L", "lab_coag"),
    "lab.ddimer": (2, "mg/L FEU", "lab_coag"),
}

TEST_ENUM_MAP = [
    ("sex", "m", "Male", "exact", 100, 0),
    ("sex", "f", "Female", "exact", 100, 0),
    ("sex", "male", "Male", "exact", 100, 0),
    ("sex", "female", "Female", "exact", 100, 0),
    ("sex", "男", "Male", "exact", 100, 0),
    ("sex", "女", "Female", "exact", 100, 0),
    ("sex", "u", "Missing", "exact", 100, 1),
    ("sex", "missing", "Missing", "exact", 100, 0),
    ("binary", "positive", "Positive", "exact", 100, 0),
    ("binary", "negative", "Negative", "exact", 100, 0),
    ("binary", "阳性", "Positive", "exact", 100, 0),
    ("binary", "阴性", "Negative", "exact", 100, 0),
    ("binary", "+", "Positive", "exact", 100, 0),
    ("binary", "-", "Negative", "exact", 100, 0),
    ("binary", "有", "Positive", "exact", 100, 0),
    ("binary", "无", "Negative", "exact", 100, 0),
    ("binary", "未见", "Negative", "exact", 100, 0),
    ("binary", "missing", "Missing", "exact", 100, 0),
    ("smoking", "never", "Never", "exact", 100, 0),
    ("smoking", "former", "Former", "exact", 100, 0),
    ("smoking", "current", "Current", "exact", 100, 0),
    ("smoking", "missing", "Missing", "exact", 100, 0),
]

TEST_ENUM_SETS = [
    ("sex", "Male|Female|Missing", 3),
    ("binary", "Positive|Negative|Missing", 3),
    ("smoking", "Never|Former|Current|Missing", 4),
]

TEST_UNIT_CONVERSION = [
    ("lab.hgb", "g/dL", "g/L", "10", "0", 1, None),
    ("lab.alb", "g/dL", "g/L", "10", "0", 1, None),
    ("lab.tp", "g/dL", "g/L", "10", "0", 1, None),
    ("lab.wbc", "/uL", "10^9/L", "0.001", "0", 1, None),
    ("lab.wbc", "/mm3", "10^9/L", "0.001", "0", 1, None),
    ("lab.plt", "/uL", "10^9/L", "0.001", "0", 1, None),
    ("lab.creatinine", "mg/dL", "umol/L", "88.4", "0", 1, None),
    ("lab.ua", "mg/dL", "umol/L", "59.48", "0", 1, None),
    ("lab.tbil", "mg/dL", "umol/L", "17.1", "0", 1, None),
    ("lab.dbil", "mg/dL", "umol/L", "17.1", "0", 1, None),
    ("lab.ddimer", "mg/L DDU", "mg/L FEU", None, "0", 0, "DDU/FEU assay-dependent"),
    ("lab.hba1c", "%", "mmol/mol", None, "0", 0, "NGSP/IFCC method-dependent"),
    ("lab.po2", "mmHg", "kPa", "0.133322", "0", 1, None),
    ("lab.pco2", "mmHg", "kPa", "0.133322", "0", 1, None),
    ("lab.insulin", "mIU/L", "pmol/L", None, "0", 0, "assay-dependent"),
    ("lab.hbsag", "S/CO", "IU/mL", None, "0", 0, "assay-dependent"),
]


def _make_dict_db(path: Path, *, seed: bool = True) -> Path:
    conn = sqlite3.connect(path)
    conn.executescript(DICT_DDL)
    conn.executemany(
        'INSERT INTO enum_set(enum_id, "values", max_levels) VALUES (?,?,?)',
        TEST_ENUM_SETS,
    )
    conn.executemany(
        "INSERT INTO enum_map(enum_id, src_value_norm, norm_value, match_kind, priority, review, active) "
        "VALUES (?,?,?,?,?,?,1)",
        TEST_ENUM_MAP,
    )
    conn.executemany(
        "INSERT INTO unit_conversion(item_id, from_unit, to_unit, factor, offset, exact, blocked_reason) "
        "VALUES (?,?,?,?,?,?,?)",
        TEST_UNIT_CONVERSION,
    )
    for cid, (decimals, unit_si, cluster) in TEST_ITEM_META.items():
        conn.execute(
            "INSERT INTO dict(scope, table_name, column_name, role, canonical_id, added_on, "
            "cluster, decimals, unit_si, status) VALUES ('ref','meta',?,'feature',?,'2026-12-16',?,?,?,'active')",
            (cid, cid, cluster, decimals, unit_si),
        )
    conn.executemany(
        f"INSERT INTO canonical_item({', '.join(CANONICAL_ITEM_COLUMNS)}) "
        f"VALUES ({', '.join(['?'] * len(CANONICAL_ITEM_COLUMNS))})",
        canonical_item_rows(),
    )
    if seed:
        rule_cols = [r[1] for r in conn.execute("PRAGMA table_info(extract_rule)")]
        for rule in SEED.RULES:
            conn.execute(
                f"INSERT INTO extract_rule({', '.join(rule_cols)}) "
                f"VALUES ({', '.join(['?'] * len(rule_cols))})",
                [rule.get(c) for c in rule_cols],
            )
        fx_cols = [r[1] for r in conn.execute("PRAGMA table_info(extract_fixture)")]
        for fx in SEED.FIXTURES:
            conn.execute(
                f"INSERT INTO extract_fixture({', '.join(fx_cols)}) "
                f"VALUES ({', '.join(['?'] * len(fx_cols))})",
                [fx.get(c) for c in fx_cols],
            )
    conn.commit()
    conn.close()
    return path


def _add_target(dict_db: Path, canonical_id: str, column: str, *, scope: str = "proj:testproj",
                table_name: str = "clin") -> None:
    meta = TEST_ITEM_META.get(canonical_id, (None, None, None))
    conn = sqlite3.connect(dict_db)
    conn.execute(
        "INSERT INTO dict(scope, table_name, column_name, role, canonical_id, added_on, "
        "cluster, decimals, unit_si, status) VALUES (?,?,?,'feature',?,'2026-12-16',?,?,?,'active')",
        (scope, table_name, column, canonical_id, meta[2], meta[0], meta[1]),
    )
    conn.commit()
    conn.close()


PROJECT_DDL = """
CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE src(
  src_id INTEGER PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active',
  rel_path TEXT NOT NULL, sha256 TEXT, rows INTEGER, note TEXT
);
CREATE TABLE person(
  family_uid TEXT PRIMARY KEY, subject_label TEXT, id_status TEXT,
  visit_n INTEGER, first_month TEXT, last_month TEXT, note TEXT
);
CREATE TABLE clin(
  family_uid TEXT NOT NULL, period_month TEXT NOT NULL,
  unk_seq INTEGER NOT NULL DEFAULT 0, src_id INTEGER, src_row INTEGER,
  alt REAL, alt2 REAL, ast REAL, ast2 REAL, wbc REAL, hgb REAL, ddimer REAL,
  sex TEXT, diagnosis TEXT, name TEXT,
  PRIMARY KEY (family_uid, period_month, unk_seq)
);
"""


def _make_project_db(path: Path, *, slug: str = "testproj", family: str = "TST",
                     subject_label: str = "sample1") -> Path:
    conn = sqlite3.connect(path)
    conn.executescript(PROJECT_DDL)
    conn.execute("INSERT INTO meta VALUES ('slug',?)", (slug,))
    conn.execute("INSERT INTO meta VALUES ('family',?)", (family,))
    conn.execute("INSERT INTO meta VALUES ('kind','project')")
    conn.execute("INSERT INTO person(family_uid, subject_label) VALUES ('P1',?)", (subject_label,))
    conn.execute(
        "INSERT INTO clin(family_uid, period_month, unk_seq, src_id, src_row) "
        "VALUES ('P1','2026-01',0,1,1)"
    )
    conn.commit()
    conn.close()
    return path


def _add_src(project_db: Path, file_path: Path) -> str:
    sha = hashlib.sha256(file_path.read_bytes()).hexdigest()
    conn = sqlite3.connect(project_db)
    conn.execute(
        "INSERT INTO src(src_id, kind, rel_path, sha256, status) VALUES (1,'txt',?,?,'active')",
        (str(file_path), sha),
    )
    conn.commit()
    conn.close()
    return sha


@pytest.fixture()
def dict_db(tmp_path: Path) -> Path:
    return _make_dict_db(tmp_path / "dict.db")


def _extract(cfg: ExtractConfig, text: str, rule_ids: set[str] | None = None):
    return extract_block(cfg, text, src_file="test.txt", only_rule_ids=rule_ids)


# ---------------------------------------------------------------------------
# Normalisation / parsing / rounding
# ---------------------------------------------------------------------------


def test_normalize_text_order_and_width():
    out = normalize_text("10⁹/L  µmol  ５  Ａ\t\tb\r\n c")
    assert out == "109/L umol 5 A b\n c"
    # superscripts are expanded before NFKC, so 10⁹ becomes 109 (the unit
    # normaliser later maps 109/L -> 10^9/L)
    assert "10^9" not in out


def test_normalize_unit():
    assert normalize_unit("×10⁹/L") == "10^9/L"
    assert normalize_unit("109/L") == "10^9/L"
    assert normalize_unit("10*9/L") == "10^9/L"
    assert normalize_unit("µmol/L") == "umol/L"
    assert normalize_unit("Kpa") == "kPa"
    assert normalize_unit("mg/L FEU") == "mg/L FEU"
    assert normalize_unit("/ul") == "/uL"
    assert normalize_unit("mg/dL") == "mg/dL"


def test_parse_number_thousands_comparators_ranges_pm():
    assert parse_number("1,234.5").value == 1234.5
    assert parse_number("1,234").value == 1234.0
    assert parse_number("9-50") is None
    parsed = parse_number("9-50", allow_range=True)
    assert parsed is not None and parsed.is_range
    assert parsed.value == 9.0 and parsed.value2 == 50.0
    assert parse_number("40±10") is None
    assert parse_number("") is None
    assert parse_number("abc") is None


def test_round_half_up_to_dict_decimals():
    assert round_value(2.675, 2) == 2.68
    assert round_value(2.5, 0) == 3.0
    assert round_value(1.25, 1) == 1.3
    assert round_value(1.0, None) is None
    assert round_value(106.08, 1) == 106.1


def test_fixtures_pass_through_real_matcher(dict_db):
    cfg = ExtractConfig.from_db(dict_db)
    assert fixture_coverage_problems(cfg) == []
    results = verify_fixtures(cfg)
    assert len(results) == len(SEED.FIXTURES)
    bad = [r for r in results if not r["ok"]]
    assert bad == []
    # every active rule has >=1 positive and >=1 negative fixture (checked above
    # as coverage problems; assert explicitly for the task requirement)
    for rule in cfg.rules:
        own = [f for f in cfg.fixtures if f.rule_id == rule.rule_id]
        assert any(f.polarity == "pos" for f in own), rule.rule_id
        assert any(f.polarity == "neg" for f in own), rule.rule_id


def test_enum_mapping_and_review_flag(dict_db):
    cfg = ExtractConfig.from_db(dict_db)
    assert cfg.map_enum("sex", "M") == ("Male", False)
    assert cfg.map_enum("sex", "男") == ("Male", False)
    assert cfg.map_enum("binary", "阳性") == ("Positive", False)
    assert cfg.map_enum("sex", "u") == ("Missing", True)
    hits = _extract(cfg, "性别：女", {"cln.sex"})
    assert hits and hits[0]["value_enum"] == "Female"


def test_canonical_item_definitions_supply_metadata(dict_db):
    cfg = ExtractConfig.from_db(dict_db)
    assert cfg.get_item_meta("lab.rbc").decimals == 2
    assert cfg.get_item_meta("lab.rbc").unit_si == "10^12/L"
    assert cfg.get_item_meta("lab.hct").decimals == 2
    assert cfg.get_item_meta("lab.egfr").decimals == 1
    assert cfg.get_item_meta("lab.egfr").unit_si == "mL/min/1.73m2"
    assert "lab.rbc" in cfg.canonical_items
    assert canonical_definition_problems(cfg) == []


def test_canonical_definition_gate_catches_gaps(dict_db):
    cfg = ExtractConfig.from_db(dict_db)
    assert canonical_definition_problems(cfg) == []
    conn = sqlite3.connect(dict_db)
    try:
        conn.execute("DELETE FROM canonical_item WHERE canonical_id='lab.rbc'")
        conn.execute("INSERT INTO canonical_item(canonical_id, standard_name, status, "
                     "standard_version, updated_at) VALUES ('lab.orphan','Orphan','active','v1','x')")
        conn.commit()
    finally:
        conn.close()
    problems = canonical_definition_problems(ExtractConfig.from_db(dict_db))
    joined = "\n".join(problems)
    assert "lab.rbc" in joined and "no active canonical_item definition" in joined
    assert "lab.orphan" in joined and "no active rule" in joined


def test_rule_v2_old_rules_and_his_code_line(dict_db):
    cfg = ExtractConfig.from_db(dict_db)
    versions = {r.rule_id: r.version for r in cfg.rules}
    assert versions["lab.alt"] == 2
    assert versions["cln.age"] == 2
    assert versions["lab.hbsag"] == 2
    assert versions["lab.ammonia"] == 1
    alt = _extract(cfg, "谷丙转氨酶\nAUTO1476\n45 U/L", {"lab.alt"})
    assert alt and alt[0]["value_rounded"] == 45.0
    age = _extract(cfg, "年龄\nAUTO1476\n56岁", {"cln.age"})
    assert age and age[0]["value_rounded"] == 56.0


def test_template_fields_and_hbsag_qualitative_quantitative(dict_db):
    cfg = ExtractConfig.from_db(dict_db)
    assert _extract(cfg, "死亡患者尸检", {"cln.death"}) == []
    assert _extract(cfg, "4.死亡 5.其他", {"cln.death"}) == []
    assert _extract(cfg, "抢救：\n次", {"cln.resuscitation"}) == []
    quant = _extract(cfg, "乙肝表面抗原0.021(-) IU/ml", {"lab.hbsag"})
    assert quant and quant[0]["value_rounded"] == 0.02
    assert quant[0]["unit_si"] == "IU/mL"
    qual = _extract(cfg, "乙肝表面抗原 阴性", {"lab.hbsag.qual"})
    assert qual and qual[0]["value_enum"] == "Negative"
    blocked = _extract(cfg, "乙肝表面抗原 10 S/CO", {"lab.hbsag"})
    assert blocked and "unit_conversion_blocked" in (blocked[0]["review_reason"] or "")
    insulin = _extract(cfg, "血清胰岛素 12.3 mIU/L", {"lab.insulin"})
    assert insulin and "unit_conversion_blocked" in (insulin[0]["review_reason"] or "")
    po2 = _extract(cfg, "血氧分压 120 mmHg", {"lab.po2"})
    assert po2 and po2[0]["unit_si"] == "kPa" and po2[0]["value_rounded"] == 16.0


def test_360id_alignment_rules_and_new_fallback_meta(dict_db):
    cfg = ExtractConfig.from_db(dict_db)
    ids = {rule.rule_id for rule in cfg.rules}
    required = {
        "cln.past_history", "cln.personal_history", "cln.blood_viscosity",
        "cln.fecal_routine", "cln.critical_illness", "cln.resuscitation",
        "cln.death", "cln.auto_discharge", "cln.copd",
        "cln.respiratory_failure", "cln.pulmonary_hypertension",
        "cln.atherosclerosis", "cln.ckd", "cln.renal_failure",
        "cln.hepatorenal_syndrome", "cln.splenomegaly",
        "cln.splenic_infarction", "cln.post_splenectomy",
        "cln.hepatic_encephalopathy", "cln.cognitive_impairment",
        "cln.anxiety", "cln.epilepsy", "cln.parkinson",
        "cln.schizophrenia", "cln.gi_bleeding", "cln.ascites",
        "cln.hyperlipidemia", "cln.cirrhosis", "cln.intestinal_polyp",
        "cln.intestinal_obstruction", "cln.colorectal_cancer",
        "cln.malignancy", "cln.cholecystitis", "cln.cholangitis",
        "cln.anemia", "cln.appendicitis", "cln.ulcer",
        "cln.urinary_infection", "lab.ammonia", "lab.tba",
        "lab.lactate", "lab.insulin", "lab.ferritin", "lab.hbsag",
        "lab.po2", "lab.pco2",
    }
    assert required <= ids
    for cid, decimals, unit in [
        ("lab.ammonia", 1, "umol/L"),
        ("lab.tba", 1, "umol/L"),
        ("lab.lactate", 1, "mmol/L"),
        ("lab.insulin", 2, "pmol/L"),
        ("lab.ferritin", 1, "ng/mL"),
        ("lab.hbsag", 2, "IU/mL"),
        ("lab.po2", 2, "kPa"),
        ("lab.pco2", 2, "kPa"),
    ]:
        assert cfg.get_item_meta(cid).decimals == decimals, cid
        assert cfg.get_item_meta(cid).unit_si == unit, cid

    history = _extract(cfg, "既往史：否认肝炎史。", {"cln.past_history"})
    assert history and history[0]["value_text"] == "否认肝炎史"
    assert _extract(cfg, "直肠恶性肿瘤个人史：吸烟20年", {"cln.personal_history"}) == []
    assert _extract(cfg, "乳酸脱氢酶 200 U/L", {"lab.lactate"}) == []
    assert _extract(cfg, "转铁蛋白 2.0 g/L", {"lab.ferritin"}) == []
    po2 = _extract(cfg, "血氧分压 16.4 kPa", {"lab.po2"})
    assert po2 and po2[0]["value_rounded"] == 16.4 and po2[0]["unit_si"] == "kPa"
    negated = _extract(cfg, "否认肝硬化", {"cln.cirrhosis"})
    assert negated and negated[0]["value_enum"] == "Negative"


def test_unit_conversion_and_blocked_conversion(dict_db):
    cfg = ExtractConfig.from_db(dict_db)
    hits = _extract(cfg, "血红蛋白 12.5 g/dL", {"lab.hgb"})
    assert hits and hits[0]["value_rounded"] == 125.0
    assert hits[0]["unit_si"] == "g/L"
    assert hits[0]["conversion_factor"] == "10"

    blocked = _extract(cfg, "D-二聚体 0.5 mg/L DDU", {"lab.ddimer"})
    assert blocked
    assert blocked[0]["unit_si"] is None
    assert "unit_conversion_blocked" in (blocked[0]["review_reason"] or "")


def test_thousands_separator_and_censored_flag(dict_db):
    cfg = ExtractConfig.from_db(dict_db)
    hits = _extract(cfg, "白细胞 6,500 /uL", {"lab.wbc"})
    assert hits and hits[0]["value_rounded"] == 6.5

    cens = _extract(cfg, "丙氨酸氨基转移酶 <10 U/L", {"lab.alt"})
    assert cens and cens[0]["op"] == "<"
    assert "censored_value" in (cens[0]["review_reason"] or "")


def test_reference_range_not_extracted(dict_db):
    cfg = ExtractConfig.from_db(dict_db)
    assert _extract(cfg, "丙氨酸氨基转移酶 9-50 U/L", {"lab.alt"}) == []
    hits = _extract(cfg, "丙氨酸氨基转移酶 45 U/L 参考范围 9-50 U/L", {"lab.alt"})
    assert hits and hits[0]["value_rounded"] == 45.0


def test_missing_tokens_do_not_create_hits(dict_db):
    cfg = ExtractConfig.from_db(dict_db)
    assert _extract(cfg, "丙氨酸氨基转移酶 未查", {"lab.alt"}) == []
    assert _extract(cfg, "性别：未查", {"cln.sex"}) == []


# ---------------------------------------------------------------------------
# Staging / review / promotion
# ---------------------------------------------------------------------------


def _stage_standard(tmp_path: Path, text: str, *, targets: list[tuple[str, str]],
                    run_id: str = "run_test") -> tuple[Path, Path, Path, dict]:
    ddb = _make_dict_db(tmp_path / "dict.db")
    for canonical, column in targets:
        _add_target(ddb, canonical, column)
    pdb = _make_project_db(tmp_path / "projdb")
    txt = tmp_path / "sample1.txt"
    txt.write_text(text, encoding="utf-8")
    _add_src(pdb, txt)
    result = run_extraction(pdb, ddb, [txt], apply=True, reader="doctor", run_id=run_id)
    return pdb, ddb, txt, result


def test_staging_tables_and_provenance(tmp_path):
    text = (
        "性别：男\n年龄：56岁\n出院诊断：结肠癌\n"
        "丙氨酸氨基转移酶 45 U/L\n白细胞 6.5 10^9/L\n"
    )
    pdb, ddb, txt, result = _stage_standard(
        tmp_path, text,
        targets=[("lab.alt", "alt"), ("cln.sex", "sex"), ("cln.diagnosis", "diagnosis")],
    )
    assert result["applied"] is True
    assert result["n_hits"] >= 5
    conn = sqlite3.connect(pdb)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"extract_run", "extract_hit", "extract_review", "extract_apply"} <= tables
        hit_cols = {r[1] for r in conn.execute("PRAGMA table_info(extract_hit)")}
        assert "reader" in hit_cols
        assert {"src_file", "src_sha256", "page", "block_no", "cell_row", "cell_col",
                "line", "sent_no", "char_start", "char_end", "matched_text", "label_text",
                "rule_id", "rule_version"} <= hit_cols
        run = conn.execute("SELECT status, rule_snapshot_sha256, src_files FROM extract_run").fetchone()
        assert run[0] == "done"
        assert run[1] == ExtractConfig.from_db(ddb).snapshot_sha
        hits = list_hits(conn)
        assert hits
        assert all(h["reader"] == "doctor" for h in hits)
        h = next(h for h in hits if h["canonical_id"] == "lab.alt")
        assert h["src_file"] == str(txt)
        assert h["src_sha256"]
        assert h["block_no"] == 1 and h["line"] == 4
        assert h["char_start"] < h["char_end"]
        assert h["matched_text"]
        assert h["label_text"]
        assert h["value_rounded"] == 45.0
        # staging alone never touches clin
        assert conn.execute("SELECT alt FROM clin").fetchone()[0] is None
        assert conn.execute("SELECT COUNT(*) FROM extract_apply").fetchone()[0] == 0
    finally:
        conn.close()


def test_dry_run_does_not_create_staging_tables(tmp_path):
    ddb = _make_dict_db(tmp_path / "dict.db")
    pdb = _make_project_db(tmp_path / "projdb")
    txt = tmp_path / "sample1.txt"
    txt.write_text("丙氨酸氨基转移酶 45 U/L\n", encoding="utf-8")
    _add_src(pdb, txt)
    result = run_extraction(pdb, ddb, [txt], apply=False, reader="doctor")
    assert result["applied"] is False and result["n_hits"] >= 1
    conn = sqlite3.connect(pdb)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "extract_run" not in tables
        assert conn.execute("SELECT COUNT(*) FROM extract_hit").fetchone()[0] == 0 if "extract_hit" in tables else True
    finally:
        conn.close()


def test_promotion_requires_acceptance(tmp_path):
    pdb, ddb, _txt, _result = _stage_standard(
        tmp_path, "丙氨酸氨基转移酶 45 U/L\n", targets=[("lab.alt", "alt")]
    )
    result = promote(pdb, ddb, run_id="run_test", apply=True)
    assert result["promoted"] == 0
    conn = sqlite3.connect(pdb)
    try:
        assert conn.execute("SELECT alt FROM clin").fetchone()[0] is None
        assert conn.execute("SELECT COUNT(*) FROM extract_apply").fetchone()[0] == 0
    finally:
        conn.close()


def test_promotion_accept_and_apply(tmp_path):
    text = "性别：男\n出院诊断：结肠癌\n丙氨酸氨基转移酶 45 U/L\n"
    pdb, ddb, _txt, result = _stage_standard(
        tmp_path, text,
        targets=[("lab.alt", "alt"), ("cln.sex", "sex"), ("cln.diagnosis", "diagnosis")],
    )
    conn = sqlite3.connect(pdb)
    try:
        hits = list_hits(conn)
        accept = [h["hit_id"] for h in hits
                  if h["canonical_id"] in {"lab.alt", "cln.sex", "cln.diagnosis"}]
    finally:
        conn.close()
    review_actions(pdb, accept=accept, apply=True, operator="tester")
    out = promote(pdb, ddb, run_id="run_test", apply=True, operator="tester")
    assert out["promoted"] == 3
    conn = sqlite3.connect(pdb)
    try:
        row = conn.execute("SELECT alt, sex, diagnosis FROM clin").fetchone()
        assert row == (45.0, "Male", "结肠癌")
        applied = conn.execute(
            "SELECT hit_id, run_id, family_uid, target_table, target_column, src_id FROM extract_apply ORDER BY hit_id"
        ).fetchall()
        assert len(applied) == 3
        assert all(a[1] == "run_test" and a[2] == "P1" and a[3] == "clin" and a[5] == 1 for a in applied)
        statuses = {r[0] for r in conn.execute("SELECT status FROM extract_hit WHERE hit_id IN (%s)"
                                               % ",".join("?" * len(accept)), accept)}
        assert statuses == {"promoted"}
    finally:
        conn.close()


def test_promotion_blocks_open_review_and_censored(tmp_path):
    pdb, ddb, _txt, result = _stage_standard(
        tmp_path, "丙氨酸氨基转移酶 <10 U/L\n", targets=[("lab.alt", "alt")]
    )
    conn = sqlite3.connect(pdb)
    try:
        hit_id = list_hits(conn)[0]["hit_id"]
        assert conn.execute("SELECT COUNT(*) FROM extract_review WHERE hit_id=? AND status='open'",
                            (hit_id,)).fetchone()[0] >= 1
    finally:
        conn.close()
    review_actions(pdb, accept=[hit_id], apply=True, operator="tester")
    out = promote(pdb, ddb, run_id="run_test", apply=True)
    assert out["promoted"] == 0
    reasons = [a.get("reason") for a in out["actions"] if a["action"] == "blocked"]
    assert "censored_value" in reasons
    conn = sqlite3.connect(pdb)
    try:
        assert conn.execute("SELECT alt FROM clin").fetchone()[0] is None
    finally:
        conn.close()


def test_promotion_blocks_blocked_unit_even_after_review(tmp_path):
    pdb, ddb, _txt, result = _stage_standard(
        tmp_path, "D-二聚体 0.5 mg/L DDU\n", targets=[("lab.ddimer", "ddimer")]
    )
    conn = sqlite3.connect(pdb)
    try:
        hit = list_hits(conn)[0]
        review = list_reviews(conn)[0]
        assert hit["canonical_id"] == "lab.ddimer"
        assert "unit_conversion_blocked" in (hit["review_reason"] or "")
    finally:
        conn.close()
    review_actions(pdb, resolve=[review["review_id"]], resolution="accepted", apply=True, operator="tester")
    out = promote(pdb, ddb, run_id="run_test", apply=True)
    assert out["promoted"] == 0
    reasons = [a.get("reason") for a in out["actions"] if a["action"] == "blocked"]
    assert "unit_unresolved" in reasons
    conn = sqlite3.connect(pdb)
    try:
        assert conn.execute("SELECT ddimer FROM clin").fetchone()[0] is None
    finally:
        conn.close()


def test_promotion_blocks_phi_even_with_target(tmp_path):
    ddb = _make_dict_db(tmp_path / "dict.db")
    _add_target(ddb, "id.name", "name")
    pdb = _make_project_db(tmp_path / "projdb")
    txt = tmp_path / "sample1.txt"
    txt.write_text("姓名：张某某\n", encoding="utf-8")
    _add_src(pdb, txt)
    conn = sqlite3.connect(pdb)
    try:
        ensure_staging_tables(conn)
        conn.execute(
            "INSERT INTO extract_run(run_id, started_at, rule_snapshot_sha256, status) "
            "VALUES ('r1','2026-12-16','sha','done')"
        )
        conn.execute(
            "INSERT INTO extract_hit(run_id, canonical_id, rule_id, rule_version, field_kind, "
            "family_uid, src_id, src_file, char_start, char_end, matched_text, label_text, "
            "value_text, status, created_at) VALUES "
            "('r1','id.name','id.name',1,'text','P1',1,'x.txt',0,3,'张某某','姓名','张某某','accepted','2026-12-16')"
        )
        conn.commit()
        hit_id = conn.execute("SELECT hit_id FROM extract_hit").fetchone()[0]
    finally:
        conn.close()
    out = promote(pdb, ddb, run_id="r1", apply=True)
    assert out["promoted"] == 0
    assert any(a.get("reason") == "phi_field_forbidden" for a in out["actions"])
    conn = sqlite3.connect(pdb)
    try:
        assert conn.execute("SELECT name FROM clin").fetchone()[0] is None
        assert conn.execute(
            "SELECT COUNT(*) FROM extract_review WHERE hit_id=? AND reason='phi_field_forbidden'",
            (hit_id,),
        ).fetchone()[0] == 1
    finally:
        conn.close()


def test_promotion_blocks_conflict_and_ambiguous_target(tmp_path):
    ddb = _make_dict_db(tmp_path / "dict.db")
    _add_target(ddb, "lab.alt", "alt")
    _add_target(ddb, "lab.ast", "ast")
    _add_target(ddb, "lab.ast", "ast2")
    pdb = _make_project_db(tmp_path / "projdb")
    conn = sqlite3.connect(pdb)
    conn.execute("UPDATE clin SET alt=99, ast=NULL, ast2=NULL")
    conn.commit()
    conn.close()
    txt = tmp_path / "sample1.txt"
    txt.write_text("丙氨酸氨基转移酶 45 U/L\n天门冬氨酸氨基转移酶 32 U/L\n", encoding="utf-8")
    _add_src(pdb, txt)
    run_extraction(pdb, ddb, [txt], apply=True, reader="doctor", run_id="run_test")
    conn = sqlite3.connect(pdb)
    hit_ids = [r[0] for r in conn.execute("SELECT hit_id FROM extract_hit")]
    conn.close()
    review_actions(pdb, accept=hit_ids, apply=True, operator="tester")
    out = promote(pdb, ddb, run_id="run_test", apply=True)
    assert out["promoted"] == 0
    reasons = {a.get("reason") for a in out["actions"] if a["action"] == "blocked"}
    assert "conflict_existing_value" in reasons
    assert "target_ambiguous" in reasons
    conn = sqlite3.connect(pdb)
    try:
        assert conn.execute("SELECT alt, ast, ast2 FROM clin").fetchone() == (99.0, None, None)
    finally:
        conn.close()


def test_promotion_uses_extract_override_target_first(tmp_path):
    ddb = _make_dict_db(tmp_path / "dict.db")
    _add_target(ddb, "lab.alt", "alt")
    conn = sqlite3.connect(ddb)
    conn.execute(
        "INSERT INTO extract_override(scope, canonical_id, rule_id, target_table, target_column, "
        "added_on, updated_at) VALUES ('proj:testproj','lab.alt','*','clin','alt2','2026-12-16','2026-12-16')"
    )
    conn.commit()
    conn.close()
    pdb = _make_project_db(tmp_path / "projdb")
    txt = tmp_path / "sample1.txt"
    txt.write_text("丙氨酸氨基转移酶 45 U/L\n", encoding="utf-8")
    _add_src(pdb, txt)
    run_extraction(pdb, ddb, [txt], apply=True, reader="doctor", run_id="run_test")
    conn = sqlite3.connect(pdb)
    hit_ids = [r[0] for r in conn.execute("SELECT hit_id FROM extract_hit")]
    conn.close()
    review_actions(pdb, accept=hit_ids, apply=True, operator="tester")
    out = promote(pdb, ddb, run_id="run_test", apply=True)
    assert out["promoted"] == 1
    conn = sqlite3.connect(pdb)
    try:
        assert conn.execute("SELECT alt, alt2 FROM clin").fetchone() == (None, 45.0)
        assert conn.execute("SELECT target_column FROM extract_apply").fetchone()[0] == "alt2"
    finally:
        conn.close()


def test_promotion_blocks_phi_target_column_via_override(tmp_path):
    ddb = _make_dict_db(tmp_path / "dict.db")
    conn = sqlite3.connect(ddb)
    conn.execute(
        "INSERT INTO extract_override(scope, canonical_id, rule_id, target_table, target_column, "
        "added_on, updated_at) VALUES ('proj:testproj','lab.alt','*','clin','phone','2026-12-16','2026-12-16')"
    )
    conn.commit()
    conn.close()
    pdb = _make_project_db(tmp_path / "projdb")
    txt = tmp_path / "sample1.txt"
    txt.write_text("丙氨酸氨基转移酶 45 U/L\n", encoding="utf-8")
    _add_src(pdb, txt)
    run_extraction(pdb, ddb, [txt], apply=True, reader="doctor", run_id="run_test")
    conn = sqlite3.connect(pdb)
    hit_ids = [r[0] for r in conn.execute("SELECT hit_id FROM extract_hit")]
    conn.close()
    review_actions(pdb, accept=hit_ids, apply=True, operator="tester")
    out = promote(pdb, ddb, run_id="run_test", apply=True)
    assert out["promoted"] == 0
    assert any(a.get("reason") == "phi_field_forbidden" for a in out["actions"])
    conn = sqlite3.connect(pdb)
    try:
        assert conn.execute("SELECT alt FROM clin").fetchone()[0] is None
        assert conn.execute("SELECT COUNT(*) FROM extract_apply").fetchone()[0] == 0
    finally:
        conn.close()


def test_review_actions_dry_run_then_apply(tmp_path):
    pdb, ddb, _txt, result = _stage_standard(
        tmp_path, "丙氨酸氨基转移酶 45 U/L\n", targets=[("lab.alt", "alt")]
    )
    conn = sqlite3.connect(pdb)
    hit_id = list_hits(conn)[0]["hit_id"]
    conn.close()
    actions = review_actions(pdb, accept=[hit_id], apply=False)
    assert actions and actions[0]["ok"]
    conn = sqlite3.connect(pdb)
    try:
        assert conn.execute("SELECT status FROM extract_hit WHERE hit_id=?", (hit_id,)).fetchone()[0] == "staged"
    finally:
        conn.close()
    review_actions(pdb, accept=[hit_id], apply=True, operator="tester")
    conn = sqlite3.connect(pdb)
    try:
        assert conn.execute("SELECT status FROM extract_hit WHERE hit_id=?", (hit_id,)).fetchone()[0] == "accepted"
    finally:
        conn.close()


def test_staging_tables_exact_columns(tmp_path):
    pdb = _make_project_db(tmp_path / "projdb")
    conn = sqlite3.connect(pdb)
    try:
        ensure_staging_tables(conn)
        expected = {
            "extract_run": [
                "run_id", "started_at", "finished_at", "rule_snapshot_sha256",
                "src_files", "status", "operator", "note",
            ],
            "extract_hit": [
                "hit_id", "run_id", "canonical_id", "rule_id", "rule_version",
                "field_kind", "family_uid", "src_id", "src_file", "src_sha256",
                "page", "block_no", "cell_row", "cell_col", "line", "sent_no",
                "char_start", "char_end", "matched_text", "label_text", "raw_value",
                "raw_value2", "raw_unit", "op", "qualifier", "value_num",
                "value_enum", "value_text", "unit_raw", "unit_si",
                "conversion_factor", "decimals", "value_rounded", "plausibility",
                "review_reason", "status", "reader", "created_at",
            ],
            "extract_review": [
                "review_id", "run_id", "hit_id", "canonical_id", "reason",
                "severity", "detail", "status", "resolution", "resolved_by",
                "resolved_at", "created_at",
            ],
            "extract_apply": [
                "hit_id", "run_id", "family_uid", "target_table", "target_column",
                "src_id", "src_row", "applied_at",
            ],
        }
        for table, cols in expected.items():
            got = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
            assert got == cols, table
    finally:
        conn.close()


def test_live_dict_fixtures_pass():
    """Integration check against the real global dict (skips if unavailable)."""
    if not LIVE_DICT.exists():
        pytest.skip(f"live dict not found: {LIVE_DICT}")
    conn = sqlite3.connect(LIVE_DICT)
    try:
        n_rules = conn.execute("SELECT COUNT(*) FROM extract_rule WHERE status='active'").fetchone()[0]
        n_fx = conn.execute("SELECT COUNT(*) FROM extract_fixture").fetchone()[0]
    finally:
        conn.close()
    if n_rules == 0 or n_fx == 0:
        pytest.skip("live dict has no extraction rules yet")
    cfg = ExtractConfig.from_db(LIVE_DICT)
    assert fixture_coverage_problems(cfg) == []
    bad = [r for r in verify_fixtures(cfg) if not r["ok"]]
    assert bad == []


def test_promotion_blocks_missing_document_src_id(tmp_path):
    ddb = _make_dict_db(tmp_path / "dict.db")
    _add_target(ddb, "lab.alt", "alt")
    pdb = _make_project_db(tmp_path / "projdb")
    conn = sqlite3.connect(pdb)
    try:
        ensure_staging_tables(conn)
        conn.execute(
            "INSERT INTO extract_run(run_id, started_at, rule_snapshot_sha256, status) "
            "VALUES ('r1','2026-12-16','sha','done')"
        )
        conn.execute(
            "INSERT INTO extract_hit(run_id, canonical_id, rule_id, rule_version, field_kind, "
            "family_uid, src_id, src_file, char_start, char_end, matched_text, label_text, "
            "value_num, value_rounded, unit_si, status, created_at) VALUES "
            "('r1','lab.alt','lab.alt',1,'num','P1',NULL,'x.txt',0,3,'45','ALT',45.0,45.0,'U/L',"
            "'accepted','2026-12-16')"
        )
        conn.commit()
    finally:
        conn.close()
    out = promote(pdb, ddb, run_id="r1", apply=True)
    assert out["promoted"] == 0
    assert any(a.get("reason") == "src_id_missing" for a in out["actions"])
    conn = sqlite3.connect(pdb)
    try:
        assert conn.execute("SELECT alt FROM clin").fetchone()[0] is None
    finally:
        conn.close()
