"""PeriFlow 的术前资料核对台账。

定位：把“系统知道什么、不知道什么”先说清楚，再交给后续测量与规则阶段。
本模块只做确定性字段核对，不调用大模型，也不判断某个症状/药物对错。
"""

from __future__ import annotations


def _present(value):
    return value is not None and value != ""


def _yes_no(value):
    return "有" if bool(value) else "无"


CORE_FIELDS = (
    ("年龄", "基本信息", "关键", lambda v: f"{v}岁", "当前规则需要年龄"),
    ("冠心病", "既往病史", "关键", _yes_no, "影响 ASA 规则与围术期关注"),
    ("糖尿病", "既往病史", "关键", _yes_no, "影响 ASA 规则与围术期关注"),
    ("肾功能不全", "既往病史", "关键", _yes_no, "影响 ASA 规则与围术期关注"),
    ("病情不稳定", "当前状态", "关键", lambda v: "不稳定" if v else "稳定", "影响 ASA 基础级别"),
    ("收缩压", "生命体征", "关键", lambda v: f"{v} mmHg", "影响血压地板与循环判断"),
    ("BMI", "体格信息", "一般", lambda v: f"{v} kg/m²", "影响体重相关规则与关注"),
    ("活动性恶性肿瘤", "既往病史", "关键", _yes_no, "影响 ASA 规则与手术计划"),
    ("急诊手术", "手术信息", "关键", lambda v: "急诊" if v else "择期", "决定 E 标识与流程节奏"),
    ("困难气道", "气道风险", "关键", lambda v: "有，需预案" if v else "无", "影响气道准备"),
)


CONTEXT_FIELDS = (
    ("当前用药", "用药信息", "关键", "围术期停药、续用与相互作用核对"),
    ("过敏史", "用药信息", "关键", "避免围术期用药与接触性过敏"),
    ("既往检查结果", "既往检查", "关键", "避免重复检查，并判断结果是否缺失/过期"),
    ("手术名称", "手术信息", "关键", "判断手术部位、创伤与围术期风险"),
    ("手术等级", "手术信息", "一般", "辅助理解手术风险层级"),
    ("活动耐量", "功能状态", "一般", "反映日常功能储备与围术期耐受背景"),
)


def build_preop_ledger(patient: dict) -> dict:
    """从患者记录构建已确认/缺失台账；缺字段保留为缺失，不默认正常。"""
    confirmed = []
    missing = []
    for key, group, priority, formatter, _ in CORE_FIELDS:
        value = patient.get(key)
        if _present(value):
            confirmed.append({
                "项目": key,
                "分组": group,
                "优先级": priority,
                "值": formatter(value),
            })
        else:
            missing.append({
                "项目": key,
                "分组": group,
                "优先级": priority,
                "为什么需要": "当前评估规则必需字段",
            })
    for key, group, priority, why in CONTEXT_FIELDS:
        value = patient.get(key)
        if _present(value):
            confirmed.append({
                "项目": key,
                "分组": group,
                "优先级": priority,
                "值": str(value),
            })
        else:
            missing.append({
                "项目": key,
                "分组": group,
                "优先级": priority,
                "为什么需要": why,
            })
    expected = len(CORE_FIELDS) + len(CONTEXT_FIELDS)
    missing_critical = [
        item for item in missing if item["优先级"] == "关键"
    ]
    return {
        "台账类型": "术前资料核对",
        "生成方式": "本地确定性字段核对",
        "已确认": confirmed,
        "缺失": missing,
        "关键缺失": missing_critical,
        "统计": {
            "应核对项": expected,
            "已确认项": len(confirmed),
            "缺失项": len(missing),
            "关键缺失项": len(missing_critical),
            "完整率": round(len(confirmed) / expected, 4) if expected else 0,
        },
        "给模型摘要": {
            "完整率": round(len(confirmed) / expected, 4) if expected else 0,
            "关键缺失项目": [item["项目"] for item in missing_critical],
            "全部缺失项目": [item["项目"] for item in missing],
            "使用规则": "只说明资料是否提供；缺失不等于正常，不得自行补写。",
        },
    }


def has_blocking_missing(ledger: dict) -> bool:
    """关键资料缺失时，完整术前评估不得继续给出综合结论。"""
    return bool(ledger.get("关键缺失"))


def _grouped_confirmed(confirmed):
    groups = {}
    for item in confirmed:
        groups.setdefault(item["分组"], []).append(
            f"{item['项目']}：{item['值']}"
        )
    return groups


def ledger_markdown(ledger: dict, include_context_note=True) -> str:
    """转成医生可快速扫读的 Markdown 摘要。"""
    stats = ledger["统计"]
    lines = [
        "### 术前资料核对摘要（本地规则生成）",
        f"**资料完整度：{stats['已确认项']}/{stats['应核对项']} 项"
        f"（{stats['完整率'] * 100:.0f}%）**",
    ]
    item_number = 1
    for group, values in _grouped_confirmed(ledger["已确认"]).items():
        lines.append(f"{item_number}. **{group}**：" + "；".join(values))
        item_number += 1
    missing = ledger.get("缺失") or []
    if missing:
        key_items = [
            f"{item['项目']}（{item['为什么需要']}）"
            for item in missing
            if item["优先级"] == "关键"
        ]
        other_items = [
            item["项目"]
            for item in missing
            if item["优先级"] != "关键"
        ]
        if key_items:
            lines.append(f"{item_number}. **关键缺失**：" + "；".join(key_items))
            item_number += 1
        if other_items:
            lines.append(f"{item_number}. **建议补充**：" + "；".join(other_items))
            item_number += 1
    else:
        lines.append(f"{item_number}. **缺失**：无")
        item_number += 1
    if include_context_note:
        lines.append(
            f"{item_number}. **说明**：用药、过敏、既往检查、术式与活动耐量为合成演示上下文；"
            "台账只核对资料是否提供，不替代医生判断。"
        )
    return "\n".join(lines)
