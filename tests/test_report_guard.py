"""最终报告程序化校验的回归测试。"""

import unittest

from report_guard import highlight_key_facts, normalize_report_style, validate_report


VALID_REPORT = """## 一、风险评估
患者收缩压146mmHg，需关注血压管理。（依据：病历工具）
算法心率85.0次/分，监护仪对照心率86.2次/分，两者基本一致。（依据：心率工具）

## 二、麻醉关注点
术中持续监测血压与心率。（依据：ASA 分级规则）

## 三、建议
按ASA II级进行常规术前准备。（依据：ASA 分级规则）
"""


class TestReportGuard(unittest.TestCase):
    def test_valid_report_passes(self):
        result = validate_report(VALID_REPORT)
        self.assertTrue(result["通过"])
        self.assertEqual(result["问题"], [])

    def test_forbidden_field_fails(self):
        report = VALID_REPORT.replace(
            "患者收缩压146mmHg",
            "患者为男性，舒张压90mmHg，收缩压146mmHg",
        )
        result = validate_report(report)
        self.assertFalse(result["通过"])
        self.assertTrue(any("禁止字段" in issue for issue in result["问题"]))

    def test_markdown_numbered_sections_pass(self):
        report = VALID_REPORT.replace(
            "【风险评估】",
            "## 一、风险评估",
        ).replace(
            "【麻醉关注点】",
            "## 二、麻醉关注点",
        ).replace(
            "【建议】",
            "## 三、建议",
        )
        result = validate_report(report)
        self.assertTrue(result["通过"], result["问题"])

    def test_bold_numbered_sections_pass(self):
        report = VALID_REPORT.replace(
            "【风险评估】",
            "**一、风险评估**",
        ).replace(
            "【麻醉关注点】",
            "**二、麻醉关注点**",
        ).replace(
            "【建议】",
            "**三、建议**",
        )
        result = validate_report(report)
        self.assertTrue(result["通过"], result["问题"])

    def test_title_alone_does_not_count_as_section(self):
        report = "# 术前风险评估报告\n\n- 没有正文依据。"
        result = validate_report(report)
        self.assertFalse(result["通过"])
        self.assertTrue(any("缺少必需章节" in issue for issue in result["问题"]))

    def test_missing_section_and_evidence_fail(self):
        report = """【风险评估】
- 患者收缩压146mmHg。

【建议】
- 进行常规术前准备。
"""
        result = validate_report(report)
        self.assertFalse(result["通过"])
        self.assertTrue(any("缺少必需章节" in issue for issue in result["问题"]))
        self.assertGreater(result["缺少证据章节数"], 0)

    def test_key_facts_are_bold_without_changing_evidence(self):
        rendered = highlight_key_facts(VALID_REPORT)
        self.assertIn("<u><strong>收缩压146mmHg</strong></u>", rendered)
        self.assertIn("<u><strong>算法心率85.0次/分</strong></u>", rendered)
        self.assertIn("<u><strong>监护仪对照心率86.2次/分</strong></u>", rendered)
        self.assertIn(
            "（依据：病历工具）",
            rendered,
        )
        self.assertNotIn("<u><strong>146mmHg</strong></u>", rendered)

    def test_asa_and_airway_facts_are_bold(self):
        report = (
            "- **ASA分级为I级（健康）**，但存在困难气道，需要困难气道预案。"
            "（依据：ASA 分级规则返回 ASA分级为I级（健康））"
        )
        rendered = highlight_key_facts(report)
        self.assertIn(
            "<u><strong>ASA分级为I级（健康）</strong></u>",
            rendered,
        )
        self.assertIn("<u><strong>困难气道</strong></u>", rendered)
        self.assertEqual(
            rendered.count("<u><strong>ASA分级为I级（健康）</strong></u>"),
            1,
        )

    def test_internal_heart_rate_aliases_fail(self):
        report = VALID_REPORT.replace("监护仪对照心率", "PLETH_HR")
        result = validate_report(report)
        self.assertFalse(result["通过"])
        self.assertTrue(any("内部简称" in issue for issue in result["问题"]))

    def test_normalize_report_removes_bullets_and_repeated_evidence(self):
        report = """## 一、风险评估
- 收缩压146mmHg。（依据：病历工具返回收缩压146mmHg）
- 数据质量正常。（依据：数据检查工具返回质量正常）
- 算法心率85.0次/分。（依据：心率工具返回算法心率85.0）

## 二、麻醉关注点
持续监测。（依据：ASA 分级规则）

## 三、建议
常规准备。（依据：ASA 分级规则）
"""
        normalized = normalize_report_style(report)
        self.assertNotIn("\n- ", normalized)
        self.assertNotIn("返回", normalized)
        self.assertLessEqual(normalized.count("（依据："), 6)
        self.assertIn("1. 收缩压146mmHg", normalized)
        self.assertIn("2. 数据质量正常", normalized)
        self.assertIn("3. 算法心率85.0次/分", normalized)

    def test_normalize_report_removes_middle_dot_bullets(self):
        report = """## 一、风险评估
·患者收缩压146mmHg。（依据：病历工具）

## 二、麻醉关注点
·持续监测血压。（依据：ASA 分级规则）

## 三、建议
·常规术前准备。（依据：ASA 分级规则）
"""
        normalized = normalize_report_style(report)
        self.assertNotIn("·患者", normalized)
        self.assertNotIn("·持续", normalized)
        self.assertNotIn("·常规", normalized)
        self.assertIn("1. 患者收缩压146mmHg", normalized)

    def test_normalize_report_keeps_only_monitor_heart_rate(self):
        report = """## 一、风险评估
算法心率91.0次/分，PLETH_HR 93.5次/分，综合HR 92.7次/分，监护仪对照心率93.5次/分。（依据：心率工具）

## 二、麻醉关注点
心率基本一致。（依据：心率工具）

## 三、建议
常规准备。（依据：ASA 分级规则）
"""
        normalized = normalize_report_style(report)
        self.assertIn("监护仪对照心率93.5次/分", normalized)
        self.assertNotIn("PLETH_HR", normalized)
        self.assertNotIn("综合HR", normalized)

    def test_key_fact_rendering_escapes_model_html(self):
        rendered = highlight_key_facts(
            "收缩压124 mmHg。<script>alert(1)</script>（依据：病历工具）"
        )
        self.assertIn("<u><strong>收缩压124 mmHg</strong></u>", rendered)
        self.assertIn("&lt;script&gt;", rendered)
        self.assertNotIn("<script>", rendered)
