# 03 — Architecture Overview（当前真实系统架构）

来源：`AGENTS.md` + 本地源码逐文件核验（Base SHA `37d9d984`）。所有类名/路径均在实际源码中确认。

## 真实系统架构图

```mermaid
graph TB
    subgraph Entry["入口层"]
        CLI["deeptutor_cli/main.py<br/>Typer CLI"]
        WS["deeptutor/api/routers/unified_ws.py<br/>WebSocket /ws"]
        SDK["deeptutor/app/facade.py<br/>DeepTutorApp SDK"]
        REST["deeptutor/api/main.py<br/>FastAPI REST (manifest 装配)"]
    end

    subgraph App["持久应用服务"]
        TAS["TurnApplicationService<br/>deeptutor/app/<br/>持久化/协调/重放 turns"]
        TE["TurnEngine<br/>runtime/turn_engine.py"]
        CO["ChatOrchestrator<br/>runtime/orchestrator.py"]
    end

    subgraph Registries["注册表"]
        CR["CapabilityRegistry → CapabilityCatalog<br/>runtime/registry/capability_registry.py"]
        TR["ToolRegistry<br/>runtime/registry/tool_registry.py"]
        MC["Module Manifests<br/>deeptutor/modules/manifests/*.json (24个)"]
    end

    subgraph Caps["Level 2 Capabilities (TurnCapability 子类)"]
        CHAT["chat (默认)"]
        VIS["visualize"]
        DS["deep_solve / deep_research / ..."]
    end

    subgraph Tools["Level 1 Tools"]
        EXEC["exec (SandboxService)"]
        RAG["rag / web_search / ..."]
    end

    subgraph Infra["基础设施"]
        SB["SandboxService<br/>services/sandbox/<br/>bwrap 0.9.0 可用 → SYSTEM 隔离"]
        LLM["LLM Provider<br/>services/llm/config.py<br/>OpenAI 兼容"]
        ST["SQLite (chat_history.db)<br/>+ JSON 文件存储"]
        BUS["StreamBus (每 turn)<br/>runtime/stream_bus.py"]
    end

    CLI & WS & SDK --> TAS
    REST --- TAS
    TAS --> TE --> CO
    MC -.声明.- CR & TR
    CO --> CR --> Caps
    CHAT --> Tools
    EXEC --> SB
    CO --> BUS
    Caps --> LLM
    TAS --> ST
```

## 真实 Agent 调用时序图

```mermaid
sequenceDiagram
    participant U as 浏览器
    participant WS as unified_ws.py (/ws)
    participant TAS as TurnApplicationService
    participant TE as TurnEngine
    participant CO as ChatOrchestrator
    participant CAP as Capability (如 visualize)
    participant SB as StreamBus
    participant DB as SQLite/JSON

    U->>WS: turn 提交 (capability + config_overrides)
    WS->>TAS: 创建并持久化 turn
    TAS->>TE: execute(UnifiedContext)
    TE->>CO: handle(context)
    CO->>CO: registry.get(context.active_capability or "chat")
    CO->>SB: 新建 per-turn StreamBus + register_bus(turn_id)
    CO-->>U: SESSION 事件
    CO->>CAP: capability.run(context, bus) [asyncio task]
    loop 能力阶段
        CAP->>SB: stream.stage()/progress()/emit()
        SB-->>U: StreamEvent (订阅流)
        SB->>DB: 事件持久化 (turn_events, 支持重放 after_seq)
    end
    CAP->>SB: emit_capability_result() 统一信封
    SB-->>U: DONE (status + usage_summary)
    CO->>CO: publish CAPABILITY_COMPLETE → EventBus
```

关键源码证据：
- 路由：`deeptutor/runtime/orchestrator.py:113` `cap_name = context.active_capability or "chat"`
- 每 turn 独立 bus：`orchestrator.py:145-148`
- 中断处理：`orchestrator.py:243-246`（消费者停止读取时取消 capability task）
- 统一完成信封：`deeptutor/agents/_shared/capability_result.py` `emit_capability_result()`
- WS 重放：`unified_ws.py:141` `subscribe_turn(turn_id, after_seq)` — 断线后可按序号重放事件

## Capability 扩展点（新增 ExperimentCapability 的最小接入位置）

1. 新建 manifest JSON `deeptutor/modules/manifests/cognitive-lab.json`：声明 `capabilities`（class_path + manifest + order）、`tools`、`routes`（auth 策略 ∈ {public, authenticated, learning, admin}）、`paths`、`navigation`。`deeptutor/modules/catalog.py:13` `manifests()` 自动发现并强校验（schema_version=1、id=文件名、无重复 owner）。
2. 实现 `TurnCapability` 子类（`deeptutor/core/capability_protocol.py:46`）。
3. 可选：`deeptutor/runtime/request_contracts.py` 注册 config model。
4. API 路由由 `deeptutor/api/main.py:533` `mount_module_routes(app, _router_loader)` 自动挂载。
5. CLI 子命令经 manifest `commands` 键自动注册（`deeptutor_cli/main.py:64-68`）。

无需修改任何核心代码 — 纯增量扩展。这是本次 PoC 最重要的架构结论。
