"""围术期评估的三类流程模式。

这些模式把麻醉医生在术前最常见的任务意图写成明确配置：
1. 快速心率核对：只看当前心率，不评估 ASA；
2. 完整术前评估：形成三段式风险评估报告；
3. 结果存疑复核：重点比较 30/60 秒窗口是否稳定。

模式是人工定义的规则化配置，不代表从真实用户点击日志学习出的偏好模型。
"""

from __future__ import annotations


DEFAULT_PROFILE = "full_assessment"
PROFILE_ORDER = (
    "quick_hr",
    "full_assessment",
    "discrepancy_review",
)


WORKFLOW_PROFILES = {
    "quick_hr": {
        "key": "quick_hr",
        "label": "快速心率核对",
        "description": "只想快速确认当前患者心率与波形是否可用，不评估 ASA。",
        "default_task": "只计算当前患者的心率，不评估 ASA，也不要生成完整术前风险评估报告。",
        "allowed_tools": (
            "get_patient_record",
            "validate_case_data",
            "analyze_waveform",
        ),
        "requires_full_report": False,
        "system_guidance": (
            "【当前流程模式：快速心率核对】\n"
            "用户显式选择快速核对。模型只会在本地开放的合法工具中自主规划；"
            "目标是完成病历读取、数据质量检查和 PPG 心率分析，不调用 ASA 分级工具。"
            "数据质量不足时由本地闸门停止，不能猜测心率或生成三章节报告。"
        ),
    },
    "full_assessment": {
        "key": "full_assessment",
        "label": "术前资料核对与评估",
        "description": "先核对用药、过敏、既往检查、术式等资料，再做质控、心率与 ASA 规则摘要。",
        "default_task": "请先核对当前患者的术前资料是否完整；关键资料齐全后，完成规则范围内评估草稿并等待医生确认。",
        "allowed_tools": (
            "get_patient_record",
            "validate_case_data",
            "analyze_waveform",
            "compare_hr_windows",
            "assess_asa_grade",
        ),
        "requires_full_report": True,
        "system_guidance": (
            "【当前流程模式：术前资料核对与评估】\n"
            "病历读取与资料核对是进入测量前的安全前提。质量闸门通过后，"
            "模型可以在每轮提供的合法工具中自主决定先分析 PPG 心率还是先做 ASA 规则分级。"
            "若算法心率与监护仪对照心率差值超过 3 次/分，compare_hr_windows 会动态进入"
            "合法动作集，且必须按 30/60 秒窗口和固定阈值复核。模型不能切换患者波形、"
            "篡改 ASA 输入或跳过尚未完成的证据；证据齐备后只整理说明草稿并等待医生确认。"
        ),
    },
    "discrepancy_review": {
        "key": "discrepancy_review",
        "label": "结果存疑复核",
        "description": "当算法值与监护值不一致或波形有疑问时，重点判断选窗稳定性。",
        "default_task": (
            "请复核当前患者的心率是否稳定：检查数据质量，比较 30 秒和 60 秒窗口，"
            "说明是否存在不一致，不评估 ASA。"
        ),
        "allowed_tools": (
            "get_patient_record",
            "validate_case_data",
            "analyze_waveform",
            "compare_hr_windows",
        ),
        "requires_full_report": False,
        "system_guidance": (
            "【当前流程模式：结果存疑复核】\n"
            "用户显式要求复核心率稳定性。质量闸门通过后，模型可在合法工具中决定先分析"
            "主窗口还是直接比较窗口，但最终必须齐备 PPG 分析结果和稳定性复核结果。"
            "窗口固定为 30/60 秒，最大允许心率差固定为 3 次/分，模型不能改阈值，"
            "也不能调用 ASA 或输出三章节完整报告。"
        ),
    },
}


def get_profile(profile_key: str = DEFAULT_PROFILE) -> dict:
    """返回一个流程模式配置；未知模式立即报错，避免静默退回默认行为。"""
    if profile_key not in WORKFLOW_PROFILES:
        choices = "、".join(PROFILE_ORDER)
        raise ValueError(f"未知流程模式：{profile_key!r}；可选值：{choices}")
    return WORKFLOW_PROFILES[profile_key]


def list_profile_options() -> list[dict]:
    """按界面展示顺序返回三种模式。"""
    return [WORKFLOW_PROFILES[key] for key in PROFILE_ORDER]


def tools_for_profile(profile_key: str, all_tools: list[dict]) -> list[dict]:
    """只向模型暴露当前模式允许的工具 Schema。"""
    allowed = set(get_profile(profile_key)["allowed_tools"])
    return [
        schema
        for schema in all_tools
        if schema.get("function", {}).get("name") in allowed
    ]


def build_profile_system_prompt(profile_key: str) -> str:
    """返回附加到主系统提示词后的模式规则。"""
    return get_profile(profile_key)["system_guidance"]
