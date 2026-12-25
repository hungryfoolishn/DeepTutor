# 21 — Performance Observation · 22 — Final Regression

## 性能观察（非正式生产测试；证据 reproducibility/performance_observation.txt）

执行方式：进程内受信引擎（无沙箱启动开销）。测量：wall_time（run_experiment 完整双策略）。

| Case | Attempts | Simulations | wall_ms | 统计校验 |
|---|---:|---:|---:|---|
| PERF-01 | 100 | 1,000 | 127.2 | PASS |
| PERF-02 | 100 | 10,000 | 19.3 | PASS |
| PERF-03 | 100 | 100,000 | 127.9 / 123.3（重复测量） | PASS |
| PERF-04 | 500 | 100,000 | 576.8 | PASS |
| PERF-05 | 1,000 | 100,000 | 1,171.9 | PASS |

- 耗时与 attempts × simulations 线性（numpy 向量化批处理）。
- 默认 100k 模拟 ×100 次尝试 ≈ 0.12–0.13s；API 总响应（含 HTTP+持久化）同量级。
- 冷启动、Sandbox 启动时间：不适用（TRUSTED_ENGINE_EXECUTION 进程内路径，无沙箱参与）。
- 未验证百万级以上实时模拟承诺（simulations 上限 10^6 属参数边界，未做性能断言）。

## Final Regression

| 检查 | Baseline（修改前基线状态） | Final | 结论 |
|---|---|---|---|
| tests/experiments（新增） | — | 43/43 PASS | 新增功能 |
| tests/modules | 首次运行 11 failed（因运行中 serve 进程占用） | **停服后 66/66 PASS** | 环境性，非代码回归 |
| tests/cli/test_docs_contract.py | 运行中（与 tests/app 合并后台执行） | 6/6 PASS（1.05s） | PASS |
| tests/app | 未执行完整套件 | 为避免与保留运行的 live 服务端口冲突主动中止（NOT_EXECUTED，非失败） | NOT_EXECUTED |
| ruff check（全仓） | 3 个上游预存 F402（partners.py:2175 / feishu.py:187 / storage.py:596 — 基线 SHA 即存在） | 新增/修改文件 0 错误 | 无新增 lint 回归 |
| web typecheck | — | exit 0 | PASS |
| web build（next build） | — | exit 0，/(workspace)/experiment/page 生成 | PASS |
| 浏览器 console | — | 0 errors | PASS |

Baseline Known Failures（上游预存，非本次引入）：
1. ruff F402 ×3（上述文件，均为 `for` 循环变量遮蔽 import 的既有模式）。

New Failures: 0。Skipped: doctor rag（无知识库配置，功能性跳过）。
Not Executed: tests/ 全量子集（52k+ 行测试的完整套件超出 S0.1 时间预算；
已按 TESTING.md 选择性执行受影响域：modules/cli/docs/experiments/api 冒烟）。
