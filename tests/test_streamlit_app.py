"""Streamlit 输入界面的无浏览器回归测试。"""

import unittest
from unittest.mock import patch
from tests.test_workflow_profiles import make_planner

from streamlit.testing.v1 import AppTest


class TestStreamlitInputs(unittest.TestCase):
    def test_agent_task_can_be_edited(self):
        app = AppTest.from_file("../app.py").run(timeout=20)
        self.assertFalse(app.exception)
        # 患者选择 + 使用场景（流程模式）
        self.assertEqual(len(app.selectbox), 2)
        self.assertEqual(len(app.text_area), 1)
        self.assertEqual(len(app.form_submit_button), 1)

        task_input = app.text_area(key="agent_task")
        task_input.set_value("只计算当前患者的心率，不评估ASA")
        self.assertEqual(
            app.text_area(key="agent_task").value,
            "只计算当前患者的心率，不评估ASA",
        )

    def test_switching_profile_updates_default_task(self):
        app = AppTest.from_file("../app.py").run(timeout=20)
        self.assertFalse(app.exception)
        profile = app.selectbox(key="workflow_profile_label")
        self.assertEqual(profile.value, "术前资料核对与评估")

        profile.set_value("快速心率核对").run(timeout=20)
        self.assertFalse(app.exception)
        self.assertIn(
            "只计算当前患者的心率",
            app.text_area(key="agent_task").value,
        )

        app.selectbox(key="workflow_profile_label").set_value(
            "结果存疑复核"
        ).run(timeout=20)
        self.assertFalse(app.exception)
        self.assertIn(
            "比较 30 秒和 60 秒窗口",
            app.text_area(key="agent_task").value,
        )

    def test_twin_lab_reacts_to_blood_pressure_and_faults(self):
        app = AppTest.from_file("../app.py").run(timeout=20)
        app.session_state["main_workspace_tab"] = "虚拟患者推演"
        app.run(timeout=20)
        self.assertFalse(app.exception)

        app.slider(key="twin_sbp_陈伟").set_value(185).run(timeout=20)
        self.assertFalse(app.exception)
        self.assertIn("III 级", app.metric[2].value)

        app.segmented_control(key="twin_scenario").set_value("波形平直").run(
            timeout=20
        )
        self.assertFalse(app.exception)
        self.assertTrue(app.error)

    def test_result_requires_doctor_confirmation_before_export(self):
        report = """## 一、风险评估
患者年龄68岁，收缩压158mmHg，BMI 26.8。（依据：病历工具）
算法心率87.0次/分，监护仪对照心率87.8次/分。（依据：心率工具）

## 二、麻醉关注点
简化 ASA 分级为III级。（依据：ASA 分级规则）

## 三、建议
结合规则关注变化。（依据：ASA 分级规则）
"""
        with patch(
            "periflow_engine.chat_without_tools",
            return_value=report,
        ), patch(
            "periflow_engine.chat_with_tools",
            side_effect=make_planner(),
        ):
            app = AppTest.from_file("../app.py").run(timeout=30)
            app.button[0].click().run(timeout=30)
            self.assertFalse(app.exception)
            self.assertTrue(
                any("待医生确认草稿" in item.value for item in app.warning)
            )
            self.assertEqual(len(app.get("download_button")), 0)
            self.assertEqual(
                {
                    button.key
                    for button in app.button
                    if button.key in {"confirm_assessment", "return_assessment"}
                },
                {"confirm_assessment", "return_assessment"},
            )
            return_button = app.button(key="return_assessment")
            self.assertEqual(return_button.label, "退回（不采用，不导出）")
            return_button.click().run(timeout=30)
            self.assertFalse(app.exception)
            self.assertTrue(
                any(
                    "本次结果不采用且不开放导出" in item.value
                    and "不会直接编辑" in item.value
                    for item in app.warning
                )
            )
            self.assertEqual(len(app.get("download_button")), 0)
            self.assertFalse(
                any(
                    button.key in {"confirm_assessment", "return_assessment"}
                    for button in app.button
                )
            )

            # 恢复待确认状态，继续验证确认后才开放导出的正向路径。
            app.session_state["assessment_status"] = "pending"
            app.run(timeout=30)
            self.assertFalse(app.exception)

            app.button(key="confirm_assessment").click().run(timeout=30)
            self.assertFalse(app.exception)
            self.assertTrue(
                any("已核对确认" in item.value for item in app.success)
            )
            self.assertEqual(len(app.get("download_button")), 1)


if __name__ == "__main__":
    unittest.main()
