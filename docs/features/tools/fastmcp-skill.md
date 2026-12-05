# fastmcp 技能：把 REST / OpenAPI 包成 MCP 服务器

> 对标：octop-harness 1.0.14 的 `builtin/skills/en/fastmcp/`
> （`scaffold_fastmcp.py` + `templates/api_wrapper.py` + `templates/file_processor.py`）。
> 状态：**🚧 P0 已实现** —— 内置技能已落地（`fastmcp`，默认停用）；
> 写操作、分页约定与市场打包在 P1/P2。目标版本 V1.5
> 关联：[connectors.md](../integrations/connectors.md)（连接器）、
> [mcp-servers.md](mcp-servers.md)（MCP 服务器信任模型）、
> [skill-packages.md](skill-packages.md)（技能包）、
> [plugin-protocol.md](plugin-protocol.md)（为什么命令只能由运维写）

## 1. 问题

连接器解决了「厂商**已经提供**官方 MCP」的那一半：GitHub、Notion、Linear、Sentry…
每一家都在自己托管 MCP，我们只需要授权 + 装配。

但企业里更大的那一半是**内部系统**：报销、工单、CMDB、内部搜索——它们有 REST / OpenAPI，
**没有官方 MCP**，也不会有人专门写。今天要接进来，只能让平台超管手写一个 MCP 服务器
（`mcp.json` + `command`），门槛高，且写出来的东西不可复用。

## 2. 现状（已核实）

| 事实 | 位置 | 含义 |
|---|---|---|
| 连接器只支持 **remote MCP** | `services/connectors/catalog.py`、`docs/features/integrations/connectors.md` | 目录里 10 条全是公网 SaaS；内部系统没有 URL 可填 |
| MCP 服务器**没有写入接口** | `services/integrations/mcp_servers.py:1` | 只能运维用 `MCP_SERVERS` 声明，或平台超管从市场装进受管目录 |
| MCP 客户端在**宿主**起子进程 | `services/integrations/mcp_client.py:1` | 所以「让技能产出一个 stdio MCP 并直接跑」等于在宿主跑任意代码 |
| 执行器是 Docker 隔离 | `rust-executor/`、`services/tooling/tool_executor.py` | 与上面那条是**两条完全不同的执行面**，不能混 |
| 内置技能是 markdown | `services/skills_catalog/builtin_skills.py:1` | 资源文件不复制、由执行器镜像提供；技能正文引用镜像里的路径 |
| 技能包可带资源 | `services/skills_catalog/skill_package.py` | 市场安装的技能包可以带 `skills/`、`agents/` 等静态文件 |

## 3. 根因

缺的不是协议（MCP 已经接好了），是**生成端**：

- 把「一个 OpenAPI 文档」变成「一组 MCP 工具」这一步，现在是纯手工；
- 而这一步恰好是模型擅长、且高度重复的（读 spec → 选端点 → 生成 tool 定义 → 写请求逻辑）。

## 4. 方案

### 4.1 产出物：一个可部署的项目，不是「一个在跑的服务」

技能生成一个目录：

```text
<name>-mcp/
  server.py          FastMCP 服务：从 openapi.json 生成工具，转发到真实 API
  openapi.json       用户提供的 spec（或子集）
  Dockerfile         python:3.12-slim + fastmcp + httpx
  .env.example       BASE_URL / API_KEY / 自定义头
  README.md          怎么跑、怎么接到 Prism（两条路径见 §4.2）
```

**关键取舍**：技能只**生成代码和说明**，不部署、不启动。原因见 §4.4。

### 4.2 两条落地路径（都走既有治理）

| 路径 | 做法 | 谁来做 | 治理 |
|---|---|---|---|
| **A. remote（推荐）** | 用户把项目部署到自己环境（`docker run` 或内部 K8s），拿到 URL + token，在控制台用连接器建 `personal` 实例（`auth_kind=personal_token` 或 `api_key`） | 业务方 | 完全复用连接器：加密凭证、作用域、白名单、配额、审计 |
| **B. 受管 stdio** | 把项目打成 zip 上传 MCP 市场 → 平台超管安装进受管目录（`mcp.json` 的 `command` 指向容器内路径） | 平台超管 | 完全复用 MCP 市场：命令只能由超管写、工具同步后走统一注册表 |

路径 A 是主推：连接器刚做完，用户能自助；路径 B 只给「不方便暴露 URL」的内部场景。

### 4.3 技能正文结构

```text
backend/app/builtin_skills/fastmcp/
  SKILL.md     触发条件 + 六步流程 + server.py 模板 + Dockerfile + 两条接入路径 + 硬边界
```

**模板内联在 SKILL.md 里，不放 `templates/` 目录**：内置技能的资源文件不复制、不进数据库，
按仓库既有约定只能由执行器镜像提供（见 `services/skills_catalog/builtin_skills.py:1`）。
一个「生成代码」的技能没有理由依赖镜像，把模板写进正文反而让模型一次就能拿到全部上下文。

SKILL.md 的流程：

1. 读 OpenAPI（`paths` / `security` / `servers`）；
2. 选端点：默认**只读方法**（GET / HEAD），写操作要用户显式确认；
3. 生成工具：一个 method+path 一个工具，`operationId` 或 `METHOD_path` 作名字；
4. 参数映射：path / query / body 三类分开，必填项进 `required`；
5. 凭证：只接受 `Authorization: Bearer` 或自定义 header，从环境变量读，**不写进代码**；
6. 产出文件 + README（含 curl 自测命令）。

### 4.4 为什么不让技能直接起进程

一条硬边界，写死：

- 我们的 MCP 客户端在**宿主**上起子进程（`mcp_client.py`），而技能运行在**执行器沙箱**里；
  让沙箱产出的代码去宿主跑，等于绕开隔离；
- MCP 服务器的 `command` 是**任意进程启动**，按仓库既有立场只能由运维 / 平台超管写
  （`mcp_servers.py` 的信任模型，与插件同一条论证）；
- 所以「技能 → 直接可用的服务」这条路**不存在**，只能产出部署物，由人在受控位置部署。

## 5. 边界（明确不做）

- **不自动部署**（不打 K8s、不跑 docker）。
- **不做 OAuth 服务端**：产物只支持 `Bearer` / 静态 header；要 OAuth 就用连接器接厂商官方 MCP。
- **不支持 gRPC / GraphQL**：只做 REST + OpenAPI 3.x（2.0 只做 GET 的基础映射）。
- **不内置厂商 SDK**：只用 `fastmcp` + `httpx`。
- **不生成写操作**，除非用户显式确认（默认只读）。
- **不替代连接器**：有官方 MCP 的 SaaS 仍然走连接器，这个技能只服务「没有官方 MCP 的内部系统」。

## 6. 验收

- 给一份 petstore 级 OpenAPI（≥10 个端点）：技能产出完整项目，`docker build` 通过；
- `docker run` 后 `tools/list` 列出 ≥ 端点数的工具，参数 schema 与 spec 对齐（必填、枚举）；
- 工具调用打到真实 mock API 成功；错误响应映射成可读错误（不是 500）；
- 路径 A：用连接器建 `personal` 实例 → `test` 通过 → `sync-tools` 后工具进注册表 → Agent 可调用；
- 路径 B：zip 上传市场 → 平台超管安装 → 出现在 MCP 服务器清单；
- 技能正文里的「不写密钥进代码」有测试兜底（生成物里 grep 不到用户 token）。

## 7. 分期

| 期 | 内容 | 前置 | 状态 |
|---|---|---|---|
| P0 | SKILL.md（含 server 模板 / Dockerfile / 两条落地路径）；只读端点 | 连接器 P1（已完成） | ✅ 已实现（默认停用） |
| P1 | 写操作（显式确认）、分页与限流约定、OpenAPI 子集裁剪 | P0 | 📋 |
| P2 | 从生成物一键打成市场 zip；生成 `mcp.json` 供受管目录使用 | P1 | 📋 |

## 8. 实现位置

| 关注点 | 位置 |
|---|---|
| 技能正文（六步流程 + 模板 + 接入说明 + 硬边界） | `backend/app/builtin_skills/fastmcp/SKILL.md` |
| 播种与发现 | `backend/app/services/skills_catalog/builtin_skills.py`（目录扫描，无需注册表） |
| 测试 | `backend/tests/skills/test_builtin_skills.py`（内置技能集合断言） |

启用方式与其它内置技能一致：**默认停用**，管理员在「技能」页启用后再绑到 Agent。

