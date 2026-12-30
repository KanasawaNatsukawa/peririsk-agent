"""PeriRisk 的有界自主评估引擎。

大模型是规划器：根据当前状态，在每轮提供的合法工具中自主选择下一步并传参。
本地执行器不是橡皮图章：逐次核对动作是否合法、参数是否来自可信证据，
并在关键资料缺失或波形质量不足时执行确定性安全闸门。

证据收集完成后，本地规则先生成权威结论；大模型只把真实证据整理为说明草稿，
草稿还要经过格式与事实核对。三种模式决定“当前任务允许追求什么目标”。
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from typing import Callable

from llm import chat_with_tools, chat_without_tools
from preop_ledger import (
    build_preop_ledger,
    has_blocking_missing,
    ledger_markdown,
)
from report_guard import (
    build_correction_message,
    normalize_report_style,
    validate_report,
)
from result_verifier import (
    authoritative_markdown,
    build_authoritative_result,
    build_claim_correction_message,
    verify_report_claims,
)
from tools import TOOL_FUNCTIONS, TOOLS
from workflow_profiles import (
    DEFAULT_PROFILE,
    build_profile_system_prompt,
    get_profile,
)


MAX_ROUNDS = 10
MAX_REPORT_REPAIRS = 2


@dataclass
class WorkflowOutcome:
    report: str
    rounds: int
    metrics: dict
    ledger: dict | None = None

REPORT_SYSTEM_PROMPT = (
    "你是 PeriRisk 围术期风险评估报告撰写器。你只能整理本轮流程返回的证据，"
    "不能调用工具、不能补写证据中没有的字段或数值。\n"
    "报告必须严格包含“风险评估、麻醉关注点、建议”三个章节。每章使用“1. 2. 3.”"
    "阿拉伯数字分点，不要用圆点列表；每章至少保留一条精简依据，格式只能是"
    "“（依据：病历工具）”“（依据：数据检查工具）”“（依据：心率工具）”"
    "“（依据：窗口稳定性工具）”“（依据：ASA 分级规则）”。\n"
    "只写“算法心率”和“监护仪对照心率”，禁止出现 PLETH_HR、HR、综合 HR。"
    "布尔字段写“有/无”或“是/否”，不要写 true/false。\n"
    "禁止出现性别、男性/女性、舒张压、高血压诊断、冠脉造影等证据没有提供的字段。"
    "“资料核对”中的缺失项目只表示没有提供，不等于正常，报告不得自行补写。\n"
)

QUICK_REPORT_PROMPT = (
    "你是 PeriRisk 快速心率核对结果撰写器。只根据本轮证据用简洁中文回答："
    "数据是否可分析、选中的分析窗口、算法心率、监护仪对照心率，以及必要的质量或"
    "误差提醒。不要输出 ASA 分级，不要套用三章节完整报告，不要编造证据之外的字段。"
    "只写“算法心率”和“监护仪对照心率”，禁止出现 PLETH_HR、HR、综合 HR。"
)

REVIEW_REPORT_PROMPT = (
    "你是 PeriRisk 结果存疑复核结果撰写器。只根据本轮证据输出简洁复核意见，"
    "必须包含：算法心率、监护仪对照心率、30/60 秒各窗口结果、最大心率差、是否稳定，"
    "以及是否需要人工复核。不要输出 ASA 分级，不要套用三章节完整报告，不要编造证据。"
    "只使用“算法心率”“监护仪对照心率”等中文名称，禁止出现 PLETH_HR、HR、综合 HR。"
)

TOOL_EVIDENCE_KEY = {
    "get_patient_record": "patient",
    "validate_case_data": "data_quality",
    "analyze_waveform": "waveform",
    "compare_hr_windows": "stability",
    "assess_asa_grade": "asa",
}

ACTION_TITLES = {
    "get_patient_record": "读取患者病历",
    "validate_case_data": "检查病历与波形质量",
    "analyze_waveform": "自动选窗并计算心率",
    "compare_hr_windows": "比较 30/60 秒窗口稳定性",
    "assess_asa_grade": "按简化 ASA 规则分级",
}

PLANNER_SYSTEM_PROMPT = (
    "你是 PeriFlow 有界自主规划器。你的任务是根据用户目标、当前状态和本轮可用工具，"
    "自主决定下一步调用哪一个允许的工具。你每次只能使用本轮提供的工具；不得计算数值、"
    "不得直接写最终报告、不得补造证据。工具结果会以 role=tool 返回，你再根据结果继续规划。"
    "如果本轮没有任何工具，说明证据链已满足，不要编造额外步骤。"
)


class PeriFlowEngine:
    """有界自主规划 + 确定性安全边界 + 可核对报告。"""

    def __init__(
        self,
        profile_key: str = DEFAULT_PROFILE,
        on_event: Callable[[dict], None] | None = None,
    ):
        self.profile = get_profile(profile_key)
        self.profile_key = profile_key
        self.on_event = on_event
        self.evidence = {}
        self.stage_no = 0
        self.rounds = 0
        self.started_at = time.perf_counter()
        self.tool_metrics = []
        self.report_generation_attempts = 0
        self.report_validation_attempts = 0
        self.validation_passed = None
        self.claim_validation_attempts = 0
        self.claim_validation_passed = None
        self.model_draft_published = False
        self.authoritative_result = None
        self.stopped_at = None
        self.ledger = None
        self.last_metrics = None
        self.completed_tools = set()
        self.planner_turns = 0
        self.invalid_action_attempts = 0
        self.agent_messages = []

    def _emit(self, event):
        if self.on_event:
            self.on_event(event)

    def _execute_tool(self, key, title, tool_name, args=None):
        """由本地执行器运行一个已通过授权与参数核验的工具。"""
        self.stage_no += 1
        self.rounds += 1
        if self.rounds > MAX_ROUNDS:
            raise RuntimeError(f"超过最大流程轮数 {MAX_ROUNDS}")
        args = args or {}
        self._emit({
            "type": "round",
            "round_no": self.stage_no,
            "stage_key": key,
            "stage_title": title,
        })
        self._emit({"type": "tool_call", "name": tool_name, "args": args})
        started = time.perf_counter()
        try:
            result = TOOL_FUNCTIONS[tool_name](**args)
        except Exception as exc:
            result = {"错误": f"{tool_name} 执行失败：{exc}"}
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        success = "错误" not in result
        self.tool_metrics.append({
            "stage_no": self.stage_no,
            "stage_key": key,
            "title": title,
            "tool": tool_name,
            "success": success,
            "duration_ms": duration_ms,
        })
        self.evidence[key] = result
        if success:
            self.completed_tools.add(tool_name)
        self._emit({"type": "tool_result", "name": tool_name, "result": result})
        return result

    def _model_evidence(self):
        """按“最小必要上下文”白名单把证据交给撰写器。

        姓名不出本机；用药/过敏/术式等真实上下文留给医生摘要与人工确认，
        旧版三段式规则报告仍只看与心率、ASA简化规则有关的字段，避免模型
        在尚未要求它处理的任务上自行扩写。
        """
        def clean(value):
            if isinstance(value, dict):
                return {
                    key: clean(item)
                    for key, item in value.items()
                    if key not in {"PLETH_HR", "HR", "综合HR差"}
                }
            if isinstance(value, list):
                return [clean(item) for item in value]
            return value

        allowed = {
            "patient": (
                "年龄",
                "冠心病",
                "糖尿病",
                "肾功能不全",
                "病情不稳定",
                "BMI",
                "收缩压",
                "活动性恶性肿瘤",
                "急诊手术",
                "困难气道",
            ),
            "data_quality": (
                "波形ID",
                "原始数据时长秒",
                "检查时长秒",
                "选择窗口起始秒",
                "选择窗口结束秒",
                "候选窗口数",
                "选窗说明",
                "有效采样点比例",
                "异常采样点",
                "波形质量",
                "问题",
                "是否可以继续分析",
            ),
            "waveform": (
                "波形ID",
                "原始数据时长秒",
                "分析窗口起始秒",
                "分析窗口结束秒",
                "候选窗口数",
                "窗口选择说明",
                "分析时长秒",
                "检测心跳次数",
                "算法心率",
                "监护仪对照心率",
            ),
            "stability": (
                "波形ID",
                "比较窗口起始秒",
                "比较窗口结束秒",
                "比较窗口秒",
                "各窗口结果",
                "最大心率差",
                "稳定阈值",
                "是否稳定",
            ),
            "asa": (
                "ASA分级",
                "急诊标识",
                "困难气道关注",
            ),
        }
        visible = {}
        for key, fields in allowed.items():
            if key in self.evidence and isinstance(self.evidence[key], dict):
                visible[key] = clean({
                    field: self.evidence[key].get(field)
                    for field in fields
                    if field in self.evidence[key]
                })
        if self.ledger is not None:
            visible["资料核对"] = self.ledger["给模型摘要"]
        return visible

    def _report_prompt(self):
        if self.profile_key == "quick_hr":
            return QUICK_REPORT_PROMPT
        if self.profile_key == "discrepancy_review":
            return REVIEW_REPORT_PROMPT
        return REPORT_SYSTEM_PROMPT

    def _write_report(self, task, correction=None, previous_report=None):
        self.rounds += 1
        self.report_generation_attempts += 1
        if self.rounds > MAX_ROUNDS:
            raise RuntimeError(f"超过最大流程轮数 {MAX_ROUNDS}")
        self._emit({
            "type": "report_generation",
            "profile_key": self.profile_key,
            "is_correction": correction is not None,
        })
        evidence_text = json.dumps(
            self._model_evidence(),
            ensure_ascii=False,
            indent=2,
        )
        messages = [
            {"role": "system", "content": self._report_prompt()},
            {
                "role": "user",
                "content": (
                    f"医生任务：{task}\n\n"
                    f"当前流程模式：{self.profile['label']}\n\n"
                    f"本轮本地工具真实返回：\n{evidence_text}\n\n"
                    "请只根据以上证据生成结果。"
                ),
            },
        ]
        if correction:
            messages.append({"role": "assistant", "content": previous_report or ""})
            messages.append({"role": "user", "content": correction})
        return chat_without_tools(messages)

    def _generate_checked_report(self, task, require_format=True):
        """生成模型草稿，同时核对格式与事实；失败两次后返回 None 隐藏草稿。"""
        report = self._write_report(task)
        repairs = 0
        while True:
            format_validation = (
                validate_report(report)
                if require_format
                else {"通过": True, "问题": []}
            )
            claim_validation = verify_report_claims(
                report,
                self.evidence,
                self.ledger,
                self.profile_key,
            )
            self.report_validation_attempts += 1
            self.claim_validation_attempts += 1
            passed = format_validation["通过"] and claim_validation["通过"]
            self.validation_passed = passed
            self.claim_validation_passed = claim_validation["通过"]
            issues = (
                list(format_validation["问题"])
                + list(claim_validation["问题"])
            )
            self._emit({
                "type": "report_validation",
                "passed": passed,
                "issues": issues,
                "format_passed": format_validation["通过"],
                "claim_passed": claim_validation["通过"],
                "claim_checks": claim_validation["核对项"],
                "attempt": repairs + 1,
            })
            if passed:
                self.model_draft_published = True
                return normalize_report_style(report)
            if repairs >= MAX_REPORT_REPAIRS:
                # 宁可隐藏模型文字，也不能把事实核对失败的内容当最终结论。
                self.model_draft_published = False
                return None
            corrections = []
            if not format_validation["通过"]:
                corrections.append(
                    build_correction_message(format_validation)
                )
            if not claim_validation["通过"]:
                corrections.append(
                    build_claim_correction_message(claim_validation)
                )
            report = self._write_report(
                task,
                correction="\n\n".join(corrections),
                previous_report=report,
            )
            repairs += 1

    def _quality_gate(self):
        """返回 None 表示可继续；否则返回给用户的质量闸门说明。"""
        quality = self.evidence["data_quality"]
        if quality.get("是否可以继续分析"):
            return None
        issues = quality.get("问题") or []
        detail = "；".join(str(item) for item in issues) if issues else "数据质量不足"
        return (
            f"{self.profile['label']}已停止：当前病例数据质量不足，不能继续给出"
            f"可靠的心率或风险结论。原因：{detail}。建议人工检查病历字段和原始波形。"
        )

    def _build_ledger(self):
        """在任何测量前，先明确已确认资料与缺失资料。"""
        patient = self.evidence.get("patient") or {}
        if "错误" in patient:
            patient = {}
        self.ledger = build_preop_ledger(patient)
        self.evidence["ledger"] = self.ledger
        self._emit({"type": "ledger_ready", "ledger": self.ledger})

    def _ledger_gate_message(self):
        stats = self.ledger["统计"]
        return (
            ledger_markdown(self.ledger)
            + "\n\n### 流程状态\n"
            + f"关键术前资料缺失 {stats['关键缺失项']} 项。"
            + "为避免在资料不完整时给出误导性的综合结论，完整评估已停止；"
            + "请先核对缺失资料，再重新开始。"
        )

    def _compose_final(self, task, require_format):
        """先给本地权威结论，再附上通过事实核对的模型草稿。"""
        self.authoritative_result = build_authoritative_result(
            self.evidence,
            self.ledger,
            self.profile_key,
        )
        core = authoritative_markdown(self.authoritative_result)
        draft = self._generate_checked_report(
            task,
            require_format=require_format,
        )
        if self.profile_key == "full_assessment":
            draft_title = "### 模型说明草稿（关键事实核对通过，待医生确认）"
        else:
            draft_title = "### 模型说明草稿（关键数值核对通过）"
        if draft is not None:
            tail = draft_title + "\n\n" + draft
        else:
            tail = (
                "### 模型草稿已隐藏\n\n"
                "模型文字连续两次未通过本地事实核对，已隐藏其内容；"
                "请以上方本地程序核对结果为准，并由医生人工核实。"
            )
        return core + "\n\n---\n\n" + tail

    def _allowed_actions(self):
        """根据当前模式、已完成工具与证据状态，计算此刻合法的下一步动作。"""
        done = self.completed_tools
        if "get_patient_record" not in done:
            return ["get_patient_record"]
        if "validate_case_data" not in done:
            return ["validate_case_data"]
        quality = self.evidence.get("data_quality") or {}
        if "错误" in quality or not quality.get("是否可以继续分析"):
            return []
        if self.profile_key == "quick_hr":
            return ["analyze_waveform"] if "analyze_waveform" not in done else []
        if self.profile_key == "discrepancy_review":
            actions = []
            if "analyze_waveform" not in done:
                actions.append("analyze_waveform")
            if "compare_hr_windows" not in done:
                actions.append("compare_hr_windows")
            return actions
        # 完整评估：质控通过后，Agent 可自主决定先测心率还是先做 ASA；
        # 只有已经看到心率结果且差异>3时，窗口复核才进入合法动作集。
        actions = []
        if "analyze_waveform" not in done:
            actions.append("analyze_waveform")
        if "assess_asa_grade" not in done:
            actions.append("assess_asa_grade")
        waveform = self.evidence.get("waveform") or {}
        if "analyze_waveform" in done and "错误" not in waveform:
            try:
                gap = abs(
                    float(waveform["算法心率"])
                    - float(waveform["监护仪对照心率"])
                )
            except (KeyError, TypeError, ValueError):
                gap = None
            if (
                gap is not None
                and gap > 3.0
                and "compare_hr_windows" not in done
            ):
                actions.append("compare_hr_windows")
        return actions

    def _planner_tool_schemas(self, actions):
        wanted = set(actions)
        return [
            schema
            for schema in TOOLS
            if schema.get("function", {}).get("name") in wanted
        ]

    def _planner_visible_result(self, tool_name, result):
        """给规划器的观察结果也做最小化，姓名和直接用药文本不进入模型上下文。"""
        if "错误" in result:
            return result
        if tool_name == "get_patient_record":
            visible = {
                "波形ID": result.get("波形ID"),
                "当前模式": self.profile["label"],
            }
            for key in (
                "年龄",
                "冠心病",
                "糖尿病",
                "肾功能不全",
                "病情不稳定",
                "BMI",
                "收缩压",
                "活动性恶性肿瘤",
                "急诊手术",
                "困难气道",
            ):
                if key in result:
                    visible[key] = result[key]
            if self.ledger:
                visible["资料台账"] = self.ledger["给模型摘要"]
            return visible
        if tool_name == "validate_case_data":
            keys = (
                "波形ID",
                "波形质量",
                "问题",
                "是否可以继续分析",
                "候选窗口数",
            )
            return {key: result.get(key) for key in keys if key in result}
        if tool_name == "analyze_waveform":
            keys = (
                "波形ID",
                "分析窗口起始秒",
                "分析窗口结束秒",
                "检测心跳次数",
                "算法心率",
                "监护仪对照心率",
            )
            return {key: result.get(key) for key in keys if key in result}
        if tool_name == "compare_hr_windows":
            keys = ("波形ID", "比较窗口秒", "最大心率差", "稳定阈值", "是否稳定")
            return {key: result.get(key) for key in keys if key in result}
        if tool_name == "assess_asa_grade":
            return dict(result)
        return result

    @staticmethod
    def _is_integer(value):
        return isinstance(value, int) and not isinstance(value, bool)

    @staticmethod
    def _is_number(value):
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(float(value))
        )

    def _trusted_waveform_id(self):
        patient = self.evidence.get("patient") or {}
        if "错误" in patient or not patient.get("波形ID"):
            return None
        return patient["波形ID"]

    def _authorize_arguments(self, tool_name, args):
        """核对工具参数并返回本地绑定后的有效参数。

        模型可以决定“何时调用、在允许范围内传什么窗口参数”，但不能
        切换患者绑定的波形、篡改 ASA 输入或放宽稳定性阈值。返回二元组
        ``(有效参数, 错误说明)``；错误说明为 None 表示通过。
        """
        if not isinstance(args, dict):
            return None, "工具参数必须是 JSON 对象"
        schema = next(
            item
            for item in TOOLS
            if item["function"]["name"] == tool_name
        )
        allowed_keys = set(schema["function"]["parameters"].get("properties", {}))
        extra_keys = sorted(set(args) - allowed_keys)
        if extra_keys:
            return None, f"{tool_name} 不接受参数：{'、'.join(extra_keys)}"

        if tool_name == "get_patient_record":
            if args:
                return None, "get_patient_record 不接受任何参数"
            return {}, None

        waveform_id = self._trusted_waveform_id()
        if waveform_id is None:
            return None, "病历工具尚未返回可信的波形ID"

        if tool_name in {"validate_case_data", "analyze_waveform"}:
            supplied_id = args.get("waveform_id")
            if supplied_id is not None and supplied_id != waveform_id:
                return None, (
                    f"波形ID越权：当前患者绑定 {waveform_id}，"
                    f"不能改为 {supplied_id!r}"
                )
            seconds = args.get("segment_seconds", 60)
            if (
                not self._is_integer(seconds)
                or not 5 <= seconds <= 60
            ):
                return None, "segment_seconds 必须是 5 到 60 之间的整数"
            # 即使模型省略 waveform_id，本地也显式绑定当前患者，避免回落歧义。
            return {
                "waveform_id": waveform_id,
                "segment_seconds": seconds,
            }, None

        if tool_name == "compare_hr_windows":
            supplied_id = args.get("waveform_id")
            if supplied_id is not None and supplied_id != waveform_id:
                return None, (
                    f"波形ID越权：当前患者绑定 {waveform_id}，"
                    f"不能改为 {supplied_id!r}"
                )
            windows = args.get("windows_seconds", [30, 60])
            if (
                not isinstance(windows, list)
                or len(windows) != 2
                or not all(self._is_integer(item) for item in windows)
                or sorted(windows) != [30, 60]
            ):
                return None, "复核窗口固定为 30 秒和 60 秒，不能改选其他窗口"
            threshold = args.get("max_difference", 3)
            if not self._is_number(threshold) or float(threshold) != 3.0:
                return None, "稳定性阈值固定为 3 次/分，模型不能自行放宽"
            return {
                "waveform_id": waveform_id,
                "windows_seconds": [30, 60],
                "max_difference": 3,
            }, None

        if tool_name == "assess_asa_grade":
            patient = self.evidence["patient"]
            trusted = {
                "age": patient["年龄"],
                "coronary_heart_disease": patient["冠心病"],
                "diabetes": patient["糖尿病"],
                "kidney_failure": patient["肾功能不全"],
                "unstable": patient["病情不稳定"],
                "systolic_bp": patient["收缩压"],
                "bmi": patient["BMI"],
                "active_malignancy": patient["活动性恶性肿瘤"],
                "emergency_surgery": patient["急诊手术"],
                "difficult_airway": patient["困难气道"],
            }
            missing = sorted(set(trusted) - set(args))
            if missing:
                return None, f"ASA 参数不完整：缺少 {'、'.join(missing)}"
            mismatched = []
            for key, expected in trusted.items():
                supplied = args.get(key)
                if isinstance(expected, bool):
                    matches = isinstance(supplied, bool) and supplied is expected
                else:
                    matches = (
                        self._is_number(supplied)
                        and math.isclose(
                            float(supplied),
                            float(expected),
                            rel_tol=0.0,
                            abs_tol=1e-9,
                        )
                    )
                if not matches:
                    mismatched.append(key)
            if mismatched:
                return None, (
                    "ASA 参数与病历工具返回不一致："
                    + "、".join(sorted(mismatched))
                )
            # 使用本地证据中的原始类型和值执行，不采信模型重复抄写的数值。
            return trusted, None

        return None, f"未知工具：{tool_name}"

    def _run_agentic(self, task):
        """有界自主 Agent：模型在合法动作集中规划，本地执行器逐次验权。"""
        system = (
            PLANNER_SYSTEM_PROMPT
            + "\n"
            + build_profile_system_prompt(self.profile_key)
            + "所有工具结果由本地程序执行；只能从每轮提供的工具中选择。"
        )
        self.agent_messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": task},
        ]
        for _planning_round in range(1, MAX_ROUNDS + 1):
            actions = self._allowed_actions()
            if not actions:
                break
            schemas = self._planner_tool_schemas(actions)
            self.planner_turns += 1
            msg = chat_with_tools(self.agent_messages, schemas)
            self.agent_messages.append(msg)
            calls = msg.get("tool_calls") or []
            if not calls:
                self.agent_messages.append({
                    "role": "user",
                    "content": (
                        "当前证据链尚未满足，不能直接结束。"
                        f"当前只允许调用：{actions}。请选择一个工具继续。"
                    ),
                })
                continue
            for call in calls:
                name = call.get("function", {}).get("name")
                current_actions = self._allowed_actions()
                if name not in current_actions:
                    self.invalid_action_attempts += 1
                    reason = (
                        f"动作越权：{name} 不在当前合法动作 {current_actions} 中"
                    )
                    result = {"错误": reason}
                    self._emit({
                        "type": "agent_rejection",
                        "tool": name,
                        "allowed": current_actions,
                        "reason": reason,
                    })
                    self.agent_messages.append({
                        "role": "tool",
                        "tool_call_id": call.get("id", ""),
                        "content": json.dumps(result, ensure_ascii=False),
                    })
                    continue
                try:
                    args = json.loads(call["function"].get("arguments") or "{}")
                except (TypeError, ValueError) as exc:
                    self.invalid_action_attempts += 1
                    reason = f"{name} 参数不是有效 JSON：{exc}"
                    result = {"错误": reason}
                    self._emit({
                        "type": "agent_rejection",
                        "tool": name,
                        "allowed": current_actions,
                        "reason": reason,
                    })
                    self.agent_messages.append({
                        "role": "tool",
                        "tool_call_id": call.get("id", ""),
                        "content": json.dumps(result, ensure_ascii=False),
                    })
                    continue
                effective_args, argument_error = self._authorize_arguments(
                    name,
                    args,
                )
                if argument_error:
                    self.invalid_action_attempts += 1
                    result = {"错误": argument_error}
                    self._emit({
                        "type": "agent_rejection",
                        "tool": name,
                        "allowed": current_actions,
                        "reason": argument_error,
                    })
                    self.agent_messages.append({
                        "role": "tool",
                        "tool_call_id": call.get("id", ""),
                        "content": json.dumps(result, ensure_ascii=False),
                    })
                    continue
                key = TOOL_EVIDENCE_KEY[name]
                result = self._execute_tool(
                    key,
                    f"Agent 选择：{ACTION_TITLES[name]}",
                    name,
                    effective_args,
                )
                if "错误" in result:
                    # 工具失败不记为已完成，也不触发“资料缺失”误判；
                    # 结果回填后由规划器决定重试。
                    self.agent_messages.append({
                        "role": "tool",
                        "tool_call_id": call.get("id", ""),
                        "content": json.dumps(result, ensure_ascii=False),
                    })
                    continue
                if name == "get_patient_record":
                    self._build_ledger()
                visible = self._planner_visible_result(name, result)
                self.agent_messages.append({
                    "role": "tool",
                    "tool_call_id": call.get("id", ""),
                    "content": json.dumps(visible, ensure_ascii=False),
                })
                if (
                    name == "get_patient_record"
                    and self.profile_key == "full_assessment"
                    and has_blocking_missing(self.ledger)
                ):
                    self.stopped_at = "preop_ledger"
                    return self._ledger_gate_message()
                if name == "validate_case_data":
                    stopped = self._quality_gate()
                    if stopped:
                        self.stopped_at = "data_quality"
                        return stopped
            if self._allowed_actions() == []:
                break
        else:
            self.stopped_at = "planning_limit"
            return (
                f"流程规划达到最大轮数 {MAX_ROUNDS} 仍未形成完整证据链，已停止。"
            )
        if self._allowed_actions():
            self.stopped_at = "planning_limit"
            return "流程规划未能形成完整证据链，已停止。"
        if self.profile_key == "quick_hr":
            return self._compose_final(task, require_format=False)
        if self.profile_key == "discrepancy_review":
            return self._compose_final(task, require_format=False)
        report = self._compose_final(task, require_format=True)
        return (
            ledger_markdown(self.ledger)
            + "\n\n---\n\n"
            + report
        )

    def _metrics_snapshot(self):
        return {
            "profile_key": self.profile_key,
            "profile_label": self.profile["label"],
            "completed": self.stopped_at is None,
            "stopped_at": self.stopped_at,
            "planner_turns": self.planner_turns,
            "invalid_action_attempts": self.invalid_action_attempts,
            "tool_stages": list(self.tool_metrics),
            "tool_calls": len(self.tool_metrics),
            "tool_failures": sum(not item["success"] for item in self.tool_metrics),
            "report_generation_attempts": self.report_generation_attempts,
            "report_validation_attempts": self.report_validation_attempts,
            "validation_passed": self.validation_passed,
            "claim_validation_attempts": self.claim_validation_attempts,
            "claim_validation_passed": self.claim_validation_passed,
            "model_draft_published": self.model_draft_published,
            "rounds": self.rounds,
            "total_duration_ms": round(
                (time.perf_counter() - self.started_at) * 1000,
                2,
            ),
            "ledger": self.ledger["统计"] if self.ledger else None,
        }

    def run(self, task):
        try:
            return self._run_agentic(task)
        except Exception:
            self.stopped_at = self.stopped_at or "exception"
            raise
        finally:
            self.last_metrics = self._metrics_snapshot()
            self._emit({"type": "workflow_metrics", "metrics": self.last_metrics})


def run_workflow_result(task, on_event=None, profile_key=DEFAULT_PROFILE):
    """运行一次流程并返回完整结果对象（报告、轮数、指标、资料台账）。"""
    engine = PeriFlowEngine(profile_key=profile_key, on_event=on_event)
    report = engine.run(task)
    return WorkflowOutcome(
        report=report,
        rounds=engine.rounds,
        metrics=engine.last_metrics,
        ledger=engine.ledger,
    )


def run_workflow(task, on_event=None, profile_key=DEFAULT_PROFILE):
    """兼容旧调用：只返回 (报告文本, 流程轮数)。"""
    outcome = run_workflow_result(
        task,
        on_event=on_event,
        profile_key=profile_key,
    )
    return outcome.report, outcome.rounds
