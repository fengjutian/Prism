# Prism

Prism 是一个开源、自托管的企业级 Agent 平台，提供 Agent 开发、运行和治理能力。

V0.1 起步，当前已到 V0.2 Harness + V0.3 执行器竖切面：React + TypeScript 前端、Python + FastAPI Agent Core、Rust Executor（Docker 隔离执行）。

## 目录结构

```text
backend/          FastAPI + SQLAlchemy + Alembic（Agent Core）
frontend/         React + TypeScript（Vite）
rust-executor/    Rust Executor —— Docker 隔离执行后端（V0.3）
scripts/          一键启动脚本（dev.py / dev.ps1 / dev.sh）
docs/             PRD / 架构 / 数据模型 / API 契约 / 安全基线 / Roadmap
```

## 一键启动（推荐）

```powershell
# Windows
.\scripts\dev.ps1

# macOS / Linux
sh scripts/dev.sh
```

> PowerShell 若提示禁止运行脚本：`powershell -ExecutionPolicy Bypass -File .\scripts\dev.ps1`；
> macOS/Linux 想直接 `./scripts/dev.sh` 的话先 `chmod +x scripts/dev.sh`。

首次运行会自动创建 `backend/.venv`、安装后端依赖与前端依赖（`npm ci`），
然后同时启动后端和前端，等两边就绪后打印地址；首次生成的 admin key 会被单独高亮一次。
日志带 `[backend]` / `[frontend]` 前缀，按 `Ctrl+C` 一起停止。

> 需要 **Python 3.12+**（后端用了 3.12 的泛型语法）。`dev.ps1` 会自动挑解释器并逐个校验版本：
> `backend/.venv` → PATH 上的 `python3.12` / `python3.13` / `python3.14` → `py -3.12` → 裸 `python`，
> 用第一个 3.12+ 的。想指定就设 `$env:OAOS_PYTHON`（完整路径）；macOS/Linux 用 `PYTHON=python3.12 sh scripts/dev.sh`。

常用参数：

| 参数 | 作用 |
|---|---|
| `--executor` | 构建 release 执行器并自动设置 `EXECUTOR_ENABLED` / `EXECUTOR_COMMAND`（需要 Docker） |
| `--backend-port 8000` / `--frontend-port 5173` | 换端口（会同步设置 CORS 与前端 API 地址） |
| `--backend-only` / `--frontend-only` | 只启动一侧 |
| `--no-setup` | 不自动创建 venv / 安装依赖 |
| `--install` | 强制重装依赖 |
| `--python PATH` | 使用现成解释器，跳过 venv |

等价命令是 `python scripts/dev.py`。启动前会检查端口占用，避免健康检查误命中旧进程；
`--help` 可查看全部参数。

## 手动启动（分步）

后端：
```bash
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --port 8000
```

前端：
```bash
cd frontend
npm ci
npm run dev
```

访问 http://localhost:5173，API 文档 http://localhost:8000/docs。

默认 Mock Provider，不需要模型密钥。配置 backend/.env 的 MODEL_PROVIDER、MODEL_BASE_URL、MODEL_API_KEY 可切换到 OpenAI-compatible API；
MODEL_NAME 是创建 Agent 时未显式指定模型所使用的默认模型——平台超管也可以在
「组织 → 模型目录」页直接设置它（优先级高于 MODEL_NAME，见
[docs/features/models/model-discovery.md](docs/features/models/model-discovery.md)）。

**多上游**（AI 网关）：配置 `MODEL_PROVIDERS`（上游清单）与 `MODEL_ROUTES`（路由规则）后，
`Agent.model` 里的逻辑模型 id 会按规则落到具体上游；上游挂了会自动重试、走 fallback、熔断，
并按 key / 租户预留 token 额度。**不配这两项时行为与单上游完全一致**。详见
[docs/features/models/ai-gateway.md](docs/features/models/ai-gateway.md)。

## 认证与权限

**认证默认开启。** 首次启动时，如果没有配置 `BOOTSTRAP_ADMIN_API_KEY`，系统会自动生成一个
管理员密钥并**只在日志里打印一次**：

```json
{"level":"WARNING","logger":"app.main","message":"已生成初始 admin API Key（仅显示这一次，请立即保存）",
 "api_key":"oak_ppvK-CZsptOgJdQuiGs1KGlThQkXbRGtUTnmaLowHz0"}
```

把它填到 `backend/.env` 的 `BOOTSTRAP_ADMIN_API_KEY`，用于 curl / CI / 运维脚本；网页登录用账号密码或 OIDC 单点登录，都不需要 API Key（见下文）。之后所有 API 请求都要带凭据：

```bash
curl -H "Authorization: Bearer $API_KEY" localhost:8000/api/v1/agents
# 或：-H "X-API-Key: $API_KEY"
```

角色与权限（矩阵写死在代码里，不通过 API 修改）：

| 角色 | 权限 |
|---|---|
| `viewer` | 只读：Agent / 会话 / 消息 / 工具 / 审计 |
| `developer` | 只读 + 创建 Agent、发消息、调用**已被放行**的工具 |
| `admin` | 全部，含注册工具、维护策略、管理密钥 |

- `/health`、`/docs`、`/openapi.json` 不需要认证。
- 密钥只存 SHA-256 摘要，明文仅在创建响应里出现一次。
- 系统不允许停用最后一个可用的 admin 密钥，避免把自己锁在门外。
- `AUTH_ENABLED=false` 等价于匿名管理员，仅供本地调试，绝不要带进部署。

```bash
# 创建一把只读密钥
curl -X POST localhost:8000/api/v1/api-keys \
  -H "Authorization: Bearer $API_KEY" -H 'Content-Type: application/json' \
  -d '{"name":"ci-viewer","role":"viewer"}'
```

## Docker Compose 启动

```bash
cp backend/.env.example backend/.env   # 可选：只有接真实模型时才需要
docker compose up --build
```

- 前端 http://localhost:5173，后端 http://localhost:8000/docs。
- `backend/.env` 在 compose 中是**可选**的（`required: false`）。缺失时后端使用代码内默认值，以 Mock Provider 正常启动。
- SQLite 数据落在命名卷 `agent-data` 的 `/app/data/agent_platform.db`，重建容器不丢数据。
  compose 的 `DATABASE_URL` 默认就是这条 SQLite 路径，但可以用同名环境变量覆盖：
  ```bash
  # MySQL 8.0（--profile mysql 才会拉起 mysql 服务）
  DATABASE_URL="mysql+pymysql://agent:agent@mysql:3306/agent_platform" \
    docker compose --profile mysql up --build
  ```

## 数据库迁移

Schema 由 Alembic 唯一负责，应用启动时会自动 `upgrade head`（空库即建表）。

```bash
cd backend
alembic upgrade head                                  # 手动升级
alembic revision --autogenerate -m "add something"    # 改完模型后生成迁移
alembic downgrade -1                                  # 回滚一步
```

数据库 URL 来自 `app.core.config.settings`（即 .env / 环境变量），`alembic.ini` 里不再重复配置，
避免两处配置漂移。`tests/platform/test_migrations.py` 会校验「迁移后的结构」与「ORM 模型」完全一致。

## 测试与构建

```bash
cd backend && pip install -r requirements-dev.txt && pytest    # 测试
cd backend && ruff check .                                     # 静态检查
cd frontend && npm run build                                   # tsc -b && vite build
cargo build --manifest-path rust-executor/Cargo.toml
```

CI（`.github/workflows/ci.yml`）会跑：Ruff、pytest、前端 `vitest` 单测与构建、Rust 构建、
`docker compose config`，以及一套真实浏览器的 e2e 冒烟（mock 后端 + 静态产物 + Playwright）。

## 错误与分页契约

- 列表接口统一返回 `{ items, total, limit, offset }`，`limit` 默认 50、上限 200。
- 错误统一返回 `{ "error": { code, message, request_id, details } }`，`code` 稳定可分支。
- 每个响应都带 `X-Request-ID`；发消息的响应额外返回 `run_id`。

详见 [docs/api-contract.md](docs/api-contract.md)。

## 可观测性

日志为单行 JSON，默认包含 `request_id`；Agent 运行期间额外带 `run_id`：

```json
{"ts":"...","level":"INFO","logger":"app.api.middleware","message":"request",
 "request_id":"req_...","method":"POST","path":"/api/v1/conversations/.../messages",
 "status":200,"duration_ms":15.98}
```

## 上下文窗口

`CONTEXT_MAX_CHARS`（默认 24000）限制单次请求的上下文预算。

**历史装不下时会先摘要，而不是直接丢弃。** 触发条件：历史长度超过预算的
`CONTEXT_SUMMARY_TRIGGER_RATIO`（默认 0.8），且尚未被摘要覆盖的消息达到
`CONTEXT_SUMMARY_KEEP_MESSAGES`（默认 6）条。摘要写回会话（`summary` +
`summary_message_count`），下一轮只压缩新增部分，不会重复调用模型。最近 6 条消息
始终原样保留；摘要失败则退回"整条丢弃"，不影响对话本身。

摘要之后的兜底仍按原逻辑：从最旧的消息开始丢弃，最新的用户输入始终保留
（过长则截断尾部），并在日志中记录 `context trimmed to budget` 事件。

## 工具治理（V0.2）

工具调用固定走五步，任一步不通过都不会进入下一步：

```text
Tool Registry → JSON Schema → Policy Engine → Audit → Execution
```

**默认拒绝。** 注册一个工具不会让它可用，必须显式添加 allow 规则：

```bash
AUTH='-H "Authorization: Bearer $API_KEY"'

# 1. 注册工具（内建实现只有 echo / current_time）
curl -X POST localhost:8000/api/v1/tools -H "Authorization: Bearer $API_KEY" \
  -H 'Content-Type: application/json' -d '{
  "name": "echo",
  "description": "回显文本",
  "input_schema": {"type":"object","properties":{"text":{"type":"string"}},
                   "required":["text"],"additionalProperties":false},
  "permissions": ["read:text"]
}'

# 2. 此时调用会被拒绝（deny-by-default）
curl -X POST localhost:8000/api/v1/agents/<AGENT_ID>/tools/echo/invoke \
  -H "Authorization: Bearer $API_KEY" \
  -H 'Content-Type: application/json' -d '{"arguments":{"text":"hi"}}'
# => {"status":"denied","error_code":"policy_denied", ...}

# 3. 显式放行后再调用
curl -X POST localhost:8000/api/v1/policy-rules -H "Authorization: Bearer $API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"agent_id":"<AGENT_ID>","tool_name":"echo","effect":"allow"}'
# => {"status":"succeeded","result":{"text":"hi"}, ...}
```

注意：注册工具与写策略需要 `admin`；`developer` 只能调用已被放行的工具。

要点：

- 策略裁决：priority 大者优先 → agent 专属优先于全局 → 同层 deny 优先于 allow。
- **注册 ≠ 有执行能力**：内建白名单（`echo`、`current_time`）可直接执行；
  `executor` 需要 Docker 与执行器（默认关闭），`mcp` 需要运维声明服务器，
  `plugin` 需要运维把插件放进插件目录。
- 每次调用都落 `ToolInvocation` 与 `AuditLog`（审计只记参数键名，不记参数值）。
- 模型只能提出调用请求：Agent Loop 里只会把**已放行**的工具告诉模型，
  被拒绝的结果会连同原因回灌给模型，最多 `MAX_TOOL_ITERATIONS`（默认 24）轮。

接口与状态码见 [docs/api-contract.md](docs/api-contract.md)。

## 插件（本地插件目录）

工具的实现不必写死在代码里。插件是**服务端插件目录**下的一个子目录，
每个子目录放一份 `plugin.json` 清单和它的实现：

```text
backend/plugins/
  word_count/
    plugin.json
    main.py
```

清单声明工具名、描述、JSON Schema 与权限；平台**自动发现**目录里的插件，
管理员在「工具」面板点「装上」把它注册进当前租户。

```bash
# 列出已发现的插件（installed 表示本租户是否已注册）
curl -H "Authorization: Bearer $API_KEY" localhost:8000/api/v1/tools/plugins

# 注册进当前租户
curl -X POST -H "Authorization: Bearer $API_KEY" \
  localhost:8000/api/v1/tools/plugins/word_count/register
```

调用协议很简单：stdin 收一行 JSON，stdout 回一行 JSON。

```json
// 写入插件 stdin
{"arguments": {"text": "你好"}}
```

```json
// 插件 stdout
{"ok": true, "result": {"chars": 2, "lines": 1, "words": 1}}
```

要点：

- **插件目录只能由运维放东西，平台没有"上传插件"的接口。** 这和 MCP 是同一条线：
  一条 `command` 就是一次任意进程启动，能通过 API 写入命令行就等于把任意代码执行
  交出去。数据库里只存插件名（`config={"plugin": "word_count"}`）。
- **插件不享受任何治理豁免**：注册后仍是普通工具，照旧走
  `Schema → 策略（默认拒绝）→ 审计 → 执行`。
- 插件以**子进程**运行，隔离级别是进程隔离（不是容器隔离）；崩溃不影响主进程，
  但仍以宿主用户身份运行。需要更强隔离用 `executor`。
- 插件进程**拿不到主进程的环境变量**，因此碰不到数据库连接串与模型密钥。
- 插件发现是**每次现扫目录**，改了插件文件下一次调用就生效；
  但已注册的工具不会自动更新，改了清单要重新注册。

完整说明见 [docs/features/tools/plugin-protocol.md](docs/features/tools/plugin-protocol.md)。

## 运行记录与事件流

每次发消息都会创建一条 `Run`（主键就是返回给客户端的 `run_id`），并追加事件：

```text
run.started → model.request → model.response → [tool.result …] → run.completed
```

```bash
curl -H "Authorization: Bearer $API_KEY" localhost:8000/api/v1/runs
curl -H "Authorization: Bearer $API_KEY" localhost:8000/api/v1/runs/<RUN_ID>
curl -H "Authorization: Bearer $API_KEY" localhost:8000/api/v1/runs/<RUN_ID>/events
```

Run 上记录了 `iterations`、`tool_calls`、`prompt_chars`、`answer_chars`、`status` 与错误码；
失败运行同样落库（`status=failed` + `run.failed` 事件），不会被静默丢弃。

## 流式输出（SSE）

```bash
curl -N -X POST localhost:8000/api/v1/conversations/<ID>/messages/stream \
  -H "Authorization: Bearer $API_KEY" -H 'Content-Type: application/json' \
  -d '{"content":"你好"}'
```

事件序列：

```text
run.started → delta(delta…) → [tool.call → tool.result …] → completed
                                          ↘ error（建流之后出错）
```

- `delta` 是增量文本；`completed` 带上落库后的 `user_message` / `assistant_message`。
- 鉴权、配额、会话存在性都在**建流之前**校验，失败仍是正常 HTTP 错误码；
  开始推送后只能通过 `error` 事件报告。
- 前端用 `fetch` + `ReadableStream` 解析（`EventSource` 只支持 GET 且带不了 Authorization 头）。
- 服务端使用纯 ASGI 中间件：`BaseHTTPMiddleware` 对 `StreamingResponse` 是已知坑，
  我们直接绕开它。

### 断线续传

**客户端断开不会杀死运行**：运行跑在独立任务里，断开只是退订；它会继续跑完并落库。

重连时用回放端点按游标续订：

```bash
curl -N -H "Authorization: Bearer $API_KEY" \
  "localhost:8000/api/v1/runs/<RUN_ID>/events/stream?after=0"
# 也支持标准头：-H "Last-Event-ID: 5"
```

- 每条事件都带 `id: <seq>`，回放从 `after` 之后开始；
- 运行仍在进行时会持续跟随，直到终态或 `RUN_STREAM_MAX_SECONDS`；
- 结束时发一条 `stream.end`（带 `status`），前端据此判断成败。

**能力边界**：增量文本（`delta`）不落库，所以重连能拿到完整生命周期事件与
**最终消息**，但拿不回断流前已经显示的那段文字。前端断流后会提示"正在恢复"，
并用回放到的 `completed` 事件替换临时草稿。

SQLite 下需要 WAL（已在连接时自动开启），否则运行任务写、回放端点读会互相阻塞。

## 评测与回归

数据集是 JSON，用例 = 一次「发消息 + 断言」，可在 CI 里跑：

```bash
cd backend
python -m app.evals --suite evals/baseline.json
python -m app.evals --suite evals/baseline.json --suite evals/tools.json --json report.json
```

```
[baseline] 3/3 通过，耗时 210ms
  PASS  简单问答  (118ms)
  PASS  中文回复不丢字  (40ms)
  PASS  回复完整落库  (39ms)
```

支持断言：`contains` / `not_contains` / `regex` / `run_status` / `min_tool_calls` /
`max_tool_calls` / `max_duration_ms`。用例里写 `mock_reply` 或 `mock_tool_call`
即使用确定性 provider，不依赖真实模型；不写则走配置里的模型（可用于评模型质量）。
退出码 0/1，可直接卡 CI。

## 限流与配额

| 限制 | 环境变量 | 默认 | 计数维度 |
|---|---|---|---|
| 请求频率 | `RATE_LIMIT_PER_MINUTE` | 120 | 每个 API Key 每分钟 |
| 运行次数 | `DAILY_RUN_QUOTA` | 200 | 每个 API Key 每 24 小时 |

超限返回 429，错误码分别是 `rate_limited` 与 `quota_exceeded`，并带 `Retry-After`。
设为 `0` 表示关闭。限流后端可选 `memory` 或 `redis`，见上文「数据库与限流后端」。

## 前端界面

单页应用，侧栏 23 个视图，按当前角色的权限自动禁用无权操作（服务端仍然会再次校验）：

- **工作区**：对话、搜索、知识库、技能、记忆、产物、代码仓库。
- **管理**：Agent Studio、Agent 管理、工具、运行、定时、审批、编排、用量、组织、凭据、
  团队、内容审核、API 密钥、平台管理、设置。

技术栈（全部开源）：

| 层 | 选型 | 说明 |
|---|---|---|
| 视图 | React 19 + TypeScript | 函数组件 + hooks |
| 组件库 | [Base UI](https://base-ui.com/) + 自研 `shared/ui/kit` | 表格、表单、Switch、Select、Upload、Drawer 等统一视觉与交互 |
| 路由 | [react-router-dom 7](https://reactrouter.com/) | `BrowserRouter`，URL 即视图（`/chat`、`/skills`…） |
| 状态 | [Zustand 5](https://zustand.docs.pmnd.rs/) | `auth` / `workspace` / `chat` / `ui` 四个 store |
| 构建 | Vite 8（Rolldown） | 页面路由级 `lazy()`，自研组件层随主包加载 |

设计与实现要点：

- **URL 即状态**：搜索跳转用 `?focus=` / `?base=&doc=&q=` 传焦点，刷新和收藏都能复现；
  `/skills` 这类深链由 Vite（开发）和 `frontend/nginx.conf` 的 `try_files`（生产）回落到 `index.html`。
- **单一身份来源**：`useAuth` 持有 API Key 与 `me`；任何 401 都经 `useUi.handle` → `auth.expire`
  回到 `/login`，不会在各个面板里各写一遍。
- **路由守卫**：未登录访问受保护路由会跳登录页；登录后按原路径继续。
- **主题**：`style.css` 的 `data-theme` 令牌同时驱动自研组件层与手写样式，
  明暗模式共用一套颜色。
- **组件层**：`shared/ui/kit` 基于 Base UI 与原生元素实现，`main.tsx` 用它提供全局 Toast。
- **窄屏（≤1024px）**：侧栏收进自研 `Drawer`，顶栏保留汉堡按钮；聊天双栏变单栏，
  表格改为横向滚动，不撑破布局。
- **首屏**：登录页与各路由都是 `lazy()` 分包，业务首屏只有几 kB。

界面截图（由 `frontend/e2e/smoke.py` 在 headless 浏览器里实际跑出来后截取）：

| 对话 | 工具与策略 |
|---|---|
| ![对话](docs/screenshots/chat.png) | ![工具](docs/screenshots/tools.png) |

| 知识库 | 用量 |
|---|---|
| ![知识库](docs/screenshots/knowledge.png) | ![用量](docs/screenshots/usage.png) |

| 组织与成员 | 手机宽度（420px） |
|---|---|
| ![组织](docs/screenshots/organization.png) | ![移动端](docs/screenshots/mobile.png) |

### 浏览器冒烟测试

`frontend/e2e/smoke.py` 用 Playwright 驱动真实浏览器，覆盖准入、新建 Agent/会话、
流式发消息、各视图切换、窄屏布局与错误提示。用法见
[frontend/e2e/README.md](frontend/e2e/README.md)。


## MCP 工具（V0.2）

MCP 服务器**只能由运维通过环境变量声明**，API 无法注册：

```bash
MCP_SERVERS='{"echo": {"command": "python", "args": ["path/to/server.py"]}}'
```

声明的服务器可以被同步进工具注册表：

```bash
curl -X POST localhost:8000/api/v1/mcp/servers/echo/sync -H "Authorization: Bearer $API_KEY"
# => {"server":"echo","registered":[{...}],"skipped":["broken_schema: ..."]}
```

同步进来的工具形如 `echo.echo`（`服务器名.远程工具名`），`execution_type=mcp`，
`config={"server":"echo","tool":"echo"}`。它们**仍然完整走治理链**：

```text
Tool Registry → JSON Schema → Policy → Audit → 执行（通过 stdio 调用 MCP 服务器）
```

所以 MCP 工具默认也是拒绝的，必须显式加 allow 规则。

### 为什么命令行只能放环境变量

MCP 本质是「借壳执行」：一条 `command` 就是一次任意进程启动。如果允许通过
`POST /tools` 写入 command，那么拿到 `write:tools` 的管理员就等于拿到任意代码执行。
所以数据库里只保存**服务器名**，真正的启动参数留在运维手里。

### 两个实现细节

- **连接池**：按服务器复用 MCP 子进程，避免每次调用都付一次启动 + 握手。
  同一服务器上的调用**串行化**（stdio JSON-RPC 是有状态单通道，并发会串响应）；
  连接空闲 `MCP_IDLE_SECONDS`（默认 60）后回收，进程死亡或协议出错立即丢弃重建，
  应用退出时统一清理。
- MCP stdio 规定 UTF-8。Windows 上 Python 子进程默认 cp936，会让中文内容变成
  乱码字节导致解析失败——客户端会给出「非 UTF-8 数据」的明确错误。

## 技能（Skill）

Skill 是**可复用的指令包**，一个技能可以挂到多个 Agent 上：

```bash
# 1. 建技能（需要 admin）
curl -X POST localhost:8000/api/v1/skills -H "Authorization: Bearer $API_KEY" \
  -H 'Content-Type: application/json' -d '{
  "name": "polite",
  "description": "礼貌应答",
  "instructions": "回答时先打招呼，并在结尾询问是否还需要帮助。"
}'

# 2. 挂到 Agent 上（引用名称，创建/更新时校验必须存在）
curl -X PATCH localhost:8000/api/v1/agents/<AGENT_ID> \
  -H "Authorization: Bearer $API_KEY" -H 'Content-Type: application/json' \
  -d '{"skill_names": ["polite"]}'
```

运行时技能内容会被拼进 system prompt：

```text
<原始 system_prompt>

## Skill: polite
回答时先打招呼，并在结尾询问是否还需要帮助。
```

要点：

- 技能内容计入 `SKILL_MAX_CHARS`（默认 8000），超预算截断并留标记，
  不会把上下文预算吃光。
- **缺失或停用的技能会被跳过而不是报错**——技能改动不会让历史 Agent 直接不可用；
  实际生效的技能列表记录在 `run.started` 事件里，可回溯。
- 只有 admin 能写技能（`write:skills`）；开发者可以引用已有技能。
- Agent 按**名称**引用技能而不是外键：代价是重命名会断引用，因此写入时校验存在性。

## 账号密码 / OIDC / JWT 认证

三种凭据并存：API Key（脚本与运维）、账号密码会话（网页）、OIDC JWT（企业 IdP）。
OIDC 三项配齐即启用：

```bash
OIDC_ISSUER=https://idp.example.com
OIDC_AUDIENCE=agent-platform
OIDC_JWKS_URL=https://idp.example.com/.well-known/jwks.json
```

之后请求可以直接带 IdP 签发的 access token：

```bash
curl -H "Authorization: Bearer $ACCESS_TOKEN" localhost:8000/api/v1/agents
```

### 前端登录

登录页提供两种方式，网页端没有 API Key 输入框（API Key 只留给脚本与运维自动化）：

> Web 构建调用同源 /api/v1：开发时 Vite 代理到 VITE_PROXY_TARGET（默认 http://127.0.0.1:8000），生产由 nginx 代理到 ackend:8000，浏览器侧不需要 CORS；只有直连绝对地址时才需要配置 CORS_ORIGINS。

**账号密码**（本地账号，不依赖外部 IdP）：

```bash
curl -X POST localhost:8000/api/v1/auth/password/login \
  -H 'Content-Type: application/json' -d '{"username":"admin","password":"..."}'
# => {"access_token":"sess_...","token_type":"bearer","expires_at":"..."}
```

- 默认会创建平台超管账号 **`admin` / `admin`**（`BOOTSTRAP_ADMIN_USERNAME` / `BOOTSTRAP_ADMIN_PASSWORD`）；
  生产环境务必改成强密码。账号已存在时启动只补平台超管标记，**不会覆盖已修改的密码**。
- 令牌形如 `sess_...`，只把 SHA-256 摘要存进 `password_sessions`；有效期
  `PASSWORD_SESSION_HOURS`（默认 12 小时），`POST /api/v1/auth/password/logout` 立即吊销。
- 密码用 scrypt 慢哈希；用户不存在时也跑一次同样的校验，避免响应时间泄露账号是否存在。
- 给用户建账号/改密码：`POST /api/v1/users`（可带 `password`）与
  `POST /api/v1/users/{user_id}/password`，都需要 `write:members`。目前**没有**自助找回密码，
  只能由管理员重置。

**OIDC 单点登录**（可选，在 `frontend/.env` 配齐后登录页才显示该按钮），走
Authorization Code + PKCE：

- 在 `frontend/.env` 配 `VITE_OIDC_ISSUER`、`VITE_OIDC_CLIENT_ID`、`VITE_OIDC_SCOPE`；
  需要指定受众时再加 `VITE_OIDC_AUDIENCE`，示例见 `frontend/.env.example`。
- 在 IdP 里登记回调地址 `<前端站点>/auth/callback`。
- 后端仍用 `OIDC_ISSUER` / `OIDC_AUDIENCE` / `OIDC_JWKS_URL` 校验前端拿到的 access token。
- token 存在 `sessionStorage`，关闭标签页即失效；收到 401 会清除并回到登录页。

- **三种凭据并存**：`sess_` 前缀查密码会话表，带两个点的按 JWT 校验，其余按 API Key 查库
  （我们的 Key 形如 `oak_xxx`，不含点，三者不会混淆）。
- 只信任 IdP 的 JWKS，本地不存公钥；JWKS 有 TTL 缓存，遇到未知 `kid`
  会**强制刷新一次**再判定失败——IdP 轮换密钥不需要重启服务。
- 校验 `signature`、`iss`、`aud`、`exp`、`nbf`，`sub/exp/iss/aud` 为必需字段。
- 角色来自 `OIDC_ROLE_CLAIM`（默认 `role`），只接受 `admin`/`developer`/`viewer`；
  取不到或不认识的值**降级为** `OIDC_DEFAULT_ROLE`（默认 `viewer`），
  避免 IdP 加了个新角色就把所有人挡在门外。
- `GET /api/v1/me` 会返回 `auth_method`（`api_key` / `oidc` / `password` / `none`），便于排查。

> 租户归属：OIDC 用户取 `OIDC_TENANT_CLAIM`（默认 `tenant`）claim，密码账号取所属租户，
> API Key 取密钥自身的租户。数据层强制隔离、跨租户一律 404，见下文「多租户隔离」。

## 组织与成员

租户（组织）现在是**有生命周期、有成员**的实体，而不再只是一个字符串：

```bash
# 1. 开通租户（admin）
curl -X POST localhost:8000/api/v1/tenants -H "Authorization: Bearer $API_KEY" \
  -H 'Content-Type: application/json' -d '{"id":"acme","name":"Acme Inc"}'

# 2. 为该租户签发第一把密钥（admin）
curl -X POST localhost:8000/api/v1/api-keys -H "Authorization: Bearer $API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"name":"acme-admin","role":"admin","tenant_id":"acme"}'

# 3. 把 OIDC 用户加进租户并指定角色
curl -X POST localhost:8000/api/v1/memberships -H "Authorization: Bearer $API_KEY" \
  -H 'Content-Type: application/json' -d '{"subject":"oidc:user-1","role":"developer"}'
```

### 成员关系会覆盖 IdP 的角色

OIDC 用户的角色来自 token 的 claim，但**如果他是某个租户的成员，则以成员关系为准**：

```text
token.role = admin   +   membership.role = viewer   →   实际权限 = viewer
```

这样平台可以在不改 IdP 的前提下按租户调整授权。不设成员时沿用 claim 角色；
把 `OIDC_REQUIRE_MEMBERSHIP=true` 打开后，**没有成员的 OIDC 用户会被直接拒绝**（403），
适合"必须显式邀请才能进入"的场景。

### 其它行为

- `GET /tenants/current` 返回当前租户；`GET/POST/PATCH/DELETE /memberships` 管理成员，
  全部只在**自己所在租户**内生效。
- 为不存在的租户发密钥会返回 404——必须先开通租户。
- 租户被停用（`status=disabled`）后，该租户的所有请求立即 403。
- 已知取舍：**任何 admin 都能开通新租户**（没有平台级超管角色）。
  自托管场景可接受，但在多组织托管场景需要额外限制。

## 多租户隔离

所有业务表都带 `tenant_id`，请求的租户由凭据决定：

| 凭据 | 租户来源 |
|---|---|
| API Key | 密钥自身的 `tenant_id` |
| OIDC / JWT | `OIDC_TENANT_CLAIM`（默认 `tenant`）claim，取不到则 `default` |
| 认证关闭（本地） | `default` |

**隔离不是靠每条查询自觉加 `where`**，而是在数据访问层统一施加：

```python
# app/db/tenancy.py
with_loader_criteria(Base, _criteria, include_aliases=True)
```

这个 ORM 事件会被注入到所有 SELECT，实测覆盖 `select()`、`Session.get()`、
`count()` 以及带显式 where 的查询。因此跨租户访问**统一表现为 404**，
不会泄露「这个 id 是否存在」。

确实需要跨租户读的地方必须显式声明，让绕过在代码里可见：

```python
select(ApiKey).execution_options(include_all_tenants=True)  # 仅认证时按哈希查密钥
```

### 开一个新租户

admin 可以为指定租户签发密钥：

```bash
curl -X POST localhost:8000/api/v1/api-keys -H "Authorization: Bearer $API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"name":"acme-admin","role":"admin","tenant_id":"acme"}'
```

之后用这把密钥创建的资源都落在 `acme` 租户下，对其他租户不可见。

### 已知取舍

- 工具与技能的名称是**租户内唯一**（`(tenant_id, name)`），因此不同租户可以各自
  拥有 `echo`。
- API Key 的名称仍是**全局唯一**（它是人类标签，改动涉及不可回滚的约束重建），
  跨租户重名会返回 409。
- 没有组织/成员的管理动作，也没有**平台超管的管理动作**（建租户、改配置）；
  跨租户的用量与金额视图只对平台超管开放（见「计费与成本」）。

## 可观测性（OpenTelemetry）

默认关闭，埋点代码始终存在——没有 provider 时 OTel API 就是 no-op，成本接近于零。
需要时配三项即可：

```bash
OTEL_ENABLED=true
OTEL_SERVICE_NAME=agent-platform
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318   # Collector / Jaeger 的 OTLP/HTTP
OTEL_SAMPLE_RATIO=1.0                                # 0..1，生产建议调低
```

### 链路

```text
http.server
└─ agent.run            (tenant.id, agent.id, run.id, model, run.status)
   ├─ model.request     (iteration, reply.text_chars, reply.tool_calls)
   ├─ tool.call         (tool.name, tool.status, tool.allowed)
   │  └─ mcp.call       (mcp.server, mcp.tool, mcp.is_error)
   └─ model.request
```

`run_id` / `request_id` 都在 span 属性里，能和持久化的 `Run` / `RunEvent` 对上。
流式与非流式走同一套埋点（`agent.stream=true` 区分）。

### 指标

只有三个，刻意保持低基数（**不把工具名放进指标属性**，否则会随租户增长）：

- `agent.runs`（按 `status`）
- `agent.run.duration_ms`（按 `status`）
- `tool.invocations`（按 `status`）

### 日志关联

有活动 span 时，JSON 日志里会自动带上 `trace_id` / `span_id`，可以直接从日志跳到链路：

```json
{"level":"INFO","logger":"app.services.agents.agent_runtime","message":"agent run started",
 "request_id":"req_...","run_id":"run_...","trace_id":"4bf92f3577b34da6a3ce929d0e0e4736"}
```

### 本地验证

不需要部署 Jaeger：测试用 `InMemorySpanExporter` / `InMemoryMetricReader` 断言整棵
span 树、父子关系、属性与指标（`tests/operations/test_telemetry.py`）。
真实导出（Collector / Jaeger）需要你启动一个 OTLP 后端——本机 Docker 未启动，未实测。

## 审计防篡改

审计日志是**只追加**的，并且每条记录都链进按租户的哈希链：

```text
entry_hash = sha256(prev_hash + canonical(entry))
canonical   = 固定字段 + 固定顺序的 JSON
```

```bash
curl -H "Authorization: Bearer $API_KEY" localhost:8000/api/v1/audit-logs/verify
# => {"valid":true,"checked":12,"legacy":0,"broken_at":null,"reason":null}
```

被改动时会指出首个断裂点：

```json
{"valid":false,"checked":1,"broken_at":2,"reason":"entry_hash 不匹配（内容被修改）"}
```

能被发现的改动：

| 行为 | 检测方式 |
|---|---|
| 改某条记录的内容 | `entry_hash` 不匹配 |
| 删除中间某条 | `seq` 不连续 + `prev_hash` 断链 |
| 插入伪造记录 | `seq` 不连续 |
| 通过 ORM 更新/删除 | 直接抛出 `RuntimeError`（只追加保护） |

### 边界：这是「防篡改」不是「防重写」

- **未锚定时删除尾部记录检测不到**——剩下的链本身仍然自洽。
- 拥有数据库完整写权限的人可以重算整条链，让它重新自洽。

外部锚定已实现：`AUDIT_ANCHOR_ENABLED=true` 时定期把链头 `(seq, entry_hash)`
写入 `audit_anchors`，并可选追加到文件（`AUDIT_ANCHOR_BACKEND=file`）或外部
透明日志（`http`）。校验端点会额外检查「当前最大 seq 是否小于已锚定 seq」，
从而发现锚点之后的尾部删除。要真正不可变，仍需把文件指到 WORM/对象锁介质。
见 [docs/features/governance/audit-anchoring.md](docs/features/governance/audit-anchoring.md)。

## 计费与成本（V0.4）

用量报表除了 token，还能给出**金额与覆盖率**。价格不进代码，由运维注入：

```bash
# backend/.env
MODEL_PRICES='{"gpt-4o": {"input": 2.5, "output": 10.0}, "gpt-4o-mini": {"input": 0.15, "output": 0.6}}'
MODEL_PRICE_CURRENCY=USD
```

- 单位是「每 100 万 token 的价格」；`default` 可作为兜底，也可以不配（未列出的模型不算钱）。
- 金额在库里以**整数微单位**（1e-6 币种单位）保存；每次运行写一条 `run_costs` 快照，
  含当时的单价——调价不会改历史账。
- 报表同时给 `cost_coverage`：**覆盖率不到 100% 时金额是下限**，不是全部花费。
- `GET /api/v1/usage/platform` 是唯一跨租户视图，只对 `is_platform_admin` 的 admin 开放；
  该标记不能通过 API 授予（首个 bootstrap admin 自动获得，其余需运维改库）。
- XLSX 导出同步包含 `输入 token` / `输出 token` / `金额` / `计费覆盖率` 四列。

完整口径与边界见 [docs/features/operations/cost-accounting.md](docs/features/operations/cost-accounting.md)。

## Agent 发布、灰度与 Secret（V0.4）

**版本是存档，发布是承诺。** 发布之后，线上跑的是发布快照，而不是 `agents` 表当前值：

```bash
# 存一版 → 发布为稳定版 → 再发一个 10% 的灰度 → 转正
curl -X POST .../agents/$ID/versions -d '{"label":"上线前"}'
curl -X POST .../agents/$ID/releases -d '{"version_id":"<vid>","channel":"stable"}'
curl -X POST .../agents/$ID/releases -d '{"version_id":"<vid2>","channel":"canary","traffic_percent":10}'
curl -X POST .../agents/$ID/releases/<canary_id>/promote
```

- 分流按 **conversation_id 的稳定哈希**：同一会话永远落在同一条发布上；
- 首次发布必须是 stable；canary 上限 99%（100% 请用 promote）；
- `runs.release_id` 记录每次运行实际用了哪条发布；
- 全部动作写审计。

**Secret 只写不读。** 写进去的凭据不落明文、不可回读：

```bash
# 生成密钥，写进 backend/.env
python -c "import base64,os; print(base64.b64encode(os.urandom(32)).decode())"
SECRETS_KEY=<输出>

curl -X POST .../secrets -d '{"name":"GITHUB_TOKEN","value":"ghp_xxx"}'
curl -X PATCH .../agents/$ID -d '{"secret_names":["GITHUB_TOKEN"]}'
```

工具参数里写 `{{secret:GITHUB_TOKEN}}`：执行前一刻替换成明文，
**落库的是模板**（invocation / 审批 / 审计都不会出现明文）。
未配置 `SECRETS_KEY` 时写入返回 503，不会降级成明文存储。

详见 [agent-releases.md](docs/features/agents/agent-releases.md) 与 [secrets.md](docs/features/governance/secrets.md)。

## Python SDK 与 CLI（V0.4）

零依赖（只用标准库）的客户端与命令行：

```bash
pip install -e sdk/python

export AGENT_PLATFORM_URL=http://localhost:8000/api/v1
export AGENT_PLATFORM_API_KEY=oak_xxx

agent-platform agents list
agent-platform chat send --agent <id> --message "你好"
agent-platform usage overview --days 7
agent-platform secrets put GITHUB_TOKEN   # 值从 stdin 读，不进 shell 历史
```

```python
from agent_platform import Client

client = Client("http://localhost:8000/api/v1", "oak_xxx")
client.list_agents()
```

错误映射成 `ApiError(status, message, code, request_id, details)`；
传输层可注入，测试不需要网络。详见 [docs/features/integrations/sdk-cli.md](docs/features/integrations/sdk-cli.md)。

## 多 Agent 协作（团队，V0.4）

一个团队 = 一个协调者 Agent + 1..8 个成员 Agent。团队不改 Agent 配置，只记录
「谁协调、谁参与、各自擅长什么」：

```bash
curl -X POST .../teams -d '{
  "name":"交付团队","supervisor_agent_id":"<supervisor>",
  "members":[{"agent_id":"<writer>","role":"写作"},{"agent_id":"<reviewer>","role":"审稿"}]
}'

curl -X POST .../teams/<team_id>/runs -d '{"message":"写一篇关于灰度发布的短文"}'
```

- 运行时把成员清单拼进协调者的系统提示词；
- 协调者用 `spawn_subagent` 派活，**网关只允许派给团队成员**（403 `policy_denied`）；
- 每次派发是一次完整子运行（自己的会话与 Run 记录），团队只是加了约束与说明；
- 前端「团队」页可建团队、发起协作并看协调者回复。

前提：`spawn_subagent` 工具要注册并给协调者放行（平台是 deny-by-default）。
详见 [docs/features/agents/team-collaboration.md](docs/features/agents/team-collaboration.md)。

## 持久化工作流（V0.4）

把「运行一次 Agent」拆成可续跑的步骤（`prepare → respond → finish`），每步提交到
`workflow_executions`。进程挂了，`POST /workflows/{id}/resume` 从断点继续，
而不是从头再来。

```bash
# 异步启动（202），然后轮询
curl -X POST .../workflows/agent-runs -d '{"conversation_id":"<id>","content":"你好"}'
curl .../workflows/<execution_id>
```

- **幂等**：执行创建时固定 `run_id`；`respond` 发现该 Run 已成功就取回回复，
  不再调模型；Run 存在但没成功 → `workflow_interrupted`，**不自动重跑**（可能已有副作用）。
- **两个后端**：默认 `inprocess`（零依赖）；`WORKFLOW_BACKEND=temporal` 时把每步交给
  Temporal Activity（需要 `pip install temporalio` + 一个 Temporal 服务）。
- Temporal 未装或连不上时不会拖垮应用：失败原因写回执行记录
  （`backend_unavailable`），调用方可查。

完整设计、边界与"未在真实 Temporal 上验证"的说明见
[docs/features/workflows/durable-workflows.md](docs/features/workflows/durable-workflows.md)。

## 数据库与限流后端

### SQLite → PostgreSQL / MySQL

`DATABASE_URL` 换成 PG 或 MySQL 即可，schema 由同一套 Alembic 迁移负责：

```bash
# PostgreSQL
DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/agent_platform
# MySQL 8.0.13+（驱动是纯 Python 的 PyMySQL；库和表必须是 utf8mb4，MySQL 8 默认即是）
DATABASE_URL=mysql+pymysql://user:password@localhost:3306/agent_platform
alembic upgrade head
```

驱动的方言差异（`TIMESTAMP WITH TIME ZONE`、索引语法等）由 Alembic 处理；
`render_as_batch` 只对 SQLite 开启。`tests/platform/test_postgres_dialect.py` 与
`tests/platform/test_mysql_dialect.py` 会用离线模式（`alembic upgrade head --sql`）
校验迁移能为对应方言渲染出合法 SQL——不需要真实实例。

MySQL 的几条服务端限制已经在 schema 里处理掉，换库时不用逐条改：

- **TEXT / JSON 列的默认值**必须写成括号表达式（`DEFAULT ('[]')`），字面量会报
  `1101 BLOB, TEXT, GEOMETRY or JSON column ... can't have a default value`。
  模型与迁移统一用 `server_default=text("('[]')")`；这也是为什么最低要求是
  **MySQL 8.0.13+**（5.7 完全不支持 JSON 默认值）。
- `key` / `match` 是 MySQL 保留字：ORM 由 SQLAlchemy 自动引用，迁移里的裸 SQL
  按方言加引号。
- MySQL 没有 `randomblob()`，默认也不把 `||` 当字符串拼接（那是逻辑或）：
  用户/偏好回填按方言用 `UUID()` + `CONCAT()`。
- MySQL 不能直接给 TEXT/JSON 建索引；当前 schema 没有这类索引。
- 连接层统一用 `READ COMMITTED`（默认的 REPEATABLE READ 会带来间隙锁和旧快照），
  并按 `pool_recycle=1800` 回收连接，避开服务端 `wait_timeout` 8 小时。

想用真实 MySQL 验证迁移与模型一致性（需要一个可写库）：

```bash
TEST_MYSQL_DSN=mysql+pymysql://root:root@127.0.0.1:3306/prism_test \
  pytest tests/platform/test_mysql_dialect.py
```

> 记忆库（`prism-memory`）与主库分开配置：`MEMORY_BACKEND` 支持 `sqlite` / `postgres`，
> 主库是 MySQL 时默认仍用「每租户一个 SQLite 文件」，不需要额外迁移。

### 限流后端

| `RATE_LIMIT_BACKEND` | 说明 |
|---|---|
| `memory`（默认） | 进程内滑动窗口，零依赖，单实例够用 |
| `redis` | ZSET 滑动窗口，多副本共享计数；需 `REDIS_URL` |

```bash
RATE_LIMIT_BACKEND=redis
REDIS_URL=redis://localhost:6379/0
```

两种后端语义一致（滑动窗口、429 + `Retry-After`）。Redis 实现用
`pipeline(transaction=True)` 把「清理过期 + 记账 + 计数 + 续期」做成原子操作，
不会在窗口边界出现双倍突发。测试用 `fakeredis` 覆盖，无需真实 Redis。

每日运行配额始终基于数据库中的 Run 记录统计，与限流后端无关。

## 依赖锁定

- 前端：`package.json` 使用精确版本，`package-lock.json` 已提交，CI/镜像用 `npm ci`。
- 后端：在 `backend/` 下安装 `requirements.txt` 可获得默认运行环境（核心、OCR 和浏览器）。只部署核心服务时可安装 `requirements-core.txt`。需要扫描件 OCR、浏览器工具或 ONNX 嵌入时，分别追加 `requirements-ocr.txt`、`requirements-browser.txt` 或 `requirements-onnx.txt`。`requirements-dev.txt` 在默认运行环境上增加测试与 lint 依赖。
- 升级依赖请显式改版本并同时更新锁文件，不要用 `latest`。

## 隔离执行器（V0.3 竖切面）

`execution_type=executor` 的工具现在会真正进入 **Docker 容器**执行。链路：

```text
Tool Registry → JSON Schema → Policy → Audit → Rust Executor → Docker
                                                      └─ /workspace/output → 产物
```

### 构建与启用

```bash
cargo build --release --manifest-path rust-executor/Cargo.toml
export EXECUTOR_ENABLED=true
export EXECUTOR_COMMAND="$PWD/rust-executor/target/release/agent-executor"
# 可选：EXECUTOR_IMAGE=python:3.12-slim
```

宿主机必须能访问 Docker daemon。`agent-executor --check` 可以在不执行任何东西的
前提下检查 Docker 是否就绪，并打印默认镜像与容器用户。

> 不要把 `/var/run/docker.sock` 挂进业务容器再运行执行器：那会让执行器所在容器
> 获得宿主机 root 等价能力。执行器应运行在受控宿主机或专用 runner 上。

### 注册与调用

```bash
# 1. 注册（命令只能来自调用参数，config 里不允许写死命令）
curl -X POST localhost:8000/api/v1/tools -H "Authorization: Bearer $API_KEY" \
  -H 'Content-Type: application/json' -d '{
  "name": "run_python",
  "description": "执行一段 Python 代码",
  "execution_type": "executor",
  "config": {"runtime": "python", "image": "python:3.12-slim"},
  "input_schema": {"type":"object","properties":{"command":{"type":"string"}},
                   "required":["command"],"additionalProperties":false}
}'

# 2. 默认拒绝，仍需显式放行
curl -X POST localhost:8000/api/v1/policy-rules -H "Authorization: Bearer $API_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"agent_id":"<AGENT_ID>","tool_name":"run_python","effect":"allow"}'

# 3. 调用
curl -X POST localhost:8000/api/v1/agents/<AGENT_ID>/tools/run_python/invoke \
  -H "Authorization: Bearer $API_KEY" -H 'Content-Type: application/json' \
  -d '{"arguments":{"command":"print(1+1)"}}'
```

成功时 `result`：

```json
{"exit_code": 0, "stdout": "2\n", "stderr": "", "stdout_truncated": false,
 "duration_ms": 412,
 "artifacts": [{"path": "report.txt", "size": 14, "sha256": "...", "artifact_id": "..."}]}
```

失败时 `status=failed`，`error_code` 是 `tool_execution_failed` / `tool_timeout` /
`executor_not_available`，`error_message` 会带上截断后的 stderr，方便模型自我修正。

### 产物

命令写到 `/workspace/output/` 下的普通文件会被收集、落盘并登记：

```bash
GET /api/v1/tool-invocations/{invocation_id}/artifacts
GET /api/v1/artifacts/{artifact_id}/download
```

- 只收集 `output/` 下的普通文件；**不跟随符号链接**，`../` 与绝对路径一律拒绝；
- 大小以宿主机重新读取为准，SHA-256 也在 Python 侧重算，执行器上报的清单只当索引；
- 落盘路径 `ARTIFACT_DIR/<tenant>/<invocation_id>/<相对路径>`，下载强制
  `application/octet-stream` + attachment，避免把用户内容当 HTML 渲染。

### 隔离参数

| 参数 | 值 | 作用 |
|---|---|---|
| `--network none` | 固定 | 默认禁网 |
| `--read-only` | 固定 | 根文件系统只读 |
| `--tmpfs /tmp` | 固定 | 唯一可写临时区 |
| `--cap-drop ALL` | 固定 | 去掉所有 capability |
| `--security-opt no-new-privileges` | 固定 | 禁止提权 |
| `--pids-limit` | `EXECUTOR_PIDS_LIMIT` | 进程数上限 |
| `--memory` / `--memory-swap` | `EXECUTOR_MEMORY_MB` | 内存上限（不落 swap） |
| `--cpus` | `EXECUTOR_CPUS` | CPU 上限 |
| `--user` | `EXECUTOR_USER` | 默认用后端进程的 uid:gid（Windows 为 0:0） |
| `-v <workspace>:/workspace` | 每次调用 | 只挂载本次工作目录，不挂 docker socket |

Windows 上 Docker Desktop 的 uid 映射不可靠，容器默认以 root 运行；在
`--read-only` + `--cap-drop ALL` + `--network none` + 资源限制之下仍有边界，
但**不要**把它当成与 Linux 非 root 同等级别的隔离。

### 配置

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `EXECUTOR_ENABLED` | `false` | 总开关；关闭时执行器工具返回 `executor_not_available` |
| `EXECUTOR_COMMAND` | `agent-executor` | 可执行文件，允许带参数（POSIX 引号规则） |
| `EXECUTOR_IMAGE` | `python:3.12-slim` | 默认镜像 |
| `EXECUTOR_OFFICE_IMAGE` | 空 | 内置 Office 能力镜像（Word/Excel/PPT 生成与页面预览）。**留空 = 不开启**：配了才注册内置 `office.exec` 工具与 `office-documents` 技能，见 [features/tools/office-documents-skill.md](features/tools/office-documents-skill.md) |
| `EXECUTOR_USER` | 后端进程 uid:gid | 容器内用户；Windows 为 0:0 |
| `EXECUTOR_TIMEOUT_SECONDS` | `30` | 硬超时；工具自身 timeout 只能更小 |
| `EXECUTOR_MEMORY_MB` / `EXECUTOR_CPUS` | `512` / `1.0` | 资源上限 |
| `EXECUTOR_PIDS_LIMIT` | `128` | 进程数上限 |
| `EXECUTOR_MAX_OUTPUT_BYTES` | `65536` | stdout/stderr 各自上限，超出截断并标记 |
| `EXECUTOR_MAX_ARTIFACT_BYTES` | `5242880` | 单文件上限（0 表示不限） |
| `EXECUTOR_MAX_ARTIFACTS` | `20` | 单次调用产物数上限 |
| `EXECUTOR_MAX_TOTAL_ARTIFACT_BYTES` | `20971520` | 单次调用落盘总量上限 |
| `EXECUTOR_MAX_CONCURRENCY` | `2` | 同时运行的容器数 |
| `EXECUTOR_GRACE_SECONDS` | `10` | 工具超时后给执行器收尾的宽限 |
| `ARTIFACT_DIR` | `./artifacts` | 产物根目录 |
| `EXECUTOR_WORKDIR` | 系统临时目录 | 执行工作目录的父目录 |
| `EXECUTOR_SANDBOX_BACKEND` | `docker` | `docker` / `gvisor` / `firecracker` |
| `AGENT_EXECUTOR_FC_KERNEL` | 空 | Firecracker 内核镜像（vmlinux）路径 |
| `AGENT_EXECUTOR_FC_INITRD` | 空 | Firecracker initramfs（含 `/agent`，脚本生成） |
| `AGENT_EXECUTOR_FC_BIN` | `firecracker` | Firecracker 二进制（可带参数） |

### 终端的宿主直跑（无 Docker 的开发机）

没有 Docker 时，终端页默认返回 501。要在自己机器上直接用，需要**显式**打开宿主后端：

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `TERMINAL_LOCAL_ENABLED` | `false` | 终端命令直接在后端宿主上执行（**非隔离**）；打开时优先于 `EXECUTOR_ENABLED` |
| `TERMINAL_LOCAL_PATH` | 空 | 额外加进 `PATH` 的目录；Windows 留空会自动识别 Git for Windows 的 `usr\bin`（coreutils） |

> 宿主模式保留白名单并额外拒绝 `find` / 绝对路径 / `..` / `~`，但没有进程、文件系统
> 与网络隔离：命令以当前用户身份运行。**只适合个人开发机**，多租户部署请继续用
> 容器执行器。细节见 [docs/features/tools/terminal.md](docs/features/tools/terminal.md) §8。

开发机上最省事的开启方式：

```powershell
.\scripts\dev.ps1 --terminal-local
```

> Firecracker 的完整部署步骤见
> [docs/features/execution/executor-firecracker.md](docs/features/execution/executor-firecracker.md)。

### 已知边界

- 容器后端 `docker` / `gvisor` 已接入；microVM 后端 `firecracker` 已实现，
  但需要 Linux + `/dev/kvm` + 内核镜像 + initramfs，见
  [docs/features/execution/executor-firecracker.md](docs/features/execution/executor-firecracker.md)。
- 镜像预热/快照、Firecracker 的网络白名单与持久盘都还没有；输入文件挂载、
  网络白名单（容器后端）与执行中流式日志已落地。
- 单机同步调用：没有队列与跨进程调度；后端进程崩溃时容器可能残留，
  可用 `docker ps --filter label=agent-executor=1` 清理。
- 产物没有保留期与清理任务：`ARTIFACT_DIR` 会随调用增长，需要运维自行制定清理策略；
  删除 `tool_artifacts` 记录不会删除磁盘文件。
- 前端对话里暂不展示工具调用结果与产物，产物需要通过上面的 API 查看。
- 执行器配额只按工具调用次数计，不按容器时长 / CPU / 内存计。

## 当前能力
- Agent CRUD（创建、列表、详情、更新、删除）
- 创建会话、查看消息、发送消息
- SQLite 持久化 + Alembic 迁移
- Mock / OpenAI-compatible 模型适配器
- 模型目录（供应商管理 + 连通性测试 + 默认模型页面设置）
- 统一错误信封、分页、结构化日志与 request_id/run_id
- 工具注册表 + JSON Schema 校验 + 服务端策略（deny-by-default）+ 审计
- Agent Loop 工具调用（轮次上限可配）
- API Key 认证 + admin/developer/viewer 三角色 RBAC
- 账号密码登录（scrypt 慢哈希 + 服务端会话令牌，`BOOTSTRAP_ADMIN_PASSWORD` 引导首个管理员）
- OIDC / JWT 认证（与 API Key 并存，JWKS 验签）
- 多租户隔离（数据层强制过滤，跨租户 404）
- 组织与成员（租户生命周期、成员关系覆盖 IdP 角色）
- 审计哈希链（只追加 + 篡改可检出 + **外部锚定**：文件 / HTTP 后端，能检出尾部删除）
- 资源级授权 ABAC（owner / labels + 规则，按资源类型显式开启；见 docs/features/governance/abac.md）
- 按工具调用次数配额（key / user / agent / tenant / global × 工具 × 窗口；见 docs/features/governance/tool-call-quota.md）
- 上下文摘要、长期记忆、子代理（派生运行）
- OpenTelemetry 链路 / 指标 / 日志关联（默认关闭，可接 OTLP）
- Run / RunEvent 持久化与事件流查询
- 每密钥限流与每日运行配额（可切换 Redis 后端）
- PostgreSQL / SQLite 双支持（同一套迁移）
- SSE 流式输出（前端增量渲染）
- 评估与回归（JSON 数据集 + 断言 + CLI）
- 计费与成本（运维配置的价格表 + 运行级成本快照 + 金额覆盖率 + 平台超管跨租户视图）
- Agent 发布与灰度（stable / canary、按会话粘性分流、转正与撤回）
- Secret 管理（AES-256-GCM、Agent 绑定、`{{secret:NAME}}` 参数替换、审计只记名称）
- Python SDK 与 `agent-platform` CLI（零依赖，覆盖 Agent / 对话 / 运行 / 用量 / 凭据）
- 多 Agent 协作（团队：协调者 + 成员，派发边界服务端强制）
- 人工审批（HITL）：单步 / 多级串行审批链、审批超时自动拒绝、检查点续跑
- Agent 自定义头像（PNG/JPEG/WebP，存储后端 + ETag；无头像回退 DiceBear）
- 持久化工作流（每步提交、幂等续跑；进程内后端 + Temporal 适配层）
- 工作流表达式增强（白名单函数/下标/三元）与沙箱脚本节点（隔离执行器、默认审批）
- MCP 工具接入（stdio 客户端 + 同步 + 仍走治理链）
- 技能系统（可复用指令包 + 运行时注入）
- 隔离执行器（Docker / gVisor / Firecracker：超时取消、CPU/内存/PID 限制、输出截断、产物收集）
- 工具产物索引、SHA-256 校验与下载接口
- React 界面（Base UI + 自研组件层 + react-router + Zustand）：23 个视图，含对话、技能、工具与策略、
  运行与审计、组织与成员、用量与产物、凭据、团队、编排与代码仓库
- Agent Studio（单 Agent 工作台：配置、未保存差异、真实运行预览、运行事件、只读组成图、
  按 Agent 过滤并嵌入的工作流画布与灰度发布同页；
  见 [docs/features/agents/agent-studio.md](docs/features/agents/agent-studio.md)）
- 语义缓存（按 Agent 开启，只缓存确定性问答；配置指纹 + TTL + 命中统计；
  见 [docs/features/models/semantic-cache.md](docs/features/models/semantic-cache.md)）
- Prompt 防火墙（租户级 input/output 策略：block / redact / log；输出流式先缓冲；
  事件只存哈希；见 [docs/features/governance/guardrails.md](docs/features/governance/guardrails.md)）
- 通用流程节点（HTTP / 人工表单 / 延时 / 子流程，共用同一套 checkpoint 与挂起续跑；
  HTTP 默认拒绝私网且不跟随跳转；见 [docs/features/workflows/workflow-general-nodes.md](docs/features/workflows/workflow-general-nodes.md)）

## 重要边界

- **代码执行默认关闭，后端可选 `docker` / `gvisor` / `firecracker`。** 容器后端共享
  宿主机内核；microVM 有独立内核，但当前只支持断网、不挂持久盘，且本仓没有在真实
  KVM 上跑过端到端（协议与参数层有单测与脚本）。
- 人工审批（HITL）、输入文件挂载、执行器网络白名单都已实现；配额有「每密钥每分钟
  限流 + 每日运行数 + 每模型每日 token + 每工具调用次数」四层，但没有按容器时长计费。
- 没有 Temporal 级的持久任务恢复：运行与容器都绑在当前进程上，进程崩溃会留下
  半截运行与可能残留的容器（手工清理见上文）。
- 审计哈希链 + 外部锚定能检出局部改动与尾部删除；但锚点之前的记录被整体重算、
  且外部介质本身可被改写时，仍无法证明。真正的不可变需要 WORM / 透明日志。
- 平台超管已有管理动作（租户启停、成员、密钥、按人视角）；但 API Key 没有轮换 / 过期机制。
- 计费口径已落地（价格表 + `RunCost` + 覆盖率），但没有预算/告警与多币种换算。
- 多租户隔离、OIDC、限流与配额已实现（见上文），跨租户视图只对平台超管开放。
- 生产环境仍需补充：组织级鉴权细化、成本控制、任务恢复与更强的执行隔离。
- **已立项、尚未实现**：专家市场发布、通用流程引擎（HTTP/form/delay/subflow）、
  跨租户 impersonation、语义缓存、Prompt 防火墙。目标、设计与验收见
  [docs/features/planning/planned-backlog.md](docs/features/planning/planned-backlog.md)。

## 许可证

本项目采用 **Apache License 2.0**，全文见 [LICENSE](LICENSE)。可商用、修改和再分发，
需保留许可证与版权声明。

仓库内随附的第三方组件（如 `Octop/`、`memory/`、`backend/app/agent_templates/`）
保留各自的 MIT 许可证与版权声明，见各目录下的 `LICENSE`。
