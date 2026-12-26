# 00 — Baseline & Scope · 01 — S0.1 Reaudit

冻结时间：2026-12-26。执行目录：`/data/python/DeepTutor-s02abc`（独立 worktree）。

## Git 基线（真实核验）

| 项 | 值 |
|---|---|
| Base Branch | codex/cognitive-lab-s0.1-audit-poc |
| Base SHA | `909e1f501fe81d8fad30003d26cd755275d33e1a`（S0.1 Final，非 main） |
| Development Branch | `codex/cognitive-lab-s0.2abc-intelligence-execution` |
| Worktree | `/data/python/DeepTutor-s02abc`（git worktree add 自 Base SHA） |
| Origin fetch/push | 均为 hungryfoolishn/DeepTutor.git（已核验） |
| Upstream | HKUDS/DeepTutor.git（只读约束不变） |
| S0.1 主工作区 | `/data/python/DeepTutor` 分支干净，未占用新分支/路径 |
| 凭证授权 | 用户已明确批准继续复用 Ark 密钥（2026-12-26），SEC-01=CLOSED（附轮换建议）；禁止再次进入其他项目/容器提取凭证 |

## S0.1 证据完整性（A02 初验）

`evidence/manifest.json`：21/21 项存在、SHA-256 全部一致、可读取。语义核验与执行来源见
`security/A02_EVIDENCE_INTEGRITY.md`。

## S0.1 缺口表（Phase 0 输出）

| Finding | Previous Claim | Actual Source | Actual Evidence | Observed Gap | Severity | Required Action |
|---|---|---|---|---|---|---|
| GAP-01 | 真实 LLM 仅验证部分语料 | nl_adapter.py `_apply_llm_proposal` | S0.1 仅 case 1 走 REAL_LLM | 60 场景评测缺失 | P1(阶段) | S0.2B-5 冻结评测集 + REAL_LLM 全量执行 |
| GAP-02 | 无 ExperimentCapability | deeptutor/agents/（无 experiment 目录） | S0.1 仅 REST parse | 原生 Runtime 接入缺失 | P2 | S0.2B-4 最小 Capability（显式入口，不侵入自动路由） |
| GAP-03 | 澄清单轮 | nl_adapter.py（CLARIFICATION 后无状态） | 场景 7 返回即终止 | 多轮澄清/草稿生命周期缺失 | P1(阶段) | S0.2B-3 Draft + 多轮状态机 |
| GAP-04 | SB14 未验证 | services/sandbox/ | S0.1 未运行沙箱内 NumPy | 隔离科学计算未证实 | P1(阶段) | S0.2C-3 SCI-01..12 实测 |
| GAP-05 | 无异步执行 | service.execute_run 同步阻塞 | FastAPI worker 内跑 CPU 密集（100k 模拟阻塞事件循环风险） | 长实验不可取消/无进度 | P1(阶段) | S0.2C 独立 Worker 闭环 |
| GAP-06 | tests/app 未执行 | 21_REGRESSION.md NOT_EXECUTED | S0.1 主动中止 | 回归未闭合 | P2 | S0.2A 独立回归环境执行 |
| GAP-07 | 跨项目密钥副本 | .s01-home/model_catalog.json | S0.1 报告已披露 | SEC-01 | P1(安全) | 用户已批准复用；新环境独立配置 + 记录轮换建议 |
| GAP-08 | Golden 口径不一致 | 18_GOLDEN_TEST_MATRIX.md `Total: 57` 但 PASS+NOT_EXEC+NOT_APPLICABLE=63 | 分类混计（后端 43 + API 组 + 浏览器行） | 统计违反 TOTAL=Σ | P2 | A03 分集合重新对账 |
| GAP-09 | F-09 cap 自由度 | nl_adapter.py learning 策略 cap 由模型提案 | 概率合法但来源未标记 | 未确认科学参数静默注入风险 | P2 | S0.2B 参数来源 provenance 强制 |
| GAP-10 | 幂等键不绑定 payload | store.py UNIQUE(version_id, key)，服务端无 payload 指纹 | 相同键+不同语义参数会复用旧结果 | A05 要求冲突语义 | P2 | A05 修复：绑定 spec_digest |
| GAP-11 | 同步执行阻塞事件循环 | api/routers/experiments.py `create_and_execute_run`（def，同步） | FastAPI 线程池兜底但占用 worker 线程；无取消 | 与 GAP-05 合并处理 | P2 | S0.2C 异步化 |
| GAP-12 | 收敛曲线 checkpoint 线性 32 点 | engine.py `_simulate_strategy` | S0.1 修复后语义正确（非缺陷，勘误记录） | — | — | 仅记录 |

关键链路复审结论（S0.2 worktree @ 909e1f501）：
- NL→Spec→校验→创建→预测→运行→引擎→结果→存储→前端：与 S0.1 报告一致，`store.py`/`service.py`/`engine.py` 逐文件核对无漂移。
- StreamBus 明确为单 turn 进程内 fan-out（stream_bus.py:32-33）→ 跨进程进度必须走持久化桥接（S0.2C 设计前提确认）。
- manifest/catalog/路由装配未变。

本阶段范围：S0.2A/B/C（见任务书 §5）；禁止 S0.2D/E/F、S1、任意代码执行（L3）、生产部署、Second Brain 读写。
