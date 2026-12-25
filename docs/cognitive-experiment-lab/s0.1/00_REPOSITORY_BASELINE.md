# 00 — Repository Baseline

冻结时间：2026-12-25（S0.1 执行时）

## Repository 事实

| 项目 | 值 |
|---|---|
| Repository | https://github.com/hungryfoolishn/DeepTutor （用户个人 Fork） |
| Origin URL | https://github.com/hungryfoolishn/DeepTutor.git (fetch/push 均已验证) |
| Upstream URL | https://github.com/HKUDS/DeepTutor.git （只读，禁止推送） |
| Base Branch | main |
| Base SHA | `37d9d984683e014a17c01751baf391dbe2933eec` |
| Base Commit | `ci: reduce GitHub Actions concurrency and runner usage (#3692) (#3819)` |
| 上一 Release | `1961fbe95 Release DeepTutor v1.7.7` |
| Development Branch | `codex/cognitive-lab-s0.1-audit-poc`（自 Base SHA 创建，非 worktree，本地克隆为唯一工作副本） |
| Worktree Path | `/data/python/DeepTutor` |
| 初始工作区状态 | 干净（无用户未提交修改，全新克隆） |
| Second Brain 仓库 | `/data/python/second-brain` —— 本次未做任何修改 |

验证命令与输出（真实执行）：

```text
$ git ls-remote https://github.com/hungryfoolishn/DeepTutor.git HEAD
37d9d984683e014a17c01751baf391dbe2933eec	HEAD   → 仓库存在，可读

$ git remote -v
origin  https://github.com/hungryfoolishn/DeepTutor.git (fetch)
origin  https://github.com/hungryfoolishn/DeepTutor.git (push)
upstream https://github.com/HKUDS/DeepTutor.git (fetch)   ← 本次任务添加
upstream https://github.com/HKUDS/DeepTutor.git (push)    ← 约束：禁止使用

$ git branch --show-current
codex/cognitive-lab-s0.1-audit-poc
```

## 项目形态（来自实际文件树）

| 组成 | 路径 | 说明 |
|---|---|---|
| Python 后端 | `deeptutor/` | 核心 runtime、agents、api、services |
| Python CLI | `deeptutor_cli/` | Typer 入口（`deeptutor` 命令） |
| 前端 | `web/` | Next.js 16（App Router）+ TypeScript，包名 `opentutor-web` |
| 模块清单 | `deeptutor/modules/manifests/*.json` | 24 个模块 manifest（capability/tool/route 声明源） |
| 桌面端 | `apps/desktop/` | Electron（本次不涉及） |
| 依赖声明 | `pyproject.toml`, `requirements/full.txt`, `web/package.json` | requires-python >=3.11,<3.15 |
| 许可证 | `LICENSE` | Apache-2.0（202 行完整文本已核验） |
| 第三方声明 | `THIRD_PARTY_NOTICES.md` | 逐一列明借设计来源（如 CSSwitch, MIT） |
