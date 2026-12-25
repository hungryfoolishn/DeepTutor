# 05 — Visualization Audit (A02)

## 实际源码路径

| 文件 | 内容 |
|---|---|
| `deeptutor/agents/visualize/capability.py` | `VisualizeCapability`(TurnCapability) — analyzing→generating→reviewing 阶段；manim 走专用子管线 |
| `deeptutor/agents/visualize/pipeline.py` + `agents/` | 生成/修复循环；`visualization_generation` loop capability |
| `deeptutor/visualizers/` | 可视化器注册表、`SubmitVisualizationTool` |
| `deeptutor/modules/manifests/visualize.json` | manifest 声明 |
| `web/components/visualize/VisualizationViewer.tsx` | 渲染器 |
| `web/components/visualize/VisualizeConfigPanel.tsx` | 配置面板（render_mode/quality/style_hint） |
| `web/lib/iframe-html.ts` | srcdoc 注入（KaTeX/主题/sanitize） |
| `web/lib/visualize-types.ts` | 类型定义 |

## 支持的真实输出形式（源码核验）

`svg` / `chartjs` / `mermaid` / `mindmap` / `html` / `geogebra` / `manim_video` / `manim_image`（`visualize-types.ts:3-7` + RENDER_LABELS）

## 15 项审计结论

| # | 审计项 | 结论 |
|---|---|---|
| 1 | 可视化内容生成 | 由 LLM 生成（agent loop + SubmitVisualizationTool 提交） |
| 2 | 是否审查 | 可选 review 阶段（`enable_visual_review` 默认 false） |
| 3 | 内容存储 | 作为 turn 结果/工件（render_storage 路由管理） |
| 4 | iframe 创建 | `VisualizationViewer.tsx:152` `iframe.srcdoc = prepared` |
| 5 | 沙箱权限 | `sandbox="allow-scripts"` **无 allow-same-origin**（iframe-html.ts:231 注释明确） |
| 6 | srcdoc | 是 |
| 7 | postMessage | 是 — 宿主桥（iframe-html.ts:243,261） |
| 8 | iframe→宿主通信 | postMessage 单向消息 |
| 9 | 参数修改 | 无 — 修改参数 = 重写 srcdoc 重载整个 widget（Viewer.tsx:127 注释） |
| 10 | 参数触发后端计算 | **不存在**。前端本地交互/计算，无后端重算通道 |
| 11 | 结果缓存 | turn 级工件存储，无参数级缓存 |
| 12 | 可视化历史 | 随会话 turn 历史保留 |
| 13 | 组件复用 | Viewer/ConfigPanel 可复用渲染静态结果 |
| 14 | 任意脚本风险 | 脚本在无 same-origin 的 sandbox iframe 中执行 — 隔离良好 |

## 关键区分（防止能力混同）

```text
静态图表(chartjs/svg)          → LLM 生成静态代码，前端渲染
前端本地交互(iframe JS)        → 生成时固化，参数不可变
前端本地计算                   → 仅限生成代码内的逻辑
后端重新执行                   → ❌ 不存在此机制
实验状态持久化                 → ❌ 无实验领域模型
实验版本管理                   → ❌ 无
```

## Visualization Reuse Matrix

| 能力 | 支持度 | 决策 |
|---|---|---|
| 展示实验结果图表（PNG/Chart.js 数据） | REUSE_WITH_EXTENSION — 图表数据由后端真实计算后下发，前端仅渲染 | REUSE_WITH_EXTENSION |
| 参数化科学实验（改参→后端重算） | NOT_SUPPORTED — 需原生 React ExperimentViewer + REST API | NEW_MODULE_REQUIRED |
| LLM 生成实验图表 | 可选增强，非本阶段路径 | NOT_RECOMMENDED(本阶段) |

结论：EXP-001 采用原生 React 页面 + Chart.js 渲染**后端返回的真实数据**；iframe/LLM 生成路径不用于实验计算（R3）。iframe 沙箱机制本身设计良好（无 same-origin 泄漏）。
