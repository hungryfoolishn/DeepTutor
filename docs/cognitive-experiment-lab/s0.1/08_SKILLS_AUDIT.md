# 08 — Skills Audit (A05)

## 实际源码路径

| 文件 | 内容 |
|---|---|
| `deeptutor/services/skill/service.py` | 发现/注册/元数据/requires 门控/安装删除 |
| `deeptutor/services/skill/spec.py` | SKILL.md frontmatter 解析（agentskills.io 开放规范） |
| `deeptutor/services/skill/runtime.py` / `hub.py` | 运行时与 hub 安装（ClawHub 等） |
| `deeptutor/skills/builtin/` | 内建：docx / pdf / pptx / xlsx / skill-creator |
| `deeptutor_cli/skill.py` | CLI 管理（manifest commands 注册） |
| `deeptutor/tools/` read_skill | 模型按需拉取 skill 全文（system prompt 仅含 name+description） |

## 逐项确认

- 目录结构：`<name>/SKILL.md`（必须）+ `references/`（可选，按需加载）。
- 发现：内建目录 + 用户安装目录；注册进 system prompt 摘要。
- 元数据：frontmatter `name` / `description`；扩展头 `deeptutor-requires-bins` / `deeptutor-requires-env` / `deeptutor-requires-sandbox`（service.py:37-39）。
- 权限声明：`requires.sandbox: shell` 门控走 `exec_capability_available()`（service.py:202），sandbox 不满足则 skill 不可用。
- Script 执行：skill 可携带脚本，但执行必须经 sandbox 且受 requires 门控。
- Prompt 注入：仅 name+description 进 system prompt，正文经 read_skill 拉取 — 注入面可控。
- 安装/删除：CLI `deeptutor skill` 子命令；hub 安装。
- 版本管理：无显式版本字段（hub 源 commit 记录）。

## 设计可行性验证

```text
Experiment Skill（实验方法知识，无脚本）
    SKILL.md: frontmatter(name/description) + 方法论文正文 + references/
    无 requires.sandbox → 不依赖执行环境，纯知识注入
```

**可行（CONFIRMED）**：新增一个不执行任意代码的实验方法 Skill 零障碍 — skill 本身默认不执行代码，只有显式 requires.sandbox 才关联执行。

分工结论：
```text
Experiment Skill   → 实验设计方法论、模型假设清单、参数歧义澄清规则（知识层）
Experiment Engine  → 确定性科学计算（pydantic 校验 + 固定实现，代码层）
两者解耦：Skill 不携带可执行脚本；Engine 不依赖 LLM
```

本阶段仅新增内置 skill 目录文件，不引入第三方 skill（符合任务约束）。
