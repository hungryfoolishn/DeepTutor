# 15 — Experiment Contract (EXP-001) · 16 — Numerical Reference

## ExperimentSpec 最小正式契约

实现为 Pydantic v2 模型（与项目一致，`deeptutor/experiments/models.py`，语义对应任务 §11）：

```yaml
schema_version: "1.0"
experiment:
  type: repeated_probability        # 唯一注册类型
  title: 低概率事件与学习反馈
question: { original_text: ... }
hypothesis: { statement: ... }
assumptions: [...]
parameters:
  initial_probability: float 0-1
  attempts: int 0-10000
  simulations: int 1-1000000
  seed: int >=0 (<2**64)
strategies:
  - id: fixed      (learning_increment=0.0)
  - id: learning   (learning_increment, probability_cap)
outputs: [analytical_probability, simulated_probability, probability_curve,
          convergence_curve, strategy_comparison]
```

参数校验（服务端，全部实施）：
- initial_probability ∈ [0,1]；attempts ∈ [0,10000]；learning_increment ∈ [0,1]
- probability_cap ∈ [initial_probability,1]（显式拒绝 cap<p0 = G18）
- simulations ∈ [1,1000000]；seed 非负 int
- 拒绝 NaN/Infinity/错误类型/未知实验类型/未知引擎（pydantic strict + 显式校验器）
- 计算预算：attempts × simulations ≤ 10^9 且 simulations ≤ 10^6（G21），超限 RESOURCE_REJECTED
- 校验失败 → 422 结构化错误（类型/字段/原因），不泄露路径

参数歧义（§11.2）：
- 「每次提高0.1%」→ 相对增量（×1.001），**本实验不支持**，需澄清
- 「每次提高0.1个百分点」→ 绝对增量 +0.001 = 学习策略 learning_increment
- 「至少成功一次」= P(at least one) ≠ 「期望成功次数」E = n·p（问题 9 判定 CLARIFICATION/UNSUPPORTED 分支，给出期望值解释但非本实验输出类型）
- 5 个自然语言测试输入的判定见 18_GOLDEN_TEST_MATRIX

## 数值基准（独立参考实现）

EXP-001 数值事实（seed=42, simulations=100000，numpy PCG64 向量化实现，语义与参考程序一致）：

| 量 | 精确值 |
|---|---|
| A: 1 − 0.99^100 | 0.6339676587267709 |
| B: 1 − Π(1−p_i), p_i = min(0.1, 0.01+(i−1)×0.001) | 理论 ≈ 0.997826（运行时以 math.fsum/log 域独立计算） |

容差规则（§10）：
- 理论计算：absolute_error ≤ 1e-10 vs math 参考实现（常规参数）；log1p/expm1 稳定实现；p=0/1 边界直接处理
- Monte Carlo 统计验证：|est − theory| ≤ max(5·SE, 5/simulations)，SE = sqrt(p(1−p)/N)；Wilson 95% CI（10.2 要求）
- 不得因单次 CI 未覆盖即失败（是 5σ 规则）；不得换种子重跑规避（固定 seed=42）

G01–G12 预期值：
| ID | 参数 | 预期 |
|---|---|---|
| G05 | p=.01,n=100 | 0.6339676587267709 |
| G10 | 学习策略默认 | ≈0.997826（以独立公式实现为准） |
| G07 | p=.1,n=10 | 1−0.9^10 = 0.6513215599… |
| 其余 | 边界 | 0 / 1 / 0.01 / 0.75 直算 |
