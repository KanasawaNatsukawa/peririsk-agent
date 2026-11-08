"""把完整术前风险评估报告导出为可打印 Word 文档。"""

from datetime import datetime, timezone
from io import BytesIO
import re
from zipfile import ZIP_DEFLATED, ZipFile
from xml.sax.saxutils import escape

from report_guard import (
    EVIDENCE_PATTERN,
    KEY_FACT_PATTERN,
    REQUIRED_SECTIONS,
    extract_section,
)


W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def extract_section_points(report, section):
    """把一个报告章节拆成可直接打印的分点。"""
    body = extract_section(report, section)
    if not body:
        return []

    body = re.sub(r"\s+(?=\d+[.、]\s+)", "\n", body)
    points = []
    for block in re.split(r"\n\s*\n|(?=^\d+[.、]\s*)", body, flags=re.MULTILINE):
        text = " ".join(
            line.strip()
            for line in block.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        )
        text = re.sub(r"^(?:\d+[.、]\s*|[-*•·]\s*)", "", text).strip()
        text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
        if text:
            points.append(text)
    return points


def extract_report_sections(report):
    """按固定顺序返回完整报告各章节的分点。"""
    return [
        (section, extract_section_points(report, section))
        for section in REQUIRED_SECTIONS
    ]


def _run_xml(
    text,
    *,
    bold=False,
    underline=False,
    italic=False,
    color=None,
    size=24,
):
    props = [
        '<w:rFonts w:ascii="Microsoft YaHei" '
        'w:hAnsi="Microsoft YaHei" w:eastAsia="Microsoft YaHei"/>',
        f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/>',
    ]
    if bold:
        props.append("<w:b/>")
    if underline:
        props.append('<w:u w:val="single"/>')
    if italic:
        props.append("<w:i/>")
    if color:
        props.append(f'<w:color w:val="{color}"/>')
    return (
        "<w:r><w:rPr>"
        + "".join(props)
        + f'</w:rPr><w:t xml:space="preserve">{escape(text)}</w:t></w:r>'
    )


def _paragraph_xml(
    text,
    *,
    style=None,
    before=0,
    after=160,
    left_indent=None,
    hanging=None,
    keep_next=False,
    align=None,
):
    props = [
        f'<w:spacing w:before="{before}" w:after="{after}" '
        'w:line="240" w:lineRule="auto"/>',
    ]
    if style:
        props.insert(0, f'<w:pStyle w:val="{style}"/>')
    if left_indent is not None:
        indent = f'<w:ind w:left="{left_indent}"'
        if hanging is not None:
            indent += f' w:hanging="{hanging}"'
        props.append(indent + "/>")
    if keep_next:
        props.append("<w:keepNext/>")
    if align:
        props.append(f'<w:jc w:val="{align}"/>')
    return f"<w:p><w:pPr>{''.join(props)}</w:pPr>{text}</w:p>"


def _highlighted_runs(text):
    """保留关键事实的加粗下划线，并把依据显示为灰色小字。"""
    cleaned = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    evidence_match = EVIDENCE_PATTERN.search(cleaned)
    if evidence_match:
        conclusion = cleaned[:evidence_match.start()]
        evidence = cleaned[evidence_match.start():]
    else:
        conclusion = cleaned
        evidence = ""

    runs = []
    cursor = 0
    for match in KEY_FACT_PATTERN.finditer(conclusion):
        if match.start() > cursor:
            runs.append(_run_xml(conclusion[cursor:match.start()]))
        runs.append(
            _run_xml(
                match.group(0),
                bold=True,
                underline=True,
            )
        )
        cursor = match.end()
    if cursor < len(conclusion):
        runs.append(_run_xml(conclusion[cursor:]))
    if evidence:
        runs.append(
            _run_xml(
                evidence,
                italic=True,
                color="666666",
                size=19,
            )
        )
    return "".join(runs)


def _document_xml(patient_name, sections, generated_at):
    body = [
        _paragraph_xml(
            _run_xml("术前风险评估报告", size=36, bold=True),
            style="Title",
            align="center",
            after=220,
        ),
        _paragraph_xml(
            _run_xml(f"患者：{patient_name}", size=22, color="444444"),
            after=60,
        ),
        _paragraph_xml(
            _run_xml(
                f"生成时间：{generated_at:%Y年%m月%d日 %H:%M}",
                size=19,
                color="666666",
            ),
            after=120,
        ),
        _paragraph_xml(
            _run_xml(
                "来源：PeriRisk Agent 术前风险评估报告",
                size=19,
                color="666666",
            ),
            after=260,
        ),
    ]

    section_numbers = "一二三四五六七八九十"
    for section_index, (section_name, points) in enumerate(sections):
        heading = (
            f"{section_numbers[section_index]}、{section_name}"
            if section_index < len(section_numbers)
            else section_name
        )
        body.append(
            _paragraph_xml(
                _run_xml(heading, size=28, bold=True),
                before=260,
                after=120,
                keep_next=True,
            )
        )
        for index, point in enumerate(points, 1):
            body.append(
                _paragraph_xml(
                    _run_xml(f"{index}. ", bold=True)
                    + _highlighted_runs(point),
                    left_indent=420,
                    hanging=300,
                    after=160,
                )
            )

    body.append(
        _paragraph_xml(
            _run_xml(
                "说明：本报告用于围术期风险沟通和打印留档，不替代医生判断。"
                "ASA 分级为教学简化规则，不构成医疗器械输出或医疗建议。",
                size=19,
                color="666666",
            ),
            before=300,
            after=0,
        )
    )

    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{W_NS}" xmlns:r="{R_NS}"><w:body>'
        + "".join(body)
        + (
            '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
            '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" '
            'w:left="1440" w:header="720" w:footer="720" w:gutter="0"/>'
            '</w:sectPr>'
        )
        + "</w:body></w:document>"
    )


def build_report_docx(report, patient_name, generated_at=None):
    """生成包含完整三段式报告的 DOCX 字节。"""
    sections = extract_report_sections(report)
    if not all(points for _, points in sections):
        raise ValueError("报告中未找到完整的风险评估、麻醉关注点或建议章节")

    generated_at = generated_at or datetime.now().astimezone()
    created = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    content_types = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
  <Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>
  <Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>
</Types>"""
    package_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>
  <Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>
</Relationships>"""
    document_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""
    styles = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="{W_NS}">
  <w:docDefaults>
    <w:rPrDefault><w:rPr>
      <w:rFonts w:ascii="Microsoft YaHei" w:hAnsi="Microsoft YaHei" w:eastAsia="Microsoft YaHei"/>
      <w:sz w:val="24"/><w:szCs w:val="24"/><w:color w:val="000000"/>
    </w:rPr></w:rPrDefault>
  </w:docDefaults>
  <w:style w:type="paragraph" w:default="1" w:styleId="Normal">
    <w:name w:val="Normal"/><w:qFormat/>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Title">
    <w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>
    <w:rPr><w:b/><w:sz w:val="36"/><w:color w:val="000000"/></w:rPr>
  </w:style>
  <w:style w:type="paragraph" w:styleId="Heading1">
    <w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>
    <w:rPr><w:b/><w:sz w:val="28"/><w:color w:val="000000"/></w:rPr>
  </w:style>
</w:styles>"""
    core = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <dc:title>术前风险评估报告</dc:title>
  <dc:subject>PeriRisk Agent 围术期术前风险评估报告</dc:subject>
  <dc:creator>PeriRisk Agent</dc:creator>
  <dcterms:created xsi:type="dcterms:W3CDTF">{created}</dcterms:created>
  <dcterms:modified xsi:type="dcterms:W3CDTF">{created}</dcterms:modified>
</cp:coreProperties>"""
    app = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">
  <Application>PeriRisk Agent</Application>
</Properties>"""

    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", package_rels)
        archive.writestr(
            "word/document.xml",
            _document_xml(patient_name, sections, generated_at),
        )
        archive.writestr("word/styles.xml", styles)
        archive.writestr("word/_rels/document.xml.rels", document_rels)
        archive.writestr("docProps/core.xml", core)
        archive.writestr("docProps/app.xml", app)
    return output.getvalue()
