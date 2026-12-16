"""extract_360id: legacy 360ID field set, lab-code handling, and CLI."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "clean-data" / "clinical-data-extraction" / "extract_360id.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("extract_360id_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


M = _load_module()
FLAGS = tuple(M.FLAG_PATTERNS)
LEGACY_COLUMNS = [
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

# Synthetic text shaped like the local HIS panorama export. Names, IDs and
# numbers are invented; no real patient text is stored in this repository.
SAMPLE = """患者全景视图
姓名 身份证号 门诊号 住院号 卡号

张三
男性
当前64岁

患者主页

姓名：
张三
性别：
男
年龄：
64岁
证件号码：
0000********0000

就诊信息
住院次数
6
住院号：
123456
住院号：
654321

入院时间：
2025
年
1
月
2
日
入院时间：
2024
年
12
月
9
日

出院诊断:
1、直肠恶性肿瘤
出院诊断:西医诊断:2、高血压病3级（极高危），3、贫血
医生:王医生
结石
医生:李医生
动脉粥样硬化
主诉：头晕、头痛。

病理诊断：(胃窦)慢性非萎缩性炎。
病理诊断：
无
诊疗经过:患者入院。术中病理诊断：右甲状腺滤泡性腺伴非典型增生。术顺安返病房，术后予补液。

既往史：否认肝炎史。
个人史：吸烟20年。
身份证号：
000000000000000000

主要化验结果（注明日期）:2025.01.02：丙氨酸氨基转移酶40 U/L↑；葡萄糖6.08 mmol/L↑；
白细胞3.9 10^9/L；血红蛋白130 g/L；血小板142 10^9/L；超敏C反应蛋白<0.50 mg/L。

1
丙氨酸氨基转移酶
0209006
29
U/L
0--35
2
丙氨酸氨基转移酶
AUTO1476
15
U/L
9--50
3
天门冬氨酸氨基转移酶
AST
17
U/L
13--35
4
白蛋白
0209012
42.9
g/L
35--50
5
葡萄糖
0101025
4.56
mmol/L
3.9--6.1
6
肌酐
0209016
70
μmol/L
46--92
7
尿素
0209015
5.1
mmol/L
2.5--6.4
8
尿酸
0209017
325
μmol/L
149--369
9
血小板
PLT
142
10^9/L
100--300
10
白细胞
WBC
3.9
10^9/L
3.5--9.5
11
红细胞
RBC
4.23
10^12/L
3.8--5.1
12
凝血酶原时间
pt
11.40
秒
9--14
13
国际标准化比值
INR
0.85
14
甘油三酯
TG
4.79
mmol/L
0--1.7
15
铁蛋白
FERRITIN
31.4
ng/ml
11--306
16
乙肝表面抗原
HBSAG
0.02
IU/ml
0--0.05
17
血氧分压
PO2
80
mmHg
80--100
18
二氧化碳分压
PCO2
40
mmHg
35--45
19
氨
0209028
11
μmol/L
9--30
20
总胆汁酸
TBA
4.7
umol/L
0--10
21
总胆红素
TBIL
8.2
μmol/L
3--22
22
低密度脂蛋白胆固醇
LDLC
2.74
mmol/L
0--4.11
23
高密度脂蛋白胆固醇
HDLC
1.30
mmol/L
0.9--2.0
24
总胆固醇
CHOL
5.24
mmol/L
0--5.6
25
乳酸
LAC
2.1
mmol/L
0.5--2.2
26
血清胰岛素
INS
12.3
pmol/L
10--100
27
糖化血红蛋白
HbA1c
8.6
%
4--6
28
C反应蛋白
CRP
4.10
mg/L
0--10
29
甲胎蛋白
AFP
0.74
ng/ml
0--7
30
癌胚抗原
CEA
1.50
ng/ml
0--5
31
糖类抗原125
CA125
12.73
U/ml
0--35
32
糖类抗原199
CA199
44.00
U/ml
0--37

体液白蛋白 16.1 g/L；尿微量白蛋白 210 mg/L；糖化白蛋白 10.1 %；尿葡萄糖 1.2 mmol/L；
体液葡萄糖 4.62 mmol/L；尿肌酐 3918；尿尿酸 1255；尿尿素 127.12；尿素13CHP呼气实验；
输注悬浮红细胞1U；输血小板2u升高血小板；血小板分布宽度 11.70 fl；尿白细胞 5 /HP；
大便镜检红细胞0 /HP；尿红细胞 3 /HP；活化部分凝血酶原时间 24.47 秒；
小而密低密度脂蛋白胆固醇 22 mg/dL；铁蛋白 31.4 ng/ml；转铁蛋白 2.07 g/L；
尿转铁蛋白 6.78 mg/L；CA199：44.00均升高；血氨<9 μmol/L；BP 137/65mmHg；
血压 120/80 mmHg；血氨 45 μmol/L
"""


def test_legacy_columns_and_order():
    assert M.COLUMNS == LEGACY_COLUMNS
    assert len(M.COLUMNS) == 64
    assert len(set(M.COLUMNS)) == 64


def test_missing_fields_return_empty_strings_and_zero_flags():
    row = M.extract_record("", "p0")
    assert list(row) == LEGACY_COLUMNS
    assert row["id"] == "p0"
    for col in LEGACY_COLUMNS:
        if col == "id":
            continue
        if col in FLAGS:
            assert row[col] == 0
        else:
            assert row[col] == ""


def test_fixture_core_fields_and_flags():
    row = M.extract_record(SAMPLE, "p1")
    assert list(row) == LEGACY_COLUMNS
    assert row["id"] == "p1"
    assert row["name"] == "张三"
    assert row["gender"] == "男"
    assert row["age"] == "64"
    assert row["chid"] == "000000000000000000"
    assert row["APP"] == "123456; 654321"
    assert row["date"] == "2025年1月2日; 2024年12月9日"
    assert row["diag"] == (
        "1、直肠恶性肿瘤; 西医诊断:2、高血压病3级（极高危），3、贫血; "
        "结石; 动脉粥样硬化"
    )
    assert row["history"] == "否认肝炎史"
    assert row["person"] == "吸烟20年。"
    assert "(胃窦)慢性非萎缩性炎。" in row["patho"]
    assert "无" in row["patho"].split("; ")
    assert "术顺" not in row["patho"]
    assert "右甲状腺" not in row["patho"]
    assert row["HBP"] == "137/65; 120/80"
    # 头晕/头痛 are symptoms, not hepatic encephalopathy: HE must stay 0.
    assert row["HE"] == 0
    assert row["HD"] == 1
    assert row["MS"] == 1
    assert row["AN"] == 1
    assert all(row[col] in (0, 1) for col in FLAGS)


def test_lab_values_skip_codes_and_reject_foreign_analytes():
    row = M.extract_record(SAMPLE, "p1")
    expected = {
        "ALT": "40; 29; 15",
        "AST": "17",
        "ALB": "42.9",
        "TTB": "8.2",
        "TBA": "4.7",
        "BC": "4.23",
        "WBC": "3.9",
        "PT": "11.40",
        "IFF": "0.85",
        "AM": "11; <9; 45",
        "CRP": "4.10",
        "PLT": "142",
        "LAC": "2.1",
        "INS": "12.3",
        "GLC": "6.08; 4.56",
        "GH": "8.6",
        "URE": "5.1",
        "CRE": "70",
        "UAD": "325",
        "TG": "4.79",
        "CHOL": "5.24",
        "LDLC": "2.74",
        "HDLC": "1.30",
        "AFP": "0.74",
        "CEA": "1.50",
        "CA125": "12.73",
        "CA199": "44.00",
        "FP": "31.4",
        "HBV": "0.02",
        "O2": "80",
        "CO2": "40",
    }
    for col, value in expected.items():
        assert row[col] == value, col
    assert "0209006" not in row["ALT"]
    assert "0209012" not in row["ALB"]
    assert "0209028" not in row["AM"]
    assert "0101025" not in row["GLC"]
    assert "2.07" not in row["FP"]
    assert "6.78" not in row["FP"]
    assert "24.47" not in row["PT"]
    assert "210" not in row["ALB"]
    assert "3918" not in row["CRE"]
    assert "1255" not in row["UAD"]
    assert "127.12" not in row["URE"]
    assert "2u" not in row["PLT"]


def test_multi_values_stay_in_document_order_and_are_deduped():
    text = (
        "ALT 55 U/L\n"
        "丙氨酸氨基转移酶33 U/L\n"
        "ALT 55 U/L\n"
        "葡萄糖 7.49 mmol/L\n"
        "葡萄糖 6.08 mmol/L\n"
    )
    row = M.extract_record(text, "p2")
    assert row["ALT"] == "55; 33"
    assert row["GLC"] == "7.49; 6.08"


def test_all_flags_can_be_positive_but_only_binary():
    text = (
        "危重 自动出院 AECOPD 肺动脉高压 动脉粥样硬化 CKD 脾大 肝性脑病 "
        "上消化道出血 腹腔积液 高血压病3级 高脂血症 2型糖尿病 肝硬化 "
        "肠梗阻 结肠癌 胆囊炎 贫血 阑尾炎 溃疡 尿路感染"
    )
    row = M.extract_record(text, "p3")
    assert all(row[col] == 1 for col in FLAGS)


def test_dizziness_alone_does_not_set_he_flag():
    row = M.extract_record("主诉：头晕、头痛。", "p4")
    assert row["HE"] == 0


def test_read_text_encoding_fallback_and_normalisation(tmp_path):
    p_gbk = tmp_path / "gbk.txt"
    p_gbk.write_bytes("姓名：\r\n张三\n".encode("gbk"))
    assert M.read_text(p_gbk) == "姓名：\n张三\n"
    assert M.read_text(p_gbk, "ANSI") == "姓名：\n张三\n"

    p_utf = tmp_path / "utf8.txt"
    p_utf.write_bytes("姓名：\xa0张三\n".encode("utf-8-sig"))
    assert M.read_text(p_utf) == "姓名： 张三\n"


def test_cli_help_and_invalid_output(tmp_path, capsys):
    with pytest.raises(SystemExit) as excinfo:
        M.main(["--help"])
    assert excinfo.value.code == 0
    assert "usage:" in capsys.readouterr().out

    src = tmp_path / "empty"
    src.mkdir()
    out = tmp_path / "out.txt"
    assert M.main(["--input", str(src), "--output", str(out)]) == 1
    assert not out.exists()
    assert "--output must end with .xlsx or .csv" in capsys.readouterr().err


def test_cli_csv_xlsx_columns_and_pattern(tmp_path, capsys):
    src = tmp_path / "in"
    src.mkdir()
    (src / "p1.txt").write_bytes(
        "姓名：\n张三\n当前64岁\n丙氨酸氨基转移酶40 U/L\n".encode("gbk")
    )
    (src / "p2.txt").write_bytes("空文件\n".encode("utf-8-sig"))
    (src / "ignore.md").write_text("not an input\n", encoding="utf-8")

    out_csv = tmp_path / "out.csv"
    assert M.main(["--input", str(src), "--output", str(out_csv)]) == 0
    df = pd.read_csv(out_csv, dtype=str, keep_default_na=False)
    assert list(df.columns) == LEGACY_COLUMNS
    assert len(df) == 2
    assert df["id"].tolist() == ["p1", "p2"]
    assert df.loc[0, "name"] == "张三"
    assert df.loc[0, "age"] == "64"
    assert df.loc[0, "ALT"] == "40"
    assert df.loc[1, "name"] == ""
    assert df.loc[1, "die"] == "0"

    out_xlsx = tmp_path / "out.xlsx"
    assert M.main(["--input", str(src), "--output", str(out_xlsx)]) == 0
    df_x = pd.read_excel(out_xlsx, dtype=str, keep_default_na=False)
    assert list(df_x.columns) == LEGACY_COLUMNS
    assert len(df_x) == 2
    assert df_x.loc[0, "ALT"] == "40"

    out_md = tmp_path / "md.csv"
    assert M.main(
        ["--input", str(src), "--output", str(out_md), "--pattern", "*.md"]
    ) == 0
    df_md = pd.read_csv(out_md, dtype=str, keep_default_na=False)
    assert df_md["id"].tolist() == ["ignore"]

    bad_out = tmp_path / "bad.csv"
    assert M.main(["--input", str(tmp_path / "missing"), "--output", str(bad_out)]) == 1
    assert "no input files" in capsys.readouterr().err
    assert not bad_out.exists()
