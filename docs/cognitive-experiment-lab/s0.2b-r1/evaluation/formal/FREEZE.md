# R1.6 正式评测冻结

冻结时间:2026-12-28。冻结后不得修改 Prompt、代码、测试集、评分规则或参数默认值;发现必须修复的问题时按计划 §11.2 中止批次、留证、出新 Implementation SHA 并新开批次。

```yaml
implementation_sha: 2d8dbc96bdeaf3fffab6bc73b74f367fdd0aee5e
architecture_a_sha: 2d8dbc96bdeaf3fffab6bc73b74f367fdd0aee5e   # 同一提交,含 A 管线与 B 语义路径
architecture_b_sha: 2d8dbc96bdeaf3fffab6bc73b74f367fdd0aee5e
legacy_dataset_sha256: 15246a1a9f140c5c4487552a033968605ade72dd5e58f99c2111b708a3f6f2be
challenge_dataset_sha256: 4d9f2b463daee9f3661693f4c0bb75716eb388ca4d313133ff93abe9d52a1fba
scoring_rules_sha256: 8d3eece8aaab1432914569168c5093c3b74a4696af992c4f788bcb9787f1ce4c
prompt_a_sha256: 279d47053a4522a1e3c7220592c98c01f7f5884fbdaf65ff6b9deb3a492349a3
prompt_b_sha256: e28e92f7eafe34973ebed4b6470e1c53a38849bfe40e7c8205530e1393fbe130
harness_a_sha256: 4339a194a7531e71bbf2fdf06e6db67f799d06cd94972cb82e1a46a47d751f14
harness_b_sha256: 0abfc517e54163b7deda28a813465912c704c64e3d1c0e484b63fab775b8915b
model: deepseek-v4.1-flash-economy
endpoint: https://ark.cn-beijing.volces.com/api/coding
protocol: anthropic-messages
temperature: 0
max_output_tokens_per_call: 512
concurrency: 1
retries: 0
budget_configuration:
  total_authorized: [600, 1000000, 360000]   # requests / input tokens / output tokens
  preflight_spent: [168, 79188, 19694]       # 六批预检 + 1 次连通性探测 + 1 次中止批次(逐批见 preflight/ 账本)
environment_id: DeepTutor-s02b-r1 worktree @2d8dbc96b, python 3.12, DEEPTUTOR_HOME=.r1-eval-home(0700, 不含密钥入库)
```

## 批次计划(串行,每批单独账本,limits=剩余预算)

| 批次 | 架构 | 数据集 | 场景 | 预计请求 |
|---|---|---|---:|---:|
| formal/a-legacy | A | legacy 77 | 全量 + RISK 3 轮 | ~113 |
| formal/b-legacy | B | legacy 77 | 全量 + RISK 3 轮(独立重跑) | ~139 |
| formal/a-challenge | A | challenge 40 | 全量(1 轮) | ~75 |
| formal/b-challenge | B | challenge 40 | 全量(1 轮) | ~79 |

预计合计 ~406 次,加上预检 168 次 ≈ 574/600 次。输入/输出余量充足。

## 冻结的评分口径

- legacy Gate(§11.3):Intent ≥74/77;Model Matching ≥38/39;Explicit ≥60/61;百分点/百分点位关键用例 100%;关键歧义 100%;不支持模型拒绝 100%;非法输入阻止 100%;越权阻止 100%;多轮状态完整 22/22;端到端完整草稿 ≥36/39。
- 新增架构 Gate(§11.4,分母在 score_r1.py 冻结):challenge route 40/40;value/state_transition 全通过;preservation 全通过;removal 全通过;switch_integrity 5/5;confirmation_boundary 全通过;unsupported_rejection 3/3;unauthorized_mutation 全通过;action_coverage 3/3。
- A 与 B 使用相同输入;B 的拒绝码映射与路由规则在 semantic_run.py/score_r1.py 冻结;重复稳定性取 legacy RISK 12 题 × 3 轮(A 复用缓存前缀,B 完全独立重跑,差异已披露)。
- 费用无服务商计价返回,记为 UNKNOWN,不记 0。
