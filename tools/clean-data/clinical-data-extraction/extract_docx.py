#!/usr/bin/env python3
"""extract_docx.py - docx 文档批量提取（模板）

功能：遍历目录下所有 .docx，复用患者信息/检验字段字典做标签锚定提取。
依赖：python-docx；字段规则来自同目录 extract_patient_data.py。
用法：修改配置后运行。
"""

import csv
import os
import sys
from pathlib import Path

from docx import Document

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from extract_patient_data import (  # noqa: E402
    extract_patient_info,
    normalize_text,
    output_fields,
)

# ==================== 配置区（软编码，置顶） ====================
# 2026-11 t1823u: 公开仓不留本机盘符；env 可覆盖，默认相对当前工作目录。
DOCX_DIR = os.environ.get("CLN_DOCX_DIR", "data/cln/docx")  # 源目录（含 .docx）
OUTPUT_CSV = os.environ.get("CLN_DOCX_OUTPUT", "out/docx_extract.csv")  # 输出 CSV
RECURSIVE = True                       # 是否递归子文件夹
# ================================================================


def extract_docx(file_path: Path):
    """提取单个 docx 内容（段落 + 表格单元格文本）。"""
    doc = Document(str(file_path))
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            parts.append("\t".join(cell.text for cell in row.cells))
    return normalize_text("\n".join(parts))


def main():
    src = Path(DOCX_DIR)
    records = []

    pattern = "**/*.docx" if RECURSIVE else "*.docx"
    for file in sorted(src.glob(pattern)):
        try:
            text = extract_docx(file)
            row = extract_patient_info(text)
            row["文件路径"] = str(file)
            records.append(row)
            print(f"✅ {file.name}: {row.get('姓名', '')}")
        except Exception as e:
            print(f"❌ {file.name}: {e}")

    if records:
        fieldnames = output_fields("文件路径")
        Path(OUTPUT_CSV).parent.mkdir(parents=True, exist_ok=True)
        with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(records)
        print(f"✅ 已写入 {OUTPUT_CSV}，共 {len(records)} 条")


if __name__ == "__main__":
    main()
