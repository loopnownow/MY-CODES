# -*- coding: utf-8 -*-
"""Initial standard v1 extraction rules and fixtures (seed data).

The live authority is the global dictionary ``{RAW}\\Family\\dict.db``
(``extract_rule`` / ``extract_fixture``).  This module exists so the seed can
be reviewed, re-applied idempotently and verified through the real matcher.

Coverage comes from ``360ID.py`` and the ``extract`` skill:
demographics (age, sex, BP), diagnosis, pathology diagnosis / histology,
comorbidity flags (hypertension, diabetes, family history, smoking), and the
standard v1 core labs / tumour markers whose canonical ids and decimals are
available in the dictionary.

The 2026-12-16 expansion aligns the remaining 360ID clinical items: history /
personal-history text, expanded comorbidity flags, blood-viscosity / fecal
routine text, and TBA, ammonia, lactate, insulin, ferritin, HBsAg, PaO2,
PaCO2.  Their metadata now lives in the global ``canonical_item`` definition
layer (seed: ``modules.utils.standard_v1_items``).  PHI fields (name / ID card
/ admission and visit numbers / dates) remain deliberately without rules.
"""
from __future__ import annotations

import re
from typing import Any

SOURCE = (
    "standard-v1-extract-rules.md; standard-v1-spec.md; "
    "02_data-processing/advanced/extract.md; 360ID.py"
)
UPDATED_AT = "2026-12-16T00:00:00+08:00"

# Shared regex fragments.  These are written into the DB pattern text; the
# extractor does not import this module.
_UNIT_ALT = (
    r"(?:[×xX*]?10(?:9|12|\^(?:9|12)|\*(?:9|12))?/L"
    r"|[A-Za-z]+(?:/[A-Za-z0-9.]+)+(?:\s*(?:FEU|DDU))?"
    r"|/(?:uL|mm3|HP|LP)"
    r"|%|mmHg|cm|kg(?:\s*/\s*m2)?|ratio|s|mL|fL|pg)"
)
_UNIT_ALT_WITH_KPA = _UNIT_ALT.replace("|%|mmHg|", "|%|mmHg|kPa|")
_HBSAG_UNIT_ALT = _UNIT_ALT_WITH_KPA + r"|COI"
_CODE_LINE = (
    r"(?:(?:AUTO\d{3,6}|0\d{5,7}|[A-Za-z][A-Za-z0-9_./-]{1,11})[ \t]*\n[ \t]*)?"
)
_NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
_VALUE = rf"(?P<value>{_NUM}(?:\s*(?:[-~–—]|±)\s*{_NUM})?)"
_OP = r"(?P<op>[<>≤≥]=?)?"
_UNIT = rf"(?:\s*(?P<unit>{_UNIT_ALT})(?![A-Za-z0-9]))?"

# The original 53 extraction rules were migrated to v2 with optional HIS
# project-code lines (``label\n<code>\nvalue``); HBsAg also moves to v2 for
# its quantitative/qualitative split.  Other 360ID-aligned rules keep v1.
V2_RULE_IDS = frozenset({
    "cln.age", "cln.sex", "cln.sbp", "cln.dbp", "cln.diagnosis", "pth.dx",
    "pth.histology", "cln.hypertension", "cln.diabetes",
    "cln.family_history.pos", "cln.family_history.neg", "cln.smoking.never",
    "cln.smoking.former", "cln.smoking.current", "lab.alt", "lab.ast",
    "lab.alb", "lab.tbil", "lab.dbil", "lab.tp", "lab.alp", "lab.ggt",
    "lab.wbc", "lab.rbc", "lab.hgb", "lab.hct", "lab.plt",
    "lab.neutrophil", "lab.lymphocyte", "lab.crp", "lab.urea", "lab.bun",
    "lab.creatinine", "lab.ua", "lab.glucose", "lab.hba1c", "lab.tc",
    "lab.tg", "lab.ldl_c", "lab.hdl_c", "lab.afp", "lab.cea", "lab.ca125",
    "lab.ca153", "lab.ca199", "lab.ca724", "lab.he4", "lab.pt", "lab.aptt",
    "lab.inr", "lab.fibrinogen", "lab.ddimer", "lab.egfr", "lab.hbsag",
})


def _labels(labels: list[str]) -> str:
    """Label-anchored alternation with ASCII / CJK boundaries."""
    parts = []
    # Deterministic order: longest first, then lexicographic.  A plain
    # sorted(set(...)) is not stable across processes for equal-length labels,
    # which made pattern text differ between seed runs.
    for label in sorted(set(labels), key=lambda x: (-len(x), x)):
        esc = _re_escape(label)
        if label and (label[-1].isascii() and label[-1].isalnum()):
            esc += r"(?![A-Za-z0-9])"
        else:
            esc += r"(?![A-Za-z\u4e00-\u9fff])"
        parts.append(esc)
    return r"(?<![A-Za-z0-9\u4e00-\u9fff])(?:" + "|".join(parts) + ")"


def _re_escape(text: str) -> str:
    return re.escape(text)


def _term_pattern(term: str) -> str:
    """Boundary only on ASCII-alnum ends; CJK terms stay substring-safe."""
    esc = _re_escape(term)
    if term and term[0].isascii() and term[0].isalnum():
        esc = r"(?<![A-Za-z0-9])" + esc
    if term and term[-1].isascii() and term[-1].isalnum():
        esc += r"(?![A-Za-z0-9])"
    return esc


def _flag_value(terms: list[str]) -> str:
    ordered = sorted(set(terms), key=lambda x: (-len(x), x))
    return r"(?P<value>" + "|".join(_term_pattern(t) for t in ordered) + r")"


def _num_pattern(
    labels: list[str], unit_alt: str | None = None, skip_code: bool = False
) -> str:
    unit = rf"(?:\s*(?P<unit>{unit_alt or _UNIT_ALT})(?![A-Za-z0-9]))?"
    code = _CODE_LINE if skip_code else ""
    return _labels(labels) + r"\s*[：:]?\s*" + code + _OP + r"\s*" + _VALUE + r"\s*" + unit


def _rule(
    rule_id: str,
    canonical_id: str,
    field_kind: str,
    pattern: str,
    *,
    flags: str = "i",
    priority: int = 100,
    match_mode: str = "first",
    unit_default: str | None = None,
    require_unit: int = 0,
    enum_id: str | None = None,
    allow_range: int = 0,
    label_value: str | None = None,
    context_guard: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    return {
        "rule_id": rule_id,
        "version": 2 if rule_id in V2_RULE_IDS else 1,
        "canonical_id": canonical_id,
        "field_kind": field_kind,
        "priority": priority,
        "match_mode": match_mode,
        "pattern": pattern,
        "flags": flags,
        "unit_default": unit_default,
        "require_unit": require_unit,
        "enum_id": enum_id,
        "allow_range": allow_range,
        "label_value": label_value,
        "context_guard": context_guard,
        "review_when": None,
        "status": "active",
        "source": SOURCE,
        "notes": notes,
        "updated_at": UPDATED_AT,
    }


def _num_rule(
    rule_id: str,
    canonical_id: str,
    labels: list[str],
    unit: str,
    *,
    require_unit: int = 0,
    unit_alt: str | None = None,
    skip_code: bool = False,
    notes: str | None = None,
) -> dict[str, Any]:
    return _rule(
        rule_id,
        canonical_id,
        "num",
        _num_pattern(labels, unit_alt, skip_code),
        unit_default=unit,
        require_unit=require_unit,
        notes=notes,
    )


def _fx(
    rule_id: str,
    fixture_no: int,
    polarity: str,
    text: str,
    *,
    expected_value: str | None = None,
    expected_unit: str | None = None,
    expect_hit: int | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    if expect_hit is None:
        expect_hit = 1 if polarity == "pos" else 0
    return {
        "rule_id": rule_id,
        "rule_version": 2 if rule_id in V2_RULE_IDS else 1,
        "fixture_no": fixture_no,
        "polarity": polarity,
        "text": text,
        "expected_value": expected_value,
        "expected_unit": expected_unit,
        "expect_hit": expect_hit,
        "note": note,
    }


# ---------------------------------------------------------------------------
# Rules
# ---------------------------------------------------------------------------

RULES: list[dict[str, Any]] = []

# --- demographics (standard v1 cln.age / cln.sex / cln.sbp / cln.dbp) -----
RULES.append(
    _rule(
        "cln.age",
        "cln.age",
        "num",
        (
            r"(?:(?:(?<![A-Za-z])(?:年龄|Age)\s*[：:]?\s*)|(?<=当前)\s*)"
            + _CODE_LINE
            + _OP
            + r"\s*"
            + rf"(?P<value>{_NUM})"
            + r"(?!\d|\.\d)(?:\s*岁|\s*years?)?"
        ),
        unit_default="years",
        notes="label 年龄/Age, or the 360ID layout 当前N岁",
    )
)
RULES.append(
    _rule(
        "cln.sex",
        "cln.sex",
        "enum",
        (
            r"(?:(?:性别\s*[：:]?\s*)|(?<=[\n;；。])\s*|(?<![\s\S]))"
            r"(?P<value>男|女|Male|Female|M|F)(?![A-Za-z0-9\u4e00-\u9fff])"
        ),
        enum_id="sex",
        notes="label 性别, or the bare 360ID line 男/女",
    )
)
RULES.append(
    _rule(
        "cln.sbp",
        "cln.sbp",
        "num",
        r"(?:血压|BP)\s*[：:]?\s*" + _CODE_LINE
        + r"(?P<value>\d{2,3})\s*/\s*\d{2,3}\s*(?P<unit>mmHg)?",
        unit_default="mmHg",
        notes="systolic of 血压 120/80 mmHg",
    )
)
RULES.append(
    _rule(
        "cln.dbp",
        "cln.dbp",
        "num",
        r"(?:血压|BP)\s*[：:]?\s*" + _CODE_LINE
        + r"\d{2,3}\s*/\s*(?P<value>\d{2,3})\s*(?P<unit>mmHg)?",
        unit_default="mmHg",
        notes="diastolic of 血压 120/80 mmHg",
    )
)

# --- clinical / pathology text -------------------------------------------
RULES.append(
    _rule(
        "cln.diagnosis",
        "cln.diagnosis",
        "text",
        (
            r"(?<![A-Za-z0-9\u4e00-\u9fff])(?:(?:出院|临床|入院|初步|最终)诊断|(?<!病理)诊断)"
            r"\s*(?:[：:]\s*|\n\s*)(?P<value>[^\n。]{1,200})"
        ),
        notes="does not match 病理诊断 (pth.dx owns that)",
    )
)
RULES.append(
    _rule(
        "pth.dx",
        "pth.dx",
        "text",
        (
            r"(?<![A-Za-z0-9\u4e00-\u9fff])病理诊断\s*"
            r"(?:[：:]\s*|\n\s*)(?P<value>[^\n。]{1,200})"
        ),
    )
)
RULES.append(
    _rule(
        "pth.histology",
        "pth.histology",
        "text",
        (
            r"(?<![A-Za-z0-9\u4e00-\u9fff])"
            r"(?:组织学类型|病理类型|组织学诊断|Histology)\s*"
            r"(?:[：:]\s*|\n\s*)(?P<value>[^\n。]{1,200})"
        ),
    )
)

# --- clinical text added for 360ID alignment -----------------------------
RULES.append(
    _rule(
        "cln.past_history",
        "cln.past_history",
        "text",
        (
            r"(?<![A-Za-z0-9\u4e00-\u9fff])既往史[ \t]*(?:[：:][ \t]*)?"
            r"(?P<value>[^\n。]{1,500})"
        ),
        notes="360ID history text; stop at line end or first sentence period",
    )
)
RULES.append(
    _rule(
        "cln.personal_history",
        "cln.personal_history",
        "text",
        (
            r"(?<![A-Za-z0-9\u4e00-\u9fff])个人史[ \t]*(?:[：:][ \t]*)?"
            r"(?P<value>[^\n。]{1,500})"
        ),
        notes="360ID person text; boundary avoids 疾病个人史 suffixes",
    )
)
RULES.append(
    _rule(
        "cln.blood_viscosity",
        "cln.blood_viscosity",
        "text",
        (
            r"(?<![A-Za-z0-9\u4e00-\u9fff])(?:血液流变学|全血粘度|血粘度)"
            r"[ \t]*(?:[：:][ \t]*)?(?P<value>[^\n。]{1,500})"
        ),
        notes="360ID XN text (legacy 血粘 tail)",
    )
)
RULES.append(
    _rule(
        "cln.fecal_routine",
        "cln.fecal_routine",
        "text",
        (
            r"(?<![A-Za-z0-9\u4e00-\u9fff])(?:粪便常规|大便常规|便常规|粪常规)"
            r"[ \t]*(?:[：:][ \t]*)?(?P<value>[^\n。]{1,500})"
        ),
        notes="360ID FAC text (legacy fecal routine)",
    )
)

# --- history flags -------------------------------------------------------
_NEG_Q = r"(?P<qualifier>否认|无|未见|未发现|未患|排除|不伴)?"
RULES.append(
    _rule(
        "cln.hypertension",
        "cln.hypertension",
        "enum",
        _NEG_Q + r"\s*(?P<value>原发性高血压|高血压病?|高血压)",
        enum_id="binary",
        label_value="Positive",
    )
)
RULES.append(
    _rule(
        "cln.diabetes",
        "cln.diabetes",
        "enum",
        _NEG_Q + r"\s*(?P<value>(?:[12]型)?糖尿病)",
        enum_id="binary",
        label_value="Positive",
    )
)
RULES.append(
    _rule(
        "cln.family_history.pos",
        "cln.family_history",
        "enum",
        r"(?P<value>(?:肿瘤|癌症|恶性肿瘤)家族史|家族史\s*[：:]?\s*阳性)",
        enum_id="binary",
        label_value="Positive",
        context_guard=r"(?:否认|无|未见|未发现|未患|排除|不伴|不伴)\s*$",
    )
)
RULES.append(
    _rule(
        "cln.family_history.neg",
        "cln.family_history",
        "enum",
        r"(?P<value>(?:否认|无|未见|未发现|未患)\s*(?:肿瘤|癌症|恶性肿瘤)?家族史)",
        enum_id="binary",
        label_value="Negative",
    )
)
RULES.append(
    _rule(
        "cln.smoking.never",
        "cln.smoking",
        "enum",
        r"(?P<value>不吸烟|从不吸烟|从未吸烟|无吸烟史|否认吸烟|Never)",
        enum_id="smoking",
        label_value="Never",
    )
)
RULES.append(
    _rule(
        "cln.smoking.former",
        "cln.smoking",
        "enum",
        r"(?P<value>已戒烟|戒烟|过去吸烟|Former)",
        enum_id="smoking",
        label_value="Former",
    )
)
RULES.append(
    _rule(
        "cln.smoking.current",
        "cln.smoking",
        "enum",
        r"(?P<value>吸烟|现吸烟|Current)",
        enum_id="smoking",
        label_value="Current",
        context_guard=r"(?:不|未|无|否认|从不|从未|已戒|戒|过去|既往)\s*$",
    )
)

# --- expanded 360ID comorbidity / outcome flags --------------------------
# One canonical_id per clinically distinct concept; legacy 360ID composite
# columns map to the union of the listed canonical fields (see HANDOFF).
ALIGNED_FLAGS: list[tuple[str, list[str]]] = [
    ("cln.critical_illness", ["危重"]),
    ("cln.resuscitation", ["抢救"]),
    ("cln.death", ["死亡"]),
    ("cln.auto_discharge", ["自动出院"]),
    ("cln.copd", ["AECOPD", "COPD", "慢性阻塞性肺病", "慢性阻塞性肺疾病"]),
    ("cln.respiratory_failure", ["呼吸衰竭", "呼衰"]),
    ("cln.pulmonary_hypertension", ["肺动脉高压"]),
    ("cln.atherosclerosis", ["动脉粥样硬化"]),
    ("cln.ckd", ["CKD", "慢性肾病", "慢性肾脏病"]),
    ("cln.renal_failure", ["肾功能不全", "肾衰竭"]),
    ("cln.hepatorenal_syndrome", ["肝肾综合征"]),
    ("cln.splenomegaly", ["脾大", "脾肿大", "脾亢", "脾功能亢进"]),
    ("cln.splenic_infarction", ["脾梗死"]),
    ("cln.post_splenectomy", ["脾切", "脾术后", "脾缺失"]),
    ("cln.hepatic_encephalopathy", ["肝性脑病", "肝脑", "代谢性脑病"]),
    ("cln.cognitive_impairment", ["认知功能障碍"]),
    ("cln.anxiety", ["焦虑症", "焦虑障碍", "焦虑状态"]),
    ("cln.epilepsy", ["癫痫"]),
    ("cln.parkinson", ["帕金森"]),
    ("cln.schizophrenia", ["精神分裂症"]),
    ("cln.gi_bleeding", ["上消化道出血", "静脉曲张破裂出血", "消化道出血"]),
    ("cln.ascites", ["腹水", "腹腔积液"]),
    ("cln.hyperlipidemia", ["高脂血症", "高血脂", "血脂异常"]),
    ("cln.cirrhosis", ["肝硬化"]),
    ("cln.intestinal_polyp", ["息肉"]),
    ("cln.intestinal_obstruction", ["肠梗阻"]),
    ("cln.colorectal_cancer", ["结肠癌", "结肠MT", "直肠癌", "直肠MT", "结直肠癌"]),
    ("cln.malignancy", ["腺癌", "MT"]),
    ("cln.cholecystitis", ["胆囊炎"]),
    ("cln.cholangitis", ["胆管炎"]),
    ("cln.anemia", ["贫血"]),
    ("cln.appendicitis", ["阑尾炎"]),
    ("cln.ulcer", ["溃疡"]),
    ("cln.urinary_infection", ["泌尿系感染", "尿路感染", "泌尿道感染", "肾盂肾炎"]),
]

_ALIGNED_FLAG_PATTERNS = {
    # 病案首页 templates contain "死亡患者尸检" / "4.死亡 5.其他" on
    # every admission; "抢救：\n次\n成功：\n次" is likewise a blank field.
    "cln.death": r"(?P<value>死亡(?!\s*(?:患者尸检|\d+\.其他|\d+\.)))",
    "cln.resuscitation": r"(?P<value>抢救(?!\s*[：:]\s*次))",
}

for _rid, _terms in ALIGNED_FLAGS:
    RULES.append(
        _rule(
            _rid,
            _rid,
            "enum",
            _NEG_Q + r"\s*" + _ALIGNED_FLAG_PATTERNS.get(_rid, _flag_value(_terms)),
            enum_id="binary",
            label_value="Positive",
            notes="360ID-aligned comorbidity / outcome flag",
        )
    )

# --- labs / tumour markers ------------------------------------------------
LAB_RULES: list[tuple[str, str, list[str], str]] = [
    ("lab.alt", "lab.alt", ["谷丙转氨酶", "丙氨酸氨基转移酶", "ALT"], "U/L"),
    ("lab.ast", "lab.ast", ["谷草转氨酶", "天门冬氨酸氨基转移酶", "AST"], "U/L"),
    ("lab.alb", "lab.alb", ["白蛋白", "清蛋白", "ALB", "Albumin"], "g/L"),
    ("lab.tbil", "lab.tbil", ["总胆红素", "TBIL", "T-BIL"], "umol/L"),
    ("lab.dbil", "lab.dbil", ["直接胆红素", "DBIL", "D-BIL"], "umol/L"),
    ("lab.tp", "lab.tp", ["总蛋白", "TP", "Total protein"], "g/L"),
    ("lab.alp", "lab.alp", ["碱性磷酸酶", "ALP"], "U/L"),
    ("lab.ggt", "lab.ggt", ["谷氨酰转移酶", "γ-谷氨酰转移酶", "γ-谷氨酰基转移酶", "GGT"], "U/L"),
    ("lab.wbc", "lab.wbc", ["白细胞", "白细胞计数", "WBC"], "10^9/L"),
    ("lab.rbc", "lab.rbc", ["红细胞", "红细胞计数", "RBC"], "10^12/L"),
    ("lab.hgb", "lab.hgb", ["血红蛋白", "血红蛋白浓度", "Hb", "HGB", "HB"], "g/L"),
    ("lab.hct", "lab.hct", ["红细胞压积", "红细胞比容", "血细胞比容", "HCT"], "L/L"),
    ("lab.plt", "lab.plt", ["血小板", "血小板计数", "PLT"], "10^9/L"),
    ("lab.neutrophil", "lab.neutrophil", ["中性粒细胞", "中性粒细胞计数", "NEUT"], "10^9/L"),
    ("lab.lymphocyte", "lab.lymphocyte", ["淋巴细胞", "淋巴细胞计数", "LYMPH"], "10^9/L"),
    ("lab.crp", "lab.crp", ["C反应蛋白", "C-反应蛋白", "CRP"], "mg/L"),
    ("lab.urea", "lab.urea", ["尿素", "UREA", "URE"], "mmol/L"),
    ("lab.bun", "lab.bun", ["尿素氮", "BUN"], "mmol/L"),
    ("lab.creatinine", "lab.creatinine", ["肌酐", "血清肌酐", "Cr", "CREA", "Creatinine"], "umol/L"),
    ("lab.ua", "lab.ua", ["尿酸", "UA", "Uric acid"], "umol/L"),
    ("lab.glucose", "lab.glucose", ["血糖", "葡萄糖", "Glu", "GLU", "Glucose", "空腹血糖"], "mmol/L"),
    ("lab.hba1c", "lab.hba1c", ["糖化血红蛋白", "HbA1c"], "%"),
    ("lab.tc", "lab.tc", ["总胆固醇", "TC", "CHOL", "Cholesterol"], "mmol/L"),
    ("lab.tg", "lab.tg", ["甘油三酯", "TG", "Triglyceride"], "mmol/L"),
    ("lab.ldl_c", "lab.ldl_c", ["低密度脂蛋白胆固醇", "低密度脂蛋白", "LDL-C", "LDLC", "LDL"], "mmol/L"),
    ("lab.hdl_c", "lab.hdl_c", ["高密度脂蛋白胆固醇", "高密度脂蛋白", "HDL-C", "HDLC", "HDL"], "mmol/L"),
    ("lab.afp", "lab.afp", ["甲胎蛋白", "AFP"], "ng/mL"),
    ("lab.cea", "lab.cea", ["癌胚抗原", "CEA"], "ng/mL"),
    ("lab.ca125", "lab.ca125", ["糖类抗原125", "糖链抗原125", "CA125", "CA-125"], "U/mL"),
    ("lab.ca153", "lab.ca153", ["糖类抗原153", "糖链抗原153", "CA153", "CA-153"], "U/mL"),
    ("lab.ca199", "lab.ca199", ["糖类抗原199", "糖链抗原199", "CA199", "CA19-9"], "U/mL"),
    ("lab.ca724", "lab.ca724", ["糖类抗原724", "糖链抗原724", "CA724"], "U/mL"),
    ("lab.he4", "lab.he4", ["人附睾蛋白4", "HE4"], "pmol/L"),
    ("lab.pt", "lab.pt", ["凝血酶原时间", "PT"], "s"),
    ("lab.aptt", "lab.aptt", ["活化部分凝血活酶时间", "APTT"], "s"),
    ("lab.inr", "lab.inr", ["国际标准化比值", "INR"], "ratio"),
    ("lab.fibrinogen", "lab.fibrinogen", ["纤维蛋白原", "FIB", "Fibrinogen"], "g/L"),
    ("lab.ddimer", "lab.ddimer", ["D-二聚体", "D二聚体", "D-Dimer", "DD"], "mg/L FEU"),
    ("lab.ammonia", "lab.ammonia", ["血氨", "血浆氨", "氨"], "umol/L"),
    ("lab.tba", "lab.tba", ["总胆汁酸", "TBA"], "umol/L"),
    ("lab.lactate", "lab.lactate", ["乳酸", "LAC"], "mmol/L"),
    ("lab.insulin", "lab.insulin", ["血清胰岛素", "胰岛素", "INS"], "pmol/L"),
    ("lab.ferritin", "lab.ferritin", ["铁蛋白", "血清铁蛋白", "FERRITIN"], "ng/mL"),
    ("lab.po2", "lab.po2", ["血氧分压", "动脉血氧分压", "PaO2", "PO2"], "kPa"),
    ("lab.pco2", "lab.pco2", ["二氧化碳分压", "动脉血二氧化碳分压", "PaCO2", "PCO2"], "kPa"),
]

for _rid, _cid, _labs, _unit in LAB_RULES:
    RULES.append(
        _num_rule(
            _rid,
            _cid,
            _labs,
            _unit,
            require_unit=1 if _cid == "lab.ddimer" else 0,
            unit_alt=_UNIT_ALT_WITH_KPA if _cid in {"lab.po2", "lab.pco2"} else None,
            skip_code=True,
            notes="D-dimer requires an explicit unit because FEU/DDU is assay-dependent"
            if _cid == "lab.ddimer"
            else None,
        )
    )

# eGFR must not be confused with the pathology marker EGFR.
RULES.append(
    _rule(
        "lab.egfr",
        "lab.egfr",
        "num",
        (
            r"(?<![A-Za-z0-9\u4e00-\u9fff])(?:估算肾小球滤过率|(?-i:eGFR|egfr))"
            r"(?![A-Za-z0-9])\s*[：:]?\s*"
            + _CODE_LINE
            + _OP
            + r"\s*"
            + _VALUE
            + r"\s*"
            + _UNIT
        ),
        unit_default="mL/min/1.73m2",
        notes="only eGFR/egfr (kidney) or the Chinese label; EGFR is not auto-filled",
    )
)

# HBsAg is both a quantitative assay and a qualitative positive/negative call.
# A quantitative value requires a quantitative unit; the qualitative rule owns
# reports that only state positive/negative.
_HBSAG_LABEL = (
    r"(?<![A-Za-z0-9\u4e00-\u9fff])(?:"
    r"乙肝表面抗原(?![A-Za-z\u4e00-\u9fff])|HBsAg(?![A-Za-z0-9]))"
)
RULES.append(
    _rule(
        "lab.hbsag",
        "lab.hbsag",
        "num",
        (
            _HBSAG_LABEL
            + r"\s*[：:]?\s*"
            + _CODE_LINE
            + _OP
            + r"\s*"
            + _VALUE
            + r"(?:\s*(?P<qualifier>[（(]\s*[+-]\s*[）)]|[+-]))?\s*"
            + r"(?:\s*(?P<unit>"
            + _HBSAG_UNIT_ALT
            + r")(?![A-Za-z0-9]))?"
        ),
        unit_default="IU/mL",
        require_unit=1,
        notes=(
            "quantitative HBsAg requires a quantitative unit; COI / S/CO are "
            "reviewed via unit_conversion; qualitative text is lab.hbsag.qual"
        ),
    )
)
RULES.append(
    _rule(
        "lab.hbsag.qual",
        "lab.hbsag",
        "enum",
        (
            _HBSAG_LABEL
            + r"\s*[：:]?\s*[（(]?\s*"
            + r"(?P<value>阳性|阴性|Positive|Negative|[+-])"
            + r"\s*[）)]?"
        ),
        enum_id="binary",
        notes="qualitative HBsAg positive/negative; numeric values are lab.hbsag",
    )
)


# ---------------------------------------------------------------------------
# Fixtures (at least one positive and one negative per active rule)
# ---------------------------------------------------------------------------

FIXTURES: list[dict[str, Any]] = []


def _add(rule_id: str, entries: list[dict[str, Any]]) -> None:
    for idx, entry in enumerate(entries, 1):
        entry.setdefault("fixture_no", idx)
        entry.setdefault("rule_version", 1)
        entry.setdefault("rule_id", rule_id)
        FIXTURES.append(entry)


# demographics
_add("cln.age", [
    _fx("cln.age", 1, "pos", "年龄：56岁", expected_value="56", expected_unit="years"),
    _fx("cln.age", 2, "pos", "当前56岁", expected_value="56", expected_unit="years",
        note="360ID layout"),
    _fx("cln.age", 3, "neg", "体温 36.5 ℃"),
])
_add("cln.sex", [
    _fx("cln.sex", 1, "pos", "性别：女", expected_value="Female"),
    _fx("cln.sex", 2, "pos", "男\n当前56岁", expected_value="Male",
        note="360ID layout"),
    _fx("cln.sex", 3, "neg", "患者神志清楚"),
])
_add("cln.sbp", [
    _fx("cln.sbp", 1, "pos", "血压 120/80 mmHg", expected_value="120", expected_unit="mmHg"),
    _fx("cln.sbp", 2, "neg", "心率 80 次/分"),
])
_add("cln.dbp", [
    _fx("cln.dbp", 1, "pos", "血压 120/80 mmHg", expected_value="80", expected_unit="mmHg"),
    _fx("cln.dbp", 2, "neg", "心率 80 次/分"),
])

# text
_add("cln.diagnosis", [
    _fx("cln.diagnosis", 1, "pos", "出院诊断：结肠癌", expected_value="结肠癌"),
    _fx("cln.diagnosis", 2, "neg", "病理诊断：腺癌",
        note="pth.dx owns 病理诊断; cln.diagnosis must not match it"),
])
_add("pth.dx", [
    _fx("pth.dx", 1, "pos", "病理诊断：腺癌", expected_value="腺癌"),
    _fx("pth.dx", 2, "neg", "出院诊断：结肠癌"),
])
_add("pth.histology", [
    _fx("pth.histology", 1, "pos", "组织学类型：腺癌", expected_value="腺癌"),
    _fx("pth.histology", 2, "neg", "病理诊断：腺癌"),
])

# history flags
_add("cln.hypertension", [
    _fx("cln.hypertension", 1, "pos", "高血压病史10年", expected_value="Positive"),
    _fx("cln.hypertension", 2, "pos", "否认高血压", expected_value="Negative",
        note="negation qualifier -> Negative"),
    _fx("cln.hypertension", 3, "neg", "患者一般情况良好"),
])
_add("cln.diabetes", [
    _fx("cln.diabetes", 1, "pos", "2型糖尿病", expected_value="Positive"),
    _fx("cln.diabetes", 2, "pos", "否认糖尿病", expected_value="Negative"),
    _fx("cln.diabetes", 3, "neg", "患者一般情况良好"),
])
_add("cln.family_history.pos", [
    _fx("cln.family_history.pos", 1, "pos", "肿瘤家族史阳性", expected_value="Positive"),
    _fx("cln.family_history.pos", 2, "neg", "患者一般情况良好"),
])
_add("cln.family_history.neg", [
    _fx("cln.family_history.neg", 1, "pos", "否认肿瘤家族史", expected_value="Negative"),
    _fx("cln.family_history.neg", 2, "neg", "患者一般情况良好"),
])
_add("cln.smoking.never", [
    _fx("cln.smoking.never", 1, "pos", "不吸烟", expected_value="Never"),
    _fx("cln.smoking.never", 2, "neg", "吸烟20年"),
])
_add("cln.smoking.former", [
    _fx("cln.smoking.former", 1, "pos", "已戒烟5年", expected_value="Former"),
    _fx("cln.smoking.former", 2, "neg", "不吸烟"),
])
_add("cln.smoking.current", [
    _fx("cln.smoking.current", 1, "pos", "吸烟20年", expected_value="Current"),
    _fx("cln.smoking.current", 2, "neg", "不吸烟",
        note="context guard must suppress the 吸烟 inside 不吸烟"),
])

# labs: (rule_id, positive text, expected value, expected unit, negative text)
_LAB_FIXTURES = [
    ("lab.alt", "丙氨酸氨基转移酶 45 U/L", "45", "U/L", "参考范围 9-50 U/L"),
    ("lab.ast", "天门冬氨酸氨基转移酶 32 U/L", "32", "U/L", "ALT 45 U/L"),
    ("lab.dbil", "直接胆红素 5.6 umol/L", "5.6", "umol/L", "总胆红素 20.5 umol/L"),
    ("lab.tp", "总蛋白 70 g/L", "70", "g/L", "白蛋白 42 g/L"),
    ("lab.alp", "碱性磷酸酶 80 U/L", "80", "U/L", "ALT 45 U/L"),
    ("lab.ggt", "谷氨酰转移酶 50 U/L", "50", "U/L", "碱性磷酸酶 80 U/L"),
    ("lab.rbc", "红细胞 4.5 10^12/L", "4.5", "10^12/L", "白细胞 6.5 10^9/L"),
    ("lab.hct", "红细胞压积 0.42 L/L", "0.42", "L/L", "血红蛋白 125 g/L"),
    ("lab.neutrophil", "中性粒细胞 4.2 10^9/L", "4.2", "10^9/L", "淋巴细胞 1.5 10^9/L"),
    ("lab.lymphocyte", "淋巴细胞 1.5 10^9/L", "1.5", "10^9/L", "中性粒细胞 4.2 10^9/L"),
    ("lab.crp", "C反应蛋白 12.5 mg/L", "12.5", "mg/L", "ALT 45 U/L"),
    ("lab.urea", "尿素 5.2 mmol/L", "5.2", "mmol/L", "尿素氮 5.2 mmol/L"),
    ("lab.bun", "尿素氮 5.2 mmol/L", "5.2", "mmol/L", "尿素 5.2 mmol/L"),
    ("lab.glucose", "血糖 5.6 mmol/L", "5.6", "mmol/L", "糖化血红蛋白 6.5 %"),
    ("lab.hba1c", "糖化血红蛋白 6.5 %", "6.5", "%", "血糖 5.6 mmol/L"),
    ("lab.tc", "总胆固醇 4.5 mmol/L", "4.5", "mmol/L", "甘油三酯 1.5 mmol/L"),
    ("lab.tg", "甘油三酯 1.5 mmol/L", "1.5", "mmol/L", "总胆固醇 4.5 mmol/L"),
    ("lab.ldl_c", "低密度脂蛋白胆固醇 2.6 mmol/L", "2.6", "mmol/L", "高密度脂蛋白胆固醇 1.2 mmol/L"),
    ("lab.hdl_c", "高密度脂蛋白胆固醇 1.2 mmol/L", "1.2", "mmol/L", "低密度脂蛋白胆固醇 2.6 mmol/L"),
    ("lab.afp", "甲胎蛋白 3.5 ng/mL", "3.5", "ng/mL", "CEA 2.0 ng/mL"),
    ("lab.cea", "癌胚抗原 2.0 ng/mL", "2.0", "ng/mL", "AFP 3.5 ng/mL"),
    ("lab.ca125", "糖类抗原125 15.0 U/mL", "15.0", "U/mL", "CA199 20 U/mL"),
    ("lab.ca153", "糖类抗原153 12.0 U/mL", "12.0", "U/mL", "CA125 15.0 U/mL"),
    ("lab.ca199", "糖类抗原199 20.0 U/mL", "20.0", "U/mL", "CA125 15.0 U/mL"),
    ("lab.ca724", "糖类抗原724 5.0 U/mL", "5.0", "U/mL", "CA199 20.0 U/mL"),
    ("lab.he4", "人附睾蛋白4 50.0 pmol/L", "50.0", "pmol/L", "AFP 3.5 ng/mL"),
    ("lab.pt", "凝血酶原时间 12.0 s", "12.0", "s", "APTT 28 s"),
    ("lab.aptt", "活化部分凝血活酶时间 28.0 s", "28.0", "s", "PT 12.0 s"),
    ("lab.inr", "国际标准化比值 1.05", "1.05", "ratio", "凝血酶原时间 12.0 s"),
    ("lab.fibrinogen", "纤维蛋白原 3.0 g/L", "3.0", "g/L", "PT 12.0 s"),
    ("lab.ddimer", "D-二聚体 0.5 mg/L FEU", "0.5", "mg/L FEU", "纤维蛋白原 3.0 g/L"),
]

for _rid, _pos, _val, _unit, _neg in _LAB_FIXTURES:
    _add(_rid, [
        _fx(_rid, 1, "pos", _pos, expected_value=_val, expected_unit=_unit),
        _fx(_rid, 2, "neg", _neg),
    ])

_add("lab.egfr", [
    _fx("lab.egfr", 1, "pos", "eGFR 85.5 mL/min/1.73m2", expected_value="85.5",
        expected_unit="mL/min/1.73m2"),
    _fx("lab.egfr", 2, "neg", "EGFR 阳性",
        note="pathology EGFR must not be auto-filled as renal eGFR"),
])

# Unit-conversion fixtures (same rule, additional positive examples).
_add("lab.alb", [
    _fx("lab.alb", 1, "pos", "白蛋白 42 g/L", expected_value="42", expected_unit="g/L"),
    _fx("lab.alb", 2, "pos", "白蛋白 4.2 g/dL", expected_value="42", expected_unit="g/L",
        note="g/dL -> g/L factor 10"),
    _fx("lab.alb", 3, "neg", "参考范围 40-55 g/L"),
])
_add("lab.tbil", [
    _fx("lab.tbil", 1, "pos", "总胆红素 20.5 umol/L", expected_value="20.5", expected_unit="umol/L"),
    _fx("lab.tbil", 2, "pos", "总胆红素 1.2 mg/dL", expected_value="20.5", expected_unit="umol/L",
        note="mg/dL -> umol/L factor 17.1"),
    _fx("lab.tbil", 3, "neg", "直接胆红素 5.6 umol/L"),
])
_add("lab.creatinine", [
    _fx("lab.creatinine", 1, "pos", "肌酐 80 umol/L", expected_value="80", expected_unit="umol/L"),
    _fx("lab.creatinine", 2, "pos", "肌酐 1.2 mg/dL", expected_value="106.1", expected_unit="umol/L",
        note="mg/dL -> umol/L factor 88.4"),
    _fx("lab.creatinine", 3, "neg", "CRP 12.5 mg/L"),
])
_add("lab.ua", [
    _fx("lab.ua", 1, "pos", "尿酸 350 umol/L", expected_value="350", expected_unit="umol/L"),
    _fx("lab.ua", 2, "pos", "尿酸 6.0 mg/dL", expected_value="356.9", expected_unit="umol/L",
        note="mg/dL -> umol/L factor 59.48"),
    _fx("lab.ua", 3, "neg", "尿素 5.2 mmol/L"),
])
_add("lab.wbc", [
    _fx("lab.wbc", 1, "pos", "白细胞 6.5 10^9/L", expected_value="6.5", expected_unit="10^9/L"),
    _fx("lab.wbc", 2, "pos", "白细胞 6500 /uL", expected_value="6.5", expected_unit="10^9/L",
        note="/uL -> 10^9/L factor 0.001"),
    _fx("lab.wbc", 3, "neg", "红细胞 4.5 10^12/L"),
])
_add("lab.plt", [
    _fx("lab.plt", 1, "pos", "血小板 150 10^9/L", expected_value="150", expected_unit="10^9/L"),
    _fx("lab.plt", 2, "pos", "血小板 150000 /uL", expected_value="150", expected_unit="10^9/L",
        note="/uL -> 10^9/L factor 0.001"),
    _fx("lab.plt", 3, "neg", "白细胞 6.5 10^9/L"),
])
_add("lab.hgb", [
    _fx("lab.hgb", 1, "pos", "血红蛋白 125 g/L", expected_value="125", expected_unit="g/L"),
    _fx("lab.hgb", 2, "pos", "血红蛋白 12.5 g/dL", expected_value="125", expected_unit="g/L",
        note="g/dL -> g/L factor 10"),
    _fx("lab.hgb", 3, "neg", "HbA1c 6.5 %"),
])

# --- 360ID alignment: text, flags, and missing analytes -------------------
_add("cln.past_history", [
    _fx("cln.past_history", 1, "pos", "既往史：否认肝炎史。", expected_value="否认肝炎史"),
    _fx("cln.past_history", 2, "neg", "个人史：吸烟20年。"),
])
_add("cln.personal_history", [
    _fx("cln.personal_history", 1, "pos", "个人史：吸烟20年。", expected_value="吸烟20年"),
    _fx("cln.personal_history", 2, "neg", "直肠恶性肿瘤个人史：吸烟20年",
        note="disease-history suffix must not match"),
])
_add("cln.blood_viscosity", [
    _fx("cln.blood_viscosity", 1, "pos", "血粘度：全血低切 8.34，高切 4.23",
        expected_value="全血低切 8.34,高切 4.23"),
    _fx("cln.blood_viscosity", 2, "neg", "血常规：正常"),
])
_add("cln.fecal_routine", [
    _fx("cln.fecal_routine", 1, "pos", "便常规：隐血试验阴性", expected_value="隐血试验阴性"),
    _fx("cln.fecal_routine", 2, "neg", "血常规：正常"),
])

for _rid, _terms in ALIGNED_FLAGS:
    _add(_rid, [
        _fx(_rid, 1, "pos", _terms[0], expected_value="Positive"),
        _fx(_rid, 2, "neg", "患者一般情况良好"),
    ])

_add("lab.ammonia", [
    _fx("lab.ammonia", 1, "pos", "血氨 45 umol/L", expected_value="45", expected_unit="umol/L"),
    _fx("lab.ammonia", 2, "neg", "ALT 45 U/L"),
])
_add("lab.tba", [
    _fx("lab.tba", 1, "pos", "总胆汁酸 4.7 umol/L", expected_value="4.7", expected_unit="umol/L"),
    _fx("lab.tba", 2, "neg", "总胆红素 20.5 umol/L"),
])
_add("lab.lactate", [
    _fx("lab.lactate", 1, "pos", "乳酸 2.1 mmol/L", expected_value="2.1", expected_unit="mmol/L"),
    _fx("lab.lactate", 2, "neg", "乳酸脱氢酶 200 U/L"),
])
_add("lab.insulin", [
    _fx("lab.insulin", 1, "pos", "血清胰岛素 12.3 pmol/L", expected_value="12.3",
        expected_unit="pmol/L"),
    _fx("lab.insulin", 2, "neg", "门冬胰岛素30 降血糖"),
    _fx("lab.insulin", 3, "pos", "血清胰岛素 12.3 mIU/L", expected_value="12.3",
        note="mIU/L -> pmol/L is assay/kit dependent; staged for review"),
])
_add("lab.ferritin", [
    _fx("lab.ferritin", 1, "pos", "铁蛋白 31.4 ng/mL", expected_value="31.4", expected_unit="ng/mL"),
    _fx("lab.ferritin", 2, "neg", "转铁蛋白 2.0 g/L"),
])
_add("lab.hbsag", [
    _fx("lab.hbsag", 1, "pos", "乙肝表面抗原 0.02 IU/mL", expected_value="0.02",
        expected_unit="IU/mL"),
    _fx("lab.hbsag", 2, "pos", "乙肝表面抗原0.021(-) IU/ml", expected_value="0.02",
        expected_unit="IU/mL", note="real HIS layout: value + (-) + IU/ml"),
    _fx("lab.hbsag", 3, "pos", "乙肝表面抗原53.66 IU/ml+", expected_value="53.66",
        expected_unit="IU/mL", note="real HIS layout: value + IU/ml + plus flag"),
    _fx("lab.hbsag", 4, "pos", "乙肝表面抗原 10 S/CO", expected_value="10",
        note="S/CO -> IU/mL blocked; review"),
    _fx("lab.hbsag", 5, "neg", "乙肝表面抗体 100 mIU/mL"),
])
_add("lab.hbsag.qual", [
    _fx("lab.hbsag.qual", 1, "pos", "乙肝表面抗原 阴性", expected_value="Negative"),
    _fx("lab.hbsag.qual", 2, "pos", "HBsAg(-)", expected_value="Negative"),
    _fx("lab.hbsag.qual", 3, "pos", "乙肝表面抗原 阳性", expected_value="Positive"),
    _fx("lab.hbsag.qual", 4, "neg", "乙肝表面抗原 0.02 IU/mL"),
])
_add("lab.po2", [
    _fx("lab.po2", 1, "pos", "血氧分压 16.4 kPa", expected_value="16.4", expected_unit="kPa"),
    _fx("lab.po2", 2, "neg", "血氧饱和度 98 %"),
    _fx("lab.po2", 3, "pos", "血氧分压 120 mmHg", expected_value="16.0", expected_unit="kPa",
        note="mmHg -> kPa exact SI conversion"),
])
_add("lab.pco2", [
    _fx("lab.pco2", 1, "pos", "二氧化碳分压 4.75 kPa", expected_value="4.75",
        expected_unit="kPa"),
    _fx("lab.pco2", 2, "neg", "血氧分压 16.4 kPa"),
    _fx("lab.pco2", 3, "pos", "二氧化碳分压 35.6 mmHg", expected_value="4.75",
        expected_unit="kPa", note="mmHg -> kPa exact SI conversion"),
])

# Template fields from the admission front sheet: these phrases are blank
# fields / option lists, never patient findings.
for _rid, _fixtures in {
    "cln.death": ["死亡患者尸检", "4.死亡 5.其他"],
    "cln.resuscitation": ["抢救：\n次", "抢救：次"],
}.items():
    for _offset, _text in enumerate(_fixtures, 3):
        FIXTURES.append(_fx(_rid, _offset, "neg", _text,
                            note="admission template option must not be a hit"))


def _add_code_line_fixtures() -> None:
    """Old numeric rules get a positive fixture in the HIS label/code/value layout."""
    def next_no(rule_id: str) -> int:
        return 1 + max(
            (int(f["fixture_no"]) for f in FIXTURES if f["rule_id"] == rule_id),
            default=0,
        )

    for _rid, _cid, _labels, _unit in LAB_RULES:
        if _rid not in V2_RULE_IDS:
            continue
        positives = [
            f for f in FIXTURES
            if f["rule_id"] == _rid and f["polarity"] == "pos"
        ]
        if not positives:
            continue
        first = positives[0]
        value = str(first.get("expected_value") or "")
        unit = str(first.get("expected_unit") or _unit or "")
        text = f"{_labels[0]}\nAUTO1476\n{value} {unit}".strip()
        FIXTURES.append(
            _fx(
                _rid,
                next_no(_rid),
                "pos",
                text,
                expected_value=value,
                expected_unit=_unit,
                note="HIS label/code/value layout",
            )
        )
    for _rid, _text, _value, _unit in (
        ("cln.age", "年龄\nAUTO1476\n56岁", "56", "years"),
        ("cln.sbp", "血压\nAUTO1476\n120/80 mmHg", "120", "mmHg"),
        ("cln.dbp", "血压\nAUTO1476\n120/80 mmHg", "80", "mmHg"),
        ("lab.egfr", "eGFR\nAUTO1476\n85.5 mL/min/1.73m2", "85.5",
         "mL/min/1.73m2"),
    ):
        FIXTURES.append(
            _fx(
                _rid,
                next_no(_rid),
                "pos",
                _text,
                expected_value=_value,
                expected_unit=_unit,
                note="HIS label/code/value layout",
            )
        )


_add_code_line_fixtures()


def duplicate_rule_ids() -> list[str]:
    seen: set[str] = set()
    dups: list[str] = []
    for rule in RULES:
        rid = rule["rule_id"]
        if rid in seen:
            dups.append(rid)
        seen.add(rid)
    return sorted(set(dups))


def duplicate_fixture_keys() -> list[tuple[str, int, int]]:
    seen: set[tuple[str, int, int]] = set()
    dups: list[tuple[str, int, int]] = []
    for fx in FIXTURES:
        key = (fx["rule_id"], int(fx["rule_version"]), int(fx["fixture_no"]))
        if key in seen:
            dups.append(key)
        seen.add(key)
    return dups
