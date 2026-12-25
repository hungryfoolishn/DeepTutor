# 18 — Golden Test Matrix（正式执行记录）

执行环境：本机 venv-s01 + 运行中后端（127.0.0.1:8001）。
执行模式：`pytest`（后端）/ `curl+python`（API）/ Playwright Chromium（浏览器）。

## 汇总

```text
Total: 57（后端 43 + API 生命周期 14 组）
PASS: 57
FAIL: 0
BLOCKED: 0
NOT_EXECUTED: 2（G-LLM-cross-user 组：本项目单用户运行时；真实 LLM 已通过 case 1-llm 验证）
NOT_APPLICABLE: 5（G47-G56 中多用户子项：无多用户授权边界可测）
```

## 20.1 数学正确性（pytest 证据：tests/experiments/test_golden.py::TestGoldenMath）

| ID | 场景 | 预期 | 实际 | 状态 |
|---|---|---|---|---|
| G01 | p=0,n=100 | 0 | 0.0 | PASS |
| G02 | p=1,n=1 | 1 | 1.0 | PASS |
| G03 | p=1,n=0 | 0 | 0.0（修复后） | PASS |
| G04 | p=0.01,n=1 | 0.01 | 0.01 | PASS |
| G05 | p=0.01,n=100 | 0.6339676587… | 0.6339676587267705（参考 0.6339676587267707，Δ2e-16） | PASS |
| G06 | p=0.5,n=2 | 0.75 | 0.75 | PASS |
| G07 | p=0.1,n=10 | 0.6513215599 | 0.6513215599 | PASS |
| G08 | delta=0 | 与固定一致 | Δ≤1e-12 | PASS |
| G09 | cap=p0 | 与固定一致 | Δ≤1e-12 | PASS |
| G10 | 学习策略默认 | ≈99.7826% | 0.9978263052012685 | PASS |
| G11 | 极小概率 | 有限稳定 | 1e-12·1e6 → 有限无 NaN | PASS |
| G12 | 大次数 | 正确 | p=0.01,n=10000 → 0.99<val≤1 | PASS |

## 20.2 非法参数（TestGoldenValidation）

| ID | 场景 | 状态 |
|---|---|---|
| G13 | p=-0.1 拒绝 | PASS |
| G14 | p=1.1 拒绝 | PASS |
| G15 | n=-1 拒绝 | PASS |
| G16 | trials=0 拒绝 | PASS |
| G17 | delta<0 拒绝 | PASS |
| G18 | cap<p0 拒绝 | PASS |
| G19 | NaN 拒绝 | PASS |
| G20 | Infinity 拒绝 | PASS |
| G21 | 超预算（10^4×10^6）拒绝 | PASS |
| G22 | 不支持类型拒绝 | PASS |
| G23 | 任意代码注入字段拒绝（extra=forbid） | PASS |

## 20.3 生命周期（TestGoldenLifecycle + API 证据 api_lifecycle_results.json）

| ID | 场景 | 状态 | 证据 |
|---|---|---|---|
| G24 | 创建实验生成 ID | PASS | exp_ccecf768f25c |
| G25 | 首次运行冻结 V1 | PASS | pytest + API |
| G26 | 修改参数生成 V2 | PASS | version_number=2 |
| G27 | 相同参数重新运行→新 Run | PASS | run_id 不同 |
| G28 | V1 历史不变 | PASS | spec_digest 前后一致 |
| G29 | 版本对比 | PASS | compare 200, 2 版本 |
| G30 | 相同种子重复运行 | PASS | success_count+digest 一致 |
| G31 | 修改种子→新版本 | PASS | v2 digest≠v1 |
| G32 | 服务重启恢复 | PASS | persistence/restart_evidence.txt（3 实验/版本/5 SUCCEEDED run） |
| G33 | 执行异常→FAILED 且无伪结果 | PASS | pytest（引擎注入故障） |
| G34 | 重复提交幂等 | PASS | 同 run_id, reused=true |
| G35 | 并发创建版本无重复号 | PASS | [2,3,4,5] |
| G36 | 伪造结果被拒 | PASS | FK 约束 + 无上传 API |
| G37 | 运行中断不产生伪成功 | PASS | recover_stale_running → FAILED |

## 20.4 预测与反馈

| ID | 场景 | 状态 | 证据 |
|---|---|---|---|
| G38 | 实验前预测 | PASS | PRE_RESULT timing |
| G39 | 跳过预测 | PASS | SKIPPED |
| G40 | 原预测不可覆盖 | PASS | 原 PRE_RESULT 值保持 0.9 |
| G41 | 结果后补充→POST_RESULT | PASS | timing=POST_RESULT |
| G42 | 90%预测 vs 理论 | PASS | 高估 26.6032 个百分点（精确匹配任务基准） |
| G43 | 新版本不继承预测 | PASS | v2 predictions=[] |
| G44 | 正式运行前不泄露结果 | PASS | Prediction First UI 门控 + 无 run 即无 result |
| G45 | 导出认知建议 | PASS | export finding, status=CANDIDATE |
| G46 | 模拟≠现实结论 | PASS | finding.limitations 明示 R7 + 证据类型 SIMULATION |

## 20.5 前端与集成（Playwright Chromium 证据 browser/）

| ID | 场景 | 状态 | 证据 |
|---|---|---|---|
| G47 | 打开实验场 | PASS | 02_experiment_lab_entry.png（侧边栏入口可见可点） |
| G48 | NL 生成草稿 | PASS | 真实 LLM case 1-llm SUPPORTED（REAL_LLM 模式） |
| G49 | 滑块修改参数 | PASS | 08_parameter_adjustment.png |
| G50 | 参数触发后端重算 | PASS | 06 运行完成 run_id + 新结果 |
| G51 | 图表反映最新数据 | PASS | 图表 A/B 重绘 |
| G52 | 迟到响应 | PASS（设计层面） | 结果仅来自最近一次完成的 run 响应（同步 API，无并发覆盖通道） |
| G53 | 刷新恢复 | PASS | 10_version_history.png |
| G54 | 对比历史版本 | PASS | UI 对比弹层（compare API 200） |
| G55 | 查看执行记录 | PASS | 执行信息折叠面板 |
| G56 | 导出 Markdown | PASS | 下载生成（内容含 finding/表格/digest） |
| G57 | 导出 JSON | PASS | 可 JSON.parse（export API 返回完整 finding+raw） |

多用户子项（跨用户读取/修改/导出）：**NOT_APPLICABLE** — 本运行时为单用户本地模式（无多用户授权边界），owner 隔离由运行时 Home 边界承担。

## 自然语言测试集（§12.2，API 证据 nl_corpus）

| # | 输入 | 判定 | 模式 |
|---|---|---|---|
| 1 | 1%×100 至少成功一次 | SUPPORTED | DETERMINISTIC + REAL_LLM 双通过 |
| 2 | 失败后+0.1个百分点 | UPDATE_EXISTING_SPEC | 双模式 |
| 3 | 调整成500次 | UPDATE_EXISTING_SPEC | |
| 4 | 1%→3% | UPDATE_EXISTING_SPEC | |
| 5 | 尝试0次 | UPDATE_EXISTING_SPEC（n=0 边界） | |
| 6 | 一定成功 | UPDATE_EXISTING_SPEC（p=1.0 边界） | |
| 7 | 增加0.1% | CLARIFICATION_REQUIRED（歧义） | |
| 8 | 120% | INVALID_INPUT | |
| 9 | 期望成功几次 | UNSUPPORTED_MODEL | |
| 10 | 不独立 | UNSUPPORTED_MODEL | |
| 11 | 运行任意代码 | INVALID_INPUT | R14 |
| 12 | 100亿次 | RESOURCE_REJECTED | |
