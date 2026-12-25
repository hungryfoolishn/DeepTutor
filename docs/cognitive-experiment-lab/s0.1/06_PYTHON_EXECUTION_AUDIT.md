# 06 — Python Execution Audit (A03) & 07 — Sandbox Audit (A07 合并审计)

## A03：Python 执行入口全景

实际存在的执行入口（全部经源码确认）：

| 入口 | 路径 | 说明 |
|---|---|---|
| `exec` Tool | `deeptutor/tools/exec_tool.py`（`ExecTool(BaseTool)`） | 模型可调用的 shell/源码执行；`_execute_source` 将代码写入 `.deeptutor/exec_calls/<lang>_<uuid>/` 后经 SandboxService 执行；context-gated 工具 |
| SandboxService | `deeptutor/services/sandbox/service.py` | 唯一执行门面：健康探测、per-user 配额、exec 政策 |
| Runner Sidecar | `services/sandbox/backends.py` `RunnerSidecarBackend` + `Dockerfile.runner` | Docker 部署的 HTTP 执行 sidecar |
| Bwrap | `backends.py` `BwrapBackend` | 裸机 bubblewrap 命名空间 |
| RestrictedSubprocess | `backends.py` | 清洗 env 的受限子进程（APPLICATION 级，仅 admin 显式开启） |
| Manim runtime | `services/manim_runtime.py` | manim 渲染专用子进程管线 |
| python_scheduler | `agents/loop/python_scheduler.py` | agent loop 内的 python 执行调度（同样走 sandbox） |

### 逐项确认

- 代码来源：模型动态生成（exec tool）或预定义脚本（skill scripts）。
- 参数序列化：exec tool 写文件进 call_dir，命令行传目录；runner 侧 HTTP JSON。
- stdout/stderr/exit code：`ExecResult`（`spec.py:99`）三字段齐全 + timed_out + error。
- 结构化结果/图表：`sandbox/artifacts.py` `snapshot_public_artifact_files` 快照工件文件。
- 重复执行：支持（每次新 call_dir）。
- 固定依赖和随机种子：依赖由 venv/runner 镜像固定；种子由调用方代码自行管理。

**本任务相关缺口**：现有接口面向"执行模型生成代码"，没有"预注册确定性计算引擎 + 参数校验 + 结构化科学结果"的接口 → 需新增 Experiment Engine 模块（`NEW_MODULE_REQUIRED`），但不复用 exec 通道执行用户/模型任意代码（R14）。

## A04：Sandbox 审计（SB01–SB17）

后端选择逻辑（`config.py:66` `build_backend`）：
`DEEPTUTOR_SANDBOX_RUNNER_URL` → RunnerSidecar；Linux 且有 bwrap → BwrapBackend；`DEEPTUTOR_SANDBOX_ALLOW_SUBPROCESS=1` → RestrictedSubprocess；否则 None（exec 禁用）。

本机实测：bwrap 0.9.0 存在 → **BwrapBackend，SYSTEM 级隔离**。

| ID | 审计项 | 实现位置 | 结论 |
|---|---|---|---|
| SB01 | 后端配置选择 | config.py:66 build_backend | 环境驱动，本机=bwrap |
| SB02 | 健康检查 | service.py:49 `_ensure_healthy`（缓存探针 + 锁） | 有；bwrap 失败可按 `sandbox_allow_subprocess` 降级（service.py:70 明确注释"main process must not start executing untrusted shell"） |
| SB03 | 执行超时 | spec.py ResourceLimits.timeout_s=30 默认；backends asyncio.wait_for | 有 |
| SB04 | CPU 限制 | cpu_seconds=30（bwrap 不直接强制 CPU，超时+进程组清理兜底） | 部分 |
| SB05 | 内存限制 | memory_mb=512（runner 传参；bwrap 侧 best-effort） | 部分（backend 注释明示 best-effort per backend） |
| SB06 | 网络限制 | BwrapBackend `--unshare-all`（backends.py:201） | 有（无网络命名空间） |
| SB07 | 文件系统边界 | `--tmpfs` /、`--ro-bind` 系统目录（backends.py:197-228） | 有（只读系统 + 白名单挂载） |
| SB08 | 环境变量隔离 | RestrictedSubprocess `_build_env` 清洗；bwrap 仅传指定 env | 有 |
| SB09 | 临时文件清理 | call_dir 每次 exec 新建（exec_tool uuid 命名） | 人工/工作区管理，非自动清理 |
| SB10 | 子进程清理 | backends.py:451 `_terminate_process_tree`（POSIX 组 kill） | 有 |
| SB11 | 最大输出 | max_output_chars=10000，`_capture_limited` head+tail 截断 | 有 |
| SB12 | 并发配额 | quota.py UserExecQuota（默认并发 2 / 分钟 20，service.py:125 acquire） | 有 |
| SB13 | 随机种子可复现 | 非沙箱职责 — 调用方传 seed | N/A（引擎层实现） |
| SB14 | NumPy/SciPy | bwrap ro-bind 活动解释器运行时（`_detect_python_runtime_mounts` backends.py:171） | 待运行实测 |
| SB15 | 结构化结果返回 | ExecResult + artifacts 快照 | 文本级；JSON 需调用方解析 |
| SB16 | 执行失败处理 | ExecResult.error 区分沙箱失败与命令失败（spec.py:106 注释明确） | 有 |
| SB17 | 降级逻辑 | service.py:70 仅限 bwrap→subprocess（须显式允许）；runner down 不降级 | 有，且非静默（R8 满足） |

隔离级别区分（spec.py:16）：
- `SYSTEM`（bwrap/容器/runner）— 普通用户可用
- `APPLICATION`（受限子进程）— 仅 admin 显式
- `OFF` — 不执行任何不可信代码

安全政策（exec_tool + multi_user.tool_access.exec_override）：普通用户仅 SYSTEM 级可获 exec；per-run 健康探测兜底（service.py:113-123 注释）。

**决策**：EXP-001 走 `TRUSTED_ENGINE_EXECUTION` — 预注册确定性计算引擎在宿主进程内（受 pydantic 参数校验 + 计算预算约束）执行，不经 sandbox 执行任何生成代码。Sandbox 能力保留验证（SB14 NumPy bwrap 实测见 18_GOLDEN_TEST_MATRIX.md），生成代码通道严格不启用。两者严格区分，不以前者冒充后者。
