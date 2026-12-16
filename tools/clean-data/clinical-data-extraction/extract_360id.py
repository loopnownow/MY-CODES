#!/usr/bin/env python3
"""extract_360id.py - optimized successor of the archived 360ID.py.

Reads local patient .txt reports (one file per patient) and extracts the
original 360ID field set into a wide table. The three archived
``360ID.py`` copies under project ``ref/code-gates`` are left untouched.

Usage:
    python -B extract_360id.py --input <dir-or-file> --output out.xlsx
    python -B extract_360id.py --input <dir> --output out.csv --encoding gbk
    python -B extract_360id.py --help

Notes:
    - The input is PHI. Run locally; never commit or send the output out.
    - Missing fields return empty strings / flags 0; they do not raise.
    - Lab exports may place an item code on its own line between the item
      name and the result ("丙氨酸氨基转移酶\\n0209006\\n29\\nU/L" or
      "...\\nAUTO1476\\n15\\nU/L"); the code line is skipped, never returned
      as the result.  Urine/body-fluid analytes are excluded from the blood
      fields.
    - Requires pandas + an Excel writer (openpyxl) only for .xlsx output.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Iterable, Sequence

import pandas as pd

DEFAULT_PATTERN = "*.txt"
DEFAULT_OUTPUT = "360ID_extracted.xlsx"
_ENCODINGS = ("utf-8-sig", "gb18030", "gbk", "utf-8")
_ENCODING_ALIASES = {"ansi": "gbk"}
NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
# Item codes that can sit on their own line between a lab name and its
# result: numeric codes (0209006), AUTO codes, or a short alphanumeric
# assay code (pt, FERRITIN, HBSAG, hs-CRP).  Letter codes used to be
# picked up only by the abbreviation patterns; skipping them here lets the
# Chinese label match the same result in document order.
_CODE_LINE = (
    r"(?:(?:AUTO\d{3,6}|0\d{5,7}|[A-Za-z][A-Za-z0-9_./-]{1,11})[ \t]*\n[ \t]*)?"
)
# Units may directly follow a lab result without a space ("19U/L",
# "36g/L", "60umol/L").  Anything else attached (a drug dose, a
# transfusion "2U", a test name "13CHP") means this number is not a lab
# result; rejecting it keeps prose out of the lab columns.
_ATTACHED_UNIT = (
    r"(?:"
    r"U/(?:L|l|ml|mL)|IU/(?:L|l|ml|mL)|m?IU/(?:L|l|ml|mL)|uIU/(?:ml|mL|L)|"
    r"(?:k?g|mg|ug)/(?:L|dl|dL|ml|mL)|"
    r"(?:mmol|umol|mol)/(?:L|l|mol)|"
    r"(?:ng|pg|mg|ug)/(?:mL|ml|L|dl|dL)|pmol/L|nmol/L|"
    r"fL|pg|/HP|/LP|/ul|/uL|"
    r"秒|分钟|小时|克|毫克|微克|升|毫升"
    r")"
)
_VALUE_END = r"(?:(?![A-Za-z0-9])(?!\.\d)(?!,\d{3})|(?=" + _ATTACHED_UNIT + r"))"

COLUMNS = [
    "id", "name", "gender", "age", "chid", "APP", "date",
    "diag", "patho", "history", "person",
    "die", "AO", "CO", "PD", "HD", "KD", "HP", "HE", "UB", "AC", "MS", "LD",
    "CT", "CA", "CC", "AN", "AP", "US", "IF",
    "HBP",
    "ALT", "AST", "ALB", "TTB", "TBA", "BC", "WBC", "PT", "IFF", "AM",
    "CRP", "PLT", "LAC", "INS", "GLC", "GH", "URE", "CRE", "UAD", "TG",
    "CHOL", "LDLC", "HDLC", "AFP", "CEA", "CA125", "CA199", "FP", "XN",
    "FAC", "HBV", "O2", "CO2",
]

FLAG_PATTERNS = {
    "die": r"危重|抢救|死亡",
    "AO": r"自动出院",
    "CO": r"AECOPD|呼吸衰竭|呼衰|COPD|慢性阻塞性肺病",
    "PD": r"肺动脉高压",
    "HD": r"动脉粥样硬化",
    "KD": r"肝肾综合征|肾功能不全|肾衰竭|CKD|慢性肾病",
    "HP": r"脾大|脾亢|脾肿大|脾梗死|脾功能亢进|脾切|脾术后|脾缺失",
    "HE": r"肝性脑病|肝脑|代谢性脑病|认知功能障碍|焦虑症|焦虑障碍|焦虑状态|癫痫|帕金森|精神分裂症",
    "UB": r"上消化道出血|静脉曲张破裂出血|消化道出血",
    "AC": r"腹水|腹腔积液",
    "MS": r"原发性高血压|高血压\s*[0-9Ⅰ-Ⅲ]*级|高血压病|高脂血症|高血脂|血脂异常|糖尿病",
    "LD": r"肝硬化",
    "CT": r"息肉|肠梗阻",
    "CA": r"结肠癌|结肠MT|直肠癌|直肠MT|腺癌|MT",
    "CC": r"胆囊炎|胆管炎",
    "AN": r"贫血",
    "AP": r"阑尾炎",
    "US": r"溃疡",
    "IF": r"泌尿系感染|尿路感染|泌尿道感染|肾盂肾炎",
}

_RBC_TERMS = r"(?<![尿液检])红细胞(?!分布宽度)"
_WBC_TERMS = r"(?<![尿液检])白细胞(?!介素)"
_PLT_TERMS = r"(?<![尿液检])血小板(?!分布宽度)"


def _value_after(label: str) -> str:
    """label [+ optional (unit)] [: ] number."""
    return (
        label
        + r"\s*(?:[\(（][^()（）\n]{0,24}[\)）])?\s*[：:]?\s*"
        + _CODE_LINE
        + r"(" + NUMBER + r")"
        + _VALUE_END
    )


def _lab_patterns(
    terms: Sequence[str] = (),
    abbrs: Sequence[str] = (),
    extra: Sequence[str] = (),
) -> list[str]:
    out = [_value_after(t) for t in terms]
    for a in abbrs:
        out.append(
            _value_after(r"(?<![A-Za-z0-9])" + re.escape(a) + r"(?![A-Za-z0-9])")
        )
    out.extend(extra)
    return out


LAB_PATTERNS = {
    "ALT": _lab_patterns(
        ["丙氨酸氨基转移酶", "谷丙转氨酶"],
        ["ALT"],
        extra=[_value_after("AUTO1476")],
    ),
    "AST": _lab_patterns(["天门冬氨酸氨基转移酶", "谷草转氨酶"], ["AST"]),
    "ALB": _lab_patterns(
        [r"(?<![前尿液化])(?<!微量)白蛋白"],
        ["ALB"],
    ),
    "TTB": _lab_patterns(["总胆红素"], ["TBIL"]),
    "TBA": _lab_patterns(["总胆汁酸"], ["TBA"]),
    "BC": _lab_patterns([_RBC_TERMS], ["RBC"]),
    "WBC": _lab_patterns([_WBC_TERMS], ["WBC"]),
    "PT": _lab_patterns([r"(?<!部分)凝血酶原时间"], ["PT"]),
    "IFF": _lab_patterns(["国际标准化比值"], ["INR"]),
    "AM": _lab_patterns(
        ["血氨"],
        extra=[
            r"氨\s*" + _CODE_LINE + r"([<>≤≥]?" + NUMBER + r")\s*[μu]mol"
        ],
    ),
    "CRP": _lab_patterns([r"C-?反应蛋白"], ["CRP"]),
    "PLT": _lab_patterns([_PLT_TERMS], ["PLT"]),
    "LAC": _lab_patterns([r"乳酸(?!脱氢酶)"], ["LAC"]),
    "INS": _lab_patterns(["血清胰岛素"], ["INS"]),
    "GLC": _lab_patterns([r"(?<![尿液])葡萄糖"], ["GLC"]),
    "GH": _lab_patterns(["糖化血红蛋白"], ["HbA1c"]),
    "URE": _lab_patterns([r"(?<!尿)尿素"], ["UREA"]),
    "CRE": _lab_patterns([r"(?<!尿)肌酐(?!清除率)"], ["CREA"]),
    "UAD": _lab_patterns([r"(?<!尿)尿酸(?!碱度)"], ["UA"]),
    "TG": _lab_patterns(["甘油三酯"], ["TG"]),
    "CHOL": _lab_patterns(["总胆固醇"], ["CHOL"]),
    "LDLC": _lab_patterns(
        [r"(?<![密极中化])低密度脂蛋白胆固醇"],
        ["LDLC", "LDL-C"],
    ),
    "HDLC": _lab_patterns(["高密度脂蛋白胆固醇"], ["HDLC", "HDL-C"]),
    "AFP": _lab_patterns(["甲胎蛋白"], ["AFP"]),
    "CEA": _lab_patterns(["癌胚抗原"], ["CEA"]),
    "CA125": _lab_patterns(["糖类抗原125"], ["CA125", "CA-125"]),
    "CA199": _lab_patterns(["糖类抗原199"], ["CA199", "CA19-9"]),
    "FP": _lab_patterns([r"(?<!转)铁蛋白"]),
    "HBV": _lab_patterns(["乙肝表面抗原"], ["HBsAg"]),
    "O2": _lab_patterns(["血氧分压"], ["PO2"]),
    "CO2": _lab_patterns(["二氧化碳分压"], ["PCO2"]),
}


def _first(pattern: str, text: str, flags: int = 0) -> str:
    m = re.search(pattern, text, flags)
    if not m:
        return ""
    if m.groups():
        return (m.group(1) or "").strip()
    return m.group(0).strip()


def _first_any(patterns: Iterable[str], text: str, flags: int = 0) -> str:
    for pattern in patterns:
        value = _first(pattern, text, flags)
        if value:
            return value
    return ""


def _all_unique(
    patterns: Iterable[str],
    text: str,
    flags: int = 0,
    groups: int = 1,
) -> str:
    found: list[tuple[int, str]] = []
    for pattern in patterns:
        for m in re.finditer(pattern, text, flags):
            if m.groups():
                vals = [(m.group(i) or "").strip() for i in range(1, groups + 1)]
                value = "/".join(vals) if groups > 1 else vals[0]
            else:
                value = m.group(0).strip()
            if value:
                found.append((m.start(), value))
    # Document order, not pattern order: callers rely on first appearance.
    found.sort(key=lambda item: item[0])
    out: list[str] = []
    for _, value in found:
        if value not in out:
            out.append(value)
    return "; ".join(out)


def read_text(path: Path, encoding: str | None = None) -> str:
    """Read a patient txt with encoding fallback and newline normalisation."""
    encs: list[str] = []
    if encoding and encoding.lower() != "auto":
        encs.append(_ENCODING_ALIASES.get(encoding.lower(), encoding))
    encs.extend(e for e in _ENCODINGS if e not in encs)
    for enc in encs:
        try:
            text = path.read_text(encoding=enc)
            break
        except (UnicodeDecodeError, LookupError):
            continue
    else:
        print(
            f"  warning: could not decode {path.name}; using replacement characters",
            file=sys.stderr,
        )
        text = path.read_text(encoding=encs[0] if encs else "utf-8", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ")


def _diag(text: str) -> str:
    found: list[tuple[int, str]] = []
    for pat in (
        r"医生[:：][^\n]*\n(?!\s*(?:出院诊断|诊断|病理诊断|出院|入院|科室)[:：])([^\n]+)",
        r"出院诊断[:：]\s*([^\n]+)",
    ):
        for m in re.finditer(pat, text):
            v = (m.group(1) or "").strip()
            if v:
                found.append((m.start(), v))
    found.sort(key=lambda item: item[0])
    vals: list[str] = []
    for _, v in found:
        if v not in vals:
            vals.append(v)
    return "; ".join(vals)


def _date(text: str) -> str:
    vals: list[str] = []
    multi = r"入院时间[：:]\s*(\d+\s*\n\s*\S\s*\n\s*\d+\s*\n\s*\S\s*\n\s*\d+\s*\n\s*\S)"
    for m in re.finditer(multi, text):
        v = re.sub(r"\s+", "", m.group(1) or "")
        if v and v not in vals:
            vals.append(v)
    if not vals:
        for m in re.finditer(r"入院时间[：:]\s*([^\n]+)", text):
            v = re.sub(r"\s+", "", m.group(1) or "")
            if v and v not in vals:
                vals.append(v)
    return "; ".join(vals)


def extract_record(text: str, file_id: str) -> dict[str, object]:
    """Extract one patient record from text (never raises on missing fields)."""
    r: dict[str, object] = {"id": file_id}
    r["name"] = _first_any(
        [r"\n\n(\S+)\n[男女]", r"姓名[:：]\s*(\S+)"], text
    )
    r["gender"] = _first_any(
        [r"\n\n\S+\n([男女])\n当前", r"性别[:：]\s*([男女])"], text
    )
    r["age"] = _first_any(
        [r"当前\s*(\d+)\s*岁", r"年龄[:：]\s*(\d+)\s*岁?"], text
    )
    r["chid"] = _all_unique(
        [r"身份证[：:]\s*\n?\s*(\S+)", r"身份证号[:：]\s*(\S+)"], text
    )
    r["APP"] = _all_unique(
        [r"住院\s*(\d+)\s*\n", r"住院号[:：]?\s*(\d+)"], text
    )
    r["date"] = _date(text)
    r["diag"] = _diag(text)
    r["patho"] = _all_unique(
        [r"(?<!术中)病理诊断[:：][ \t]*\n?[ \t]*([^\n]+)"], text
    )
    r["history"] = _all_unique([r"既往史[：:]?[ \t]*(.*)。"], text)
    r["person"] = _all_unique([r"个人史[：:]?[ \t]*(.*)"], text)

    for key, pat in FLAG_PATTERNS.items():
        r[key] = 1 if re.search(pat, text) else 0

    r["HBP"] = _all_unique(
        [r"(" + NUMBER + r")\s*/\s*(" + NUMBER + r")\s*mmHg"],
        text,
        groups=2,
    )
    for key, pats in LAB_PATTERNS.items():
        r[key] = _all_unique(pats, text)
    r["XN"] = _all_unique([r"血粘(.*)"], text)
    r["FAC"] = _all_unique([r"(?:粪|便常规)[ \t]*(\S+)"], text)
    return {col: r.get(col, "") for col in COLUMNS}


def collect_inputs(input_path: Path, pattern: str) -> list[Path]:
    if input_path.is_file():
        return [input_path]
    if input_path.is_dir():
        return sorted(input_path.glob(pattern))
    return []


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Extract the original 360ID field set from local patient .txt reports."
    )
    ap.add_argument("--input", required=True, help="txt file or directory")
    ap.add_argument("--output", default=DEFAULT_OUTPUT, help="output .xlsx or .csv")
    ap.add_argument("--pattern", default=DEFAULT_PATTERN, help="glob inside --input dir")
    ap.add_argument(
        "--encoding", default="auto",
        help="input encoding (default auto: utf-8-sig, gb18030, gbk; ansi -> gbk)",
    )
    args = ap.parse_args(argv)

    out = Path(args.output)
    if out.suffix.lower() not in (".xlsx", ".xlsm", ".csv"):
        print("--output must end with .xlsx or .csv", file=sys.stderr)
        return 1

    files = collect_inputs(Path(args.input), args.pattern)
    if not files:
        print(f"no input files: {args.input} / {args.pattern}", file=sys.stderr)
        return 1

    rows: list[dict[str, object]] = []
    for file in files:
        try:
            text = read_text(file, args.encoding)
        except OSError as exc:
            print(f"  warning: cannot read {file}: {exc}", file=sys.stderr)
            continue
        rows.append(extract_record(text, file.stem))

    out.parent.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(rows, columns=COLUMNS)
    if out.suffix.lower() in (".xlsx", ".xlsm"):
        df.to_excel(out, index=False, sheet_name="Sheet1")
    elif out.suffix.lower() == ".csv":
        df.to_csv(out, index=False, encoding="utf-8-sig")
    print(f"wrote {len(rows)} rows to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
