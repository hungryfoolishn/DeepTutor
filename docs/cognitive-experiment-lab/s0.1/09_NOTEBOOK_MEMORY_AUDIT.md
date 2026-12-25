# 09 — Notebook Audit (A06) · 10 — Memory Audit (A07)

## A06：Notebook

实际源码：`deeptutor/services/notebook/service.py`（`NotebookManager`），路由 `deeptutor/api/routers/notebook.py`，前端 `web/lib/notebook-api.ts`。

核心类型（源码确认）：`RecordType`(Enum), `NotebookRecord`(Pydantic: id/type/title/summary/user_query/output/metadata/created_at/kb_name), `Notebook`, `NotebookCorruptedError`。

机制：
- 存储：JSON 文件（`data/user/workspace/notebook/`），索引 `notebooks_index.json`。
- 并发控制：per-notebook 文件锁（`_locked`，service.py:118）+ `atomic_write_json`（`services/file_io.py`）原子写。
- 损坏恢复：`_sanitize_loaded_notebook` + NotebookCorruptedError 上抛。
- 用户隔离：跟随 Content Workspace / 运行时 Home 边界。
- API/UI：`/api/notebooks` REST + 笔记本 UI。

### 适用性判定（EXP-001 数据）

| 数据类型 | 判定 | 理由 |
|---|---|---|
| 实验摘要/报告 | 适合（沉淀阶段可用） | 文本+metadata，无事务需求 |
| 个人观察 | 适合 | 同上 |
| 实验定义 | 需审查 — 可引用但非事实源 | 可变、可删除，无版本冻结 |
| 不可变实验版本 | **不采用** | JSON 文件无版本冻结/唯一约束 |
| 实验执行状态 | **不采用** | 同上 |
| 实验原始结果 | **不采用** | 需 digest 与事务一致性 |
| 证据事实来源 | **不采用** | 需 SQLite 事务 + 约束 |

结论：实验事实走独立 SQLite（见 12_PERSISTENCE_AUDIT），Notebook 仅作可选的最终沉淀展示通道。

## A07：Memory

实际源码：
- `deeptutor/agents/loop/native_memory.py` — agent loop 自动记忆
- `deeptutor/api/routers/memory.py` — REST
- `deeptutor_cli/memory.py` — CLI（`deeptutor memory show`）
- `deeptutor/tools/partner_memory.py` — partner 场景
- `deeptutor/services/memory/` — 核心：`store.py`(MemoryStore), `trace.py`(L1 jsonl 追加), `paths.py`(分层目录 trace/<surface>/<date>.jsonl), `consolidator/`(自动摘要), `recall.py`(检索), `snapshot/`

机制确认：
- 写入：turn 过程中 L1 trace（append-only JSONL）→ consolidator 定期摘要提升。
- 作用域：surface 分层（tutorbot/partner 等 meta 分文件）。
- 跨会话：recall 检索注入上下文。

三类 Memory 分离判定：

| 类型 | 现状 | 判定 |
|---|---|---|
| Working Memory | agent loop 会话内上下文 | 原生已有，不动 |
| Experiment Memory | ❌ 无对应物 | 由 Experiment Store 承担（结构化、带 digest），**不用** agent 自动记忆 |
| Cognitive Memory | 部分对应（consolidated 摘要） | 自动记忆不可作为正式实验记录（不精确、会被摘要重写） |

边界约束（已列入实现）：
1. 实验运行记录 = Experiment Store SQLite，绝不写 DeepTutor Memory。
2. DeepTutor Memory 不得覆盖 Second Brain 正式认知（R12 — 本次甚至不写 Second Brain，仅结构化导出）。
