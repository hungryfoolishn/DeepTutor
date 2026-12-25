# 19 — Browser E2E Report · 20 — Reproducibility Report

## 浏览器真实 E2E（Playwright Chromium 1.57, headless）

- 前端：`http://127.0.0.1:3100`（next dev，DEEPTUTOR_API_BASE_URL=127.0.0.1:8001）
- 后端：`http://127.0.0.1:8001`（deeptutor serve，DEEPTUTOR_HOME=.s01-home）
- 驱动脚本：`evidence/browser/e2e_experiment_lab.py`（真实用户路径：入口点击→NL 解析→预测→运行→改参→重跑→刷新）

### 结果

```text
Console Errors: 0
Network Errors (4xx/5xx): 0
Screenshots: 9（真实 Chromium 截图）
所有交互步骤: PASS
```

### 截图清单（evidence/browser/）

| 文件 | 内容 |
|---|---|
| 01_deeptutor_home.png | DeepTutor 首页（侧边栏含 Experiment Lab 入口） |
| 02_experiment_lab_entry.png | 实验场入口点击后导航到 /experiment |
| 03_experiment_question.png | 自然语言输入实验问题 |
| 05_prediction_before_run.png | Prediction First 表单与已记录预测 |
| 06_probability_result.png | 运行完成 run_id=run_21844f39d421 + 双策略结果卡 |
| 07_monte_carlo_convergence.png | 图表 B 收敛曲线 |
| 08_parameter_adjustment.png | 滑块参数调整 |
| 09_strategy_comparison.png | 图表 C 策略对比 |
| 10_version_history.png | 刷新后完整恢复（实验列表/版本/预测/结果） |

### 交互结论

前后端真实交互：UI 全部数据来自 REST API（/api/experiments*），图表渲染后端返回的
真实概率曲线/收敛点/条件成功率；无前端伪造数据。原 DeepTutor 核心功能（首页 Chat、
Workspace 导航）未被破坏（01 截图 + 全程 0 console error）。

# 20 — Reproducibility Report

## 复现等级判定：NUMERICALLY_REPRODUCIBLE（同环境同种子）

证据（evidence/numerical/montecarlo_run1.txt）：

```text
同参数同 seed=42 连续两次 run_experiment：
  fixed    success_count 63398 == 63398, result_digest ff02dbafed0a57f5 == ff02dbafed0a57f5
  learning success_count 99789 == 99789, result_digest 0906b1b13d5e6a9f == 0906b1b13d5e6a9f
```

- 确定性部分（解析解、概率曲线）：BITWISE_REPRODUCIBLE（纯函数无随机性）。
- 模拟部分：同 Python/NumPy 版本下同种子完全一致（PCG64 确定性流）→ 数值级可复现。
- 跨 RNG 算法（stdlib random.Random(42) vs numpy PCG64(42)）：STATISTICALLY_CONSISTENT
  （参考程序 sim 0.632280 vs 引擎 0.633980，均在 5σ 内；任务明确不要求跨 RNG 一致）。

## 复现信息记录（每次运行持久化于 run/result）

```yaml
engine_name: deterministic_probability_engine_v1
engine_version: "1.0"
execution_backend: trusted_engine_inprocess
random: { seed: 42, algorithm: "numpy PCG64 (numpy.random.default_rng)" }
environment: { python: 3.12.4, numpy: 2.5.5 }
source: { git_commit: <implementation freeze sha>, working_tree_state: clean }
execution: { started_at, completed_at, status }   # SQLite experiment_runs
```

result_digest 仅覆盖科学内容（参数/策略/解析值/成功数/seed/引擎），不含 run_id/时间戳 —
重复运行可直接比较 digest（G30）。

## 数值正确性独立基准

独立参考程序（stdlib math.prod + random.Random，evidence/numerical/probability_reference.py）：

```text
fixed   exact=0.6339676587267707  sim=0.632280
learned exact=0.9978263052012685  sim=0.997940
```

引擎（log1p/expm1 + numpy PCG64）：
- fixed exact=0.6339676587267705（Δ=2e-16 ≤ 1e-10 要求）
- learned exact=0.9978263052012685（完全一致）
- 模拟差异属不同 RNG 算法的正常抽样波动，均通过 5σ 统计规则。
