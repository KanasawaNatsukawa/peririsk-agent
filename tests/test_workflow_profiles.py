"""PeriFlow 三类配置与有界自主 Agent 回归测试。"""

import json
import unittest
from unittest.mock import patch

import periflow_engine
from workflow_profiles import (
    DEFAULT_PROFILE,
    PROFILE_ORDER,
    WORKFLOW_PROFILES,
    build_profile_system_prompt,
    get_profile,
    tools_for_profile,
)
from tools import TOOLS


VALID_REPORT = """## 一、风险评估
患者收缩压130mmHg。（依据：病历工具）
算法心率91.0次/分，监护仪对照心率93.5次/分。（依据：心率工具）

## 二、麻醉关注点
简化 ASA 分级为II级，按规则完成围术期风险关注。（依据：ASA 分级规则）

## 三、建议
结合规则关注血压与心率变化。（依据：ASA 分级规则）
"""


def make_fakes(
    hr=91.0,
    monitor=93.5,
    can_continue=True,
    missing_fields=(),
):
    calls = []
    patient = {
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
        "波形ID": "case_test",
        "当前用药": "无长期用药",
        "过敏史": "否认药物过敏",
        "既往检查结果": "近期心电图、血常规、肾功能已提供",
        "手术名称": "测试手术",
        "手术等级": "中危手术",
        "活动耐量": "日常活动不受限",
    }
    for key in missing_fields:
        patient.pop(key, None)

    def record(name, value):
        def fn(**kwargs):
            calls.append((name, kwargs))
            return value() if callable(value) else dict(value)
        return fn

    fakes = {
        "get_patient_record": record("get_patient_record", patient),
        "validate_case_data": record(
            "validate_case_data",
            lambda: {
                "波形ID": "case_test",
                "波形质量": "通过" if can_continue else "不足",
                "是否可以继续分析": can_continue,
                "问题": [] if can_continue else ["波形有效采样率不足"],
            },
        ),
        "analyze_waveform": record(
            "analyze_waveform",
            lambda: {
                "波形ID": "case_test",
                "分析窗口起始秒": 10,
                "分析窗口结束秒": 70,
                "检测心跳次数": int(hr),
                "算法心率": hr,
                "PLETH_HR": monitor,
                "HR": monitor - 0.2,
                "监护仪对照心率": monitor,
            },
        ),
        "compare_hr_windows": record(
            "compare_hr_windows",
            lambda: {
                "波形ID": "case_test",
                "比较窗口秒": kwargs_seen[0],
                "最大心率差": 1.0,
                "稳定阈值": 3,
                "是否稳定": True,
                "各窗口结果": [
                    {"窗口秒": 30, "算法心率": hr - 0.5},
                    {"窗口秒": 60, "算法心率": hr},
                ],
            },
        ),
        "assess_asa_grade": record(
            "assess_asa_grade",
            lambda: {
                "ASA分级": "II 级（轻度系统性疾病）",
                "急诊标识": "无",
                "困难气道关注": "无",
            },
        ),
    }
    # compare 的返回在调用时才能拿到本次 kwargs。
    kwargs_seen = [None]
    original_compare = fakes["compare_hr_windows"]

    def compare_wrapper(**kwargs):
        kwargs_seen[0] = kwargs.get("windows_seconds", [30, 60])
        return original_compare(**kwargs)

    fakes["compare_hr_windows"] = compare_wrapper
    return fakes, calls


def make_planner(preference=None):
    """模拟有界自主规划器：只从本轮提供的工具里选择，不直接写报告。"""
    preference = list(preference or [])

    def planner(messages, allowed_schemas):
        names = [
            schema["function"]["name"]
            for schema in allowed_schemas
        ]
        # 从已返回的观察结果中取当前病例的波形 ID，模拟模型按工具结果传参。
        # 真实工具会校验 waveform_id；固定传 case_test 会在网页默认病例上一直失败。
        patient_payload = {}
        for message in messages:
            if message.get("role") != "tool":
                continue
            try:
                payload = json.loads(message.get("content", "{}"))
            except (TypeError, ValueError):
                continue
            if "年龄" in payload and "波形ID" in payload:
                patient_payload = payload
        waveform_id = patient_payload.get("波形ID", "case_test")
        # 默认顺序：先完成核心测量，再按条件复核，最后 ASA。
        default_order = [
            "get_patient_record",
            "validate_case_data",
            "analyze_waveform",
            "compare_hr_windows",
            "assess_asa_grade",
        ]
        preferred = [name for name in preference if name in names]
        ordered = preferred + [name for name in default_order if name in names]
        name = ordered[0]
        args = {}
        if name == "analyze_waveform":
            args = {"waveform_id": waveform_id, "segment_seconds": 60}
        elif name == "compare_hr_windows":
            args = {
                "waveform_id": waveform_id,
                "windows_seconds": [30, 60],
                "max_difference": 3,
            }
        elif name == "assess_asa_grade":
            patient = patient_payload
            args = {
                "age": patient.get("年龄", 60),
                "coronary_heart_disease": patient.get("冠心病", False),
                "diabetes": patient.get("糖尿病", False),
                "kidney_failure": patient.get("肾功能不全", False),
                "unstable": patient.get("病情不稳定", False),
                "systolic_bp": patient.get("收缩压", 130),
                "bmi": patient.get("BMI", 24.0),
                "active_malignancy": patient.get("活动性恶性肿瘤", False),
                "emergency_surgery": patient.get("急诊手术", False),
                "difficult_airway": patient.get("困难气道", False),
            }
        return {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": f"call_{len(messages)}",
                    "type": "function",
                    "function": {
                        "name": name,
                        "arguments": json.dumps(args, ensure_ascii=False),
                    },
                }
            ],
        }

    return planner


class TestWorkflowProfiles(unittest.TestCase):
    def test_default_is_full_assessment(self):
        self.assertEqual(DEFAULT_PROFILE, "full_assessment")
        self.assertTrue(get_profile()["requires_full_report"])

    def test_three_profiles_are_available_in_display_order(self):
        self.assertEqual(
            PROFILE_ORDER,
            ("quick_hr", "full_assessment", "discrepancy_review"),
        )
        self.assertEqual(set(WORKFLOW_PROFILES), set(PROFILE_ORDER))

    def test_profile_tool_boundaries(self):
        quick = set(get_profile("quick_hr")["allowed_tools"])
        review = set(get_profile("discrepancy_review")["allowed_tools"])
        full = set(get_profile("full_assessment")["allowed_tools"])
        self.assertEqual(
            quick,
            {"get_patient_record", "validate_case_data", "analyze_waveform"},
        )
        self.assertIn("compare_hr_windows", review)
        self.assertNotIn("assess_asa_grade", review)
        self.assertEqual(full, {t["function"]["name"] for t in TOOLS})

    def test_unknown_profile_fails_fast(self):
        with self.assertRaises(ValueError):
            get_profile("unknown_mode")

    def test_profile_prompt_states_priority(self):
        prompt = build_profile_system_prompt("quick_hr")
        self.assertIn("当前流程模式：快速心率核对", prompt)
        self.assertIn("只会在本地开放的合法工具中自主规划", prompt)


class TestBoundedAgentEngine(unittest.TestCase):
    def test_agent_can_choose_asa_before_waveform_when_both_are_legal(self):
        fakes, calls = make_fakes()
        events = []
        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=make_planner(
                preference=["assess_asa_grade", "analyze_waveform"]
            ),
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
            return_value=VALID_REPORT,
        ):
            outcome = periflow_engine.run_workflow_result(
                "核对资料并评估",
                on_event=events.append,
                profile_key="full_assessment",
            )
        self.assertEqual(
            [name for name, _ in calls],
            [
                "get_patient_record",
                "validate_case_data",
                "assess_asa_grade",
                "analyze_waveform",
            ],
        )
        self.assertTrue(outcome.metrics["completed"])
        self.assertGreater(outcome.metrics["planner_turns"], 0)
        self.assertEqual(outcome.metrics["invalid_action_attempts"], 0)

    def test_local_executor_rejects_agent_skipping_to_waveform_before_quality(self):
        fakes, calls = make_fakes()
        events = []
        automatic = make_planner()
        first = [True]

        def rogue_once(messages, schemas):
            if first[0]:
                first[0] = False
                return {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "rogue_call",
                            "type": "function",
                            "function": {
                                "name": "analyze_waveform",
                                "arguments": '{"waveform_id": "case_test"}',
                            },
                        }
                    ],
                }
            return automatic(messages, schemas)

        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=rogue_once,
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
            return_value=VALID_REPORT,
        ):
            outcome = periflow_engine.run_workflow_result(
                "核对资料并评估",
                on_event=events.append,
                profile_key="full_assessment",
            )
        self.assertEqual(
            [name for name, _ in calls[:2]],
            ["get_patient_record", "validate_case_data"],
        )
        rejections = [e for e in events if e["type"] == "agent_rejection"]
        self.assertEqual(len(rejections), 1)
        self.assertEqual(rejections[0]["tool"], "analyze_waveform")
        self.assertEqual(outcome.metrics["invalid_action_attempts"], 1)
        self.assertTrue(outcome.metrics["completed"])

    def test_premature_plain_text_is_rejected_until_evidence_complete(self):
        fakes, calls = make_fakes()
        automatic = make_planner()
        first = [True]

        def stop_too_early_once(messages, schemas):
            if first[0]:
                first[0] = False
                return {"role": "assistant", "content": "已经完成，不再调用工具。"}
            return automatic(messages, schemas)

        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=stop_too_early_once,
        ) as planner, patch.object(
            periflow_engine,
            "chat_without_tools",
            return_value=VALID_REPORT,
        ):
            outcome = periflow_engine.run_workflow_result(
                "核对资料并评估",
                profile_key="full_assessment",
            )
        self.assertEqual(len(calls), 4)
        # 首次提前结束被纠正，四次真实工具调用各一次规划，共5次规划调用。
        self.assertEqual(planner.call_count, 5)
        self.assertTrue(outcome.metrics["completed"])

    def test_planner_only_receives_currently_legal_tool_schemas(self):
        fakes, calls = make_fakes()
        automatic = make_planner()
        offered = []

        def observing_planner(messages, schemas):
            offered.append([item["function"]["name"] for item in schemas])
            return automatic(messages, schemas)

        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=observing_planner,
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
            return_value=VALID_REPORT,
        ):
            outcome = periflow_engine.run_workflow_result(
                "完整术前评估",
                profile_key="full_assessment",
            )
        self.assertEqual(
            offered,
            [
                ["get_patient_record"],
                ["validate_case_data"],
                ["analyze_waveform", "assess_asa_grade"],
                ["assess_asa_grade"],
            ],
        )
        self.assertEqual(
            [name for name, _ in calls],
            [
                "get_patient_record",
                "validate_case_data",
                "analyze_waveform",
                "assess_asa_grade",
            ],
        )
        self.assertTrue(outcome.metrics["completed"])

    def test_transient_tool_failure_is_retried_not_misread_as_missing_data(self):
        fakes, calls = make_fakes()
        record_success = fakes["get_patient_record"]
        record_seen = [0]
        validate_success = fakes["validate_case_data"]
        validate_seen = [0]

        def flaky_record(**kwargs):
            result = record_success(**kwargs)
            record_seen[0] += 1
            if record_seen[0] == 1:
                return {"错误": "模拟病历接口临时超时"}
            return result

        def flaky_validate(**kwargs):
            result = validate_success(**kwargs)
            validate_seen[0] += 1
            if validate_seen[0] == 1:
                return {"错误": "模拟波形读取临时失败"}
            return result

        fakes["get_patient_record"] = flaky_record
        fakes["validate_case_data"] = flaky_validate
        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=make_planner(),
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
            return_value=VALID_REPORT,
        ):
            outcome = periflow_engine.run_workflow_result(
                "完整术前评估",
                profile_key="full_assessment",
            )
        self.assertEqual(
            [name for name, _ in calls],
            [
                "get_patient_record",
                "get_patient_record",
                "validate_case_data",
                "validate_case_data",
                "analyze_waveform",
                "assess_asa_grade",
            ],
        )
        self.assertTrue(outcome.metrics["completed"])
        self.assertEqual(outcome.metrics["tool_calls"], 6)
        self.assertEqual(outcome.metrics["tool_failures"], 2)
        self.assertNotIn("完整评估已停止", outcome.report)

    def test_planner_cannot_switch_to_another_patients_waveform(self):
        fakes, calls = make_fakes()
        automatic = make_planner()
        tampered = [False]

        def switch_waveform_once(messages, schemas):
            response = automatic(messages, schemas)
            call = response["tool_calls"][0]
            if (
                call["function"]["name"] == "analyze_waveform"
                and not tampered[0]
            ):
                tampered[0] = True
                args = json.loads(call["function"]["arguments"])
                args["waveform_id"] = "case_another_patient"
                call["function"]["arguments"] = json.dumps(args)
            return response

        events = []
        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=switch_waveform_once,
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
            return_value=VALID_REPORT,
        ):
            outcome = periflow_engine.run_workflow_result(
                "完整术前评估",
                on_event=events.append,
                profile_key="full_assessment",
            )
        actual_names = [name for name, _ in calls]
        self.assertEqual(
            actual_names,
            [
                "get_patient_record",
                "validate_case_data",
                "analyze_waveform",
                "assess_asa_grade",
            ],
        )
        analyze_call = calls[2][1]
        self.assertEqual(analyze_call["waveform_id"], "case_test")
        self.assertEqual(outcome.metrics["invalid_action_attempts"], 1)
        rejections = [e for e in events if e["type"] == "agent_rejection"]
        self.assertIn("波形ID越权", rejections[0]["reason"])
        self.assertTrue(outcome.metrics["completed"])

    def test_planner_cannot_tamper_with_asa_inputs(self):
        fakes, calls = make_fakes()
        automatic = make_planner()
        tampered = [False]

        def alter_asa_once(messages, schemas):
            response = automatic(messages, schemas)
            call = response["tool_calls"][0]
            if (
                call["function"]["name"] == "assess_asa_grade"
                and not tampered[0]
            ):
                tampered[0] = True
                args = json.loads(call["function"]["arguments"])
                args["systolic_bp"] = 999
                call["function"]["arguments"] = json.dumps(args)
            return response

        events = []
        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=alter_asa_once,
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
            return_value=VALID_REPORT,
        ):
            outcome = periflow_engine.run_workflow_result(
                "完整术前评估",
                on_event=events.append,
                profile_key="full_assessment",
            )
        self.assertEqual(
            [name for name, _ in calls],
            [
                "get_patient_record",
                "validate_case_data",
                "analyze_waveform",
                "assess_asa_grade",
            ],
        )
        self.assertEqual(calls[-1][1]["systolic_bp"], 130)
        self.assertEqual(outcome.metrics["invalid_action_attempts"], 1)
        rejections = [e for e in events if e["type"] == "agent_rejection"]
        self.assertIn("ASA 参数与病历工具返回不一致", rejections[0]["reason"])
        self.assertTrue(outcome.metrics["completed"])

    def test_planner_cannot_loosen_stability_threshold(self):
        fakes, calls = make_fakes(hr=70.0, monitor=78.0)
        automatic = make_planner()
        tampered = [False]

        def loosen_threshold_once(messages, schemas):
            response = automatic(messages, schemas)
            call = response["tool_calls"][0]
            if (
                call["function"]["name"] == "compare_hr_windows"
                and not tampered[0]
            ):
                tampered[0] = True
                args = json.loads(call["function"]["arguments"])
                args["max_difference"] = 20
                call["function"]["arguments"] = json.dumps(args)
            return response

        events = []
        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=loosen_threshold_once,
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
            return_value=(
                "算法心率70.0次/分，监护仪对照心率78.0次/分，"
                "最大心率差1.0次/分，30/60秒窗口结果稳定，建议人工复核。"
            ),
        ):
            outcome = periflow_engine.run_workflow_result(
                "复核心率是否稳定",
                on_event=events.append,
                profile_key="discrepancy_review",
            )
        self.assertEqual(
            [name for name, _ in calls],
            [
                "get_patient_record",
                "validate_case_data",
                "analyze_waveform",
                "compare_hr_windows",
            ],
        )
        self.assertEqual(calls[-1][1]["windows_seconds"], [30, 60])
        self.assertEqual(calls[-1][1]["max_difference"], 3)
        self.assertEqual(outcome.metrics["invalid_action_attempts"], 1)
        rejections = [e for e in events if e["type"] == "agent_rejection"]
        self.assertIn("稳定性阈值固定为 3", rejections[0]["reason"])
        self.assertTrue(outcome.metrics["completed"])

    def test_quick_mode_collects_three_required_tools_then_writes_once(self):
        fakes, calls = make_fakes()
        events = []
        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=make_planner(),
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
            return_value="算法心率91.0次/分，监护仪对照心率93.5次/分。",
        ) as writer:
            report, rounds = periflow_engine.run_workflow(
                "只看心率",
                on_event=events.append,
                profile_key="quick_hr",
            )
        self.assertEqual(
            [name for name, _ in calls],
            ["get_patient_record", "validate_case_data", "analyze_waveform"],
        )
        writer.assert_called_once()
        self.assertEqual(rounds, 4)
        self.assertIn("算法心率91.0", report)
        validations = [e for e in events if e["type"] == "report_validation"]
        self.assertEqual(len(validations), 1)
        self.assertTrue(validations[0]["claim_passed"])
        self.assertTrue(validations[0]["format_passed"])
        self.assertEqual(
            [e["type"] for e in events].count("report_generation"),
            1,
        )

    def test_full_default_path_is_record_quality_wave_asa_then_report(self):
        fakes, calls = make_fakes(hr=91.0, monitor=93.5)
        events = []
        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=make_planner(),
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
            return_value=VALID_REPORT,
        ) as writer:
            report, rounds = periflow_engine.run_workflow(
                "完整术前评估",
                on_event=events.append,
                profile_key="full_assessment",
            )
        self.assertEqual(
            [name for name, _ in calls],
            [
                "get_patient_record",
                "validate_case_data",
                "analyze_waveform",
                "assess_asa_grade",
            ],
        )
        writer.assert_called_once()
        self.assertEqual(rounds, 5)
        self.assertIn("风险评估", report)
        validations = [e for e in events if e["type"] == "report_validation"]
        self.assertEqual(len(validations), 1)
        self.assertTrue(validations[0]["passed"])

    def test_gap_over_three_inserts_stability_review_before_asa(self):
        fakes, calls = make_fakes(hr=90.0, monitor=94.0)
        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=make_planner(),
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
            return_value=VALID_REPORT.replace("91.0", "90.0").replace("93.5", "94.0"),
        ):
            _, rounds = periflow_engine.run_workflow(
                "完整术前评估",
                profile_key="full_assessment",
            )
        self.assertEqual(
            [name for name, _ in calls],
            [
                "get_patient_record",
                "validate_case_data",
                "analyze_waveform",
                "compare_hr_windows",
                "assess_asa_grade",
            ],
        )
        compare_args = calls[3][1]
        self.assertEqual(compare_args["windows_seconds"], [30, 60])
        self.assertEqual(compare_args["max_difference"], 3)
        self.assertEqual(rounds, 6)

    def test_data_quality_gate_stops_before_analysis_or_writer(self):
        fakes, calls = make_fakes(can_continue=False)
        events = []
        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=make_planner(),
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
        ) as writer:
            report, rounds = periflow_engine.run_workflow(
                "完整术前评估",
                on_event=events.append,
                profile_key="full_assessment",
            )
        self.assertEqual(
            [name for name, _ in calls],
            ["get_patient_record", "validate_case_data"],
        )
        writer.assert_not_called()
        self.assertEqual(rounds, 2)
        self.assertIn("数据质量不足", report)
        self.assertIn("有效采样率不足", report)
        self.assertFalse(any(e["type"] == "report_generation" for e in events))

    def test_review_always_compares_windows_and_never_calls_asa(self):
        fakes, calls = make_fakes(hr=70.0, monitor=78.0)
        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=make_planner(),
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
            return_value=(
                "算法心率70.0次/分，监护仪对照心率78.0次/分，"
                "最大心率差1.0次/分，30/60秒窗口结果稳定，建议人工复核。"
            ),
        ) as writer:
            report, rounds = periflow_engine.run_workflow(
                "复核心率是否稳定",
                profile_key="discrepancy_review",
            )
        self.assertEqual(
            [name for name, _ in calls],
            [
                "get_patient_record",
                "validate_case_data",
                "analyze_waveform",
                "compare_hr_windows",
            ],
        )
        self.assertNotIn("assess_asa_grade", [n for n, _ in calls])
        writer.assert_called_once()
        self.assertEqual(rounds, 5)
        self.assertIn("结果稳定", report)

    def test_writer_receives_evidence_without_internal_hr_aliases(self):
        fakes, _ = make_fakes()
        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=make_planner(),
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
            return_value=VALID_REPORT,
        ) as writer:
            periflow_engine.run_workflow("完整术前评估", profile_key="full_assessment")
        messages = writer.call_args.args[0]
        joined = "\n".join(message["content"] for message in messages)
        self.assertIn("算法心率", joined)
        self.assertIn("监护仪对照心率", joined)
        self.assertNotIn('"PLETH_HR"', joined)
        self.assertNotIn('"HR"', joined)
        self.assertNotIn('"tools"', str(messages))

    def test_report_guard_repairs_successfully_after_one_retry(self):
        fakes, _ = make_fakes()
        events = []
        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=make_planner(),
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
            side_effect=["不完整报告", VALID_REPORT],
        ) as writer:
            report, rounds = periflow_engine.run_workflow(
                "完整术前评估",
                on_event=events.append,
                profile_key="full_assessment",
            )
        self.assertEqual(writer.call_count, 2)
        self.assertEqual(rounds, 6)
        validations = [e for e in events if e["type"] == "report_validation"]
        self.assertEqual([v["passed"] for v in validations], [False, True])
        self.assertIn("麻醉关注点", report)

    def test_report_guard_stops_after_two_repairs(self):
        fakes, _ = make_fakes()
        events = []
        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=make_planner(),
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
            return_value="仍然不完整",
        ) as writer:
            report, rounds = periflow_engine.run_workflow(
                "完整术前评估",
                on_event=events.append,
                profile_key="full_assessment",
            )
        self.assertEqual(writer.call_count, 3)  # 初次 + 最多 2 次重写
        self.assertEqual(rounds, 7)
        validations = [e for e in events if e["type"] == "report_validation"]
        self.assertEqual(len(validations), 3)
        self.assertTrue(all(not v["passed"] for v in validations))
        self.assertIn("模型草稿已隐藏", report)
        self.assertNotIn("仍然不完整", report)

    def test_missing_medication_stops_full_flow_before_measurement(self):
        fakes, calls = make_fakes(missing_fields=("当前用药",))
        events = []
        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=make_planner(),
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
        ) as writer:
            outcome = periflow_engine.run_workflow_result(
                "核对术前资料并评估",
                on_event=events.append,
                profile_key="full_assessment",
            )
        self.assertEqual(
            [name for name, _ in calls],
            ["get_patient_record"],
        )
        writer.assert_not_called()
        self.assertEqual(outcome.rounds, 1)
        self.assertIn("术前资料核对摘要", outcome.report)
        self.assertIn("关键缺失", outcome.report)
        self.assertIn("当前用药", outcome.report)
        self.assertIn("完整评估已停止", outcome.report)
        ledger_event = next(e for e in events if e["type"] == "ledger_ready")
        self.assertEqual(
            ledger_event["ledger"]["统计"]["关键缺失项"],
            1,
        )
        self.assertFalse(outcome.metrics["completed"])
        self.assertEqual(outcome.metrics["stopped_at"], "preop_ledger")
        self.assertEqual(outcome.metrics["tool_calls"], 1)

    def test_full_result_puts_ledger_before_doctor_confirmation_draft(self):
        fakes, _ = make_fakes()
        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=make_planner(),
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
            return_value=VALID_REPORT,
        ):
            outcome = periflow_engine.run_workflow_result(
                "核对术前资料并评估",
                profile_key="full_assessment",
            )
        self.assertTrue(outcome.report.startswith("### 术前资料核对摘要"))
        self.assertIn("资料完整度：16/16 项", outcome.report)
        self.assertIn("本地程序核对结果（权威结论）", outcome.report)
        self.assertIn("模型说明草稿（关键事实核对通过，待医生确认）", outcome.report)
        self.assertEqual(outcome.ledger["统计"]["关键缺失项"], 0)

    def test_metrics_record_each_tool_success_attempts_and_latency(self):
        fakes, _ = make_fakes()
        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=make_planner(),
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
            side_effect=["不完整报告", VALID_REPORT],
        ):
            outcome = periflow_engine.run_workflow_result(
                "核对术前资料并评估",
                profile_key="full_assessment",
            )
        metrics = outcome.metrics
        self.assertTrue(metrics["completed"])
        self.assertEqual(metrics["tool_calls"], 4)
        self.assertEqual(metrics["tool_failures"], 0)
        self.assertEqual(len(metrics["tool_stages"]), 4)
        self.assertTrue(
            all(item["success"] and item["duration_ms"] >= 0 for item in metrics["tool_stages"])
        )
        self.assertEqual(metrics["report_generation_attempts"], 2)
        self.assertEqual(metrics["report_validation_attempts"], 2)
        self.assertTrue(metrics["validation_passed"])
        self.assertEqual(metrics["claim_validation_attempts"], 2)
        self.assertTrue(metrics["claim_validation_passed"])
        self.assertTrue(metrics["model_draft_published"])
        self.assertGreaterEqual(metrics["total_duration_ms"], 0)
        self.assertEqual(metrics["ledger"]["已确认项"], 16)

    def test_writer_context_excludes_name_and_direct_medication_values(self):
        fakes, _ = make_fakes()
        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=make_planner(),
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
            return_value=VALID_REPORT,
        ) as writer:
            periflow_engine.run_workflow(
                "核对术前资料并评估",
                profile_key="full_assessment",
            )
        messages = writer.call_args.args[0]
        user_context = messages[1]["content"]
        self.assertNotIn("测试患者", user_context)
        self.assertNotIn("无长期用药", user_context)
        self.assertNotIn("否认药物过敏", user_context)
        self.assertIn('"资料核对"', user_context)

    def test_factually_wrong_model_draft_is_retried_then_hidden(self):
        fakes, _ = make_fakes()
        wrong = VALID_REPORT.replace("算法心率91.0", "算法心率120.0")
        events = []
        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=make_planner(),
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
            return_value=wrong,
        ) as writer:
            outcome = periflow_engine.run_workflow_result(
                "核对术前资料并评估",
                on_event=events.append,
                profile_key="full_assessment",
            )
        self.assertEqual(writer.call_count, 3)  # 初次 + 最多 2 次修正
        self.assertIn("本地程序核对结果（权威结论）", outcome.report)
        self.assertIn("模型草稿已隐藏", outcome.report)
        self.assertNotIn("算法心率120.0", outcome.report)
        self.assertFalse(outcome.metrics["claim_validation_passed"])
        self.assertFalse(outcome.metrics["model_draft_published"])
        validations = [e for e in events if e["type"] == "report_validation"]
        self.assertEqual(len(validations), 3)
        self.assertTrue(all(not v["passed"] for v in validations))
        self.assertTrue(all(not v["claim_passed"] for v in validations))

    def test_factually_wrong_draft_can_be_repaired(self):
        fakes, _ = make_fakes()
        wrong = VALID_REPORT.replace("监护仪对照心率93.5", "监护仪对照心率88.0")
        events = []
        with patch.dict(periflow_engine.TOOL_FUNCTIONS, fakes, clear=True), patch.object(
            periflow_engine,
            "chat_with_tools",
            side_effect=make_planner(),
        ), patch.object(
            periflow_engine,
            "chat_without_tools",
            side_effect=[wrong, VALID_REPORT],
        ) as writer:
            outcome = periflow_engine.run_workflow_result(
                "核对术前资料并评估",
                on_event=events.append,
                profile_key="full_assessment",
            )
        self.assertEqual(writer.call_count, 2)
        validations = [e for e in events if e["type"] == "report_validation"]
        self.assertEqual(
            [(v["format_passed"], v["claim_passed"]) for v in validations],
            [(True, False), (True, True)],
        )
        self.assertIn("模型说明草稿（关键事实核对通过，待医生确认）", outcome.report)
        self.assertTrue(outcome.metrics["model_draft_published"])


if __name__ == "__main__":
    unittest.main()
