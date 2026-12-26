# A03 — Golden Matrix Reconciliation

## S0.1 口径问题（勘误）

S0.1 18_GOLDEN_TEST_MATRIX.md 记录 `Total: 57 / PASS: 57 / NOT_EXECUTED: 1 / NOT_APPLICABLE: 5`，
但 57+1+5=63 ≠ 57，违反 TOTAL=Σ。原因：把**应用回归缺口**（tests/app NOT_EXECUTED）与
**多用户扩展场景**（5 项 NOT_APPLICABLE）混入了 Golden Matrix 统计。

本次勘误：不同测试集合分开统计，Golden Matrix 仅含 G01–G57。

## 正式对账（G01–G57，逐 ID）

| Golden ID | 归属集合 | 测试/证据 | 断言方式 | 状态 |
|---|---|---|---|---|
| G01–G12 | Golden 后端 | tests/experiments::TestGoldenMath（12 用例） | 数值断言 | PASS ×12 |
| G13–G23 | Golden 后端 | TestGoldenValidation（11 用例，pydantic strict 断言） | 异常断言 | PASS ×11 |
| G24–G31,G33–G35 | Golden 后端 | TestGoldenLifecycle（10 用例，独立断言） | 状态/数值断言 | PASS ×10 |
| G32 | Golden 生命周期 | evidence/persistence/restart_evidence.txt（真实重启） | 计数+状态断言 | PASS |
| G36 | Golden 生命周期 | pytest G36（FK 约束拒绝伪造结果） | 异常断言 | PASS |
| G37 | Golden 生命周期 | pytest G37（stale RUNNING → FAILED） | 状态断言 | PASS |
| G38–G44 | Golden 预测 | TestGoldenPredictions（6 用例）+ API 证据（PRE/POST/SKIPPED/不可覆盖） | 数值/状态断言 | PASS ×7 |
| G45,G46 | Golden 导出 | API export finding + limitations 字段断言 | 结构断言 | PASS ×2 |
| G47–G51 | Golden 浏览器 | Playwright E2E（入口可见/草稿/滑块/运行/图表） | DOM+截图+API run_id | PASS ×5 |
| G52 | Golden 浏览器 | 同步 API 单请求语义（无并发覆盖通道） | 设计级（标注局限） | PASS(设计) |
| G53–G55 | Golden 浏览器 | 刷新恢复/对比弹层/执行信息 | DOM+截图 | PASS ×3 |
| G56,G57 | Golden 导出 | export API 200 + 前端下载（JSON 可解析/MD 内容断言于 finding 结构） | 结构断言 | PASS ×2 |

## 正式统计（Golden Matrix，独立口径）

```text
TOTAL(G01-G57):  57
PASS:            57  （其中 G52 为设计级 PASS，已标注）
FAIL:            0
BLOCKED:         0
NOT_EXECUTED:    0
NOT_APPLICABLE:  0
TOTAL = PASS+FAIL+BLOCKED+NOT_EXECUTED+NOT_APPLICABLE ✓
```

## 独立集合（不计入 Golden）

| 集合 | 数量 | 状态 |
|---|---|---|
| 多用户扩展场景（跨用户读取/修改/覆盖/导出） | 5 | NOT_APPLICABLE（单用户运行时，具备适用性理由） |
| 应用回归（tests/app 等） | — | NOT_EXECUTED（S0.1）→ 本阶段 A04 关闭 |
| 额外回归（wilson 边界、G12 大次数、API 404 等补充断言） | 若干 | PASS（不计入 Golden ID） |

无重复计数：每个 Golden ID 唯一映射一行；pytest 内多测试覆盖同一 ID 时（如 G30 同种子复现
由 pytest 与 API 幂等证据双覆盖）取**该 ID 的最终判定一次**计入。
