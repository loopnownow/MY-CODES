#!/usr/bin/env python3
"""extract_patient_data.py - 患者信息与检验指标提取（模板）

功能：从 .txt 文件提取患者基本信息、诊断/病理/病史、共病标志与检验指标。
规则：标签锚定 + 边界 + 单位捕获 + Missing 处理；不是完整 staging 流水线。
依赖：仅标准库。
用法：修改配置后运行。
"""

import csv
import os
import re
import unicodedata
from pathlib import Path

# ==================== 配置区（软编码，置顶） ====================
# 2026-11 t1823u: 公开仓不留本机盘符；env 可覆盖，默认相对当前工作目录。
TXT_DIR = os.environ.get("CLN_TXT_DIR", "data/cln/txt")  # 源目录（含 .txt 文件）
OUTPUT_CSV = os.environ.get("CLN_PATIENT_OUTPUT", "out/patient_data.csv")  # 输出 CSV
ALLOW_CENSORED = False  # < / > / ≤ / ≥ 默认不写成数值；需要时显式打开
# ================================================================

MISSING = "Missing"

# 上标先归一，再 NFKC；µ/μ 统一成 u，空白收成单空格。
_SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻", "0123456789+-")
_MISSING_RE = (
    r"未查|未做|未测|未检|未报告|未报|未提供|未检验|"
    r"not\s+reported|not\s+done|N/?A|暂无|—|－"
)
_UNIT_TOKENS = [
    "×10^9/L", "10^9/L", "10^12/L", "109/L", "×109/L", "10*9/L",
    "mmol/L", "umol/L", "umol", "mol/L", "mmol/mol",
    "mg/dL", "g/dL", "g/L", "mg/L", "ug/L", "ng/mL", "pg/mL", "ng/L",
    "U/L", "IU/L", "mIU/L", "mIU/mL", "mU/L", "mmol/L",
    "mmHg", "cm", "kg", "m2", "%", "fL", "pg", "K/uL", "/HP", "/LP",
]
_UNIT_ALT = "(?:" + "|".join(
    re.escape(u) for u in sorted(_UNIT_TOKENS, key=len, reverse=True)
) + ")"
_NUM_RAW = (
    r"(?:[<>≤≥]=?\s*)?"
    r"[-+]?\d[\d,]*(?:\.\d+)?"
    r"(?:\s*(?:[-~–—]|±)\s*[-+]?\d[\d,]*(?:\.\d+)?)?"
)


def normalize_text(text: str) -> str:
    """Whitespace / width / µ-u / superscript normalization before matching."""
    s = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    s = s.replace("µ", "u").replace("μ", "u")
    s = s.translate(_SUPERSCRIPTS)
    s = unicodedata.normalize("NFKC", s)
    s = s.replace("\u3000", " ")
    s = re.sub(r"[ \t]+", " ", s)
    return s


def _label_alt(labels):
    """Label-anchored alternation with boundaries (longest label first)."""
    labels = [str(x) for x in labels if str(x).strip()]
    parts = []
    for x in sorted(labels, key=len, reverse=True):
        if re.search(r"[A-Za-z]", x):
            # ASCII labels must not run into a following letter/digit ("TP53").
            parts.append(re.escape(x) + r"(?![A-Za-z0-9])")
        else:
            # Chinese labels may be followed directly by a digit ("年龄56岁").
            parts.append(re.escape(x) + r"(?![A-Za-z\u4e00-\u9fff])")
    return r"(?<![A-Za-z0-9\u4e00-\u9fff])(?:" + "|".join(parts) + ")"


def _is_missing_text(value: str) -> bool:
    v = str(value or "").strip()
    return bool(v) and bool(re.match(r"(?:" + _MISSING_RE + r")", v, re.I))


def _parse_numeric(raw: str):
    """Plain number only. Comparators/ranges/± need ALLOW_CENSORED / are skipped."""
    s = str(raw or "").strip().replace(",", "")
    if not s:
        return None
    if re.search(r"[<>≤≥]", s):
        if not ALLOW_CENSORED:
            return None
        m = re.search(r"[-+]?\d+(?:\.\d+)?", s)
        return m.group(0) if m else None
    if "±" in s or re.search(r"\d\s*[-~–—]\s*\d", s):
        return None  # mean±SD / interval / reference range: not one value
    m = re.fullmatch(r"[-+]?\d+(?:\.\d+)?", s)
    if not m:
        return None
    return m.group(0)


def _extract_number(text: str, labels):
    """Return (value_text, unit). Numeric missing -> ('', '')."""
    pat = (
        _label_alt(labels)
        + r"[：:\s]*"
        + r"(?P<raw>" + _NUM_RAW + r")"
        + r"\s*(?P<unit>" + _UNIT_ALT + r")?"
    )
    for m in re.finditer(pat, text):
        raw = _parse_numeric(m.group("raw"))
        if raw is None:
            continue
        return raw, (m.group("unit") or "")
    return "", ""


def _extract_text_label(text: str, labels):
    """Return value, 'Missing' on explicit missing, or None when label absent."""
    for m in re.finditer(_label_alt(labels), text):
        tail = text[m.end():]
        mm = re.match(
            r"[：:\s]*(?P<v>[^\n。]{0,200})",
            tail,
        )
        if not mm:
            continue
        v = mm.group("v").strip(" ：:，,;；")
        if not v:
            return "Missing"
        if _is_missing_text(v):
            return "Missing"
        return v
    return None


def _extract_text_field(text: str, labels):
    v = _extract_text_label(text, labels)
    return "Missing" if v is None else v


def _canonical_sex(value) -> str:
    s = str(value or "").strip()
    low = s.lower()
    if low in {"m", "male", "男", "1"}:
        return "Male"
    if low in {"f", "female", "女", "2"}:
        return "Female"
    if "男" in s:
        return "Male"
    if "女" in s:
        return "Female"
    return "Missing"


def _extract_name(text: str, labels):
    v = _extract_text_label(text, labels)
    if v is not None and v != "Missing":
        return v
    # 360ID layout fallback: a bare name line immediately followed by 男/女.
    m = re.search(
        r"(?m)^\s*(?P<v>[\u4e00-\u9fff·]{2,10})\s*$\n^\s*(?:男|女)\s*$",
        text,
    )
    if m:
        return m.group("v").strip()
    return "Missing"


def _extract_sex(text: str) -> str:
    for m in re.finditer(_label_alt(["性别"]), text):
        tail = text[m.end():m.end() + 12]
        mm = re.match(
            r"[：:\s]*(男|女|M|F|U|Male|Female|Unknown|1|2)",
            tail,
            re.I,
        )
        if mm:
            return _canonical_sex(mm.group(1))
        if re.match(r"[：:\s]*(?:" + _MISSING_RE + r")", tail, re.I):
            return "Missing"
    # 360ID layout fallback: 男/女 line followed by 当前 N 岁.
    m = re.search(r"(男|女)\s*(?:\n\s*)?当前\s*\d+\s*岁", text)
    if m:
        return _canonical_sex(m.group(1))
    return "Missing"


def _extract_age(text: str) -> str:
    raw, _ = _extract_number(text, ["年龄", "Age"])
    if not raw:
        m = re.search(r"(?:当前\s*)?(\d{1,3})\s*岁", text)
        if m:
            raw = m.group(1)
    if not raw:
        return ""
    try:
        val = float(raw)
    except ValueError:
        return ""
    if val != val:
        return ""
    # Standard v1: age 1-120; out-of-range values are clamped, not invented.
    val = min(max(val, 1.0), 120.0)
    return str(int(val)) if val == int(val) else str(val)


def _extract_date(text: str, labels) -> str:
    for m in re.finditer(_label_alt(labels), text):
        tail = text[m.end():m.end() + 40]
        if re.match(r"[：:\s]*(?:" + _MISSING_RE + r")", tail, re.I):
            return "Missing"
        mm = re.search(r"(\d{4})\D{0,4}(\d{1,2})\D{0,4}(\d{1,2})", tail)
        if mm:
            y, mo, d = (int(mm.group(i)) for i in (1, 2, 3))
            if 1 <= mo <= 12 and 1 <= d <= 31:
                return f"{y:04d}-{mo:02d}-{d:02d}"
    return "Missing"


def _extract_flag(text: str, keywords) -> str:
    """Clinical text flag: Positive / Negative / Missing (default Missing)."""
    neg = re.compile(
        r"(?:否认|无|未见|未发现|未患|排除|不伴|阴性|[（(]\s*[-—－]\s*[)）])"
    )
    mentioned = False
    for kw in keywords:
        for m in re.finditer(re.escape(str(kw)), text):
            mentioned = True
            pre = text[max(0, m.start() - 12):m.start()]
            post = text[m.end():m.end() + 6]
            if neg.search(pre):
                continue
            if re.search(r"^\s*[（(]?\s*[-—－]\s*[)）]?", post):
                continue
            return "Positive"
    return "Negative" if mentioned else "Missing"


def _extract_bp(text: str, which: str):
    """Systolic / diastolic from 血压 / XX/XX mmHg; unit kept separately."""
    for m in re.finditer(_label_alt(["血压", "BP"]), text):
        tail = text[m.end():m.end() + 40]
        mm = re.search(r"(\d{2,3})\s*[/／]\s*(\d{2,3})\s*(mmHg)?", tail)
        if mm:
            val = mm.group(1) if which == "bp_sys" else mm.group(2)
            return val, (mm.group(3) or "")
    mm = re.search(r"(\d{2,3})\s*[/／]\s*(\d{2,3})\s*(mmHg)", text)
    if mm:
        val = mm.group(1) if which == "bp_sys" else mm.group(2)
        return val, mm.group(3)
    return "", ""


# ==================== 字段字典（360ID 字段 + 当前 skill 检验项） ====================
def _spec(name, labels, kind="num"):
    return {"name": name, "labels": labels, "kind": kind}


def _flag(name, keywords):
    return {"name": name, "kind": "flag", "keywords": keywords}


FIELD_SPECS = [
    # identity / demographics
    _spec("姓名", ["姓名", "患者姓名"], "name"),
    _spec("性别", ["性别"], "sex"),
    _spec("年龄", ["年龄"], "age"),
    _spec("身份证号", ["身份证号", "身份证", "ID卡号"], "text"),
    _spec("住院号", ["住院号", "病案号", "住院病历号"], "text"),
    _spec("门诊号", ["门诊号", "门诊号码"], "text"),
    _spec("入院日期", ["入院时间", "入院日期", "入院日期时间"], "date"),
    # diagnosis / history
    _spec("诊断", ["诊断", "出院诊断", "临床诊断"], "text"),
    _spec("病理诊断", ["病理诊断"], "text"),
    _spec("既往史", ["既往史"], "text"),
    _spec("个人史", ["个人史"], "text"),
    # outcome-flavoured narrative flags
    _flag("死亡", ["死亡", "病危", "危重", "抢救"]),
    _flag("自动出院", ["自动出院"]),
    # comorbidity keyword flags (360ID list)
    _flag("COPD", ["AECOPD", "COPD", "慢性阻塞性肺病", "慢性阻塞性肺疾病", "呼吸衰竭", "呼衰"]),
    _flag("肺动脉高压", ["肺动脉高压"]),
    _flag("动脉粥样硬化", ["动脉粥样硬化"]),
    _flag("慢性肾病", ["肝肾综合征", "肾功能不全", "肾衰竭", "CKD", "慢性肾病", "慢性肾脏病"]),
    _flag("脾大", ["脾大", "脾亢", "脾肿大", "脾梗死", "脾功能亢进", "脾切", "脾术后", "脾缺失"]),
    _flag("肝性脑病", ["肝性脑病", "肝脑", "代谢性脑病", "认知功能障碍"]),
    _flag("焦虑症", ["焦虑症", "焦虑障碍", "焦虑状态"]),
    _flag("癫痫", ["癫痫"]),
    _flag("帕金森", ["帕金森"]),
    _flag("精神分裂症", ["精神分裂症"]),
    _flag("上消化道出血", ["上消化道出血", "静脉曲张破裂出血", "消化道出血"]),
    _flag("腹水", ["腹水", "腹腔积液"]),
    _flag("高血压", ["原发性高血压", "高血压病", "高血压"]),
    _flag("高脂血症", ["高脂血症", "高血脂", "血脂异常"]),
    _flag("糖尿病", ["糖尿病"]),
    _flag("肝硬化", ["肝硬化"]),
    _flag("肠道息肉或梗阻", ["息肉", "肠梗阻"]),
    _flag("结直肠癌", ["结肠癌", "直肠癌", "结直肠癌", "结肠MT", "直肠MT", "腺癌"]),
    _flag("胆囊炎", ["胆囊炎", "胆管炎"]),
    _flag("贫血", ["贫血"]),
    _flag("阑尾炎", ["阑尾炎"]),
    _flag("溃疡", ["溃疡"]),
    _flag("泌尿系感染", ["泌尿系感染", "尿路感染", "泌尿道感染", "肾盂肾炎"]),
    # blood pressure (SBP / DBP)
    _spec("收缩压", ["血压", "BP"], "bp_sys"),
    _spec("舒张压", ["血压", "BP"], "bp_dia"),
    # 360ID labs + current skill lab list + standard v1 core labs
    _spec("白细胞", ["白细胞", "白细胞计数", "WBC"], "num"),
    _spec("血红蛋白", ["血红蛋白", "血红蛋白浓度", "Hb", "HGB", "HB"], "num"),
    _spec("血小板", ["血小板", "血小板计数", "PLT"], "num"),
    _spec("谷丙转氨酶", ["谷丙转氨酶", "丙氨酸氨基转移酶", "ALT"], "num"),
    _spec("谷草转氨酶", ["谷草转氨酶", "天门冬氨酸氨基转移酶", "AST"], "num"),
    _spec("肌酐", ["肌酐", "血清肌酐", "Cr", "CREA"], "num"),
    _spec("尿素氮", ["尿素氮", "BUN"], "num"),
    _spec("血糖", ["血糖", "葡萄糖", "Glu", "GLU"], "num"),
    _spec("总胆固醇", ["总胆固醇", "TC", "CHOL"], "num"),
    _spec("甘油三酯", ["甘油三酯", "TG"], "num"),
    _spec("C反应蛋白", ["C反应蛋白", "CRP"], "num"),
    _spec("白蛋白", ["白蛋白", "ALB"], "num"),
    _spec("总胆红素", ["总胆红素", "TBIL", "TTB"], "num"),
    _spec("总胆汁酸", ["总胆汁酸", "TBA"], "num"),
    _spec("红细胞", ["红细胞", "红细胞计数", "RBC", "BC"], "num"),
    _spec("凝血酶原时间", ["凝血酶原时间", "PT"], "num"),
    _spec("国际标准化比值", ["国际标准化比值", "INR", "IFF"], "num"),
    _spec("血氨", ["血氨", "氨", "AM"], "num"),
    _spec("乳酸", ["乳酸", "LAC"], "num"),
    _spec("血清胰岛素", ["血清胰岛素", "胰岛素", "INS"], "num"),
    _spec("糖化血红蛋白", ["糖化血红蛋白", "HbA1c", "GH"], "num"),
    _spec("尿素", ["尿素", "UREA", "URE"], "num"),
    _spec("尿酸", ["尿酸", "UA", "UAD"], "num"),
    _spec("低密度脂蛋白胆固醇", ["低密度脂蛋白胆固醇", "低密度脂蛋白", "LDL-C", "LDLC"], "num"),
    _spec("高密度脂蛋白胆固醇", ["高密度脂蛋白胆固醇", "高密度脂蛋白", "HDL-C", "HDLC"], "num"),
    _spec("甲胎蛋白", ["甲胎蛋白", "AFP"], "num"),
    _spec("癌胚抗原", ["癌胚抗原", "CEA"], "num"),
    _spec("糖类抗原125", ["糖类抗原125", "CA125"], "num"),
    _spec("糖类抗原199", ["糖类抗原199", "CA199", "CA19-9"], "num"),
    _spec("糖类抗原153", ["糖类抗原153", "CA153"], "num"),
    _spec("糖类抗原724", ["糖类抗原724", "CA724"], "num"),
    _spec("人附睾蛋白4", ["人附睾蛋白4", "HE4"], "num"),
    _spec("铁蛋白", ["铁蛋白", "血清铁蛋白"], "num"),
    # additional standard v1 core labs (when present in the report)
    _spec("碱性磷酸酶", ["碱性磷酸酶", "ALP"], "num"),
    _spec("谷氨酰转移酶", ["谷氨酰转移酶", "γ-谷氨酰转移酶", "GGT"], "num"),
    _spec("直接胆红素", ["直接胆红素", "DBIL"], "num"),
    _spec("总蛋白", ["总蛋白", "TP"], "num"),
    _spec("活化部分凝血活酶时间", ["活化部分凝血活酶时间", "APTT"], "num"),
    _spec("纤维蛋白原", ["纤维蛋白原", "FIB"], "num"),
    _spec("D-二聚体", ["D-二聚体", "D-Dimer", "DD"], "num"),
    _spec("红细胞压积", ["红细胞压积", "HCT"], "num"),
    _spec("中性粒细胞", ["中性粒细胞", "NEUT"], "num"),
    _spec("淋巴细胞", ["淋巴细胞", "LYMPH"], "num"),
    _spec("估算肾小球滤过率", ["估算肾小球滤过率", "eGFR"], "num"),
    # qualitative / routine fields
    _spec("乙肝表面抗原", ["乙肝表面抗原", "HBsAg", "HBsAG"], "text"),
    _spec("血氧分压", ["血氧分压", "氧分压", "PaO2", "PO2", "O2"], "num"),
    _spec("二氧化碳分压", ["二氧化碳分压", "PaCO2", "PCO2", "CO2"], "num"),
    _spec("大便常规", ["大便常规", "粪便常规", "便常规", "粪常规"], "text"),
    _spec("血粘度", ["血粘度", "血液流变学"], "text"),
]

_NUMERIC_KINDS = {"num", "bp_sys", "bp_dia"}


def output_fields(id_column: str = "文件名"):
    cols = [id_column]
    for spec in FIELD_SPECS:
        cols.append(spec["name"])
        if spec["kind"] in _NUMERIC_KINDS:
            cols.append(spec["name"] + "_单位")
    return cols


def extract_patient_info(text: str):
    """提取单个患者的全部信息（字段值 + 数值字段的单位）。"""
    text = normalize_text(text)
    row = {}
    for spec in FIELD_SPECS:
        name = spec["name"]
        kind = spec["kind"]
        if kind == "name":
            row[name] = _extract_name(text, spec["labels"])
        elif kind == "sex":
            row[name] = _extract_sex(text)
        elif kind == "age":
            row[name] = _extract_age(text)
        elif kind == "date":
            row[name] = _extract_date(text, spec["labels"])
        elif kind == "text":
            row[name] = _extract_text_field(text, spec["labels"])
        elif kind == "flag":
            row[name] = _extract_flag(text, spec["keywords"])
        elif kind == "num":
            val, unit = _extract_number(text, spec["labels"])
            row[name] = val
            row[name + "_单位"] = unit
        elif kind in {"bp_sys", "bp_dia"}:
            val, unit = _extract_bp(text, kind)
            row[name] = val
            row[name + "_单位"] = unit
        else:
            row[name] = ""
    return row


def read_text_file(path) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return Path(path).read_text(encoding="gb18030", errors="ignore")


def main():
    src = Path(TXT_DIR)
    records = []

    for file in sorted(src.glob("*.txt")):
        try:
            text = read_text_file(file)
            row = extract_patient_info(text)
            row["文件名"] = file.stem
            records.append(row)
            print(f"✅ {file.stem}: {row.get('姓名', '')}")
        except Exception as e:
            print(f"❌ {file.name}: {e}")

    if records:
        fieldnames = output_fields("文件名")
        Path(OUTPUT_CSV).parent.mkdir(parents=True, exist_ok=True)
        with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(records)
        print(f"✅ 已写入 {OUTPUT_CSV}，共 {len(records)} 条")


if __name__ == "__main__":
    main()
