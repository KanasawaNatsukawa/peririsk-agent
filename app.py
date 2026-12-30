# ============================================================
# PeriRisk Demo · Web 界面（Streamlit）
# 按钮下方 → "Agent 思考过程"区（灰色小字逐行，0.5 秒节奏）→ 最终报告
# 思考过程由 run_agent 的 on_event 回调实时驱动，和真实工具调用一一对应，不写死。
# 运行：streamlit run app.py  （或 python -m streamlit run app.py）
# ============================================================

import html
import time

import pandas as pd
import streamlit as st

# 直接复用 Agent 的主循环——工具、说明书、循环逻辑全在 peririsk_agent 里
import patient
import peririsk_agent as agent     # 用来在开跑前切换"当前患者"，Agent 本身一行不改
import twin_lab
from peririsk_agent import run_agent
from report_export import build_report_docx
from report_guard import highlight_key_facts
from workflow_profiles import (
    DEFAULT_PROFILE,
    PROFILE_ORDER,
    get_profile,
    list_profile_options,
)

st.set_page_config(
    page_title="PeriRisk 围术期风险评估智能体",
    page_icon="🏥",
    layout="centered",
)

# ---- 页面标题 ----
st.title("PeriRisk 围术期风险评估智能体")
st.caption("有界自主调度：大模型在合法动作集中选择工具，本地执行器核验参数与安全门槛")
st.html(
    """
    <style>
    .st-key-risk-report p {
        line-height: 1.8;
        margin-bottom: 0.8rem;
    }
    .st-key-risk-report h1 {
        font-size: 2rem;
        line-height: 1.35;
        margin-bottom: 0.8rem;
    }
    .st-key-risk-report h2,
    .st-key-risk-report h3 {
        font-size: 1.25rem;
        line-height: 1.4;
        margin: 0.9rem 0 0.55rem;
    }
    </style>
    """
)


# ---- 工具名 → 人类可读的中文动作（写进"[思考轮N] 正在…"标题）----
TOOL_DESC = {
    "get_patient_record": "查询患者病历",
    "validate_case_data": "检查病历与波形质量",
    "analyze_waveform": "分析监护波形",
    "compare_hr_windows": "比较心率窗口稳定性",
    "assess_asa_grade": "计算ASA麻醉分级",
}


PROFILE_OPTIONS = list_profile_options()
PROFILE_LABEL_TO_KEY = {
    profile["label"]: profile["key"]
    for profile in PROFILE_OPTIONS
}


def sync_task_to_profile():
    """切换使用场景时，把任务输入框同步为该模式的默认任务。"""
    label = st.session_state.get("workflow_profile_label")
    key = PROFILE_LABEL_TO_KEY.get(label, DEFAULT_PROFILE)
    st.session_state["agent_task"] = get_profile(key)["default_task"]


def fmt_args(args):
    """把工具参数字典格式成 key=value 串；太长就省略，免得一行太长。"""
    if not args:
        return ""
    s = ", ".join(f"{k}={v}" for k, v in args.items())
    if len(s) > 30:
        k0, v0 = next(iter(args.items()))
        return f"{k0}={v0}, ..."
    return s


def humanize_result(name, result):
    """把工具返回的原始 dict 转成一句话，比直接打印 dict 好读。"""
    if name == "get_patient_record":
        return (f"患者信息（{result.get('年龄')}岁，"
                f"冠心病{'阳性' if result.get('冠心病') else '阴性'}，"
                f"BMI {result.get('BMI')}，"
                f"收缩压 {result.get('收缩压')} mmHg）")
    if name == "validate_case_data":
        return (
            f"数据质量 {result.get('波形质量')}，"
            f"有效采样点 {result.get('有效采样点比例', 0) * 100:.1f}%，"
            f"自动选择分析窗口 {result.get('选择窗口起始秒')}–{result.get('选择窗口结束秒')} 秒，"
            f"异常采样点 {result.get('异常采样点', 0)} 个，"
            f"可继续分析：{'是' if result.get('是否可以继续分析') else '否'}"
        )
    if name == "analyze_waveform":
        waveform_id = result.get("波形ID", "?")
        start = result.get("分析窗口起始秒", "?")
        end = result.get("分析窗口结束秒", "?")
        return (f"算法心率 {result.get('算法心率')} 次/分"
                f"（{waveform_id}，自动选择 {start}–{end} 秒；"
                f"监护仪对照心率 {result.get('监护仪对照心率')}；"
                f"检测心跳 {result.get('检测心跳次数')} 次）")
    if name == "compare_hr_windows":
        return (
            f"最大心率差 {result.get('最大心率差')} 次/分，"
            f"{'稳定' if result.get('是否稳定') else '不稳定'}"
            f"（窗口 {result.get('比较窗口秒')}）")
    if name == "assess_asa_grade":
        grade = result.get("ASA分级", str(result))
        emergency = result.get("急诊标识", "无")
        airway = result.get("困难气道关注", "无")
        return f"{grade}；急诊标识 {emergency}；{airway}"
    return str(result)


def thought(text):
    """写一行灰色小字到界面：#666666、小一号、等宽、保留缩进。

    用 st.markdown + 内联 HTML 是为了精确控制颜色和字号
    （st.caption 做不到指定确切色值）。white-space:pre-wrap 保留"  →"的缩进。
    """
    safe = html.escape(text)
    st.markdown(
        f'<div style="color:#666666;font-size:0.88em;line-height:1.7;'
        f'white-space:pre-wrap;font-family:ui-monospace,SFMono-Regular,Consolas,monospace;">'
        f'{safe}</div>',
        unsafe_allow_html=True,
    )


class ThoughtRenderer:
    """把 Agent 事件流渲染成灰色小字逐行的思考过程。

    round 事件表示本地执行器即将运行模型选择的工具步骤，先缓存编号与名称；
    工具调用来了再显示。被执行器拒绝的动作单独显示拦截原因。
    报告生成事件表示证据已收齐，模型根据真实证据撰写或修正说明草稿。
    """

    def __init__(self):
        self._pending_round = None
        self.ledger = None
        self.metrics = None

    def __call__(self, ev):
        if ev["type"] == "round":
            self._pending_round = ev
        elif ev["type"] == "tool_call":
            if self._pending_round is not None:
                pending = self._pending_round
                title = pending.get("stage_title") or TOOL_DESC.get(
                    ev["name"], "执行本地工具"
                )
                thought(
                    f"[执行步骤 {pending['round_no']}] {title}..."
                )
                time.sleep(0.5)
                self._pending_round = None
            thought(f"  → 调用工具: {ev['name']}({fmt_args(ev['args'])})")
            time.sleep(0.5)
        elif ev["type"] == "tool_result":
            if "错误" in ev["result"]:
                thought(f"  ✗ 工具执行失败: {ev['result']['错误']}")
            else:
                thought(f"  ✓ 返回: {humanize_result(ev['name'], ev['result'])}")
            time.sleep(0.5)
        elif ev["type"] == "ledger_ready":
            self.ledger = ev["ledger"]
            stats = self.ledger["统计"]
            thought(
                f"  ✓ 术前资料台账: 已确认 {stats['已确认项']}/{stats['应核对项']} 项，"
                f"关键缺失 {stats['关键缺失项']} 项"
            )
            time.sleep(0.5)
        elif ev["type"] == "agent_rejection":
            thought(
                f"  ! 本地执行器已拦截不合规调用 {ev['tool']}："
                f"{ev['reason']}"
            )
            time.sleep(0.5)
        elif ev["type"] == "report_generation":
            if ev.get("is_correction"):
                thought("  → 报告未通过检查，模型按具体问题修正...")
            else:
                thought("  → 证据收集完成，模型根据真实工具返回撰写结果...")
            time.sleep(0.5)
        elif ev["type"] == "workflow_metrics":
            self.metrics = ev["metrics"]
        elif ev["type"] == "report_validation":
            if ev["passed"]:
                thought("  ✓ 本地核对: 报告格式、依据与关键事实通过")
            else:
                thought(
                    "  ! 模型草稿未通过本地格式/事实核对，已拦截，"
                    "正在要求模型修正: " + "；".join(ev["issues"])
                )
            time.sleep(0.5)


@st.cache_data(ttl="1h", max_entries=30)
def load_twin_waveform(
    waveform_id,
    display_seconds,
    flatline,
    conflict,
    cache_version=8,
):
    return twin_lab.waveform_view(
        waveform_id,
        display_seconds=display_seconds,
        flatline=flatline,
        heart_rate_conflict=conflict,
    )


@st.cache_data(ttl="1h", max_entries=10)
def load_twin_window_quality(waveform_id, cache_version=2):
    return twin_lab.candidate_quality_view(waveform_id)


@st.cache_data(ttl="1h", max_entries=20, show_spinner=False)
def make_report_docx(report, patient_name):
    try:
        return build_report_docx(report, patient_name)
    except ValueError:
        return None


def waveform_chart(waveform_df, peaks_df):
    """构造一条可缩放的 PPG 曲线，并在本地检测峰上叠加红点。"""
    line_data = [
        [float(time_value), None if pd.isna(pleth) else float(pleth)]
        for time_value, pleth in waveform_df[["time", "pleth"]].itertuples(
            index=False,
            name=None,
        )
    ]
    peak_data = peaks_df[["time", "pleth"]].to_numpy().tolist()
    max_time = float(waveform_df["time"].max()) if not waveform_df.empty else 0.0

    return {
        "animationDuration": 500,
        "grid": {"left": 58, "right": 22, "top": 26, "bottom": 52},
        "tooltip": {
            "trigger": "axis",
            "axisPointer": {"type": "cross"},
        },
        "xAxis": {
            "type": "value",
            "name": "时间（秒）",
            "min": 0,
            "max": max_time,
            "axisLabel": {"color": "#667085"},
            "nameTextStyle": {"color": "#475467"},
            "splitLine": {"show": False},
        },
        "yAxis": {
            "type": "value",
            "name": "脉搏波幅度（相对值）",
            "scale": True,
            "axisLabel": {"color": "#667085"},
            "nameTextStyle": {"color": "#475467"},
            "splitLine": {"lineStyle": {"color": "#EAECF0"}},
        },
        "dataZoom": [{"type": "inside", "filterMode": "none"}],
        "series": [
            {
                "name": "PPG 波形",
                "type": "line",
                "data": line_data,
                "showSymbol": False,
                "connectNulls": False,
                "sampling": "lttb",
                "lineStyle": {"color": "#2F6BFF", "width": 2},
                "itemStyle": {"color": "#2F6BFF"},
                "areaStyle": {
                    "color": {
                        "type": "linear",
                        "x": 0,
                        "y": 0,
                        "x2": 0,
                        "y2": 1,
                        "colorStops": [
                            {"offset": 0, "color": "rgba(47,107,255,0.20)"},
                            {"offset": 1, "color": "rgba(47,107,255,0.01)"},
                        ],
                    }
                },
            },
            {
                "name": "检测峰",
                "type": "scatter",
                "data": peak_data,
                "symbolSize": 8,
                "itemStyle": {
                    "color": "#E45756",
                    "borderColor": "#FFFFFF",
                    "borderWidth": 1,
                },
                "z": 3,
            },
        ],
    }


def candidate_quality_heatmap(candidates):
    """构造全部候选时间段的质量热力图。"""
    candidates = sorted(candidates, key=lambda item: item["起始秒"])
    x_labels = [
        f"{item['起始秒']}–{item['结束秒']}"
        for item in candidates
    ]
    max_outliers = max((item["异常采样点"] for item in candidates), default=0)
    rows = [
        (
            "异常点数量",
            [
                100.0 if max_outliers == 0
                else 100 * (1 - item["异常采样点"] / max_outliers)
                for item in candidates
            ],
            [f"{item['异常采样点']}" for item in candidates],
        ),
        (
            "有效采样率",
            [item["有效采样点比例"] * 100 for item in candidates],
            [f"{item['有效采样点比例'] * 100:.0f}%" for item in candidates],
        ),
        (
            "前后半段心率差",
            [
                max(0.0, 100 - item["前后半段心率差"] * 10)
                for item in candidates
            ],
            [f"{item['前后半段心率差']:.1f}" for item in candidates],
        ),
        (
            "监护仪心率差（仅评估）",
            [
                max(0.0, 100 - item["同源差"] * 10)
                for item in candidates
            ],
            [f"{item['同源差']:.1f}" for item in candidates],
        ),
    ]

    data = []
    for row_index, (_, scores, labels) in enumerate(rows):
        for column_index, candidate in enumerate(candidates):
            selected = candidate["是否选中"]
            data.append({
                "value": [column_index, row_index, round(scores[column_index], 1)],
                "label": {
                    "show": True,
                    "formatter": (
                        f"✓{labels[column_index]}"
                        if selected
                        else labels[column_index]
                    ),
                    "color": "#FFFFFF",
                    "fontWeight": "bold" if selected else "normal",
                },
                "itemStyle": {
                    "borderColor": "#F79009" if selected else "#FFFFFF",
                    "borderWidth": 4 if selected else 1,
                },
            })

    return {
        "animationDuration": 350,
        "grid": {"left": 126, "right": 16, "top": 16, "bottom": 72},
        "tooltip": {"show": False},
        "xAxis": {
            "type": "category",
            "data": x_labels,
            "axisLabel": {"rotate": 35, "color": "#667085"},
            "splitArea": {"show": True},
        },
        "yAxis": {
            "type": "category",
            "data": [row[0] for row in rows],
            "inverse": True,
            "axisLabel": {"color": "#475467"},
            "splitArea": {"show": True},
        },
        "visualMap": {
            "min": 0,
            "max": 100,
            "orient": "horizontal",
            "left": "center",
            "bottom": 4,
            "calculable": False,
            "text": ["好", "差"],
            "inRange": {
                "color": ["#D92D20", "#FDB022", "#D1FADF", "#12B76A"]
            },
        },
        "series": [{
            "name": "候选时间段质量",
            "type": "heatmap",
            "data": data,
            "emphasis": {
                "itemStyle": {
                    "shadowBlur": 8,
                    "shadowColor": "rgba(0,0,0,0.25)",
                }
            },
        }],
    }


def policy_comparison_chart(policies):
    """构造四种分析窗口选择策略的误差对比条形图。"""
    labels = [
        "理论上限（仅评估）"
        if item["策略"] == "参考最优"
        else item["策略"]
        for item in policies
    ]
    return {
        "animationDuration": 400,
        "grid": {"left": 116, "right": 34, "top": 38, "bottom": 28},
        "legend": {
            "top": 0,
            "data": ["监护仪心率差", "综合心率差"],
            "textStyle": {"color": "#475467"},
        },
        "tooltip": {"trigger": "axis", "axisPointer": {"type": "shadow"}},
        "xAxis": {
            "type": "value",
            "name": "次/分",
            "axisLabel": {"color": "#667085"},
            "splitLine": {"lineStyle": {"color": "#EAECF0"}},
        },
        "yAxis": {
            "type": "category",
            "data": labels,
            "inverse": True,
            "axisLabel": {"color": "#475467"},
        },
        "series": [
            {
                "name": "监护仪心率差",
                "type": "bar",
                "data": [item["同源差"] for item in policies],
                "label": {"show": True, "position": "right"},
                "itemStyle": {"color": "#2F6BFF"},
            },
            {
                "name": "综合心率差",
                "type": "bar",
                "data": [item["综合HR差"] for item in policies],
                "label": {"show": True, "position": "right"},
                "itemStyle": {"color": "#7F56D9"},
            },
        ],
    }


if "workflow_profile_label" not in st.session_state:
    st.session_state["workflow_profile_label"] = get_profile(DEFAULT_PROFILE)["label"]
if "agent_task" not in st.session_state:
    st.session_state["agent_task"] = get_profile(DEFAULT_PROFILE)["default_task"]


assessment_tab, lab_tab = st.tabs(
    ["临床评估", "虚拟患者推演"],
    key="main_workspace_tab",
    on_change="rerun",
)

if assessment_tab.open:
    with assessment_tab:
        # ---- 输入区：患者 + 自然语言任务 ----
        profile_label = st.selectbox(
            "使用场景（流程模式）",
            [profile["label"] for profile in PROFILE_OPTIONS],
            key="workflow_profile_label",
            on_change=sync_task_to_profile,
            help=(
                "三种模式使用相同的本地工具，但按医生当前任务走不同最小路径。"
                "当前是规则化流程配置，不是从历史点击日志学习出的偏好模型。"
            ),
        )
        selected_profile = get_profile(
            PROFILE_LABEL_TO_KEY.get(profile_label, DEFAULT_PROFILE)
        )
        st.caption(
            f"当前模式：{selected_profile['label']}——"
            f"{selected_profile['description']}"
        )
        with st.form("assessment_form", border=True):
            patient_label = st.selectbox(
                "选择评估患者",
                list(patient.PATIENTS.keys()),
                key="patient_label",
            )
            task = st.text_area(
                "评估任务",
                height=110,
                max_chars=1000,
                key="agent_task",
                help=(
                    "切换流程模式会自动填入该模式的默认任务；仍可按需修改措辞。"
                    "模式会限制模型可见和可执行的工具。"
                ),
            )
            submitted = st.form_submit_button(
                "开始术前风险评估",
                icon=":material/play_arrow:",
                width="stretch",
            )

        if submitted:
            task = task.strip()
            if not task:
                st.error("请输入评估任务。")
                st.stop()

            agent.set_patient(patient.PATIENTS[patient_label])
            st.markdown(
                '<p style="color:#666666;font-size:0.9em;margin:0.6em 0 0.2em;">Agent 思考过程</p>',
                unsafe_allow_html=True,
            )
            with st.status("正在调用大模型分析…", expanded=True) as status:
                renderer = ThoughtRenderer()
                report, rounds = run_agent(
                    task,
                    on_event=renderer,
                    profile_key=selected_profile["key"],
                )
                thought("信息收集完毕，正在组织结果...")
                time.sleep(0.5)
                status.update(label="分析完成", state="complete")

            st.session_state["assessment_result"] = {
                "report": report,
                "rounds": rounds,
                "profile_label": selected_profile["label"],
                "patient_name": patient.PATIENTS[patient_label]["姓名"],
                "task": task,
                "metrics": renderer.metrics,
                "ledger": renderer.ledger,
            }
            st.session_state["assessment_status"] = "pending"

        result = st.session_state.get("assessment_result")
        if result:
            result_status = st.session_state.get("assessment_status", "pending")
            st.divider()
            if result_status == "pending":
                st.warning(
                    "当前为待医生确认草稿。系统只完成资料核对、规则计算和文字整理；"
                    "确认前不作为最终报告，也不开放导出。"
                )
            elif result_status == "confirmed":
                st.success("医生已核对确认，本次结果可导出为报告草稿。")
            else:
                st.warning(
                    "医生已退回：本次结果不采用且不开放导出。系统不会直接编辑"
                    "已生成的结论；请修改输入资料或任务后重新运行流程。"
                )

            with st.container(key="risk-report"):
                st.markdown(
                    highlight_key_facts(result["report"]),
                    unsafe_allow_html=True,
                )

            action_left, action_right = st.columns(2)
            if result_status == "pending":
                with action_left:
                    if st.button(
                        "医生已核对，确认采用",
                        key="confirm_assessment",
                        icon=":material/verified:",
                        width="stretch",
                    ):
                        st.session_state["assessment_status"] = "confirmed"
                        st.rerun()
                with action_right:
                    if st.button(
                        "退回（不采用，不导出）",
                        key="return_assessment",
                        icon=":material/undo:",
                        width="stretch",
                    ):
                        st.session_state["assessment_status"] = "returned"
                        st.rerun()

            if result.get("metrics"):
                with st.expander("工程指标（本次运行）", expanded=False):
                    st.json(result["metrics"])

            if result_status == "confirmed":
                report_docx = make_report_docx(
                    result["report"],
                    result["patient_name"],
                )
                if report_docx:
                    st.download_button(
                        "下载已确认报告 Word（可打印）",
                        data=report_docx,
                        file_name=(
                            f"PeriRisk_术前风险核对摘要_"
                            f"{result['patient_name']}.docx"
                        ),
                        mime=(
                            "application/vnd.openxmlformats-officedocument."
                            "wordprocessingml.document"
                        ),
                        icon=":material/download:",
                        on_click="ignore",
                        width="content",
                    )
                    st.caption(
                        "导出发生在医生确认之后；报告是规则范围内草稿，"
                        "不是医疗器械结论喵"
                    )
            st.caption(
                f"本次流程：{result['profile_label']}，"
                f"共 {result['rounds']} 个流程步骤。"
            )

if lab_tab.open:
    with lab_tab:
        st.subheader("虚拟患者场景推演")
        st.caption(
            "拖动虚拟患者指标或注入数据故障，观察风险分级和 Agent 工具路径如何变化。"
            "本页用于验证数字孪生中的风险决策层，不是完整数字孪生。"
        )

        patient_label = st.selectbox(
            "推演患者",
            list(patient.PATIENTS.keys()),
            index=3,
            key="twin_patient_label",
        )
        selected_patient = patient.PATIENTS[patient_label]
        patient_name = selected_patient["姓名"]
        waveform_id = patient.PATIENT_WAVEFORMS[patient_name]
        baseline_bp = selected_patient["收缩压"]

        controls_left, controls_right = st.columns(2)
        with controls_left:
            display_seconds = st.segmented_control(
                "波形显示窗口",
                [5, 10, 30, 60],
                default=10,
                key="twin_display_seconds",
            ) or 10
        with controls_right:
            scenario = st.segmented_control(
                "模拟异常",
                twin_lab.SCENARIOS,
                default="正常",
                key="twin_scenario",
            ) or "正常"

        missing_bp = scenario == "缺少收缩压"
        flatline = scenario == "波形平直"
        conflict = scenario == "心率冲突"

        simulated_bp = st.slider(
            "虚拟患者收缩压（mmHg）",
            min_value=80,
            max_value=220,
            value=int(baseline_bp),
            step=1,
            key=f"twin_sbp_{patient_name}",
            disabled=missing_bp,
        )
        if missing_bp:
            simulated_bp = None

        with st.expander("扩展 ASA 参数", expanded=True):
            extra_left, extra_right = st.columns(2)
            with extra_left:
                simulated_bmi = st.slider(
                    "BMI（kg/m²）",
                    min_value=16.0,
                    max_value=50.0,
                    value=float(selected_patient["BMI"]),
                    step=0.1,
                    key=f"twin_bmi_{patient_name}",
                )
                simulated_emergency = st.toggle(
                    "急诊手术（只增加 E 标识）",
                    value=bool(selected_patient["急诊手术"]),
                    key=f"twin_emergency_{patient_name}",
                )
            with extra_right:
                simulated_malignancy = st.toggle(
                    "活动性恶性肿瘤",
                    value=bool(selected_patient["活动性恶性肿瘤"]),
                    key=f"twin_malignancy_{patient_name}",
                )
                simulated_difficult_airway = st.toggle(
                    "困难气道",
                    value=bool(selected_patient["困难气道"]),
                    key=f"twin_airway_{patient_name}",
                )

        baseline = twin_lab.asa_breakdown(selected_patient, baseline_bp)
        simulated = twin_lab.asa_breakdown(
            selected_patient,
            simulated_bp,
            bmi=simulated_bmi,
            active_malignancy=simulated_malignancy,
            emergency_surgery=simulated_emergency,
            difficult_airway=simulated_difficult_airway,
        )
        wave = load_twin_waveform(
            waveform_id,
            int(display_seconds),
            flatline,
            conflict,
            cache_version=8,
        )
        window_quality = load_twin_window_quality(
            waveform_id,
            cache_version=2,
        )

        chart_col, state_col = st.columns([1.55, 1], vertical_alignment="top")
        with chart_col:
            with st.container(border=True):
                st.markdown(
                    f"**{waveform_id} · 工具选择 "
                    f"{wave['工具选择起始秒']}–{wave['工具选择结束秒']} 秒 · "
                    f"显示前 {display_seconds} 秒**"
                )
                st.caption(
                    f"从 120 秒原始数据扫描 {wave['候选窗口数']} 个候选时间段："
                    f"{wave['窗口选择说明']}。"
                )
                st.echarts_chart(
                    waveform_chart(wave["waveform"], wave["peaks"]),
                    height=330,
                    width="stretch",
                    theme=None,
                    key="twin_ppg_chart",
                    alt=(
                        f"{patient_name} 的 PPG 波形，"
                        f"显示窗口内检测到 {wave['显示窗口峰数']} 个峰"
                    ),
                )
                st.caption(
                    f"红点为当前显示窗口检测到的峰；60 秒完整窗口检测到 "
                    f"{wave['60秒峰数']} 个峰。"
                    + (
                        f" 已断开 {wave['异常采样点']} 个原始异常采样点，"
                        f"共 {wave['异常区间数']} 段。"
                        if wave["异常采样点"]
                        else " 未检测到数据异常采样点。"
                    )
                )

        with state_col:
            with st.container(border=True):
                st.markdown("**虚拟患者状态**")
                metric_a, metric_b = st.columns(2)
                metric_a.metric("算法心率", f"{wave['算法心率']:.1f}")
                metric_b.metric("监护仪心率", f"{wave['PLETH_HR']:.1f}")
                st.caption("单位：次/分 · 监护仪心率为参考值")
                final_grade = simulated["最终分级"]
                grade_short = final_grade.split("（", 1)[0]
                st.metric(
                    "当前 ASA",
                    grade_short,
                    delta=(
                        f"较基线提高 {simulated['最终级别'] - baseline['最终级别']} 级"
                        if simulated["最终级别"] is not None
                        and simulated["最终级别"] > baseline["最终级别"]
                        else None
                    ),
                    delta_color="inverse",
                )
                if "（" in final_grade:
                    st.caption(final_grade.split("（", 1)[1].rstrip("）"))
                additional_marks = []
                if simulated["急诊标识"] == "E":
                    additional_marks.append("急诊标识 E")
                if simulated["困难气道"]:
                    additional_marks.append("困难气道需预案")
                if additional_marks:
                    st.caption(" · ".join(additional_marks))

                if flatline:
                    st.error("波形平直：峰检测失效，完整评估应暂停。")
                elif conflict:
                    st.warning(
                        f"算法心率与模拟监护仪值相差 {wave['心率差']:.1f} 次/分，"
                        "需要触发窗口稳定性复核。"
                    )
                elif missing_bp:
                    st.error("缺少收缩压：禁止继续给出可靠 ASA 分级。")
                elif wave["波形质量"] == "警告":
                    st.warning(wave["质量问题"])
                else:
                    st.success("数据质量通过，可继续完成风险评估。")

        st.markdown("#### 分析窗口质量热力图")
        with st.container(border=True):
            st.caption(
                "横轴为 120 秒原始数据中的 13 个候选 60 秒时间段，"
                "绿色越深表示质量越好，黄色边框表示工具最终选择。"
                "“监护仪心率差”表示算法心率与监护仪参考心率的差值，"
                "只用于评估展示，不参与自动选择分析窗口。"
            )
            st.echarts_chart(
                candidate_quality_heatmap(window_quality["候选窗口"]),
                height=350,
                width="stretch",
                theme=None,
                key="twin_window_quality_heatmap",
                alt=(
                    f"{patient_name} 的 13 个候选 PPG 分析窗口质量热力图"
                ),
            )
            quality_table = pd.DataFrame([
                {
                    "质量排名": item["质量排名"],
                    "时间段": f"{item['起始秒']}–{item['结束秒']} 秒",
                    "工具选择": "是" if item["是否选中"] else "否",
                    "异常/缺失": (
                        f"{item['异常采样点']} / {item['缺失采样点']}"
                    ),
                    "半窗心率差": item["前后半段心率差"],
                    "算法/参考心率": (
                        f"{item['算法心率']:.1f} / {item['PLETH_HR']:.1f}"
                    ),
                    "监护仪心率差": item["同源差"],
                    "综合心率差": item["综合HR差"],
                }
                for item in window_quality["候选窗口"]
            ])
            st.dataframe(
                quality_table,
                hide_index=True,
                width="stretch",
                column_config={
                    "质量排名": st.column_config.NumberColumn(
                        "质量排名",
                        format="%d",
                    ),
                    "半窗心率差": st.column_config.NumberColumn(
                        "半窗心率差",
                        format="%.1f",
                    ),
                    "监护仪心率差": st.column_config.NumberColumn(
                        "监护仪心率差",
                        format="%.1f",
                    ),
                    "综合心率差": st.column_config.NumberColumn(
                        "综合心率差",
                        format="%.1f",
                    ),
                },
                alt=f"{patient_name} 的候选时间段详细指标",
            )
            st.markdown("##### 分析窗口选择策略对比")
            policy_table = pd.DataFrame([
                {
                    "策略": (
                        "理论上限（仅评估）"
                        if item["策略"] == "参考最优"
                        else item["策略"]
                    ),
                    "时间段": f"{item['窗口起始秒']}–{item['窗口结束秒']} 秒",
                    "算法心率": item["算法心率"],
                    "监护仪对照心率": item["PLETH_HR"],
                    "监护仪心率差": item["同源差"],
                    "综合心率差": item["综合HR差"],
                }
                for item in window_quality["策略对比"]
            ])
            st.echarts_chart(
                policy_comparison_chart(window_quality["策略对比"]),
                height=260,
                width="stretch",
                theme=None,
                key="twin_window_policy_chart",
                alt=f"{patient_name} 的四种分析窗口选择策略误差对比",
            )
            st.dataframe(
                policy_table,
                hide_index=True,
                width="stretch",
                column_config={
                    "算法心率": st.column_config.NumberColumn(
                        "算法心率",
                        format="%.1f",
                    ),
                    "监护仪对照心率": st.column_config.NumberColumn(
                        "监护仪对照心率",
                        format="%.1f",
                    ),
                    "监护仪心率差": st.column_config.NumberColumn(
                        "监护仪心率差",
                        format="%.1f",
                    ),
                    "综合心率差": st.column_config.NumberColumn(
                        "综合心率差",
                        format="%.1f",
                    ),
                },
                alt=f"{patient_name} 的分析窗口选择策略明细",
            )
            st.caption(
                "“理论上限”直接使用参考答案挑窗，只用于展示理论下界，"
                "不能进入真实 Agent 策略。"
            )

        st.markdown("#### 基线状态与推演状态")
        comparison = pd.DataFrame([
            {
                "状态": "基线",
                "收缩压": f"{baseline_bp} mmHg",
                "ASA": baseline["最终分级"],
                "附加标记": (
                    f"BMI {baseline['BMI']}；"
                    f"急诊 {baseline['急诊标识']}；"
                    f"困难气道 {'有' if baseline['困难气道'] else '无'}"
                ),
                "说明": baseline["解释"],
            },
            {
                "状态": "推演",
                "收缩压": "缺失" if simulated_bp is None else f"{simulated_bp} mmHg",
                "ASA": simulated["最终分级"],
                "附加标记": (
                    f"BMI {simulated['BMI']}；"
                    f"急诊 {simulated['急诊标识']}；"
                    f"困难气道 {'有' if simulated['困难气道'] else '无'}"
                ),
                "说明": simulated["解释"],
            },
        ])
        st.dataframe(
            comparison,
            hide_index=True,
            width="stretch",
            column_config={
                "收缩压": st.column_config.TextColumn("收缩压"),
                "ASA": st.column_config.TextColumn("ASA"),
                "附加标记": st.column_config.TextColumn("附加标记"),
                "说明": st.column_config.TextColumn("因果说明", width="large"),
            },
        )

        path = twin_lab.scenario_path(scenario, conflict=conflict)
        st.markdown("#### Agent 工具路径")
        with st.container(border=True):
            st.markdown(" → ".join(f"`{step}`" for step in path))
            st.caption("该路径根据场景和数据质量变化，不是固定执行全部工具。")

        st.caption(
            "模拟异常仅作用于当前页面演示，不修改病例文件；"
            "本页是静态场景推演，不包含实时同步或生理仿真；"
            "不是临床决策系统，ASA 仍为简化规则。"
        )
