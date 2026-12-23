"""tools/office: the bundled OOXML XSD schemas must make validate.py work out of the box.

Regression: validate.py resolves tools/office/schemas/... but the 39-file XSD bundle was
never tracked, so any .docx carrying word/numbering.xml failed in _validate_single_file_xsd
with FileNotFoundError. These tests build a tiny .docx that contains word/numbering.xml and
run validate.py end to end, without depending on any machine-local path.

WPS Office also writes w:qFormat before w:uiPriority inside w:style. That order is
semantically equivalent in Word but violates the schema's CT_Style sequence, so the
validator normalizes that one element before XSD validation.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OFFICE = ROOT / "tools" / "office"
VALIDATE = OFFICE / "validate.py"
SCHEMAS = OFFICE / "schemas"

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>
"""

ROOT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>
"""

DOCUMENT_RELS = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/numbering" Target="numbering.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>
"""

DOCUMENT = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="{W_NS}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <w:body>
    <w:p>
      <w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr>
      <w:r><w:t>Numbered item</w:t></w:r>
    </w:p>
    <w:sectPr>
      <w:pgSz w:w="11906" w:h="16838"/>
      <w:pgMar w:top="1440" w:right="1800" w:bottom="1440" w:left="1800" w:header="851" w:footer="992" w:gutter="0"/>
    </w:sectPr>
  </w:body>
</w:document>
"""

NUMBERING = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:numbering xmlns:w="{W_NS}">
  <w:abstractNum w:abstractNumId="0">
    <w:multiLevelType w:val="hybridMultilevel"/>
    <w:lvl w:ilvl="0">
      <w:start w:val="1"/>
      <w:numFmt w:val="decimal"/>
      <w:lvlText w:val="%1."/>
      <w:lvlJc w:val="left"/>
    </w:lvl>
  </w:abstractNum>
  <w:num w:numId="1">
    <w:abstractNumId w:val="0"/>
  </w:num>
</w:numbering>
"""

STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{W_NS}">
  <w:style w:type="paragraph" w:default="1" w:styleId="Normal">
    <w:name w:val="Normal"/>
    <w:qFormat/>
    <w:uiPriority w:val="0"/>
  </w:style>
</w:styles>
"""

INVALID_STYLES = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{W_NS}">
  <w:style w:type="paragraph" w:styleId="Bad">
    <w:name w:val="Bad"/>
    <w:qFormat/>
    <w:uiPriority w:val="0"/>
    <w:bogus/>
  </w:style>
</w:styles>
"""


def _write_numbering_docx(path: Path, styles_xml: str = STYLES) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", CONTENT_TYPES)
        zf.writestr("_rels/.rels", ROOT_RELS)
        zf.writestr("word/document.xml", DOCUMENT)
        zf.writestr("word/numbering.xml", NUMBERING)
        zf.writestr("word/styles.xml", styles_xml)
        zf.writestr("word/_rels/document.xml.rels", DOCUMENT_RELS)


def _run(validate_script: Path, *args: str) -> subprocess.CompletedProcess[str]:
    # validate.py prints "Paragraphs: n → m"; keep the child's stdio UTF-8 so a
    # cp1252 Windows CI console can encode it.
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-B", str(validate_script), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        env=env,
    )


def _copy_office_without_schemas(tmp_path: Path) -> Path:
    tool_dir = tmp_path / "office_without_schemas"
    tool_dir.mkdir()
    shutil.copy2(VALIDATE, tool_dir / "validate.py")
    shutil.copytree(OFFICE / "validators", tool_dir / "validators")
    return tool_dir / "validate.py"


def test_schema_bundle_is_present_and_complete():
    assert SCHEMAS.is_dir()
    assert len(list(SCHEMAS.rglob("*.xsd"))) == 39
    for rel in (
        "ISO-IEC29500-4_2016/wml.xsd",
        "ecma/fouth-edition/opc-contentTypes.xsd",
        "ecma/fouth-edition/opc-relationships.xsd",
        "mce/mc.xsd",
        "microsoft/wml-2012.xsd",
    ):
        assert (SCHEMAS / rel).is_file(), rel


def test_validate_numbering_docx_passes_with_bundled_schemas(tmp_path):
    docx_path = tmp_path / "numbering.docx"
    _write_numbering_docx(docx_path)
    with zipfile.ZipFile(docx_path) as zf:
        assert "word/numbering.xml" in zf.namelist()

    result = _run(VALIDATE, str(docx_path))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "All validations PASSED!" in result.stdout
    assert "Missing schema file" not in result.stdout + result.stderr


def test_wps_style_order_passes_bare_validate(tmp_path):
    docx_path = tmp_path / "wps_style_order.docx"
    _write_numbering_docx(docx_path)

    result = _run(VALIDATE, str(docx_path))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "All validations PASSED!" in result.stdout


def test_invalid_style_xml_still_fails(tmp_path):
    docx_path = tmp_path / "invalid_style.docx"
    _write_numbering_docx(docx_path, styles_xml=INVALID_STYLES)

    result = _run(VALIDATE, str(docx_path))
    assert result.returncode == 1
    assert "styles.xml" in result.stdout
    assert "All validations PASSED!" not in result.stdout


def test_missing_schema_bundle_fails_loud(tmp_path):
    docx_path = tmp_path / "numbering.docx"
    _write_numbering_docx(docx_path)
    validate_script = _copy_office_without_schemas(tmp_path)

    result = _run(validate_script, str(docx_path))
    assert result.returncode == 1
    assert "Missing schema file" in result.stdout
    assert "All validations PASSED!" not in result.stdout


def test_missing_schema_not_cancelled_by_original(tmp_path):
    docx_path = tmp_path / "numbering.docx"
    _write_numbering_docx(docx_path)
    validate_script = _copy_office_without_schemas(tmp_path)

    result = _run(
        validate_script,
        str(docx_path),
        "--original",
        str(docx_path),
        "--author",
        "Aitee",
    )
    assert result.returncode == 1
    assert "Missing schema file" in result.stdout
    assert "All validations PASSED!" not in result.stdout
