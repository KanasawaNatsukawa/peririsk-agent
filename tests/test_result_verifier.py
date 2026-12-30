"""最终结果权威结论与模型事实核对测试。"""

import unittest

from preop_ledger import build_preop_ledger
from result_verifier import (
    authoritative_markdown,
    build_authoritative_result,
    build_claim_correction_message,
    verify_report_claims,
)


def complete_patient():
    return {
        "姓名": "测试患者",
        "年龄": 60,
        "冠心病": False,
        "糖尿病": False,
        "肾功能不全": False,
        "病情不稳定": False,
        "收缩压": 130,
        "BMI": 24.0,
        "活动性恶性肿瘤": False,
        "急诊手术": False,
        "困难气道": False,
        "当前用药": "无长期用药",
        "过敏史": "否认药物过敏",
        "既往检查结果": "近期检查已提供",
        "手术名称": "测试手术",
        "手术等级": "中危手术",
        "活动耐量": "正常",
    }


def evidence(hr=91.0, monitor=93.5, stable=True, grade="II 级（轻度系统性疾病）"):
    return {
        "patient": complete_patient(),
        "data_quality": {"波形质量": "通过", "是否可以继续分析": True},
        "waveform": {
            "算法心率": hr,
            "监护仪对照心率": monitor,
            "检测心跳次数": int(hr),
        },
        "stability": {
            "最大心率差": 1.0,
            "是否稳定": stable,
            "各窗口结果": [
                {"窗口秒": 30, "算法心率": hr - 0.5},
                {"窗口秒": 60, "算法心率": hr},
            ],
        },
        "asa": {
            "ASA分级": grade,
            "急诊标识": "无",
            "困难气道关注": "无",
        },
    }


class TestAuthoritativeResult(unittest.TestCase):
    def test_within_threshold_is_engineering_consistency_not_clinical_accuracy(self):
        ledger = build_preop_ledger(complete_patient())
        result = build_authoritative_result(
            evidence(hr=91.0, monitor=93.5),
            ledger,
            "full_assessment",
        )
        self.assertEqual(result["status"], "verified_in_scope")
        hr = result["heart_rate"]
        self.assertTrue(hr["within_tolerance"])
        self.assertEqual(hr["absolute_difference"], 2.5)
        text = authoritative_markdown(result)
        self.assertIn("权威结论", text)
        self.assertIn("未超过预设工程阈值", text)
        self.assertIn("不等同完整临床风险", text)

    def test_over_threshold_sets_manual_review_warning(self):
        ledger = build_preop_ledger(complete_patient())
        result = build_authoritative_result(
            evidence(hr=90.0, monitor=94.0, stable=False),
            ledger,
            "full_assessment",
        )
        self.assertEqual(result["status"], "verified_with_manual_review_flags")
        self.assertFalse(result["heart_rate"]["within_tolerance"])
        self.assertEqual(result["heart_rate"]["status"], "manual_review_required")
        self.assertTrue(result["warnings"])
        self.assertIn("需人工复核", authoritative_markdown(result))

    def test_authoritative_result_contains_rule_grade_and_modifiers(self):
        ledger = build_preop_ledger(complete_patient())
        result = build_authoritative_result(
            evidence(grade="II 级（轻度系统性疾病）"),
            ledger,
            "full_assessment",
        )
        self.assertEqual(result["asa"]["grade"], "II 级（轻度系统性疾病）")
        self.assertIn("简化 ASA 规则输出", result["asa"]["message"])


class TestReportClaimVerification(unittest.TestCase):
    def setUp(self):
        self.ev = evidence()
        self.ledger = build_preop_ledger(self.ev["patient"])
        self.valid = """## 一、风险评估
患者年龄60岁，收缩压130mmHg，BMI 24.0。（依据：病历工具）
算法心率91.0次/分，监护仪对照心率93.5次/分。（依据：心率工具）

## 二、麻醉关注点
简化 ASA 分级为II级。（依据：ASA 分级规则）

## 三、建议
结合规则关注变化。（依据：ASA 分级规则）
"""

    def test_matching_numbers_and_grade_pass(self):
        result = verify_report_claims(
            self.valid,
            self.ev,
            self.ledger,
            "full_assessment",
        )
        self.assertTrue(result["通过"], result["问题"])
        statuses = {item["项目"]: item["状态"] for item in result["核对项"]}
        self.assertEqual(statuses["算法心率"], "一致")
        self.assertEqual(statuses["ASA 分级"], "一致")

    def test_wrong_heart_rate_is_rejected(self):
        bad = self.valid.replace("算法心率91.0", "算法心率99.0")
        result = verify_report_claims(
            bad, self.ev, self.ledger, "full_assessment"
        )
        self.assertFalse(result["通过"])
        self.assertTrue(any("算法心率与工具证据不一致" in x for x in result["问题"]))

    def test_wrong_asa_grade_is_rejected(self):
        bad = self.valid.replace("ASA 分级为II级", "ASA 分级为III级")
        result = verify_report_claims(
            bad, self.ev, self.ledger, "full_assessment"
        )
        self.assertFalse(result["通过"])
        self.assertTrue(any("ASA 分级与规则工具不一致" in x for x in result["问题"]))

    def test_missing_asa_conclusion_is_rejected(self):
        bad = self.valid.replace("简化 ASA 分级为II级。", "按规则完成关注。")
        result = verify_report_claims(
            bad, self.ev, self.ledger, "full_assessment"
        )
        self.assertFalse(result["通过"])
        self.assertTrue(any("未找到 ASA 分级结论" in x for x in result["问题"]))

    def test_invented_patient_number_is_rejected(self):
        bad = self.valid.replace("BMI 24.0", "BMI 31.5")
        result = verify_report_claims(
            bad, self.ev, self.ledger, "full_assessment"
        )
        self.assertFalse(result["通过"])
        self.assertTrue(any("BMI与工具证据不一致" in x for x in result["问题"]))

    def test_internal_heart_rate_alias_rejected(self):
        bad = self.valid.replace("监护仪对照心率93.5", "PLETH_HR 93.5")
        result = verify_report_claims(
            bad, self.ev, self.ledger, "full_assessment"
        )
        self.assertFalse(result["通过"])
        self.assertTrue(any("内部心率字段简称" in x for x in result["问题"]))

    def test_quick_mode_cannot_smuggle_asa(self):
        bad = "算法心率91.0次/分，监护仪对照心率93.5次/分，ASA III级。"
        result = verify_report_claims(
            bad, self.ev, self.ledger, "quick_hr"
        )
        self.assertFalse(result["通过"])
        self.assertTrue(any("越界" in x for x in result["问题"]))

    def test_review_draft_must_include_correct_max_difference(self):
        bad = (
            "算法心率91.0次/分，监护仪对照心率93.5次/分，"
            "最大心率差2.0次/分，结果稳定。"
        )
        result = verify_report_claims(
            bad, self.ev, self.ledger, "discrepancy_review"
        )
        self.assertFalse(result["通过"])
        self.assertTrue(any("最大心率差与工具证据不一致" in x for x in result["问题"]))

    def test_correction_message_names_problems(self):
        bad = self.valid.replace("算法心率91.0", "算法心率100.0")
        validation = verify_report_claims(
            bad, self.ev, self.ledger, "full_assessment"
        )
        message = build_claim_correction_message(validation)
        self.assertIn("事实核对未通过", message)
        self.assertIn("算法心率与工具证据不一致", message)


if __name__ == "__main__":
    unittest.main()
