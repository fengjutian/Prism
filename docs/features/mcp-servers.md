# MCP 服务器管理与市场

> 对标对象：Octop `infra/connectors`（45 文件：catalog、credential、oauth）+ 官方 MCP Registry（`registry.modelcontextprotocol.io`）
> 状态：**已实现**（服务器清单 + 本地目录市场 + 安装/卸载 + 工具预览 + 子进程环境隔离 + 池指纹）

## 1. 问题

MCP 服务器以前**只能**靠环境变量声明：

```bash
MCP_SERVERS='{"echo": {"command": "python", "args": ["-m", "srv"]}}'
```

配置在 `backend/app/core/config.py` 的 `McpServerConfig`，消费点只有三处：`api/tool_routes.py`（注册校验与 sync）、`services/tooling/tool_executor.py`（执行时查表）。

这带来三个具体麻烦：

- **运维得改环境变量再重启**。容器编排里改一个 MCP 服务器要滚动重启；
- **仓库里没有 MCP 服务器的「目录」概念**。插件有 `backend/plugins/` 目录 + 市场（见 [plugin-protocol.md](plugin-protocol.md)），MCP 什么都没有；
- **子进程继承宿主全部环境变量**。`backend/app/services/mcp_client.py` 原来是 `environment = {**os.environ, **self._env}`——数据库连接串、模型密钥全都进了第三方进程。插件那边是刻意隔离的（`backend/app/services/plugins.py` 的 `_plugin_env` 不传 `os.environ`），MCP 这边一直没跟上。

## 2. 根因

原来的立场是对的，只是停在了半路：

> 一条 `command` 就是一次**任意进程启动**。如果允许通过 API 写入 command，拿到 `write:tools` 的租户管理员就等于拿到任意代码执行。
> —— `README.md`「为什么命令行只能放环境变量」、`docs/security.md`

所以「MCP 只能靠环境变量声明」不是疏漏，是**刻意的安全边界**。缺的不是「把 command 开放给 API」，而是**在不放宽这条边界的前提下**，把服务器变成**可管理**的东西：

- 运维侧：目录化的清单 + 市场，装了不用改环境变量；
- 租户侧：能看见服务器、能引用服务器、能预览它的工具，但**碰不到 command**。

## 3. 方案

### 3.1 两个来源取并集

`backend/app/services/mcp_servers.py`：

| 来源 | 位置 | 谁能写 |
|---|---|---|
| `env` | `settings.mcp_servers`（环境变量 JSON） | 运维（改环境变量 + 重启） |
| `installed` | 受管目录 `settings.mcp_server_dir`（默认 `backend/mcp/servers`） | **平台超管**（通过市场安装） |

目录结构：每个服务器一个子目录，里面放一份清单 `mcp.json`，**目录名必须等于清单里的 `name`**（与插件市场同一套规则）：

```json
{
  "name": "echo",
  "description": "回声服务器",
  "command": "python",
  "args": ["server.py"],
  "env": {},
  "timeout_seconds": 10.0
}
```

同名冲突时**已安装的优先**，并记一条 warning 日志。

清单校验：`command` 必须非空；`args` 必须是字符串数组；`env` 必须是字符串字典；`timeout_seconds > 0`；`name` 必须与目录名一致。**坏清单跳过并记日志**，不让一个坏目录把整个列表接口搞挂。

### 3.2 市场：运维维护的本地目录

`backend/app/services/mcp_market.py`，结构照抄 `backend/app/services/plugin_market.py`：

- 市场目录 `settings.mcp_market_dir`（默认 `backend/market/mcp`）。**不是数据库表**——真相是「运维放了哪些包」，目录最省心；
- `discover_market()` —— 列出条目，`installed` 标记它是否已经装上；
- `install(name)` —— 把市场条目**复制**进受管目录。已存在同名 ⇒ 409；
- `uninstall(name)` —— 删受管目录。不存在 ⇒ 404。**`env` 来源的服务器不可卸载**（那是运维用环境变量声明的，删了也没用）。

拷贝前确认源目录解析后仍在市场根内、目标也在受管根内——防 `..` 穿越与符号链接逃逸。

**不提供 zip 上传接口。** MCP 服务器是「启动配置 + 可选代码」；通过 API 上传可执行包需要单独的审核流程（谁审、审什么、放行后怎么回滚），本批次只做运维维护的目录市场。

### 3.3 权限分成两半

| 端点 | 权限 | 为什么 |
|---|---|---|
| `GET /api/v1/mcp/servers` | `read` | 看清单不改变任何东西 |
| `GET /api/v1/mcp/market` | `read` | 市场里放什么不影响看的人能不能执行它 |
| `POST /api/v1/mcp/servers/{name}/tools/preview` | `read` | 只读：连上去列工具，**不写库、不注册** |
| `POST /api/v1/mcp/servers/{name}/install` | **平台超管** | 写入 command = 宿主级任意进程启动 |
| `DELETE /api/v1/mcp/servers/{name}` | **平台超管** | 同上 |
| `POST /api/v1/mcp/servers/{server_name}/sync` | `write:tools`（既有） | 租户侧只**引用**服务器名，把它提供的工具注册进本租户 |

「平台超管」的判定统一走 `backend/app/api/deps.py` 的 `require_platform_admin`：要求 `platform_admin` 标记 **且** 角色为 admin，两条都要满足。这个标记只能由引导流程或运维直接改库授予，**没有任何 API 能写它**。

租户侧的 `sync` 端点路径、请求/响应结构、权限、审计行为**一律没变**，只是把「查服务器」那一步换成 `resolve_mcp_server(name)`——这样装了的新服务器也能 sync。

### 3.4 子进程环境隔离

这是做「可管理」必须先解决的前置问题：管理意味着**能把第三方装进宿主**，那它就不该顺手拿到宿主的全部环境变量。

`backend/app/services/mcp_client.py` 现在按三层拼环境：

1. **内置系统白名单**：`PATH` / `SYSTEMROOT` / `WINDIR` / `COMSPEC` / `PATHEXT` / `TEMP` / `TMP` / `TMPDIR` / `HOME` / `LANG` / `LC_ALL`；
2. **`settings.mcp_inherit_env`** 里点名的变量（逗号分隔，默认空）；
3. **服务器自己声明的 `env`**。

`PATH` **必须**在内：POSIX 上 `subprocess` 用传入 env 的 PATH 解析可执行文件，去掉它连 `python` 都解析不到。

数据库连接串、模型密钥这些不在白名单里，也不在点名单里——**默认拿不到**。

### 3.5 连接池的配置指纹

`backend/app/services/mcp_pool.py` 原来用**服务器名**做池的 key，于是「改了 command 但进程没重启」时，池里那条旧进程会被继续复用——配置改了却还在跑老代码。

现在池的 key 带**配置指纹**（command / args / env / timeout 的哈希）：配置变了就重连，而不是复用旧进程；服务器从清单里消失时把已有连接关掉。

## 4. 边界与已知限制

**不做什么：**

- **不开放通过 API 写入 command / args / env。** 任何接口都不行。
- **不支持 HTTP / SSE 传输的 MCP 服务器。** 客户端是 stdio 专用（`backend/app/services/mcp_client.py`）；`McpServerConfig` 也只有 `command` / `args` / `env` / `timeout_seconds` 四个字段。
- **不支持 bearer header / OAuth。** 凭据只能通过 `env` 传。
- **不做 zip 上传**（见 §3.2）。
- **不改 `sync` 端点的契约**（路径、响应结构、权限、审计）。

**已知限制：**

- 官方 MCP Registry（`registry.modelcontextprotocol.io`）托管的是**元数据而非代码**，并且明确鼓励企业自建**私有子注册表**。本仓的市场是**本地目录**，没有做「从远端注册表拉取」的同步——那需要额外的信任链（DNS 命名空间 + GitHub 所有权验证）。
- 市场是**只读可浏览**的，安装要平台超管；这比插件市场更严一档，因为 MCP 服务器带的是「启动什么进程」而不是「一段受限代码」。
- 服务器配置改完后，**已有的工具注册不会自动更新**——`sync` 是显式触发的。

## 5. 实现位置

| 位置 | 内容 |
|---|---|
| `backend/app/services/mcp_servers.py` | `McpServerSpec`、两个来源的合并、`resolve_mcp_server` |
| `backend/app/services/mcp_market.py` | 市场发现、安装、卸载、路径安全 |
| `backend/app/api/mcp_routes.py` | 清单 / 市场 / 安装 / 卸载 / 工具预览 |
| `backend/app/services/mcp_client.py` | 子进程环境隔离 |
| `backend/app/services/mcp_pool.py` | 配置指纹 |
| `backend/app/services/tooling/tool_executor.py` | 执行时改走 `resolve_mcp_server` |
| `backend/app/core/config.py` | `mcp_server_dir` / `mcp_market_dir` / `mcp_inherit_env` |
| `backend/tests/test_mcp_servers.py` | 清单合并、市场装卸、路径安全、权限、环境隔离、池指纹 |

## 6. 测试

`backend/tests/test_mcp_servers.py` 覆盖：

1. 清单合并：`env` + `installed` 同在；同名时 installed 优先；坏清单被跳过且不影响其它条目；
2. 市场安装/卸载：装完能 `resolve` 到、文件落在受管目录、目录名与清单 name 一致；重复安装 409；卸载后再查 404；**卸载 `env` 来源的服务器要拒绝**；
3. 路径安全：名字带 `..` 的条目、指向市场根外的符号链接 ⇒ 拒绝安装；
4. 权限：非平台超管装/卸 ⇒ 403；平台超管 ⇒ 成功；
5. 环境隔离：父进程里的敏感变量子进程看不到；`PATH` 在；服务器自己声明的 `env` 在；`mcp_inherit_env` 点名的在；
6. 池指纹：同名但 command 改了 ⇒ 不是同一条连接。

改造前就有的测试（**不许修改，必须全绿**）：`backend/tests/test_mcp.py`、`backend/tests/test_mcp_pool.py`。
