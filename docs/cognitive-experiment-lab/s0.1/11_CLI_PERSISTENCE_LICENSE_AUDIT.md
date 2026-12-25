# 11 — CLI Audit (A08) · 12 — Persistence Audit (A09) · 13 — License Audit (A10)

## A08：CLI

实际源码：`deeptutor_cli/main.py`（Typer app），子命令组：chat/skill/plugin/config/session/provider/workspace/module（main.py:37-73）；通用 `run` 命令（main.py:77）调用任意 capability；`start`/`stop`/`serve` 生命周期。

- 扩展方式：manifest `commands` 键 → main.py:64-68 动态 add_typer（`deeptutor_cli/<file>.py:register`）。notebook/memory/skill 均由此挂载。
- 本地 vs HTTP：`run` 走进程内 runtime；部分管理命令可指向本地服务；session/provider 等操作运行时 Home。
- 配置加载：`deeptutor init --home` / `DEEPTUTOR_HOME`；`deeptutor config show`。

未来命令可行性（`deeptutor experiment create/run/rerun/compare/export`）：
**可行（CONFIRMED）** — 新增 manifest `commands` 条目 + `deeptutor_cli/experiment.py` 即可；S0.1 不实现，架构决策中列为 S0.2 范围。

## A09：持久化

当前真实存储架构（`docs-for-dev/DATA_STORAGE.md` + 源码核验）：

| 存储 | 技术 | 数据 |
|---|---|---|
| SQLite | `services/session/sqlite_store.py` | sessions/messages/turns/turn_submissions/turn_events/notebook_entries（chat_history.db） |
| SQLite | `data/user/.runtime/workspaces.sqlite3` | workspace 注册 |
| JSON | settings/、notebook/、memory/ | 设置、收藏、记忆 |
| 文件 | knowledge_bases/、parse_cache/、workspace/ | 索引与工件 |

- 无 PostgreSQL/MySQL 支持（文档明确 DATABASE_URL 无效）。
- 无 ORM 迁移框架（SQLite 建表 `CREATE TABLE IF NOT EXISTS` + legacy_migration.py 手工迁移）。

评估：
1. 原有 chat_history.db 追加实验表 — 可行但耦合会话 schema 与迁移责任。
2. **独立 SQLite 实验数据库**（`data/user/experiments/experiments.db`）— PoC 采用：独立建表/约束/事务，不触碰原库。
3. 独立存储模块 — `deeptutor/services/experiment_store/`（清单 paths 声明）。
4. PostgreSQL 迁移 — S0.2+ 考虑，PoC 用 SQLAlchemy-free 轻封装保证可替换。

事务保障：SQLite WAL + `sqlite3` 连接级事务；版本冻结用唯一约束（experiment_id+version_number）与 INSERT-only 语义。

## A10：License & Extension

- 根 LICENSE：**Apache-2.0**（202 行完整文本核验）。二次开发、再分发、商用均允许（保留 NOTICE/署名）。
- THIRD_PARTY_NOTICES.md：CSSwitch(MIT) 等借设计来源已声明。
- 依赖风险：核心依赖 Apache/MIT/BSD 系（pydantic MIT、fastapi MIT、numpy BSD、scipy BSD、pandas BSD）— 无 copyleft 传染。
- 商业版专有依赖：无。
- 上游升级冲突：所有改动为新增文件 + 少量前端路由注册点，manifest 驱动 → 冲突面小。前端新增 `/experiment` 页面为独立路由段，`request_contracts.py` 若改需关注合并。

结论：无许可证阻塞。
