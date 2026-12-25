# 14 — Native Capability Reuse Matrix

| Capability | Native Support | Source Evidence | Runtime Evidence | Gap | Decision |
|---|---|---|---|---|---|
| Web App / 路由体系 | 是 | `web/app/` Next.js App Router + `(workspace)` 路由组 | Phase E 验证 | 无 | REUSE |
| 后端服务 / API Router | 是 | `deeptutor/api/main.py` + manifest routes 自动挂载 | Phase D/E 验证 | 无 | REUSE |
| 用户体系 / 认证 | 是 | multi_user/、auth router、route auth 策略 | 启动验证 | 无 | REUSE |
| Agent Runtime | 是 | TurnEngine/ChatOrchestrator/CapabilityRegistry | 启动+LLM 调用验证 | 无 | REUSE |
| Capability 注册机制 | 是 | manifest `capabilities` 键 + catalog 强校验 | module list 验证 | 无 | REUSE |
| Tools | 是 | ToolRegistry + manifest tools | chat turn 验证 | 无 | REUSE |
| Skills | 是 | services/skill/ + SKILL.md | 注册验证 | 无 | REUSE（新增知识型 skill） |
| Sandbox | 是 | services/sandbox/，bwrap 0.9.0 SYSTEM 级 | Golden SB14 实测 | 科学计算接口缺位 | REUSE_WITH_EXTENSION（作为可选执行后端；EXP-001 主路径为受信引擎） |
| 流式输出 | 是 | StreamBus + turn_events 持久化 + after_seq 重放 | WS 验证 | 无 | REUSE |
| Visualization（实验图表） | 部分 | chartjs/svg 渲染器 | Phase E 验证 | 参数化后端重算不存在 | REUSE_WITH_EXTENSION（数据由后端下发） |
| Notebook | 是 | NotebookManager（JSON+锁+原子写） | - | 无事务/版本冻结 | REUSE（仅沉淀展示） |
| Memory | 是 | services/memory/ 三层 | - | 不适合作为实验事实 | REUSE（工作记忆）；实验记忆 NEW_MODULE_REQUIRED |
| CLI | 是 | Typer + manifest commands | - | 无 experiment 命令 | REUSE_WITH_EXTENSION（S0.2） |
| 数据库 | 是 | SQLite（chat_history.db 等） | - | 无实验表 | REUSE_WITH_EXTENSION（独立实验库） |
| 测试体系 | 是 | pytest + web playwright/vitest | 02 回归 | 无 | REUSE |
| 部署机制 | 是 | Dockerfile / compose / launcher | - | 无 | REUSE |
| 自然语言→实验契约 | 部分 | agent loop + json_output/structured 解析基础设施 | Phase D 验证 | ExperimentSpec 生成/校验链 | ADAPTER_REQUIRED（ExperimentCapability） |
| Experiment Store | 否 | - | - | 完整领域模型缺失 | NEW_MODULE_REQUIRED |
| 确定性科学计算引擎 | 否 | - | - | 无 | NEW_MODULE_REQUIRED |

判定枚举仅使用：REUSE / REUSE_WITH_EXTENSION / ADAPTER_REQUIRED / NEW_MODULE_REQUIRED（本表未出现 NOT_RECOMMENDED / NOT_VERIFIED 用于已验证项）。
