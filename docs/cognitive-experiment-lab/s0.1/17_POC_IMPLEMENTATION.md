# 17 — PoC Implementation（实验实现清单）

## 新增文件（全部为增量，零核心代码修改）

| 文件 | 内容 |
|---|---|
| `deeptutor/experiments/__init__.py` | 包入口 |
| `deeptutor/experiments/models.py` | ExperimentSpec/Strategy/Parameters/Result Pydantic 契约 + 稳定 digest |
| `deeptutor/experiments/engine.py` | TRUSTED_ENGINE_EXECUTION：解析引擎（log1p/expm1 稳定）+ Monte Carlo（PCG64、真实收敛 checkpoint、Wilson CI、5σ 规则） |
| `deeptutor/experiments/store.py` | 独立 SQLite 事实库（experiments/versions/runs/results/predictions；WAL；版本 INSERT-only；幂等键） |
| `deeptutor/experiments/service.py` | 应用服务：生命周期/预测门控/运行状态机/对比/导出/认知建议 |
| `deeptutor/experiments/nl_adapter.py` | 自然语言→契约：确定性规则适配器 + 真实 LLM 适配器（模式显式标注） |
| `deeptutor/api/routers/experiments.py` | REST 路由（13 个端点，结构化 error_code） |
| `deeptutor/modules/manifests/cognitive-lab.json` | 模块 manifest（routes auth=learning） |
| `tests/experiments/test_golden.py` | 后端 Golden 测试 43 项 |
| `web/lib/experiment-api.ts` | 前端类型化 API 客户端 |
| `web/features/experiment/ExperimentLab.tsx` | 实验场主界面（三栏布局，4 图表，Prediction First 门控） |
| `web/app/(workspace)/experiment/page.tsx` | `/experiment` 路由 |
| `web/components/sidebar/nav-entries.ts`（修改） | 侧边栏入口「Experiment Lab」 |

## API 端点

```text
POST /api/experiments/parse                              NL→草稿（use_llm 可选）
POST /api/experiments                                    创建实验+冻结V1
GET  /api/experiments                                    列表
GET  /api/experiments/{id}                               详情
POST /api/experiments/{id}/versions                      冻结新版本（同 digest 复用）
GET  /api/experiments/{id}/versions                      版本列表
GET  /api/experiment-versions/{id}                       版本详情
POST /api/experiment-versions/{id}/predictions           提交预测（PRE_RESULT/POST_RESULT）
POST /api/experiment-versions/{id}/predictions/skip      跳过预测（SKIPPED）
GET  /api/experiment-versions/{id}/predictions           预测列表
GET  /api/experiment-versions/{id}/predictions/{sid}/feedback  预测误差
POST /api/experiment-versions/{id}/runs                  创建并同步执行（幂等键）
GET  /api/experiment-versions/{id}/runs                  运行列表
GET  /api/experiment-runs/{id}                           运行详情
GET  /api/experiment-runs/{id}/result                    结构化结果（含 result_digest）
POST /api/experiments/compare                            版本对比
GET  /api/experiment-runs/{id}/export                    finding 导出（JSON）
```

## 与 DeepTutor 原架构的接入方式

1. **模块系统**：新 manifest `cognitive-lab.json` 被 `deeptutor/modules/catalog.py` 自动发现并强校验；路由由 `api/main.py mount_module_routes` 自动挂载 — 未改任何核心文件。
2. **存储**：独立 SQLite `data/user/experiments/experiments.db`，不触碰 chat_history.db。
3. **安全边界**：不使用 sandbox 执行任何生成代码；引擎为预注册实现（TRUSTED_ENGINE_EXECUTION），与 GENERATED_CODE_SANDBOX_EXECUTION 严格分离（R14）。
4. **前端**：复用 AppShell/CapabilityGate 布局与 chart.js 依赖；`/experiment` 独立路由，不混入聊天流。
5. **LLM**：复用 `services/llm` 解析链（模型目录配置），仅产出结构化草稿（pydantic 服务端校验），不产生正式数值（R3）。

## 执行环境

- 执行后端：`trusted_engine_inprocess`（受信引擎，宿主进程内，参数经严格校验+预算约束）
- bwrap SYSTEM 沙箱存在且可用，但本阶段实验路径不经过它（预注册代码无需隔离执行）
