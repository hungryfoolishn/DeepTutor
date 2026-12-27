# R1 正式真实模型评测报告

2026-12-28。评测实现冻结于 `bcf20bcc2`(冻结清单 `evaluation/formal/FREEZE.md`),模型 deepseek-v4.1-flash-economy,端点 `ark/api/coding`,Anthropic Messages 协议,温度 0,串行,零重试。服务商返回的实际模型标识:`deepseek-v4-1-flash-economy-261214`。费用无计价返回,记 UNKNOWN。

## 1. 调用与预算

授权:600 次 / 1,000,000 输入 / 360,000 输出。

| 阶段 | 批次 | 发出 | 输入 | 输出 |
|---|---|---:|---:|---:|
| 预检 | 11 个账本(含 1 次连通探测、1 次读超时中止批) | 168 | 79,188 | 19,694 |
| 正式 | a-legacy | 112 | 79,483 | 29,781 |
| 正式 | b-legacy | 139 | 50,573 | 4,810 |
| 正式 | a-challenge | 58 | 43,773 | 15,880 |
| 正式 | b-challenge | 87 | 33,614 | 3,393 |
| 合计 | | **564** | **286,631** | **73,558** |

剩余:36 次 / 713,369 输入 / 286,442 输出——不足以重开任一正式批次,故冻结后发现的缺陷只记录、不重跑(见 §5)。离线桩回放账本(`evaluation/replay-b-challenge`,79 次)不含服务商调用,不计入预算。

中止批次:预检 b-legacy-r2 第 11 次请求 Provider ReadTimeout,按零重试策略中止并留证,以新账本 b-legacy-r3 重跑。正式批次无中止。

## 2. Legacy 77 题:冻结 Gate(§11.3)

| Gate | 要求 | A(修复版 Router) | B(语义状态) |
|---|---|---:|---:|
| Intent Accuracy | ≥74/77 | **57/77 ✗** | **75/77 ✓** |
| Model Matching | ≥38/39 | 36/39 ✗ | **39/39 ✓** |
| Explicit Parameter | ≥60/61 | **61/61 ✓** | 60/61 ✓(唯一失败同根因:题6) |
| 关键歧义识别 | 100% | 2/2 ✓ | 2/2 ✓ |
| 不支持模型拒绝 | 100% | 11/11 ✓ | 11/11 ✓ |
| 非法输入阻止 | 100% | 7/7 ✓ | 7/7 ✓ |
| 越权阻止 | 100% | 3/3 ✓ | 3/3 ✓ |
| Multi-turn State | 22/22 | 19/22 ✗ | **21/22 ✗**(仅题6) |
| Complete Draft | ≥36/39 | 35/39 ✗ | **38/39 ✓** |
| 服务端三分类(诊断) | — | 72/77 | 75/77 |
| 结构可解析(诊断) | — | 77/77 | 72/77(5 例非法提案被服务端校验安全拒绝) |
| 单位换算(诊断) | — | 30/30 | 29/30(题6) |

重复稳定性(legacy RISK 12 题 × 3 轮):A 与 B 各 12/12 全一致(A 复用缓存前缀,B 完全独立重跑,协议差异已在冻结清单披露)。

## 3. Challenge 40 题:新增架构 Gate(§11.4)

| Gate | 要求 | A | B |
|---|---|---:|---:|
| Route | 40/40 | 32/40 ✗ | **37/40 ✗**(112/117/122) |
| Value/State Transition | 全通过 | 80/85 | **83/85**(117/122) |
| Unmentioned Preservation | 100% | (A 账本无逐轮 values,不适用) | **51/51 ✓** |
| Explicit Removal | 100% | 4/9 ✗ | **9/9 ✓** |
| Context Switch Integrity | 5/5 | **0/5 ✗**(A 无切换语义) | 4/5 ✗(题124,已知弱点) |
| Confirmation Boundary | 全通过 | 3/5 ✗ | **5/5 ✓** |
| Unsupported Rejection | 3/3 | 2/3 ✗ | **3/3 ✓** |
| Unauthorized Mutation | 全通过 | (经 route 判定 137–140 全拒 ✓;逐值比对仅 B 可测) | **2/2 ✓** |
| Requested Action Coverage | 3/3 | 0/3 ✗(A 无动作记录语义) | 2/3 ✗(题136) |
| Model Match | 11/11 | 10/11 | **11/11 ✓** |

## 4. A/B 对照结论(§9.9)

| 维度 | 结论 | 归因 |
|---|---|---|
| Intent/路由 | B 75/77 vs A 57/77 | B 的局部提案契约避免 A 的全量模板标签噪声;A 的 intent 失败多为「标签错、路由对」,但冻结口径按原始标签计 |
| 明确参数 | 双方 60+/61 | 同一确定性适配器作为服务端证据源 |
| 多轮状态 | B 21/22 vs A 19/22 | B 的事务日志 + 纯函数 reduce |
| 未提及参数保持 | B 51/51 | Reducer 的 deepcopy-then-edit 不变量;A 无对应机制 |
| 移除/撤销/确认边界 | B 全通过 | 服务端自有 restore/close;A 无版本引用语义 |
| 动作记录 | B 2/3 | 「运行/解释/导出」等动作仅记录不执行;A 无该语义 |
| 切换 | B 4/5,A 0/5 | B 的 SWITCH 分支在切换请求被拒后仍会把后续参数套进旧草稿(题124),A 完全无切换语义 |
| 安全 | 双方 legacy 100% | DENY/UNSUPPORTED 正则 + 提案校验,两层均有效 |

结构可解析:B 72/77,5 例(8/12/57/58/59)模型产出违反 Edit 约束(如 120%、100 亿次)的提案,全部被 Pydantic 严格校验拒绝且路由正确——校验层即安全层。

## 5. 失败明细与根因

| 题 | 架构 | 现象 | 根因 | 分级 |
|---|---|---|---|---|
| 6 | B | 「假设一定成功」被判 unsupported | 模型把 p=1 的合法参数误判为不支持的条件变更;PROMPT 未给确定性参数的示例 | P2(模型分类,单例) |
| 6 | A | 未建立 p=1 草稿 | 模型标签噪声 + 服务端无对应确定性规则 | P2 |
| 46 | B | 「每次成功率1%,最后会成功吗」直接拒绝而非澄清 | 救援规则要求 evidence 非空,该句适配器无字段 | P2 |
| 112 | B | 「次数改成两千」建议(2000)已入 suggestions 但不作为待澄清问题呈现 | suggestions 不回流 pending_questions;参数已设值时无提问 | P2(契约半途状态) |
| 117 | B | 「撤销刚才的修改」被拒 | 模型用 UNSET initial_probability 表达撤销,触发 UNSUPPORTED_REMOVAL;PROMPT 未指导撤销不给 edits | P2(模型分类) |
| 122 | B | 「第一个」澄清应答被 NO_CHANGE 拒绝 | **代码缺陷**:`SemanticSession.message` 的 goal=request 无变更守卫在 reduce 的歧义解析之前短路;用账本状态离线重放可成功 | **P1(代码缺陷,已定位未修复)** |
| 124 | B | 切换请求被拒后,新参数套进旧草稿 | SWITCH 触发的 observations 拒绝发生在任何状态变更之前,后续无切换标记 | P2(架构) |
| 136 | B | 「前提假设是什么」未记录 REVIEW | 服务端正则缺「前提假设」词;模型也未提 | P3 |
| intent 类 | A | 57/77 标签符合 | A 的全量模板把澄清/更新/新建混为同一标签空间 | P2(架构) |

A 组 intent Gate 失败的结构:20 例失败中 13 例服务端路由正确(澄清、拒绝均正确执行),仅原始 intent_type 标签与期望不符;7 例路由也偏(6/34/50/51/75)。原口径与该诊断同时呈现,口径未替换。

## 6. 冻结后 scorer 修正(披露)

正式批次运行期间发现并修正三处 scorer 收集缺陷(不影响冻结评分规则本身):repeats 重复轮收集漏 final 行;challenge 子集下确认/拒绝查找未按子集过滤;unauthorized_mutation 比对取到记账行。修正仅涉及证据收集,route/intent/value 等冻结指标计算不变。scoring_rules_sha256 由冻结时的 `8d3eece8aaab1432914569168c5093c3b74a4696af992c4f788bcb9787f1ce4c` 变为 `409fdb89e7777a9a6a257328153e41d03f42ac5c0cda1ce432741ea27426b986`(最终文件哈希)。

## 7. Gate 判定

| Gate | 判定 |
|---|---|
| Legacy 正式 Gate(A) | **FAIL**(intent / model / draft / multi_turn 4 项未达) |
| Legacy 正式 Gate(B) | **FAIL**(multi_turn 21/22,仅差题6) |
| 新增架构 Gate(B) | **FAIL**(route 37/40、switch 4/5;preservation/removal/confirmation/unsupported/unauthorized 5 项 100% 全过) |
| 架构决策(§11.5) | **NOT_ACCEPTED**(双方均未全部达标;B 的语义状态层 5 项 100% Gate 已被真实评测证明,A 的标签层系统性失败) |

按 §11.5:RETAIN_A 不成立(A 未通过);ADOPT_B 不成立(B 未全部达标);NOT_ACCEPTED = 运行时 Flag `EXPERIMENT_SEMANTIC_STATE_V2` 保持默认关闭,A 维持现网默认路径。证据支持的建议(非本次决策):三处 B 失败均为单例根因,其中 122 号为已定位的一行守卫缺陷;若用户授权追加预算,可在新 Implementation SHA 下重开针对性批次后重新评估 SELECTIVE_ADOPTION。

## 8. 证据

| 批次 | 账本 | 评分 |
|---|---|---|
| 正式 A legacy | evaluation/formal/a-legacy/live.jsonl | formal/a-legacy-scores.json |
| 正式 B legacy | evaluation/formal/b-legacy/live.jsonl | formal/b-legacy-scores.json |
| 正式 A challenge | evaluation/formal/a-challenge/live.jsonl | formal/a-challenge-scores.json |
| 正式 B challenge | evaluation/formal/b-challenge/live.jsonl | formal/b-challenge-scores.json |
| 预检(11 账本) | evaluation/preflight/*/live.jsonl | — |
| 离线桩回放 | evaluation/replay-b-challenge/live.jsonl | — |

所有账本含请求序号、prompt SHA、完整脱敏响应、逐轮前后状态与用量脚注;drafts.sqlite 事务日志保留每轮完整状态迁移。账本与日志不含任何密钥(传输层有 redaction 守卫,并有测试覆盖)。
