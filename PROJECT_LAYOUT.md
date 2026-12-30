# PeriRisk 项目目录说明

## 根目录只保留运行入口和公共模块

| 文件 | 用途 |
|---|---|
| `peririsk_agent.py` | 命令行入口，复用有界自主评估引擎 |
| `periflow_engine.py` | 动态合法动作集、本地执行器、证据收集与报告核对主循环 |
| `workflow_profiles.py` | 快速心率、完整评估、存疑复核三类任务配置 |
| `preop_context.py` / `preop_ledger.py` | 补充术前资料与 16 项核对台账 |
| `result_verifier.py` | 本地权威结论、模型关键事实核对 |
| `app.py` | Streamlit Web 界面 |
| `evaluate.py` | 20 例批量评估 |
| `window_evaluation_results.csv` | 260 个候选窗口的逐窗明细 |
| `window_evaluation_summary.csv` | 自动选窗与全候选窗口汇总 |
| `window_policy_comparison.csv` | 四种选窗策略对比 |
| `heart_rate_parameter_search.csv` | 40 组心率检测参数网格搜索结果 |
| `asa_risk.py` | ASA 规则引擎 |
| `patient.py` | 患者档案与摘要 |
| `llm.py` | DeepSeek 调用入口 |
| `runtime_state.py` | 当前评估患者的运行时状态 |
| `report_guard.py` | 最终报告的程序化校验 |
| `twin_lab.py` | 数字孪生推演舱的确定性计算 |
| `tools/` | 五工具实现、Schema 和注册表 |
| `config.py` | 本地 API Key，不提交 |

## 子目录

| 目录 | 内容 |
|---|---|
| `data_cases/` | 当前主用的 20 个不同 VitalDB 病例，每个 120 秒 |
| `images/` | README 使用的界面截图 |
| `tests/` | 规则、工具、Agent 路径、报告、推演舱和 Streamlit 页面测试 |
| `docs/` | 开发日志、术语表、讲解、决策记录、组会计划 |
| `tools/` | 病历、数据质量、心率、窗口稳定性、ASA 五个工具 |
| `deck_output/` | 当前最终去味版 PPT、核心参考文献全文与核验记录 |
| `competition/` | openJiuwen 比赛 PPT、补充材料、调研和草稿 |
| `final_defense/` | 高项最终答辩 PPT、讲稿、研究报告、复现数据与完整源代码压缩包 |

## 常用命令

```bash
python peririsk_agent.py
python peririsk_agent.py --mode quick_hr
python -m streamlit run app.py
python evaluate.py
python -m unittest discover -s tests -v
```

## 整理原则

- `config.py` 和 `evaluation_results.csv` 不动，因为它们分别被代码直接导入和写入。
- 主程序和公共模块不移动，保证当前 Agent 路径可运行。
- 比赛材料保留，历史脚本和旧单例数据不再维护。
