"""最终结果可信性：权威结论生成 + 模型报告事实核对。

“正确”在本项目中分两层：
1. 本地程序根据真实输入与固定规则生成权威结论，不依赖模型自述；
2. 模型写出的说明只能作为草稿，必须通过数值、ASA/修饰标识和禁用内容核对。
心率与监护仪心率参考的差异只按预设工程阈值描述，不宣称临床金标准正确。
"""

from __future__ import annotations

import re

from report_guard import FORBIDDEN_TERMS, REDUNDANT_HEART_RATE_PATTERN


HR_TOLERANCE = 3.0


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _same_number(observed, expected, tolerance=0.11):
    obs = _number(observed)
    exp = _number(expected)
    return obs is not None and exp is not None and abs(obs - exp) <= tolerance


def _heart_rate_assessment(evidence):
    waveform = evidence.get("waveform") or {}
    algorithm = _number(waveform.get("算法心率"))
    reference = _number(waveform.get("监护仪对照心率"))
    if algorithm is None or reference is None:
        return {
            "available": False,
            "status": "unavailable",
            "message": "缺少算法心率或监护仪对照心率，无法核对。",
            "warnings": ["心率结果不完整"],
        }
    gap = round(abs(algorithm - reference), 2)
    within = gap <= HR_TOLERANCE
    stability = evidence.get("stability") or {}
    compared = bool(stability) and "错误" not in stability
    stable = stability.get("是否稳定") if compared else None
    warnings = []
    if not within:
        warnings.append(
            f"算法心率与监护仪心率参考相差 {gap:.1f} 次/分，超过工程阈值 {HR_TOLERANCE:.1f}"
        )
    if compared and stable is False:
        warnings.append("30/60 秒窗口复核判定为不稳定")
    if within:
        text = (
            f"算法心率 {algorithm:.1f} 次/分，监护仪对照心率 {reference:.1f} 次/分，"
            f"绝对差 {gap:.1f} 次/分，未超过预设工程阈值 {HR_TOLERANCE:.1f} 次/分。"
        )
        status = "within_engineering_tolerance"
    else:
        text = (
            f"算法心率 {algorithm:.1f} 次/分，监护仪对照心率 {reference:.1f} 次/分，"
            f"绝对差 {gap:.1f} 次/分，超过工程阈值 {HR_TOLERANCE:.1f} 次/分，需人工复核。"
        )
        status = "manual_review_required"
    if compared:
        max_diff = _number(stability.get("最大心率差"))
        stability_text = (
            f"30/60 秒窗口最大心率差 {max_diff:.1f} 次/分，"
            + ("判定稳定。" if stable else "判定不稳定。")
        )
    else:
        stability_text = ""
    return {
        "available": True,
        "algorithm": algorithm,
        "reference": reference,
        "absolute_difference": gap,
        "threshold": HR_TOLERANCE,
        "within_tolerance": within,
        "stability_compared": compared,
        "stable": stable,
        "status": status,
        "message": text,
        "stability_message": stability_text,
        "warnings": warnings,
    }


def build_authoritative_result(evidence, ledger, profile_key):
    """由本地真实证据生成最终权威结论；不经过大模型。"""
    result = {
        "profile_key": profile_key,
        "ledger": ledger["统计"],
        "heart_rate": _heart_rate_assessment(evidence),
        "asa": None,
        "warnings": [],
        "status": "verified_in_scope",
    }
    result["warnings"].extend(result["heart_rate"].get("warnings", []))
    if ledger.get("关键缺失"):
        result["status"] = "stopped_incomplete_information"
        result["warnings"].append("关键术前资料缺失")
    if profile_key == "full_assessment":
        asa = evidence.get("asa") or {}
        grade = asa.get("ASA分级")
        emergency = asa.get("急诊标识", "无")
        airway = asa.get("困难气道关注", "无")
        if not grade:
            result["status"] = "unavailable"
            result["warnings"].append("缺少 ASA 规则工具返回")
        else:
            result["asa"] = {
                "grade": grade,
                "emergency_marker": emergency,
                "difficult_airway": airway,
                "message": (
                    f"简化 ASA 规则输出：{grade}；急诊标识：{emergency}；"
                    f"困难气道关注：{airway}。"
                ),
            }
            if emergency == "E":
                result["warnings"].append("急诊手术只附加 E 标识，需按临床流程人工确认")
            if airway not in ("无", "", None):
                result["warnings"].append("规则提示困难气道关注，需麻醉医生确认预案")
    if result["warnings"]:
        result["status"] = "verified_with_manual_review_flags"
    return result


def authoritative_markdown(result):
    """把本地权威结论转成医生可读摘要。"""
    title = "本地程序核对结果（权威结论）"
    items = []
    if result["status"] == "verified_in_scope":
        items.append("**工程核对状态**：通过，未触发数值差异或缺失警告。")
    elif result["status"] == "verified_with_manual_review_flags":
        items.append("**工程核对状态**：已完成，但存在需人工复核项。")
    else:
        items.append("**工程核对状态**：未完成，不能作为确定结论。")

    ledger = result["ledger"]
    items.append(
        f"**资料完整度**：{ledger['已确认项']}/{ledger['应核对项']} 项，"
        f"关键缺失 {ledger['关键缺失项']} 项。"
    )
    hr = result["heart_rate"]
    if hr.get("available"):
        items.append("**心率核对**：" + hr["message"])
        if hr.get("stability_message"):
            items.append("**窗口稳定性**：" + hr["stability_message"])
    else:
        items.append("**心率核对**：" + hr.get("message", "不可用"))
    if result.get("asa"):
        items.append("**简化 ASA 规则**：" + result["asa"]["message"])
    if result["warnings"]:
        items.append("**需人工复核**：" + "；".join(result["warnings"]))
    items.append(
        "**可信性边界**：心率只按与监护仪心率参考的工程阈值描述；"
        "ASA 是简化规则内输出，不等同完整临床风险或医生诊断。"
    )
    lines = [f"### {title}"]
    lines.extend(f"{number}. {item}" for number, item in enumerate(items, 1))
    return "\n".join(lines)


def _collect_matches(report, pattern, flags=0):
    return [m.group(1) for m in re.finditer(pattern, report, flags)]


def _normalize_grade(value):
    mapping = {
        "1": "I", "一": "I", "I": "I",
        "2": "II", "二": "II", "II": "II",
        "3": "III", "三": "III", "III": "III",
        "4": "IV", "四": "IV", "IV": "IV",
        "5": "V", "五": "V", "V": "V",
    }
    return mapping.get(str(value).strip().upper())


def _evidence_grade(grade_text):
    match = re.match(
        r"\s*(III|IV|V|II|I|[1-5一二三四五])",
        str(grade_text or ""),
    )
    return _normalize_grade(match.group(1)) if match else None


def verify_report_claims(report, evidence, ledger, profile_key):
    """核对模型草稿中的关键事实；不把“格式正确”当成“内容正确”。"""
    report = report or ""
    issues = []
    checks = []

    def check_numeric(label, pattern, expected, required=False, flags=0):
        matches = _collect_matches(report, pattern, flags)
        if required and not matches:
            issues.append(f"缺少可核对数值：{label}")
            checks.append({"项目": label, "状态": "缺失"})
            return
        if not matches:
            checks.append({"项目": label, "状态": "未提及"})
            return
        wrong = [value for value in matches if not _same_number(value, expected)]
        if wrong:
            issues.append(
                f"{label}与工具证据不一致：报告写 {'、'.join(wrong)}，"
                f"证据为 {expected}"
            )
            checks.append({"项目": label, "状态": "不一致"})
        else:
            checks.append({"项目": label, "状态": "一致"})

    waveform = evidence.get("waveform") or {}
    patient = evidence.get("patient") or {}
    check_numeric(
        "算法心率",
        r"算法心率\s*(?:为|是|：|:)?\s*(\d+(?:\.\d+)?)\s*次/分",
        waveform.get("算法心率"),
        required=True,
    )
    check_numeric(
        "监护仪对照心率",
        r"监护仪(?:对照|参考)?心率\s*(?:为|是|：|:)?\s*(\d+(?:\.\d+)?)\s*次/分",
        waveform.get("监护仪对照心率"),
        required=True,
    )
    check_numeric(
        "收缩压",
        r"收缩压\s*(?:为|是|：|:)?\s*(\d+(?:\.\d+)?)\s*mmHg",
        patient.get("收缩压"),
        required=False,
        flags=re.IGNORECASE,
    )
    check_numeric(
        "BMI",
        r"BMI\s*(?:为|是|：|:)?\s*(\d+(?:\.\d+)?)",
        patient.get("BMI"),
        required=False,
        flags=re.IGNORECASE,
    )
    check_numeric(
        "年龄",
        r"(\d{1,3})\s*岁",
        patient.get("年龄"),
        required=False,
    )

    stability = evidence.get("stability") or {}
    if profile_key == "discrepancy_review":
        check_numeric(
            "最大心率差",
            r"(?:最大心率差|最大差值?)\s*(?:为|是|：|:)?\s*(\d+(?:\.\d+)?)\s*次/分",
            stability.get("最大心率差"),
            required=True,
        )

    asa = evidence.get("asa") or {}
    grade = asa.get("ASA分级")
    if profile_key == "full_assessment":
        expected_grade = _evidence_grade(grade)
        grades = [
            _normalize_grade(value)
            for value in _collect_matches(
                report,
                r"ASA\s*(?:分[级級]\s*)?(?:为|是|：|:)?\s*(III|IV|V|II|I|[1-5一二三四五])\s*级?",
                re.IGNORECASE,
            )
        ]
        if not grades:
            issues.append("未找到 ASA 分级结论")
            checks.append({"项目": "ASA 分级", "状态": "缺失"})
        elif any(item != expected_grade for item in grades):
            issues.append(
                f"ASA 分级与规则工具不一致：报告出现 {grades}，证据为 {expected_grade}"
            )
            checks.append({"项目": "ASA 分级", "状态": "不一致"})
        else:
            checks.append({"项目": "ASA 分级", "状态": "一致"})
        # 急诊 E 标识若在报告中出现，必须与工具一致。
        marker_matches = _collect_matches(
            report,
            r"急诊(?:标识|标记)\s*(?:为|是|：|:)?\s*(E|无)",
            re.IGNORECASE,
        )
        expected_marker = str(asa.get("急诊标识", "无"))
        if marker_matches and any(value.upper() != expected_marker.upper() if expected_marker == "E" else value != "无" for value in marker_matches):
            issues.append("急诊标识与规则工具不一致")
            checks.append({"项目": "急诊标识", "状态": "不一致"})
        # 规则提示困难气道时，最终草稿不得遗漏。
        if asa.get("困难气道关注") not in ("无", "", None) and "困难气道" not in report:
            issues.append("报告遗漏困难气道关注")
            checks.append({"项目": "困难气道关注", "状态": "缺失"})
    else:
        if re.search(r"ASA\s*(?:分[级級]|为|是|[IVX]|[1-5])", report, re.IGNORECASE):
            issues.append("当前流程模式不输出 ASA 分级，模型草稿越界")
            checks.append({"项目": "模式越界", "状态": "不一致"})

    for term in FORBIDDEN_TERMS:
        if term in report:
            issues.append(f"出现证据未提供的禁用字段：{term}")
    if re.search(r"\btrue\b|\bfalse\b", report, re.IGNORECASE):
        issues.append("出现未转换的 true/false")
    if REDUNDANT_HEART_RATE_PATTERN.search(report):
        issues.append("出现内部心率字段简称")
    return {"通过": not issues, "问题": issues, "核对项": checks}


def build_claim_correction_message(validation):
    problems = "；".join(validation["问题"])
    return (
        f"事实核对未通过：{problems}。请只使用本轮工具证据中的原数值和 ASA 结论重写，"
        "不得改动数字、等级、标识或补写证据外的字段。"
    )
