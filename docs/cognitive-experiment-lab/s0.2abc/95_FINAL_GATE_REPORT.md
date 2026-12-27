# DeepTutor Cognitive Experiment Lab V1.0

## S0.2A + S0.2B + S0.2C 验收报告

> 后续已获预算授权并执行真实评测。最新结论见 [96 真实评测补充报告](96_LIVE_EVALUATION.md)，以下保留切换前的历史判定。

### A. 最终 Gate

| Gate | 结论 | 证据及限制 |
|---|---|---|
| Credential Security | 有条件关闭 | security/A01。沿用历史授权记录。本轮未提取或使用任何外部模型密钥，旧配置仍建议轮换 |
| Evidence Integrity | 有条件通过 | security/A02 与 evidence/manifest.json，早期审计和本轮复测分列 |
| Golden Reconciliation | 已对账 | security/A03。历史 G01–G57 与当前 pytest 数量分开 |
| Full Regression | 通过 | 冻结基线 197 项通过，本阶段 231 项通过、1 条警告，限指定套件 |
| Lifecycle Integrity | 有条件通过 | 修订号、事务确认、重复请求、领取、终态和中断测试，适用于单机个人环境 |
| S0.2A Formal | ACCEPTED_WITH_LIMITATIONS | 生产环境和多人租户边界未验证 |
| Native Agent Integration | 部分验证 | manifest 显式入口和真实 StreamBus 拒绝代码路径。未验证模型成功路径 |
| Experiment Intent | 部分验证 | 结构化候选意图，两个注册模型。部分操作仅引导进入工作区 |
| Multi-turn Clarification | 离线通过 | test_intelligence.py，多轮修正、否定、主题切换和增量澄清 |
| Parameter Provenance | 部分验证 | 草稿保留来源。真实模型输出和旧解析接口未作全量验证 |
| Real LLM Evaluation | BLOCKED | 未获本次付费批量调用预算。真实调用数为 0 |
| Draft Lifecycle | 有条件通过 | 事务确认、取消、刷新及历史版本复制。完整多标签冲突矩阵尚未跑完 |
| S0.2B Formal | BLOCKED | 缺真实模型评测 |
| Scientific Sandbox | 限定 PoC | Linux Bubblewrap 固定入口。L2 未接入开放 API |
| Backend Equivalence | 通过 | EQ01–10，原始结果和语义摘要见 evidence/current/eq 和 equivalence.jsonl |
| Async Worker | 通过 | 每个工作进程独立连接 SQLite，真实 Chromium 到独立 Worker |
| Progress Streaming | 通过，轮询 | 数据库事件和状态轮询，未实现 SSE |
| Cancellation | 通过 | 队列取消、批间取消和结果提交时的状态检查 |
| Recovery | 有条件通过 | 真实子进程退出，测试手动推进心跳过期条件。失联不自动重领 |
| S0.2C Formal | ACCEPTED_WITH_LIMITATIONS | 限 L1 单机 Worker。L2 仅限受控实验，完整安全验收仍开放 |
| Integration | 部分验证 | 默认确定性路径端到端通过，模型链路阻塞 |
| S0.2ABC Formal | BLOCKED | 不以离线评测代替真实模型验收 |
| S0.2D Readiness | 暂缓 | 见 P |

### B. Git 交付

个人仓库 [hungryfoolishn/DeepTutor](https://github.com/hungryfoolishn/DeepTutor)，分支 [codex/cognitive-lab-s0.2abc-intelligence-execution](https://github.com/hungryfoolishn/DeepTutor/tree/codex/cognitive-lab-s0.2abc-intelligence-execution)。工作树为 /data/python/DeepTutor-s02abc。基线为 codex/cognitive-lab-s0.1-audit-poc 的 909e1f501fe81d8fad30003d26cd755275d33e1a。语料冻结提交 8e165d2ef，实施冻结提交 8ccb04929b5261f2b5cc4c8ce71a5193b40396cf。最终证据提交及远端核验值在交付消息中记录。

### C–F. 缺口、安全和回归

对照 00_BASELINE_AND_SCOPE.md，GAP-01 仍受预算阻塞。GAP-02/03 由原生入口与按会话存储的草稿处理。GAP-04 验证了隔离环境的 NumPy 路径。GAP-05/11 增加可选队列，短计算仍可同步执行。GAP-06 已补跑。GAP-07 仍建议轮换。GAP-08 见 A03。GAP-09 在新草稿流程要求学习增量和上限明确后才能确认。GAP-10 用事务检查幂等键与不可变版本的绑定。

测试采用独立 DEEPTUTOR_HOME 和 tmpfs 临时目录。基线通过 git archive 导出。两次运行均覆盖 tests/experiments、tests/modules、tests/app 和 tests/cli/test_docs_contract.py。首次最终回归与浏览器服务争用虚拟环境锁，11 项失败，服务退出后整组重新验证。各次日志见 evidence/current。未执行仓库全部 pytest。Ruff 限改动相关目录。npm run typecheck 和 npm run build 退出码均为 0。

### G–I. 自然语言、假设和评测

草稿保存模型候选、参数来源、待澄清问题、版本来源和修订号。未完成条件会阻断确认。正式版本、预测和结果分开持久化。展示的是候选假设，不能从人为设定的学习率推断现实因果。当前仅支持独立重复试验和失败后线性增加绝对概率的模型。

冻结语料 SHA-256 为 15246a1a9f140c5c4487552a033968605ade72dd5e58f99c2111b708a3f6f2be，含原始 12 条，共 77 场景 105 轮。脚本仅按最后一轮 ready、ask、refuse 判分。首轮 71/77，补充分数、中文数值和小数解析后 77/77。首轮为未提交开发态。未改预期值。已用于调试的语料不算独立泛化验证。该分数不衡量所有参数、假设质量或模型准确率。

真实模型评测状态为 NOT_EXECUTED。首轮预计最多 105 次请求，约 21 万输入和 5.25 万输出 token，并发 1，不重试。另做 12 个高风险场景重复评测须另计轮次和预算。未冻结真实模型配置，未计算真实模型指标。

### J–L. 科学执行、隔离和恢复

本机配置选中 BwrapBackend，健康检查通过。通用后端可见较多系统目录，未直接用它执行实验。专用适配器清空环境，挂载只读系统运行库、受信源码和依赖，独立网络命名空间只有回环接口。使用系统 Python 3.12.3，宿主 Python 3.12.4，NumPy 2.5.5。未安装额外科学包。限制 CPU 30 秒、地址空间 512 MiB 和文件大小 8 MiB。返回值另校验长度。通用 runner 服务与 Dockerfile.runner 未部署。没有生成代码执行入口或自动降级。

SCI 和 ISO 证据见 isolation.jsonl、equivalence.jsonl 和 recovery.jsonl。已测合成外部文件不可见、只读挂载、环境隔离、接口列表、临时目录、资源限制值、无效输入、超时后恢复。未用资源耗尽测试。文件大小限制不等于管道输出限制。未独立验证所有后代进程清理、跨进程 L2 并发上限和极限输出，不授予通用沙箱安全通过。

L1 后台运行需要与 API 共享项目虚拟环境和 DEEPTUTOR_HOME，运行 python -m deeptutor.experiments.worker。队列上限 8，默认并发上限 2，建议先运行 1 个 Worker。SQLite 事务领取任务，令牌校验提交，批次更新进度，事件序列按运行递增。断连后可读持久状态。取消和超时均不写入结果。心跳超过 60 秒的 Worker 任务标记 INTERRUPTED，需要显式重跑。测试中实际取消后 67 毫秒内观察到子进程退出，仅为单次样本。

### M. 性能

每组首轮加五次重复，下表为后五次墙钟中位数，单位毫秒。复用一个独立 Worker，计时包含本地队列交接，不含 HTTP。每次 L2 都新建命名空间。未拆分所有启动和序列化耗时，未测峰值 RSS 或生产分位数。

| 尝试 × 模拟 | 本地 L1 | 独立 Worker L1 | 隔离 L2 |
|---|---:|---:|---:|
| 100 × 1000 | 4.01 | 8.52 | 370.76 |
| 100 × 10000 | 17.49 | 25.69 | 387.65 |
| 100 × 100000 | 104.35 | 79.97 | 449.07 |
| 500 × 100000 | 367.44 | 295.60 | 662.89 |
| 1000 × 100000 | 662.85 | 616.89 | 967.56 |

短任务适合同步受信引擎。需显示进度或支持取消时选择 Worker。需要系统隔离的受信程序仅走已审核 L2 入口，隔离不可用时拒绝执行。

### N–O. 集成与同一实施者复核

浏览器使用真实 Next.js、FastAPI、SQLite 和独立 Worker，验证缺少次数、刷新、补充、确认、预测、后台计算、结果读取、历史复制和取消。见 browser.log 与四张截图。数据库采用加列和新表，迁移测试使用合成旧结构。未读写生产数据库。复核检查了修订冲突、跨会话访问、重复确认、结果原子写入、旧令牌、终态和取消竞态。未进行第三方审计。单用户 session_id 仅用于分组，不是授权凭据。保留旧解析 API 的兼容行为，不建议将旧解析结果直接视作已确认草稿。

### P–R. 下一阶段和复现

暂缓 EXP-002 和 S0.2D。先确认真实模型批量评测预算，完成留出集、多标签和迟到响应验证，补完隔离负面测试，再决定是否扩大模型范围。实际程序见 deeptutor/experiments、deeptutor/agents/experiment、deeptutor/api/routers/experiments.py、web/features/experiment。脚本从仓库根目录在隔离环境运行。

```bash
python -m pytest tests/experiments tests/modules tests/app tests/cli/test_docs_contract.py -v
python -m scripts.cognitive_lab.evaluate
python -m scripts.cognitive_lab.isolation_check
python -m scripts.cognitive_lab.equivalence /tmp/lab-eq
python -m scripts.cognitive_lab.benchmark
PYTHONPATH=. python docs/cognitive-experiment-lab/s0.2abc/evidence/current/recovery_probe.py
```

浏览器脚本 scripts/cognitive_lab/browser.py 接受本地前端 URL 和截图目录。使用空白测试目录，单独启动服务，避免与模块生命周期回归争用同一虚拟环境锁。
