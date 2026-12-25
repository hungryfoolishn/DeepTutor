# 01 — Environment & Runtime

记录时间：2026-12-25。所有数值来自真实命令输出。

## 宿主环境

| 项 | 值 |
|---|---|
| OS | Ubuntu 24.04.1 LTS, Linux 6.8.0-41-generic, x86_64 |
| CPU | 36 核 |
| 内存 | 125 GB（空闲约 78 GB） |
| 磁盘 | /data 5.5T（已用 58%，可用 2.2T） |
| Python | 3.12.4（Anaconda 基础解释器，未改动全局环境） |
| Node.js | v20.19.3, npm 10.8.2 |
| Docker | 27.1.1 / Compose v2.29.1 |
| bwrap | bubblewrap 0.9.0（/usr/bin/bwrap）— 支持 SYSTEM 级隔离 |
| 网络限制 | docker pull 需 gh-proxy.com 前缀（见既有部署记录）；GitHub git 直连可用 |

## 隔离开发环境（真实构建）

- Python：独立 venv `/data/python/DeepTutor/.venv-s01`
  - `pip install -r requirements/full.txt`（全部核心依赖）
  - `pip install -e . --no-deps`（源码可编辑安装）
  - 未污染全局 Python；未使用 conda base 安装任何依赖。
- 前端：`cd web && npm ci --legacy-peer-deps`（Node 20；项目文档要求 22 LTS，实际 20.19.3 下构建验证，见回归记录）
- 运行时 Home（DEEPTUTOR_HOME）：`/data/python/DeepTutor/.s01-home`（独立目录，不与任何既有部署混用）

## LLM Provider

| 项 | 值 |
|---|---|
| 状态 | 可用（复用用户已在 atlas-cubes-v03 容器中配置的火山方舟密钥） |
| 模型 | deepseek-v4.1-flash-economy |
| 协议 | OpenAI 兼容（Ark /api/plan/v3） |
| 密钥处理 | 仅写入 `.s01-home/data/user/settings/`（本地运行时），未打印、未提交 Git |

## 服务入口（来自源码核验）

| 入口 | 实现 |
|---|---|
| Backend | `deeptutor serve` → FastAPI app（`deeptutor/api/main.py`），路由由 `mount_module_routes` 按 manifest 装配 |
| Frontend | `web/` Next.js dev/build，经 `DEEPTUTOR_API_BASE_URL` 代理到后端 |
| 组合启动 | `deeptutor start`（launcher 含端口发现） |
| 健康检查 | `deeptutor doctor --format json` |
