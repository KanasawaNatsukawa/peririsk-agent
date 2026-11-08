"""完整报告 Word 导出的回归测试。"""

from io import BytesIO
import unittest
from zipfile import ZipFile

from report_export import (
    build_report_docx,
    extract_report_sections,
    extract_section_points,
)


REPORT = """# 术前风险评估报告

## 一、风险评估

1. 患者马超，**收缩压124 mmHg**。（依据：病历工具）

## 二、麻醉关注点

1. 存在**困难气道**，需要预案。（依据：ASA 分级规则）

## 三、建议

1. 按 **ASA I级** 进行常规术前准备。（依据：ASA 分级规则）

2. 做好**困难气道**相关器械和人员准备，并按医嘱持续监测生命体征。（依据：ASA 分级规则）
"""


class TestReportExport(unittest.TestCase):
    def test_extract_report_sections(self):
        sections = dict(extract_report_sections(REPORT))
        self.assertEqual(set(sections), {"风险评估", "麻醉关注点", "建议"})
        self.assertEqual(len(sections["风险评估"]), 1)
        self.assertEqual(len(sections["建议"]), 2)
        self.assertTrue(sections["建议"][0].startswith("按 ASA I级"))
        self.assertIn("困难气道", sections["建议"][1])

    def test_inline_numbering_is_split_into_points(self):
        report = REPORT.replace(
            "1. 按 **ASA I级** 进行常规术前准备。（依据：ASA 分级规则）"
            "\n\n2. 做好",
            "1. 按 **ASA I级** 进行常规术前准备。"
            "（依据：ASA 分级规则） 2. 做好",
        )
        points = extract_section_points(report, "建议")
        self.assertEqual(len(points), 2)

    def test_docx_contains_complete_report(self):
        data = build_report_docx(REPORT, "马超")
        self.assertTrue(data.startswith(b"PK"))

        with ZipFile(BytesIO(data)) as archive:
            names = set(archive.namelist())
            self.assertIn("word/document.xml", names)
            self.assertIn("word/styles.xml", names)
            self.assertIn("[Content_Types].xml", names)

            document = archive.read("word/document.xml").decode("utf-8")
            self.assertIn("术前风险评估报告", document)
            self.assertIn("患者：马超", document)
            self.assertIn("一、风险评估", document)
            self.assertIn("二、麻醉关注点", document)
            self.assertIn("三、建议", document)
            self.assertIn("收缩压124 mmHg", document)
            self.assertIn("按 ", document)
            self.assertIn("ASA I级", document)
            self.assertIn("困难气道", document)
            self.assertIn('w:line="240"', document)

    def test_docx_rejects_incomplete_report(self):
        with self.assertRaises(ValueError):
            build_report_docx("# 报告\n\n没有完整章节。", "马超")


if __name__ == "__main__":
    unittest.main()
