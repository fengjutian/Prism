# Prism

Prism 是一个可自托管的开源 AI Agent 平台。你可以为 Agent 指定模型、接入知识库和工具，在对话中交给它任务，再通过运行记录查看它调用了哪些工具、在哪一步失败、消耗了多少 token。

例如，给团队搭建一个内部文档助手时，可以先导入产品手册，让 Agent 根据手册回答问题。需要它进一步创建工单时，再接入工单工具，设置调用权限和人工审批。

[快速开始](#快速开始) · [功能指南](docs/features/README.md) · [系统架构](docs/architecture.md) · [API 契约](docs/api-contract.md) · [安全指南](docs/security.md)

![Prism 对话工作区](website/public/screenshots/chat.png)

## 快速开始

本地开发需要 **Python 3.12+** 和 **Node.js（推荐与 CI 一致的 24 版，含 npm）**。默认使用 SQLite，无需另外安装数据库。也可以用 [Docker Compose](#docker-compose) 启动。

以下命令均从仓库根目录执行。首次初始化请在受信任的环境中完成，创建管理员之前不要将服务开放给其他人。

### 1. 配置模型

将 [backend/.env.example](backend/.env.example) 复制为 `backend/.env`。已有配置时直接编辑原文件，保留现有设置。选择下面一种方式即可。

**OpenAI 兼容接口**　将地址、密钥和模型名换成服务商提供的值。密钥只保存在本地。

```dotenv
MODEL_PROVIDER=openai_compatible
MODEL_BASE_URL=https://api.openai.com/v1
MODEL_API_KEY=替换为你的密钥
MODEL_NAME=gpt-4o-mini
```

**本机 Ollama**　先启动 Ollama，运行 `ollama pull qwen2.5:7b` 下载示例模型，或把下面的模型名换成本机已有的名称。

```dotenv
MODEL_PROVIDER=ollama
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_MODEL=qwen2.5:7b
MODEL_NAME=qwen2.5:7b
```

如果后端运行在容器里，`127.0.0.1` 指向容器自身。请将地址改为容器可以访问的 Ollama 服务地址。详见 [Ollama 接入指南](docs/features/models/local-model-ollama.md)。

### 2. 启动前后端

**Windows PowerShell**

```powershell
.\scripts\dev.ps1
```

**macOS / Linux**

```sh scripts/dev.sh
```

首次运行会创建 `backend/.venv`、安装 Python 依赖，并在前端执行 `npm ci`。等终端提示两个服务就绪后，打开 [Prism 工作区](http://localhost:5173)。按 `Ctrl+C` 可同时停止两个服务。

### 3. 创建管理员并验证对话

1. 在新数据库的首启向导中设置管理员用户名和密码，密码至少 8 个字符。若已预设 `BOOTSTRAP_ADMIN_PASSWORD`，用配置的账号登录，用户名默认为 `admin`。修改这个变量不会重置已有账号的密码。
2. 创建一个 Agent，选择刚配置的模型，暂时不添加工具或知识库。
3. 新建对话，发送「请用一句话介绍自己」。收到回复后，打开运行记录，查看本次请求的状态和模型。

如果终端显示初始管理员 API Key，请立即妥善保存。它供脚本调用 API 使用，网页登录使用账号密码。

### 常见问题

| 现象 | 检查方法 |
| --- | --- |
| 启动脚本找不到合适的 Python | Windows 将 `$env:OAOS_PYTHON` 设为解释器完整路径。macOS / Linux 可运行 `PYTHON=python3.12 sh scripts/dev.sh`。 |
| 默认端口被占用 | 运行 `python scripts/dev.py --backend-port 8010 --frontend-port 5174`，使用终端打印的新地址。 |
| 页面打不开 | 先访问 [后端健康检查](http://localhost:8000/health)，再分别查看终端中带有 `[backend]` 和 `[frontend]` 的日志。 |
| 能登录但对话失败 | 检查后端能否访问模型服务、密钥是否有效、模型名是否匹配。修改 `backend/.env` 后重启后端。若新 Agent 默认模型与预期不同，检查[组织模型目录](docs/features/models/model-discovery.md)。 |

## Docker Compose

完成模型配置后，在仓库根目录运行以下命令。使用 Compose 时无需同时运行开发脚本。

```bash
docker compose up --build
```

浏览器访问 [工作区](http://localhost:5173) 或 [交互式 API 文档](http://localhost:8000/docs)。使用 `docker compose down` 停止服务。默认 SQLite 数据存放在命名卷 `agent-data` 中，删除卷会丢失数据。

### SQLite → MySQL 或 PostgreSQL

本地开发在 `backend/.env` 设置 `DATABASE_URL`。在 [Compose 配置](docker-compose.yml) 中，后端的同名变量会覆盖该文件的值，因此需要在宿主机环境或仓库根目录的 `.env` 中设置。

- MySQL 使用 `mysql+pymysql://user:password@host:3306/agent_platform`。使用 Compose 自带的 MySQL 时，主机名填 `mysql`，凭据和库名与服务配置保持一致，启动命令改为 `docker compose --profile mysql up --build`。
- PostgreSQL 使用 `postgresql+psycopg://user:password@host:5432/agent_platform`。

切换前先备份数据。在已配置目标数据库的后端环境中，进入 `backend/` 执行 `alembic upgrade head` 更新表结构。此命令不会把原 SQLite 中的业务数据复制到新库。

## 按任务查找文档

| 想做什么 | 从这里开始 |
| --- | --- |
| 配置多个模型服务，设置路由和故障回退 | [AI 网关](docs/features/models/ai-gateway.md) |
| 检查知识库检索结果，排查回答缺少依据的问题 | [RAG 质量](docs/rag-quality.md) |
| 把 HTTP 请求、人工表单和子流程串起来 | [工作流节点](docs/features/workflows/workflow-general-nodes.md) |
| 控制输入和输出中的敏感内容 | [Prompt 防火墙](docs/features/governance/guardrails.md) |
| 接入自己的客户端 | [API 契约](docs/api-contract.md) · [Python SDK](sdk/python/) |
| 理解服务分工和数据存储 | [架构](docs/architecture.md) · [数据模型](docs/data-model.md) |

代码执行默认关闭。需要在本地测试隔离执行时，安装 Rust 工具链并运行 `python scripts/dev.py --executor`；默认 `auto` 会优先使用已配置的 OCI rootfs 或 bwrap，没有可用轻量后端时再落到 Docker（此时仍需要 Docker）。开放给其他用户前，请阅读[执行器安全评审](docs/security-review-executor.md)，确认文件挂载、网络访问和工具审批策略。

## 参与开发

| 目录 | 内容 |
| --- | --- |
| [backend/](backend/) | Python、FastAPI、SQLAlchemy 和 Alembic，负责 Agent 运行、认证和数据管理 |
| [frontend/](frontend/) | React、TypeScript 和 Vite 工作区，共享组件位于 [@prism/ui](frontend/packages/ui/) |
| [packages/gateway/](packages/gateway/) | 消息渠道网关 |
| [packages/harness/](packages/harness/) | 平台无关的 Agent Loop（`prism-harness` 独立包） |
| [packages/sandbox/](packages/sandbox/) | 独立沙箱包（Rust crate；轻量后端与 Docker 选项） |
| [rust-executor/](rust-executor/) | 隔离执行器 |
| [scripts/](scripts/) | 开发启动、检查和维护脚本 |

**后端依赖**　请在 `backend/` 目录执行 pip 命令，确保本地包路径 `../packages/` 指向仓库内的源码。默认安装使用 `python -m pip install -r requirements.txt`。

| 安装用途 | 清单 | 包含的依赖 |
|---|---|---|
| 默认运行 | `requirements.txt` | core、ocr、browser、channels |
| 开发测试 | `requirements/dev.txt` | 默认运行依赖及测试、检查工具 |
| 桌面打包 | `requirements/desktop.txt` | 默认运行依赖及 PyInstaller |
| 可选扩展 | `requirements/onnx.txt`、`requirements/window.txt` | 分别提供 ONNX 嵌入和 Windows 窗口操作 |

各模块版本在 [requirements 目录](backend/requirements/) 维护。OCR 和 ONNX 共用 `onnx-runtime.txt`。

**后端测试**　先激活开发脚本创建的虚拟环境，再运行以下命令。

```bash
cd backend
python -m pip install -r requirements/dev.txt
python -m pytest
```

**前端构建**　在另一个终端从仓库根目录运行以下命令。

```bash
cd frontend
npm ci
npm run build
```

只调试一侧时，可给 `python scripts/dev.py` 加上 `--backend-only` 或 `--frontend-only`。完整参数见 `python scripts/dev.py --help`。

## 许可证

Prism 采用 [Apache License 2.0](LICENSE)。仓库随附的第三方组件保留各自的许可证与版权声明，详见 [Octop](Octop/LICENSE)、[memory](packages/memory/LICENSE) 和 [Agent 模板](backend/app/agent_templates/LICENSE)。
