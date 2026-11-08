"""最终报告的程序化安全检查。

系统提示词要求模型只引用工具字段并附依据，但提示词属于软约束。
本模块在报告返回后进行确定性检查，发现明显违规时触发一次模型纠正。
"""

import html
import re


REQUIRED_SECTIONS = ("风险评估", "麻醉关注点", "建议")
FORBIDDEN_TERMS = (
    "男性",
    "女性",
    "舒张压",
    "高血压诊断",
    "冠脉造影",
    "冠状动脉造影",
)
SECTION_NAMES = "|".join(re.escape(section) for section in REQUIRED_SECTIONS)
SECTION_HEADING_PATTERN = re.compile(
    rf"^\s*(?:#{{1,6}}\s*)?(?:\*\*)?"
    rf"(?:[一二三四五六七八九十0-9]+[、.．]?\s*)?"
    rf"(?P<section>{SECTION_NAMES})(?:\*\*)?\s*$",
    flags=re.MULTILINE,
)
EVIDENCE_PATTERN = re.compile(r"[（(]依据[：:][^）)\n]*[）)]")
BULLET_PREFIX_PATTERN = re.compile(r"^\s*(?:[-*•·]\s*)")
REDUNDANT_HEART_RATE_PATTERN = re.compile(
    r"PLETH_HR|综合\s*HR|(?<![A-Za-z])HR\s*(?=\d)",
    flags=re.IGNORECASE,
)
HEART_RATE_ALIAS_SEGMENT_PATTERN = re.compile(
    r"(?:PLETH_HR|综合\s*HR|(?<![A-Za-z])HR)"
    r"\s*\d+(?:\.\d+)?\s*次/分\s*[、，,；;]?\s*",
    flags=re.IGNORECASE,
)
KEY_FACT_PATTERN = re.compile(
    r"(?:"
    r"收缩压\s*\d+(?:\.\d+)?\s*mmHg"
    r"|BMI\s*\d+(?:\.\d+)?\s*kg/m²"
    r"|算法心率\s*\d+(?:\.\d+)?\s*次/分"
    r"|监护仪对照心率\s*\d+(?:\.\d+)?\s*次/分"
    r"|PLETH_HR\s*\d+(?:\.\d+)?\s*次/分"
    r"|综合\s*HR\s*\d+(?:\.\d+)?\s*次/分"
    r"|选择窗口第\s*\d+\s*秒至第\s*\d+\s*秒"
    r"|ASA\s*分[级級]\s*(?:为|：|:)?\s*(?:[IVX]+|[一二三四五1-5])\s*级?"
      r"(?:（[^）]{0,12}）|\([^)]{0,12}\))?"
    r"|困难气道(?:关注|需预案|需要预案)?"
    r"|活动性恶性肿瘤"
    r"|急诊标识\s*E"
    r")",
    flags=re.IGNORECASE,
)


def _section_spans(text):
    markers = []
    for section in REQUIRED_SECTIONS:
        bracketed = re.compile(rf"【{re.escape(section)}】")
        for match in bracketed.finditer(text):
            markers.append((match.start(), match.end(), section))
        for match in SECTION_HEADING_PATTERN.finditer(text):
            if match.group("section") == section:
                markers.append((match.start(), match.end(), section))

    markers.sort(key=lambda item: item[0])
    unique_markers = []
    seen = set()
    for marker in markers:
        key = (marker[0], marker[2])
        if key not in seen:
            unique_markers.append(marker)
            seen.add(key)

    spans = []
    for index, (start, body_start, section) in enumerate(unique_markers):
        end = (
            unique_markers[index + 1][0]
            if index + 1 < len(unique_markers)
            else len(text)
        )
        spans.append((start, body_start, end, section))
    return spans


def _compact_evidence(match):
    evidence = match.group(0)
    source_labels = (
        ("病历工具", "病历工具"),
        ("数据检查工具", "数据检查工具"),
        ("数据质量工具", "数据检查工具"),
        ("心率工具", "心率工具"),
        ("窗口稳定性工具", "窗口稳定性工具"),
        ("ASA规则引擎", "ASA 分级规则"),
        ("ASA 分级规则", "ASA 分级规则"),
    )
    for marker, label in source_labels:
        if marker in evidence:
            return f"（依据：{label}）"
    return "（依据：工具返回值）"


def _limit_section_evidence(text, max_per_section=2):
    spans = _section_spans(text)
    if not spans:
        return text

    updated = text
    for _, body_start, end, _ in reversed(spans):
        body = updated[body_start:end]
        matches = list(EVIDENCE_PATTERN.finditer(body))
        for match in reversed(matches[max_per_section:]):
            body = body[:match.start()] + body[match.end():]
        updated = updated[:body_start] + body + updated[end:]
    return updated


def _number_section_paragraphs(text):
    """在每个章节内用 1.、2.、3. 给正文分点。"""
    spans = _section_spans(text)
    if not spans:
        return text

    updated = text
    for _, body_start, end, _ in reversed(spans):
        body = updated[body_start:end].strip()
        if not body:
            continue
        paragraphs = [
            paragraph.strip()
            for paragraph in re.split(r"\n\s*\n", body)
            if paragraph.strip()
        ]
        numbered = []
        for number, paragraph in enumerate(paragraphs, 1):
            paragraph = re.sub(
                r"^(?:[-*•·]\s*|\d+[.、]\s*)",
                "",
                paragraph,
            )
            numbered.append(f"{number}. {paragraph}")
        updated = (
            updated[:body_start]
            + "\n\n"
            + "\n\n".join(numbered)
            + "\n\n"
            + updated[end:]
        )
    return updated


def extract_section(report, section):
    """提取指定报告章节的正文；找不到时返回空字符串。"""
    if section not in REQUIRED_SECTIONS:
        raise ValueError(f"未知章节：{section}")
    text = report or ""
    for _, body_start, end, name in _section_spans(text):
        if name == section:
            return text[body_start:end].strip()
    return ""


def _simplify_heart_rate_terms(text):
    """最终展示时只保留监护仪对照心率。"""
    lines = []
    for line in text.splitlines():
        if "监护仪对照心率" in line:
            simplified = HEART_RATE_ALIAS_SEGMENT_PATTERN.sub("", line)
            simplified = re.sub(r"^[、，,；;]\s*", "", simplified)
            simplified = re.sub(r"([、，,；;])\1+", r"\1", simplified)
        else:
            simplified = re.sub(
                r"PLETH_HR|综合\s*HR|(?<![A-Za-z])HR",
                "监护仪对照心率",
                line,
                flags=re.IGNORECASE,
            )
        lines.append(simplified)
    return "\n".join(lines)


def normalize_report_style(report):
    """将报告整理成简洁的短段落，并压缩重复的工具依据。"""
    simplified = _simplify_heart_rate_terms(report or "")
    compacted = EVIDENCE_PATTERN.sub(_compact_evidence, simplified)
    paragraphs = []
    for line in compacted.splitlines():
        if BULLET_PREFIX_PATTERN.match(line):
            text = BULLET_PREFIX_PATTERN.sub("", line).strip()
            if paragraphs and paragraphs[-1].strip():
                paragraphs.append("")
            paragraphs.append(text)
            paragraphs.append("")
        else:
            paragraphs.append(line.rstrip())
    normalized = _limit_section_evidence("\n".join(paragraphs))
    normalized = _number_section_paragraphs(normalized)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized).strip()
    return normalized


def validate_report(report):
    """返回报告检查结果；不判断临床内容是否正确。"""
    text = report or ""
    issues = []

    section_spans = _section_spans(text)
    present_sections = {span[3] for span in section_spans}
    missing_sections = [
        section for section in REQUIRED_SECTIONS
        if section not in present_sections
    ]
    if missing_sections:
        issues.append("缺少必需章节：" + "、".join(missing_sections))

    forbidden_hits = [
        term for term in FORBIDDEN_TERMS
        if term in text
    ]
    if forbidden_hits:
        issues.append("出现禁止字段：" + "、".join(forbidden_hits))

    if re.search(r"\btrue\b|\bfalse\b", text, flags=re.IGNORECASE):
        issues.append("出现未转换的 true/false")

    if REDUNDANT_HEART_RATE_PATTERN.search(text):
        issues.append(
            "心率字段使用了内部简称；请只写“算法心率”和“监护仪对照心率”"
        )

    missing_evidence_sections = []
    for _, body_start, end, section in section_spans:
        body = text[body_start:end]
        if not EVIDENCE_PATTERN.search(body):
            missing_evidence_sections.append(section)
    if missing_evidence_sections:
        issues.append(
            "以下章节缺少至少一条精简依据："
            + "、".join(missing_evidence_sections)
        )

    paragraph_lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not SECTION_HEADING_PATTERN.match(line)
    ]

    return {
        "通过": not issues,
        "问题": issues,
        "检查结论条数": len(paragraph_lines),
        "缺少证据章节数": len(missing_evidence_sections),
    }


def build_correction_message(validation):
    problems = "；".join(validation["问题"])
    return (
        "程序校验未通过："
        f"{problems}。请重写最终报告，保持三段式结构；"
        "正文使用短段落，不要使用项目符号列表；"
        "每个章节至少附一条精简依据，格式如“（依据：病历工具）”，"
        "不要复述整段工具返回值，不要给每个句子重复依据；"
        "心率只写“算法心率”和“监护仪对照心率”，"
        "不要出现 PLETH_HR、HR 或综合 HR。"
    )


def highlight_key_facts(report):
    """转义模型文本，并给关键事实加粗下划线。"""

    highlighted_lines = []
    for line in (report or "").splitlines():
        safe_line = html.escape(line, quote=False)
        safe_line = re.sub(r"\*\*(.+?)\*\*", r"\1", safe_line)
        evidence_start = min(
            (
                index
                for marker in ("（依据：", "(依据:", "(依据：")
                if (index := safe_line.find(marker)) >= 0
            ),
            default=-1,
        )
        if evidence_start < 0:
            highlighted_lines.append(
                KEY_FACT_PATTERN.sub(
                    lambda match: (
                        "<u><strong>"
                        + match.group(0)
                        + "</strong></u>"
                    ),
                    safe_line,
                )
            )
            continue

        conclusion = safe_line[:evidence_start]
        evidence = safe_line[evidence_start:]
        highlighted_lines.append(
            KEY_FACT_PATTERN.sub(
                lambda match: (
                    "<u><strong>"
                    + match.group(0)
                    + "</strong></u>"
                ),
                conclusion,
            )
            + evidence
        )
    return "\n".join(highlighted_lines)
