# 04 — Agent Runtime Audit (A01)

## 实际源码路径与职责

| 文件 | 类/函数 | 行数 | 结论 |
|---|---|---|---|
| `deeptutor/core/capability_protocol.py` | `TurnCapability`(ABC), `CapabilityManifest`, `StreamBusProtocol` | 102 | Capability 层协议。子类提供 `manifest` + `run(context, stream)` |
| `deeptutor/core/context.py` | `UnifiedContext` | 192 | 每 turn 上下文：session_id、user_message、active_capability、config_overrides、metadata、knowledge_bases、language 等 |
| `deeptutor/core/stream.py` | `StreamEvent`, `StreamEventType` | 72 | 事件协议 |
| `deeptutor/runtime/turn_engine.py` | `TurnEngine.execute` | 43 | 薄层：构造 ChatOrchestrator 并 yield 事件；懒加载避免进程启动副作用 |
| `deeptutor/runtime/orchestrator.py` | `ChatOrchestrator.handle` | 277 | 统一路由入口：选 capability → 建 StreamBus → 后台 task 执行 → 订阅转发 → DONE/CAPABILITY_COMPLETE |
| `deeptutor/runtime/registry/capability_registry.py` | `CapabilityRegistry` → `CapabilityCatalog` | 243 | 兼容门面；由 manifest `capabilities` 键驱动；支持 `deeptutor.extensions` entry point 扩展组 |
| `deeptutor/runtime/bootstrap/builtin_capabilities.py` | `BUILTIN_CAPABILITY_SPECS` | - | manifest → class_path/manifest 映射（import-free 声明） |
| `deeptutor/api/routers/unified_ws.py` | `/ws` | - | 前端唯一实时入口；提交 turn、订阅/重放事件 |
| `deeptutor/agents/loop/agent_loop.py` | agentic loop | 1797 | chat 类能力的单 agent 循环（tool 调用、上下文预算、DSML tool calls） |

## 逐项确认

- **请求进入**：浏览器 → WebSocket `/ws` → TurnApplicationService（持久化）→ TurnEngine → ChatOrchestrator。REST API 不直接触发 turn。
- **Agent 创建**：无长驻 Agent 对象。每 turn 由 capability factory 现场实例化（`CapabilityRegistry` "every get creates an instance"）。
- **Capability 选择**：`context.active_capability` 显式指定（前端模式选择器），无则 `chat`。另有规则式预路由 `runtime/capability_routing.py`（quiz 请求 → deep_question）。
- **统一 Agent Loop**：存在 — `agents/loop/agent_loop.py`（chat/deep_solve 等共用）；非 chat 能力（visualize 等多阶段 pipeline）自带 stage 循环。
- **上下文构造**：`services/session/context_builder.py` + `core/context.py`；会话历史、RAG、memory 经 `tool_composition.py` 的 mount 规则装配。
- **Tool 注册/执行**：manifest `tools` 键 → ToolRegistry → OpenAI schema → agent loop 中 LLM 选择调用。
- **LLM 选择**：`services/llm/config.py` `get_llm_config()`（contextvar scoped + 缓存）；子代理模型经 `services/subagent/`。
- **流式事件**：per-turn `StreamBus`（fan-out）→ WS 转发；事件持久化于 `turn_events` 表，支持 `after_seq` 重放（`unified_ws.py:141`）。
- **中断/取消**：`orchestrator.py:243-246` — 消费者断开时 task.cancel()；`_terminate_process_tree` 保证子进程清理（sandbox backends.py:451）。
- **状态恢复**：TurnApplicationService 持久化 turn 状态；重启后可重放（durable turns）。

## 真实调用链（静态追踪 + 运行时将复验）

```text
Web Input → /ws (unified_ws) → TurnApplicationService (持久化 turn)
  → TurnEngine.execute → ChatOrchestrator.handle
  → CapabilityRegistry.get("visualize") → VisualizeCapability.run(context, bus)
  → agent loop → ToolRegistry → exec tool → SandboxService.run
  → StreamBus emit → WS 转发 → React 渲染
```

## 扩展点与限制

| 项 | 结论 |
|---|---|
| 新增 Capability | 纯增量：新 manifest + TurnCapability 子类，零核心代码修改。**CONFIRMED** |
| config model | `request_contracts.py` `CAPABILITY_CONFIG_MODELS` 注册，或 manifest 内 config_model 引用 |
| i18n | prompts/status 经 `capabilities/prompts/{en,zh}/<name>.yaml` |
| 完成信封 | 必须 `emit_capability_result()` 汇聚（`_shared/capability_result.py`） |
| 限制 | capability 取决于前端模式选择器是否展示（需在 web 端 capability 选择器中登记）； WS 协议事件类型需前端对应渲染 |

风险：无。R10 满足 — 无需第二套 runtime。
