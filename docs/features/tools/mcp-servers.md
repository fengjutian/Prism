# MCP 服务器管理与市场

> 对标对象：Octop `infra/connectors`（45 文件：catalog、credential、oauth）+ 官方 MCP Registry（`registry.modelcontextprotocol.io`）
> 状态：**已实现**（服务器清单 + 本地目录市场 + zip 上传 + 安装/卸载 + 工具预览 + stdio / streamable-http 双传输 + 子进程环境隔离 + 池指纹）

## 1. 问题

MCP 服务器以前**只能**靠环境变量声明：

```bash
MCP_SERVERS='{"echo": {"command": "python", "args": ["-m", "srv"]}}'
```

配置在 `backend/app/core/config.py` 的 `McpServerConfig`，消费点只有三处：`api/tool_routes.py`（注册校验与 sync）、`services/tooling/tool_executor.py`（执行时查表）。

这带来三个具体麻烦：

- **运维得改环境变量再重启**。容器编排里改一个 MCP 服务器要滚动重启；
- **仓库里没有 MCP 服务器的「目录」概念**。插件有 `backend/plugins/` 目录 + 市场（见 [plugin-protocol.md](plugin-protocol.md)），MCP 什么都没有；
- **子进程继承宿主全部环境变量**。`backend/app/services/integrations/mcp_client.py` 原来是 `environment = {**os.environ, **self._env}`——数据库连接串、模型密钥全都进了第三方进程。插件那边是刻意隔离的（`backend/app/services/integrations/plugins.py` 的 `_plugin_env` 不传 `os.environ`），MCP 这边一直没跟上。

## 2. 根因

原来的立场是对的，只是停在了半路：

> 一条 `command` 就是一次**任意进程启动**。如果允许通过 API 写入 command，拿到 `write:tools` 的租户管理员就等于拿到任意代码执行。
> —— `README.md`「为什么命令行只能放环境变量」、`docs/security.md`

所以「MCP 只能靠环境变量声明」不是疏漏，是**刻意的安全边界**。缺的不是「把 command 开放给 API」，而是**在不放宽这条边界的前提下**，把服务器变成**可管理**的东西：

- 运维侧：目录化的清单 + 市场，装了不用改环境变量；
- 租户侧：能看见服务器、能引用服务器、能预览它的工具，但**碰不到 command**。

## 3. 方案

### 3.1 两个来源取并集

`backend/app/services/integrations/mcp_servers.py`：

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

**两种传输。** 清单里 `command` 与 `url` 二选一：

```json
{
  "name": "remote-echo",
  "description": "远端回声服务器",
  "url": "https://mcp.example.com/mcp",
  "headers": { "Authorization": "Bearer <token>" },
  "timeout_seconds": 30.0
}
```

- `url` 非空 ⇒ **streamable-http**；否则 ⇒ **stdio**（本地子进程）；
- 两者都为空 = 配错了 ⇒ 这条清单被**跳过并记日志**（不抛 500 把整个列表接口打挂），且它无法被 `resolve_mcp_server()` 引用；
- `headers` 是**凭据**：清单接口只列**名**（`header_keys`），值不随任何响应出去。

同名冲突时**已安装的优先**，并记一条 warning 日志。

清单校验：`command` 必须非空（http 传输除外）；`args` 必须是字符串数组；`env` / `headers` 必须是字符串字典；`timeout_seconds > 0`；`name` 必须与目录名一致。**坏清单跳过并记日志**，不让一个坏目录把整个列表接口搞挂。

### 3.2 市场：运维维护的本地目录

`backend/app/services/integrations/mcp_market.py`，结构照抄 `backend/app/services/integrations/plugin_market.py`：

- 市场目录 `settings.mcp_market_dir`（默认 `backend/market/mcp`）。**不是数据库表**——真相是「运维放了哪些包」，目录最省心；
- `discover_market()` —— 列出条目，`installed` 标记它是否已经装上；
- `install(name)` —— 把市场条目**复制**进受管目录。已存在同名 ⇒ 409；
- `uninstall(name)` —— 删受管目录。不存在 ⇒ 404。**`env` 来源的服务器不可卸载**（那是运维用环境变量声明的，删了也没用）。

拷贝前确认源目录解析后仍在市场根内、目标也在受管根内——防 `..` 穿越与符号链接逃逸。

### 3.2.1 市场包上传（zip）

`POST /api/v1/mcp/market/upload`（`multipart/form-data`，字段名 `file`），**平台超管专用**。

包结构：里面有 `mcp.json`（可在**包根目录**或**它的一层子目录**里）。上传只是把包**放进市场目录**——**投放 ≠ 执行**：服务器还没进受管目录，更没被启动过；真正装上仍是另一次操作（`install`）。

`backend/app/services/integrations/mcp_market.py` 的 `publish_package(data, filename)`，结构照抄 `plugin_market.publish_package`：

- **只接受 zip**，逐个成员校验路径——`zipfile.extractall` 的 zip-slip 漏洞会把 `../../` 写到市场目录外面去；路径归一化复用 `safe_relative_path`，不另写一套规则；
- **符号链接成员直接拒绝**（zip 里的符号链接解出来就是个指向别处的链接）；
- 体积上限 32 MB、文件数上限 500（防解压炸弹）；
- **市场目录名以清单里的 `name` 为准**（包里的目录名可以随便起），这样装进市场后「目录名 == 服务器名」这条规则仍然成立；
- 清单本身不合法 ⇒ **回滚**（删掉刚建的目录），不留「列表里看不见但占着名字」的半成品；
- 同名 ⇒ 409。

上传端点依赖 `python-multipart`。**没装这个依赖时端点降级为 501，其余接口不受影响**——`UploadFile` / `File(...)` 会让 FastAPI 在**注册路由时**就要求这个依赖，把它留在 `mcp_routes.py` 里，一次依赖未同步的升级会让整个应用起不来，代价与「上传功能不可用」完全不成比例。所以上传路由单独放在 `backend/app/api/v1/tools/mcp_market_upload.py`，在 `main.py` 里按依赖是否存在二选一注册（与插件包 / 技能包上传同一套做法）。

### 3.3 权限分成两半

| 端点 | 权限 | 为什么 |
|---|---|---|
| `GET /api/v1/mcp/servers` | `read` | 看清单不改变任何东西 |
| `GET /api/v1/mcp/market` | `read` | 市场里放什么不影响看的人能不能执行它 |
| `POST /api/v1/mcp/servers/{name}/tools/preview` | `read` | 只读：连上去列工具，**不写库、不注册** |
| `POST /api/v1/mcp/servers/{name}/install` | **平台超管** | 写入 command = 宿主级任意进程启动 |
| `DELETE /api/v1/mcp/servers/{name}` | **平台超管** | 同上 |
| `POST /api/v1/mcp/market/upload` | **平台超管** | 投放可执行包 = 宿主级代码进入 |
| `POST /api/v1/mcp/servers/{server_name}/sync` | `write:tools`（既有） | 租户侧只**引用**服务器名，把它提供的工具注册进本租户 |

「平台超管」的判定统一走 `backend/app/api/deps.py` 的 `require_platform_admin`：要求 `platform_admin` 标记 **且** 角色为 admin，两条都要满足。这个标记只能由引导流程或运维直接改库授予，**没有任何 API 能写它**。

**清单与市场列表都把命令行藏起来。** `GET /mcp/servers` 与 `GET /mcp/market` 对非平台超管都清空 `command` / `args` / `url`：`command` 是宿主机的可执行文件与路径，`url` 里可能带着 token（query 参数）。`env` / `headers` 两边都只列**名**不列值——值是凭据。口径与插件目录接口一致（`PluginRead` 压根就没有 `command` 字段）。

租户侧的 `sync` 端点路径、请求/响应结构、权限、审计行为**一律没变**，只是把「查服务器」那一步换成 `resolve_mcp_server(name)`——这样装了的新服务器也能 sync。

### 3.4 子进程环境隔离

这是做「可管理」必须先解决的前置问题：管理意味着**能把第三方装进宿主**，那它就不该顺手拿到宿主的全部环境变量。

`backend/app/services/integrations/mcp_client.py` 现在按三层拼环境：

1. **内置系统白名单**：`PATH` / `SYSTEMROOT` / `WINDIR` / `COMSPEC` / `PATHEXT` / `TEMP` / `TMP` / `TMPDIR` / `HOME` / `LANG` / `LC_ALL`；
2. **`settings.mcp_inherit_env`** 里点名的变量（逗号分隔，默认空）；
3. **服务器自己声明的 `env`**。

`PATH` **必须**在内：POSIX 上 `subprocess` 用传入 env 的 PATH 解析可执行文件，去掉它连 `python` 都解析不到。

数据库连接串、模型密钥这些不在白名单里，也不在点名单里——**默认拿不到**。

### 3.5 连接池的配置指纹

`backend/app/services/integrations/mcp_pool.py` 原来用**服务器名**做池的 key，于是「改了 command 但进程没重启」时，池里那条旧进程会被继续复用——配置改了却还在跑老代码。

现在池的 key 带**配置指纹**（command / args / env / timeout / **url / headers** 的哈希）：配置变了就重连，而不是复用旧进程；服务器从清单里消失时把已有连接关掉。

### 3.6 streamable-http 传输

`backend/app/services/integrations/mcp_client.py` 新增 `McpHttpClient`，与 `McpStdioClient` **接口对齐**（`start` / `list_tools` / `call_tool` / `close` / `is_alive`），错误统一抛 `McpError`。工厂 `build_client(config, *, timeout)` 按 `url` 是否为空选客户端——**调用方只管把配置丢进来，不用自己判断传输**。

**JSON 与 SSE 两种响应都支持。** 客户端用 `httpx.AsyncClient.stream("POST", url, ...)`，看响应的 `content-type`：

- `application/json` ⇒ 一次性读完再 `json.loads`；
- `text/event-stream` ⇒ 按行增量喂帧解析器：**按空行切帧、一帧内多个 `data:` 行用 `\n` 拼起来再 `json.loads`**（`:` 开头当心跳跳过），逐帧按 `id` 匹配自己那条；服务器主动推的通知（无 id）跳过。

非 2xx ⇒ `McpError(code=状态码)`；超时 / 连接错误 ⇒ `McpError`。

**会话 id 跟着请求走。** `initialize` 响应头里的 `Mcp-Session-Id` 被存下，之后每个请求都加回 `Mcp-Session-Id` 头。

**治理链一个字没动。** 执行路径（`backend/app/services/tooling/tool_executor.py`）的分派放在**池里**（`url` 非空 ⇒ http，否则 stdio），所以执行器调用点不用改写法；超时 ⇒ 504 `TOOL_TIMEOUT`、`McpError` ⇒ 502 `MCP_ERROR`、远端 `isError` ⇒ 502、审计与 `ToolInvocation` 原样。`POST /mcp/servers/{name}/sync` 与 `POST /mcp/servers/{name}/tools/preview` 也都改成按传输选客户端——**http 传输的服务器同样能同步工具、预览工具**。

**两种传输各用各的超时上限。** stdio 用 `settings.mcp_timeout_seconds`（一次工具调用的整体预算），http 用 `settings.mcp_http_timeout_seconds`（单次请求的往返预算），再各自与服务器自己声明的 `timeout_seconds` 取小。

## 4. 边界与已知限制

**不做什么：**

- **不开放通过 API 写入 command / args / env / headers。** 任何接口都不行。
- **不支持 OAuth。** 鉴权只支持清单里静态声明的 `headers`（或 stdio 的 `env`）。
- **不改 `sync` 端点的契约**（路径、响应结构、权限、审计）。

**已知限制：**

- 官方 MCP Registry（`registry.modelcontextprotocol.io`）托管的是**元数据而非代码**，并且明确鼓励企业自建**私有子注册表**。本仓的市场是**本地目录**，没有做「从远端注册表拉取」的同步——那需要额外的信任链（DNS 命名空间 + GitHub 所有权验证）。
- 市场是**只读可浏览**的，安装要平台超管；这比插件市场更严一档，因为 MCP 服务器带的是「启动什么进程」而不是「一段受限代码」。
- 服务器配置改完后，**已有的工具注册不会自动更新**——`sync` 是显式触发的。
- **http 传输不做自动重连**：服务器回 404（会话过期）时不会自动重开会话换新 session id，只在池 idle / reset 时重建。
- **SSE 只支持「一条请求 → 一条响应」**：服务器长期推送的流式通道（`GET /mcp`）不接。
- zip 上传**没有审核流程**（签名、来源、静态扫描）。因此它和 `install` 一样只给平台超管，且**投放 ≠ 执行**——包进了市场不会自己跑起来。
- **平台超管看到的是完整地址**（连同 query 里的 token）。非平台超管拿到的是空串——地址里可能带凭据，这条边界不再单独拦超管：他们本来就能看到命令行、能装任意代码。

## 5. 实现位置

| 位置 | 内容 |
|---|---|
| `backend/app/services/integrations/mcp_servers.py` | `McpServerSpec`（含 `url` / `headers` / `transport`）、两个来源的合并、`resolve_mcp_server`、`resolve_transport` |
| `backend/app/services/integrations/mcp_market.py` | 市场发现、安装、卸载、**zip 包上传**、路径安全 |
| `backend/app/api/v1/tools/mcp.py` | 清单 / 市场 / 安装 / 卸载 / 工具预览 |
| `backend/app/api/v1/tools/mcp_market_upload.py` | 市场包上传端点（按 `python-multipart` 降级为 501） |
| `backend/app/services/integrations/mcp_client.py` | 子进程环境隔离 + `McpHttpClient`（JSON / SSE）+ `build_client` |
| `backend/app/services/integrations/mcp_pool.py` | 配置指纹（含 url / headers）+ 按传输建客户端 |
| `backend/app/services/tooling/tool_executor.py` | 执行时改走 `resolve_mcp_server` |
| `backend/app/api/v1/tools/mcp.py` | `sync` 端点按传输选客户端 |
| `backend/app/core/config.py` | `mcp_server_dir` / `mcp_market_dir` / `mcp_inherit_env` / `mcp_http_timeout_seconds` |
| `backend/tests/integrations/test_mcp_servers.py` | 清单合并、市场装卸、路径安全、权限、环境隔离、池指纹 |
| `backend/tests/integrations/test_mcp_http.py` | http 传输（本地假服务器，JSON / SSE 轮流回帧） |
| `backend/tests/integrations/test_mcp_market_upload.py` | 市场 zip 上传（权限、zip-slip、体积、文件数、回滚） |

## 6. 测试

`backend/tests/integrations/test_mcp_servers.py` 覆盖：

1. 清单合并：`env` + `installed` 同在；同名时 installed 优先；坏清单被跳过且不影响其它条目；
2. 市场安装/卸载：装完能 `resolve` 到、文件落在受管目录、目录名与清单 name 一致；重复安装 409；卸载后再查 404；**卸载 `env` 来源的服务器要拒绝**；
3. 路径安全：名字带 `..` 的条目、指向市场根外的符号链接 ⇒ 拒绝安装；
4. 权限：非平台超管装/卸 ⇒ 403；平台超管 ⇒ 成功；
5. 环境隔离：父进程里的敏感变量子进程看不到；`PATH` 在；服务器自己声明的 `env` 在；`mcp_inherit_env` 点名的在；
6. 池指纹：同名但 command 改了 ⇒ 不是同一条连接。

`backend/tests/integrations/test_mcp_http.py`（**19 条**）用本地假 MCP HTTP 服务器覆盖：JSON 与 SSE 两种响应、`Mcp-Session-Id` 往返、非 2xx 与超时、`command` / `url` 二选一的判定、指纹含 url / headers。

`backend/tests/integrations/test_mcp_market_upload.py`（**16 条**）覆盖上传的权限边界（租户 admin / viewer ⇒ 403）、zip-slip、符号链接成员、非 zip、空包、缺清单、清单不合法回滚、非法服务器名、同名 409、体积上限 413、文件数上限 413。

改造前就有的测试（**不许修改，必须全绿**）：`backend/tests/integrations/test_mcp.py`、`backend/tests/integrations/test_mcp_pool.py`。

