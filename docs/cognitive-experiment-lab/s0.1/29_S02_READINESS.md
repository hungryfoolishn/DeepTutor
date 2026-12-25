# 16 补充 — 实验契约冻结数值 · S0.2 Readiness

## EXP-001 正式数值事实（真实执行，run_f474eaccbf6b / 策略对比 run 见 strategy_comparison.json）

```text
Strategy A（fixed）   p=0.01, n=100, sims=100000, seed=42
  analytical = 0.6339676587267705（独立参考 0.6339676587267707，Δ2e-16）
  simulated  = 0.633980  hits=63398  CI95=[0.630989, 0.636960]  check=PASS

Strategy B（learning）delta=0.001（0.1个百分点/次失败）, cap=0.1
  analytical = 0.9978263052012685（与独立参考完全一致）
  simulated  = 0.997890  hits=99789  CI95=[0.997586, 0.998156]  check=PASS

预测反馈：fixed 预测 0.90 → 高估 26.6032 个百分点（任务基准 26.6032 精确吻合）
          learning 预测 0.95 → 低估 4.7826 个百分点
```

## S0.2 Readiness — CONDITIONAL_GO

契约准备度：

| 契约 | 状态 |
|---|---|
| ExperimentSpec | 已验证（pydantic strict + budget）→ 可冻结 |
| Prediction | 已验证（PRE/POST/SKIPPED + 不可覆盖）→ 可冻结 |
| ExperimentVersion / Run / Result | 已验证（INSERT-only/幂等/digest）→ 可冻结 |
| ExecutionBackend | 接口预留（trusted_engine_inprocess）；沙箱后端实测待做 |
| EvidenceManifest | 部分（export finding 有 evidence 块；缺 manifest.json 汇总生成器） |
| Hypothesis / CognitiveRevisionProposal / Finding | 字段级验证；语义冻结需 S0.2 |

必须在 S0.2 关闭的风险：
1. 全部自然语言语料的真实 LLM 批量验证（P01 完整化）。
2. bwrap 沙箱内 NumPy 执行实测（SB14）+ 生成代码通道授权策略设计。
3. 长时实验的异步执行与进度流（复用 StreamBus）。
4. UI i18n 键化与并发编辑冲突。

可直接演进：引擎/存储/契约/导出；需重构：无阻塞性项。
