# A02 — Evidence Integrity Audit

对 S0.1 `evidence/manifest.json` 全部 21 项执行三重核验：文件存在 + SHA-256 一致 + 语义匹配（机器判定，脚本输出 `evidence/security/a02_evidence_integrity.json`）。

## 结果汇总

```text
VERIFIED: 21 / 21
MISSING / HASH_MISMATCH / SEMANTIC_MISMATCH / NOT_VERIFIED: 0
```

## 语义核验要点（历史证据核验，非重新生成）

| 证据 | 语义断言 | 结果 |
|---|---|---|
| analytical_golden.txt | "ALL PASS (G01-G11)" + 理论值 | VERIFIED |
| montecarlo_run1.txt | check=PASS、hits=63398/99789、digest 一致 | VERIFIED（seed42/PCG64 当前环境可重放） |
| probability_reference.py / reference_output.txt | 独立参考值 0.6339676587267707 / 0.9978263052012685 | VERIFIED |
| api_lifecycle_results.json | 12 语料全 pass + create 200 + forecast_error_pp 非空 | VERIFIED |
| strategy_comparison.json | 双策略 + check_passed 全真 | VERIFIED |
| prediction_feedback.json | fixed 误差 ≈ 26.6032pp | VERIFIED |
| 9 张浏览器 PNG | PNG magic + Playwright 产物 | VERIFIED |
| restart_evidence.txt | before/after 计数一致 + SUCCEEDED | VERIFIED |
| 脚本类 (.py) | 含可执行来源（def 入口） | VERIFIED |

## 历史核验 vs 当前重新执行的区分

- 本审计为**历史证据核验**（哈希+语义），未重新生成任何证据文件。
- 当前环境重新执行（seed42 重放一致性）在 S0.2C L1/L2 等价测试中另行完成，两者独立记录。
- 敏感信息扫描：21 项证据均无密钥/凭证/真实用户数据（A01 联合核验）。

## Implementation SHA 绑定核验

S0.1 证据 manifest 记录 created_at，运行发生于 S0.1 工作树
（实现冻结 b1d422f80 → 证据采集 → e3f89a9ff/909e1f501 文档提交）。
证据内容引用的 run_id/digest 与 21_REGRESSION、18_MATRIX 描述一致 — 绑定正确。
