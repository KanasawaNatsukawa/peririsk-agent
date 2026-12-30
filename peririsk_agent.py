# ============================================================
# PeriRisk Agent 入口。
#
# 当前主链路是有界自主 Agent：
#   模型在每轮合法工具中自主选择下一步；本地执行器逐次核验动作、参数与安全门槛。
#   三类使用场景（快速心率、完整评估、存疑复核）由 workflow_profiles 配置。
# 用法：python peririsk_agent.py
# ============================================================

import argparse
import os
import sys
import threading
import time

from runtime_state import set_patient
from periflow_engine import MAX_ROUNDS, run_workflow
from workflow_profiles import (
    DEFAULT_PROFILE,
    PROFILE_ORDER,
    get_profile,
)

# ---- 终端着色 + loading 动画 ----
# Windows 下默认没开 ANSI 转义，调一次空命令激活 VT 处理（Win10+ 才支持彩色）
if os.name == "nt":
    os.system("")

# 颜色常量（ANSI 转义码）
BLUE = "\033[34m"      # 思考轮
YELLOW = "\033[33m"    # 调用工具
GREEN = "\033[32m"     # 工具结果
CYAN = "\033[36m"      # 标题 / 信息
BOLD = "\033[1m"
RESET = "\033[0m"


class Spinner:
    """命令行 loading 动画。包住会阻塞的调用（请求大脑、跑工具）。

    用法：
        with Spinner("正在分析波形…"):
            result = 阻塞调用()
    动画在后台线程转圈，主线程阻塞期间用户不会以为程序卡死。
    """
    FRAMES = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

    def __init__(self, text):
        self.text = text
        self._stop = False
        self._thread = None

    def _spin(self):
        i = 0
        while not self._stop:
            sys.stdout.write(f"\r{CYAN}{self.text} {self.FRAMES[i % len(self.FRAMES)]}{RESET}")
            sys.stdout.flush()
            time.sleep(0.08)
            i += 1
        # 退出时清掉这一行，免得和后面的输出挤在一起
        sys.stdout.write("\r" + " " * (len(self.text) + 4) + "\r")
        sys.stdout.flush()

    def __enter__(self):
        self._thread = threading.Thread(target=self._spin, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop = True
        if self._thread:
            self._thread.join()


# ============================================================
# 命令行入口
# ============================================================

def _needs_report_guard(task, report, profile_key=None):
    """判断是否需要执行完整报告的三段式和证据校验。

    profile_key 为 None 时保留旧版按任务/报告文本推断的行为，兼容已有调用；
    显式选择流程模式后，由该模式决定是否要求完整报告。
    """
    if profile_key is not None:
        return bool(get_profile(profile_key)["requires_full_report"])
    if any(section in report for section in ("【风险评估】", "【麻醉关注点】", "【建议】")):
        return True
    if any(
        phrase in task
        for phrase in ("不要生成", "不生成", "无需报告", "只要心率", "只计算心率")
    ):
        return False
    return any(
        phrase in task
        for phrase in ("完整术前风险评估", "风险评估报告", "输出报告", "生成报告")
    )


def run_agent(task, on_event=None, profile_key=DEFAULT_PROFILE):
    """运行 PeriRisk 有界自主评估，返回 (最终文本, 流程轮数)。

    规划器通过 tool_calls 在当前合法动作集中选择下一步；执行器核验动作、
    参数与安全门槛。证据收齐后由本地生成权威结论，再核对模型说明草稿。
    profile_key 决定三类使用场景之一。
    """
    return run_workflow(task, on_event=on_event, profile_key=profile_key)


def print_report(report):
    """给最终文本做终端排版：标题着色、ASA 分级行高亮突出。

    最终文本由本地权威结论与经核对的模型草稿组成。逐行扫一遍：标题行青色加粗，
    含 ASA 的行黄色加粗——答辩时观众一眼就能看到分级结论。
    """
    for line in report.splitlines():
        if line.startswith("#"):
            print(f"{BOLD}{CYAN}{line}{RESET}")
        elif "ASA" in line:
            print(f"{BOLD}{YELLOW}{line}{RESET}")
        else:
            print(line)


# ============================================================
# 启动
# ============================================================
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="PeriRisk Agent 命令行入口")
    parser.add_argument(
        "task",
        nargs="*",
        help="自然语言任务；省略时使用所选模式的默认任务",
    )
    parser.add_argument(
        "--mode",
        "--profile",
        dest="profile_key",
        choices=PROFILE_ORDER,
        default=DEFAULT_PROFILE,
        help="流程模式：quick_hr / full_assessment / discrepancy_review",
    )
    cli_args = parser.parse_args()
    # 命令行带提示词就用提示词，否则用当前模式的默认任务，方便快速测试不同输入
    task = (
        " ".join(cli_args.task).strip()
        or get_profile(cli_args.profile_key)["default_task"]
    )
    profile = get_profile(cli_args.profile_key)
    print(f"{BOLD}{CYAN}{'═' * 56}{RESET}")
    print(f"{BOLD}{CYAN}  PeriRisk Agent（有界自主调度）开始评估{RESET}")
    print(f"{CYAN}  流程模式：{profile['label']}{RESET}")
    print(f"{CYAN}  任务：{task}{RESET}")
    print(f"{BOLD}{CYAN}{'═' * 56}{RESET}")
    report, rounds = run_agent(task, profile_key=cli_args.profile_key)
    print(f"{BOLD}{CYAN}{'═' * 56}{RESET}")
    print(f"{BOLD}{CYAN}  最终输出{RESET}")
    print(f"{BOLD}{CYAN}{'═' * 56}{RESET}")
    print_report(report)
    print(f"{BOLD}{CYAN}{'═' * 56}{RESET}")
    print(f"{GREEN}{BOLD}PeriRisk Agent 完成（共 {rounds} 个流程步骤）{RESET}")
