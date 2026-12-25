# 23 — Architecture Decision · 24 — Findings · 25 — Final Gate

## 23 Architecture Decision

### 对三个候选架构的基于证据的判定

**RECOMMENDED_OPTION: Option C — DeepTutor + Modular Experiment Core**（按 PoC 实证修正为「manifest 模块 + 进程内核心」的混合形态）

实证依据：
1. DeepTutor 的模块系统（manifest JSON → catalog 强校验 → 自动路由挂载/CLI 注册）使
   「新增领域模块」成为零核心修改的纯增量扩展 — S0.1 实际只新增文件就完成了 API+前端+存储接入。
   Option A 的「原生扩展」路径成本被证明极低，但**领域代码独立成包**（deeptutor/experiments/，
   manifest paths 声明所有权）保证了可拆分性 — 即 Option C 的核心边界。
2. Option B（独立服务+Worker）的额外部署成本对单用户个人实验场不成比例：
   10 万次模拟 0.12s 进程内完成，无需队列/Worker；SQLite 单文件满足事实源要求。
   当未来出现长时模拟/多实验并发时，执行后端接口（RunOutcome/execute_run）
   已预留替换为 Worker 的接缝，属 S1+ 演进而非现在建设。
3. 受信引擎（TRUSTED_ENGINE_EXECUTION）与 Sandbox 解耦：bwrap SYSTEM 沙箱保留为
   未来 GENERATED_CODE_SANDBOX_EXECUTION 的执行后端，不与实验引擎混同。

16 个决策问题的回答（摘要）：

| # | 问题 | 决策 |
|---|---|---|
| 1 | DeepTutor 适合作为宿主？ | **是** — 模块系统/认证/前端/LLM 链全部复用，扩展成本低 |
| 2 | 复用哪些模块？ | manifest/catalog、FastAPI 路由装配、LLM client、path_service、AppShell 布局、chart.js、SQLite 范式、Playwright/pytest |
| 3 | Adapter 接入？ | 无需 — 原生扩展点足够 |
| 4 | 必须独立建设？ | Experiment Store（独立 SQLite）、Experiment Engine（确定性计算）、Experiment 前端域 |
| 5 | 现有 Visualization 足够？ | 不足以承担参数化实验（iframe 内无后端重算通道）；复用其 chart.js 依赖与 Viewer 模式 |
| 6 | 需要原生 ExperimentViewer？ | **需要** — 已实现（web/features/experiment/） |
| 7 | Sandbox 适合科学计算执行？ | 作为可选隔离后端适合（bwrap SYSTEM）；EXP-001 类预注册引擎无需经过它 |
| 8 | 独立 Scientific Runner？ | S0.1 不需要；execute_run 接口预留 |
| 9 | 独立 Experiment 数据库？ | **需要** — 已建（data/user/experiments/experiments.db） |
| 10 | 独立 Experiment Runtime？ | 不需要独立进程 — 领域包 + 服务层即可；未来 Worker 走同一接口 |
| 11 | NL→实验用何机制？ | REST parse 端点（双模式适配器）；可选演进为 TurnCapability 接入 chat |
| 12 | Skills 与 Engine 分工？ | Skill=方法论知识（无脚本）；Engine=确定性计算 — 已验证可行 |
| 13 | Memory 与 Second Brain 冲突？ | 实验事实绝不写 Memory；Memory 仅作 agent 工作记忆；Second Brain 只经结构化导出（R12） |
| 14 | 上游升级冲突面？ | 极小：2 个前端文件小改（nav-entries/CategoryNavigation 各 +4 行）；其余全为新增文件 |
| 15 | 可保留到正式版？ | 全部契约/引擎/存储/导出设计；NL 适配器（补 LLM 流式与多轮澄清） |
| 16 | 正式版需重构？ | simulations 上限时流式进度；UI i18n 键化；ExperimentCapability（chat 内嵌）；并发执行队列 |

LIMITATIONS：NL 澄清为单轮；对比弹层为表格式；无 RBAC（单用户运行时）。

## 24 Findings（二次复核由同一主 Agent 执行，只读模式）

| ID | Severity | 内容 | 状态 |
|---|---|---|---|
| F-01 | P1（已修复） | 收敛曲线 checkpoint 与批次未对齐，首个点 y>1（假曲线风险，违反任务 §15.5） | FIXED（批次对齐 checkpoint，真实验证 y≤1） |
| F-02 | P1（已修复） | NL 适配器 attempts 正则 group 索引错 →「100亿次」解析失败且 0 次启发式误匹配「100」 | FIXED（G12/API case12 复验） |
| F-03 | P1（已修复） | G03 边界：p=1,n=0 先判 p 再判 n → 返回 1 而非 0 | FIXED |
| F-04 | P2（已修复） | LLM 草稿路径缺 simulations/seed 默认 → ValidationError | FIXED（DEFAULTS 合并） |
| F-05 | P2（已修复） | 侧边栏入口缺 surfaces + manifest navigation → 入口不可见 | FIXED（复验可见可点） |
| F-06 | P2（已修复） | 幂等键在运行 SUCCEEDED 后重复提交抛 IntegrityError | FIXED（任意状态复用语义） |
| F-07 | P3 | tests/modules 在 serve 运行时失败（环境互斥，非缺陷） | DOCUMENTED（停服 66/66 过） |
| F-08 | P3 | UI 文案未走 i18n 键（中文硬编码） | OPEN（S0.2 键化） |
| F-09 | P3 | 学习策略 cap 由 LLM 提案时可能偏离 0.1 默认（模型自由度） | OPEN（服务端已校验范围合法；S0.2 收紧为固定默认） |
| F-10 | P3 | 3 个上游 ruff F402 预存问题 | OPEN（上游，不属本任务修复范围） |

P0：0。未关闭 P1：0。反例检查（§25.1）20 项逐条核查结论：
无硬编码结果（引擎全计算）；真实 Monte Carlo（numpy 调用+digest 可复现）；无理论值冒充模拟；
同种子可复现；收敛曲线真实；参数变化触发真实后端计算（API run_id 证据）；旧结果标记 stale；
预测门控存在；版本 INSERT-only；版本/运行分表；唯一约束（version_number/run digest/idempotency）；
幂等语义明确；失败即 FAILED；无静默降级（exec 通道未启用）；任意代码无法进入（extra=forbid+无执行入口）；
导出明确 SIMULATION 标签；Mock 与真实 LLM 分离标注；原有功能 0 console error；
单用户边界内无越权；Second Brain 零写入。

## 25 Final Gate

| Gate | Status | 依据 |
|---|---|---|
| Repository | PASS | fork 验证/远端约束/分支隔离/干净提交 |
| Runtime | PASS | 后端+前端真实运行，doctor 全 pass，真实 LLM 调用成功 |
| Architecture Audit | AUDIT_ACCEPTED | 10 项审计完成，调用链与扩展点经源码证实 |
| Sandbox | AUDIT_ACCEPTED_WITH_LIMITATIONS | bwrap SYSTEM 可用（SB01-17 审计）；EXP-001 未走沙箱路径（受信引擎），生成代码通道未启用 |
| Numerical Correctness | PASS | G01-G12 + 独立参考程序交叉验证 ≤1e-10 |
| Interactive UI | PASS | 真实浏览器闭环 9 截图 0 错误 |
| Persistence | PASS | 独立 SQLite + 真实重启恢复 |
| Reproducibility | PASS | NUMERICALLY_REPRODUCIBLE（digest 一致） |
| Natural Language | PASS（LIMITATIONS） | 真实 LLM 调用成功（case 1-llm REAL_LLM）；其余 11 例为确定性适配器路径（显式标注） |
| Cognitive Export | PASS | JSON 导出 finding 完整、CANDIDATE 语义正确 |
| Regression | PASS | 0 新增失败；基线失败证实为环境性 |
| **S0.1 Formal** | **ACCEPTED_WITH_LIMITATIONS** | 见下 |
| S0.2 Readiness | CONDITIONAL_GO | 见下 |

### S0.1 = ACCEPTED_WITH_LIMITATIONS（非 full ACCEPTED 的原因）

满足 ACCEPTED_WITH_LIMITATIONS 全部条件：无未关闭 P0/P1；确定性科学计算闭环真实通过；
交互重算/历史/复现/持久化真实通过；剩余限制均为外部依赖或下阶段范围且已披露。

明确未达 full ACCEPTED 的项目：
1. P01 仅部分满足：真实模型调用证据存在（parse use_llm=true 路径、5 次真实调用），
   但 12 例自然语言测试集中 11 例走确定性适配器 — 未对全部语料做真实 LLM 批量验证。
2. Sandbox Gate：SB14（bwrap 内 NumPy）未做运行实测（受信引擎路径不依赖沙箱，实测顺延 S0.2）。
3. tests/ 全量套件未执行（选择性域覆盖）。

未通过/未执行正式验收项清单：SB14 实测；全量 pytest；多用户 Golden 子项（N/A）。
