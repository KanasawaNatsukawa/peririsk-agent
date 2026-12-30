# ============================================================
# PeriRisk Demo · 公共模块：调用 DeepSeek
# 全项目只有这一处知道"怎么跟大模型说话"：
#   以后想换模型 / 改提示词 / 改接口地址，只改这个文件。
# ============================================================

import json

import requests

from config import API_KEY   # key 统一从 config.py 读取（已被 .gitignore 保护，不进仓库）

API_URL = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-chat"      # deepseek-chat = 对话模型，便宜够用

def chat_with_tools(messages, tools, timeout=60, temperature=0.2):
    """把当前合法工具菜单交给规划器，返回模型的一条回复。

    返回响应里的那条 assistant 消息（dict），调用方要看它点了什么菜：
      - 含 tool_calls → 模型选择工具，本地核验后才执行并回填结果
      - 只有 content  → 模型试图提前结束；证据未齐时执行器会拒绝并继续
    """
    payload = {
        "model": MODEL,
        "messages": messages,
        "tools": tools,
        "temperature": temperature,
    }
    resp = requests.post(
        API_URL,
        headers={
            "Authorization": "Bearer " + API_KEY,
            "Content-Type": "application/json",
        },
        data=json.dumps(payload),
        timeout=timeout,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"DeepSeek 请求失败（状态码 {resp.status_code}）：{resp.text}")
    return resp.json()["choices"][0]["message"]


def chat_without_tools(messages, timeout=60, temperature=0.2):
    """只生成文字、不向模型提供工具菜单。

    规划器收齐证据后，本地程序已经生成权威结论；这里让模型根据真实证据
    撰写或修正说明草稿，因此模型不能再发起工具调用或改变计算结果。
    """
    payload = {
        "model": MODEL,
        "messages": messages,
        "temperature": temperature,
    }
    resp = requests.post(
        API_URL,
        headers={
            "Authorization": "Bearer " + API_KEY,
            "Content-Type": "application/json",
        },
        data=json.dumps(payload),
        timeout=timeout,
    )
    if resp.status_code != 200:
        raise RuntimeError(
            f"DeepSeek 请求失败（状态码 {resp.status_code}）：{resp.text}"
        )
    return resp.json()["choices"][0]["message"]["content"]
