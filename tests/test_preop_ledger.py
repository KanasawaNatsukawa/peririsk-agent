"""术前资料核对台账测试。"""

import unittest

import patient
from preop_context import PREOP_CONTEXT
from preop_ledger import (
    build_preop_ledger,
    has_blocking_missing,
    ledger_markdown,
)


class TestPreopLedger(unittest.TestCase):
    def test_all_twenty_demo_profiles_have_complete_context(self):
        for label, profile in patient.PATIENTS.items():
            merged = {
                **profile,
                **PREOP_CONTEXT.get(profile["姓名"], {}),
            }
            ledger = build_preop_ledger(merged)
            self.assertEqual(
                ledger["统计"]["关键缺失项"],
                0,
                msg=label,
            )
            self.assertEqual(
                ledger["统计"]["已确认项"],
                ledger["统计"]["应核对项"],
                msg=label,
            )

    def test_false_boolean_is_confirmed_not_missing(self):
        profile = {
            "年龄": 45,
            "冠心病": False,
            "糖尿病": False,
            "肾功能不全": False,
            "病情不稳定": False,
            "收缩压": 120,
            "BMI": 22.5,
            "活动性恶性肿瘤": False,
            "急诊手术": False,
            "困难气道": False,
            "当前用药": "无长期用药",
            "过敏史": "否认药物过敏",
            "既往检查结果": "近期检查已提供",
            "手术名称": "腹股沟疝修补术",
            "手术等级": "中危手术",
            "活动耐量": "活动不受限",
        }
        ledger = build_preop_ledger(profile)
        values = {item["项目"]: item["值"] for item in ledger["已确认"]}
        self.assertEqual(values["冠心病"], "无")
        self.assertEqual(values["急诊手术"], "择期")
        self.assertEqual(ledger["统计"]["缺失项"], 0)

    def test_missing_medication_is_blocking_and_explained(self):
        profile = {
            "年龄": 60,
            "冠心病": False,
            "糖尿病": False,
            "肾功能不全": False,
            "病情不稳定": False,
            "收缩压": 120,
            "BMI": 23,
            "活动性恶性肿瘤": False,
            "急诊手术": False,
            "困难气道": False,
            "过敏史": "否认药物过敏",
            "既往检查结果": "已提供",
            "手术名称": "测试手术",
            "手术等级": "中危手术",
            "活动耐量": "正常",
        }
        ledger = build_preop_ledger(profile)
        self.assertTrue(has_blocking_missing(ledger))
        missing = {item["项目"]: item for item in ledger["缺失"]}
        self.assertIn("当前用药", missing)
        self.assertEqual(missing["当前用药"]["优先级"], "关键")
        self.assertIn("停药", missing["当前用药"]["为什么需要"])
        text = ledger_markdown(ledger)
        self.assertIn("关键缺失", text)
        self.assertIn("当前用药", text)
        self.assertIn("15/16", text)

    def test_missing_model_summary_does_not_claim_normal(self):
        ledger = build_preop_ledger({"年龄": 60})
        summary = ledger["给模型摘要"]
        self.assertIn("缺失不等于正常", summary["使用规则"])
        self.assertIn("当前用药", summary["关键缺失项目"])
        self.assertGreater(summary["完整率"], 0)
        self.assertLess(summary["完整率"], 1)


if __name__ == "__main__":
    unittest.main()
