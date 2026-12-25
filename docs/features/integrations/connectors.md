# 连接器（目录 + 用户级授权 + MCP 装配）

> 对标：Octop `infra/connectors`（45 文件、约 8.1k 行）、`api/routers/connectors.py`（20+ 端点）、
> `Octop/src/octop/infra/connectors/catalog.json`（**38** 个内置连接器）。本仓此前没有这个概念，见
> [octop-feature-inventory.md](../planning/octop-feature-inventory.md) §9。
> 状态：**✅ P1 已实现（默认关闭）** —— 目录 / 实例 CRUD / 两种作用域 / 加密凭证 /
> remote MCP / `sync-tools` / 执行期解析 / **OAuth 授权与刷新** / **前端连接器页**都已落地；
> P2 的**工具白名单、按 Agent 授权与 CLI 子命令**也已实现；只剩界面。
> 开关 `CONNECTORS_ENABLED`（`backend/app/core/config.py`），关闭时 `/connectors/*` 一律 404。
> 目标版本 V1.3
> 关联：[mcp-servers.md](../tools/mcp-servers.md)（MCP 服务器管理与市场）、
> [secrets.md](../governance/secrets.md)（密钥存储）、
> [oauth-ldap.md](../governance/oauth-ldap.md)（登录 OAuth，state/PKCE 实现可直接复用）

## 1. 问题

今天要接一个外部系统（腾讯文档、GitHub、Notion、语雀），只有一条路：

1. 运维在 `MCP_SERVERS` 环境变量里写一段 JSON，或平台超管从 MCP 市场装一个 zip 进受管目录；
2. 租户管理员调 `POST /api/v1/mcp/servers/{name}/sync` 把对端工具同步进注册表；
3. 用户在 Agent 里勾上这些工具。

三个具体的坑：

| 坑 | 表现 |
|---|---|
| **用户不能自己授权** | OAuth 类 SaaS 必须先走一次浏览器授权拿 token。现在没有入口，只能让用户自己去厂商后台签发长期 token，再贴进 `headers` |
| **凭证是「服务器级」的** | `MCP_SERVERS` 里一份 `headers` 被该服务器下**所有租户、所有 Agent** 共用；要按人区分就得配 N 份服务器，名字还会打架 |
| **没有状态** | token 过期没有「已过期」这个状态，只有调用失败时才知道；没有「重新授权」按钮，也没有「哪些 Agent 在用」的反查 |

对照 Octop：用户在控制台点「连接 → 授权」，一个厂商可以建多个实例（`connector-instances`），
卡片上直接显示 `ok / required / expired`（`infra/connectors/auth_status.py:1`）。

## 2. 现状（已核实）

| 事实 | 位置 | 含义 |
|---|---|---|
| MCP 清单只有两个来源 | `services/integrations/mcp_servers.py:1` | 环境变量 `MCP_SERVERS` + 受管目录里的 `mcp.json`，**二者都不写数据库** |
| 没有任何接口能写入 `url` / `headers` | `services/integrations/mcp_client.py:1` | 模块文档的原话：「URL 与请求头只能由运维通过环境变量声明，或由平台超管从市场装进受管目录——没有任何接口能写入它们」 |
| MCP 工具进注册表是**租户级** | `api/v1/tools/mcp.py:51`、`:103` | `config = {"server": name, "tool": remote}`；服务器名是**全局命名空间**（env 名 / 目录名） |
| Secret 是 **Agent 级** | `models/entities.py:194`、`services/governance/secrets.py:1` | AES-256-GCM，AAD 绑 `租户 + 名称`，以 `{{secret:NAME}}` 形式进**模型可见的工具参数** |
| OAuth 授权码实现已有 | `services/identity/oauth_login.py:1` | `make_state()`（`:82`，签名无状态，多副本可校验）、`pkce_pair()`（`:111`）、`build_authorize_url()`（`:122`） |
| 连接器概念不存在 | 全仓 `grep -i connector` = **0** | — |

## 3. 根因

不是「加几个适配器」，是三件事：

1. **信任边界要扩**：从「运维声明什么服务器」扩到「用户授权什么系统」。这一条决定 MCP 的解析
   不能再只按名字全局查——现在 `resolve_mcp_server(name)` 是全局的，一旦允许用户自建，
   重名就会串租户。
2. **凭证作用域要扩**：从「租户 / Agent」扩到「**人 × 连接器实例**」。Secret 表的结构
   （AAD 绑租户+名称，Agent 用 `secret_names` 引用）解决不了「张三的 GitHub token」。
3. **目录要能驱动 UI**：图标、分类、授权方式、凭证字段。没有这份元数据，前端只能给一个 JSON 文本框，
   那就还是「让用户写配置文件」。

## 4. 方案

### 4.1 数据模型

| 对象 | 落点 | 理由 |
|---|---|---|
| 目录（24 条元数据：kind / 名称 / 分类 / `auth_kind` / 图标 / 凭证字段 / 是否支持 OAuth / MCP 模式） | **仓库里的 JSON**（`backend/app/connector_catalog.json`），随代码发布 | 内容跟版本走，不需要迁移，也不该让运维在数据库里改 |
| 实例（一次具体连接） | 新表 `connector_instances(TenantScoped)` | 用户数据，要迁移、要审计、要跨租户隔离 |

```text
connector_instances
  id                 str(uuid)  PK
  tenant_id          str        必填（TenantScoped）
  scope              str        personal / tenant（见 §4.2）
  owner_user_id      str        scope=personal 时必填：凭证归属人
  created_by         str        谁建的（tenant 共享实例里等于"谁授权了公司账号"）
  kind               str        目录里的 kind，如 "github"
  name               str        用户可改的显示名，租户内唯一
  auth_kind          str        oauth2 / api_key / personal_token
  status             str        connected / needs_auth / expired / error
  credentials_ct     bytes      AES-256-GCM 密文（见 §4.4）
  scopes             list[str]  OAuth scope（只用于展示与判断过期）
  expires_at         datetime?  可空
  last_checked_at    datetime?
  created_at / updated_at
```

**不新建凭证表**：一条实例一行密文，与 `Secret` 的「只存密文」立场一致，但**不复用 `Secret` 表**
（理由见 §4.4 末）。

### 4.2 凭证归属：personal 与 tenant 两种作用域

一条实例的 token **归谁、谁能用**，只有两种答案：

| | `scope=personal`（个人连接） | `scope=tenant`（租户共享连接） |
|---|---|---|
| 谁建的 | 任何 developer 自己 | 只有租户管理员 / 平台超管 |
| 第三方系统看到身份 | **每个用户自己**（GitHub 上是张三提交的） | **一个授权账号**（所有人以它操作） |
| 谁可以用 | 只有 owner；**cron / 团队运行用 Agent 所有者的个人连接**（见下） | 该租户下所有 Agent |
| 撤销粒度 | 一个人一键断开 | 影响全租户，要管理员操作 |
| 典型场景 | 个人邮箱、个人云盘、个人代码托管 | 公司 GitHub 机器人、企业微信应用、公司知识库 |

**cron / 团队运行怎么办**（这是「按人」最容易漏的一条）：`services/scheduling/scheduler.py:57`
的定时任务直接 `AgentRuntime().respond(...)`，**没有 principal**。所以个人连接的解析规则定死为：

1. 有当前登录人 → 用他自己的 personal 实例；
2. 没有（cron、团队派发、子代理）→ 用 **Agent 所有者**（`Agent.owner_id`）的 personal 实例；
3. 还没有 → 工具调用返回明确错误「该连接器需要授权」，**不静默跳过、不回落成匿名调用**。

**解析优先级（定死）**：`personal → tenant → 报错`。个人连接是更具体、更可归因的身份，
共享实例是兜底；某用户连了自己的 GitHub 之后，他的调用就从共享实例切走，不需要改任何配置。
解析结果（实际用了哪个 `instance_id`）必须写进工具调用的审计 `detail`，否则排查时说不清是谁的 token 生效。

**两种作用域的权限**：

| scope | 谁能建 | 谁能改 / 删 | 谁能用 |
|---|---|---|---|
| `personal` | 任何 developer | 只有 owner | owner，以及以 owner 身份跑的 cron / 团队运行 |
| `tenant` | 租户管理员 / 平台超管 | 创建者或租户管理员 | 该租户下所有 Agent |

建 `scope=tenant` 必须**显式二次确认**（文案写清「所有 Agent 都将以这个账号操作第三方系统」），
并记审计 `connector.shared_granted`——这是唯一能防"手滑把高权限账号发给全租户"的闸门。

**已知限制（写进文档，不假装不存在）**：共享实例在第三方系统侧只有一个身份，
厂商那边的操作日志区分不出是哪个用户；**我们这侧的审计（actor = 真人）是唯一可归因来源**。

### 4.3 接口

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/v1/connectors/catalog` | READ | 目录，前端据此渲染连接器卡片与凭证表单 |
| GET | `/api/v1/connector-instances` | READ | 只返回自己的（平台超管可看全部） |
| POST | `/api/v1/connector-instances` | WRITE_TOOLS | 建实例（非 OAuth 类在这里直接提交凭证） |
| PATCH | `/api/v1/connector-instances/{id}` | WRITE_TOOLS | 改名 / 换凭证 / 启停 |
| DELETE | `/api/v1/connector-instances/{id}` | WRITE_TOOLS | 断开（同时注销该实例同步出来的工具） |
| POST | `/api/v1/connector-instances/{id}/test` | WRITE_TOOLS | 探活：起一次 MCP 握手 + `tools/list` |
| GET | `/api/v1/connectors/{kind}/oauth/start?instance_id=` | WRITE_TOOLS | 302 到厂商授权页 |
| GET | `/api/v1/connectors/oauth/callback` | 免认证（靠 state 校验） | 换 token、加密落库、302 回前端 |
| POST | `/api/v1/connector-instances/{id}/sync-tools` | WRITE_TOOLS | 把工具同步进 `tool_definitions`（**复用** `api/v1/tools/mcp.py:51` 的既有逻辑） |

> 上表的 `WRITE_TOOLS` 是粗粒度；建 / 改 / 删 `scope=tenant` 的实例额外要求租户管理员，见 §4.7。

**OAuth state 复用登录那套**：`make_state()` 是 `base64(payload).hmac` 的无状态令牌，payload 里放
`instance_id + kind + ts + code_verifier`。好处是多副本不用存 session 表；`read_state()` 已经带
过期校验。**不要**在连接器这边另写一套 state（会漂移）。

**OAuth 应用由平台超管统一注册**（已定）：catalog 里每个 `kind` 带 `client_id` 与默认 scope；
`client_secret` 走**平台级配置**（`SECRETS_KEY` 加密的一行平台配置，或环境变量），**不进 catalog JSON**。
`redirect_uri` 固定为 `${PUBLIC_BASE_URL}/api/v1/connectors/oauth/callback`。两个直接后果要写进运维说明：

1. 一个部署对应一个 OAuth 应用，用户在厂商授权页看到的应用名是 **Prism**，不是租户名；
2. 多个部署共用同一个厂商应用时，厂商侧要登记多个 `redirect_uri`，否则回跳会 400。

### 4.4 凭证存储

- 加密沿用 `services/governance/secrets.py` 的 AES-256-GCM，但 **AAD 改绑 `租户 + 实例 id`**——
  把 A 租户的密文搬到 B 租户同名实例下必须解密失败。
- 读取接口只回 `status` / `last_checked_at`，**永不回显明文，也不回显 refresh_token 是否存在之外的细节**。
- **为什么不复用 `Secret` 表**：Secret 的语义是「模型可见参数里的占位符」，它最终会以
  `{{secret:NAME}}` 的形式进入工具参数（`tool_gateway` 在执行前替换）；连接器凭证是**传输层凭据**
  （MCP 的 `Authorization` 头或 OAuth token），永远不该进模型上下文、不进工具参数、不进审批详情。
  两个东西的曝光面完全不同，共用一张表迟早会被误用。

### 4.5 与现有 MCP 的关系（本次最危险的一处）

连接器**不新造执行链**：最终产物还是一条 MCP 服务器配置 + 一组 `tool_definitions`。
区别只在配置的**来源**：

```text
env MCP_SERVERS ─┐
受管目录 mcp.json ─┼─► resolve_mcp_server(name) ─► build_client ─► 工具调用
connector_instances ┘（新增）
```

现在 `resolve_mcp_server()` 只按**名字**在整个进程里查，名字来自 env 或目录名。允许用户自建之后，
必须改成：

1. 连接器实例的服务器名带前缀：`conn:{instance_id}:{kind}`，天然全局唯一；
2. 解析顺序：**先查实例表（按当前租户 + 当前人）→ miss 再回落 env / 受管目录**；
3. 跨租户查不到就是 404，不做「模糊匹配」。

这是本次改动唯一需要动到既有执行路径的地方，回归要求：**开关关闭时，全部 MCP 行为逐字节不变**。

### 4.6 前端

- 「连接器」页两个 tab：**我的连接**（personal）/ **租户共享**（tenant，`新建` 按钮只对管理员可见）；
- 卡片：图标 / 名称 / 分类 / 状态徽标 / 来源标记（个人·共享）/ 连接或断开，网格 `minmax(320px, 1fr)`；
- 建共享实例走**二次确认弹窗**（文案见 §4.2），确认后才会跳到授权页；
- 授权回跳：`/connectors/callback` 路由只负责提示「已连接，可关闭」，成功后回到连接器页并刷新状态；
- 凭证表单：由目录里的 `credential_fields` 驱动（`key / label / type / required / placeholder`），
  不手写每个连接器的表单；
- 失效操作分开：个人连接显示「重新授权」，共享连接只有管理员能重连（普通用户看到「请联系管理员」）。

### 4.7 开关与权限

- `CONNECTORS_ENABLED` 默认 **false**（仓库约定：新能力默认关，关闭时既有路径零影响）；
- 读：viewer 能看**自己的 personal** + 本租户的 **tenant**；
- 写：`personal` 需要 developer；`tenant` 需要租户管理员 / 平台超管（非管理员提交 `scope=tenant` 返回 403）；
- 目录里的 `kind` 必须在代码白名单里（防止目录 JSON 被替换后指向任意 URL）。

### 4.8 计量：计入工具调用配额（已定）

连接器工具走的是 `tool_definitions` 这同一条执行路径，所以**不需要新代码**：

- `services/governance/tool_quota.py:1` 的配额按 `key → user → agent → tenant → global` 回退，
  再按 `tool_name`（或 `*`）分窗口计数；
- 连接器工具名固定为 `conn:{instance_id}:{tool}`，天然成为一个独立的 `tool_name` 维度，
  可以直接写「某连接器每天最多 200 次」这种规则；
- 超限返回 **429**（沿用现有语义），请求**不会**打到厂商；
- 连接器调用本身不产生模型 token，所以不进 token 配额与费用口径；厂商侧的配额由厂商负责。

### 4.9 白名单：工具级与 Agent 级（P2）

两个字段都在 `connector_instances` 上，**空列表 = 不限制**（与 P0/P1 行为一致）：

| 字段 | 作用点 | 语义 |
|---|---|---|
| `allowed_tools` | **同步时**（`sync-tools`） | 只把名单里的远程工具注册进 `tool_definitions`；不在名单里的不注册，Agent 也就选不到 |
| `allowed_agent_ids` | **执行时**（`resolve_connector_server`） | 名单非空时，只有名单内的 Agent 能解析到这台连接器；其它 Agent 调用返回 **403** |

两条设计取舍：

- `allowed_tools` 放在**同步**而不是执行：执行期再拦会让「工具列表里有、调用必然失败」，
  模型会反复试；注册期就过滤，模型看不到它。
- `allowed_agent_ids` 放在**执行**：Agent 是后建的，连接器可能先于 Agent 存在；
  而且它拦的是「谁能用」，不是「有什么工具」，必须在解析时按 `agent_id` 判。
- 名字在写入时归一化（去空白、去重、上限 200 项），避免「看着配了其实没配上」。

### 4.10 目录内容：哪些能从 Octop 直接搬

Octop 的 `catalog.json` 有 **38** 条，分三种模式（语义见 `Octop/src/octop/infra/connectors/catalog.py:72`）：

| Octop 模式 | 含义 | 能不能搬 |
|---|---|---|
| `remote` | 直连厂商的远程 MCP | ✅ 能搬 |
| `gateway` | Octop 自己的进程内 Python 适配器把厂商 REST API 转成 MCP | ❌ 要重写适配器 |
| `internal` | Octop 自托管的 `/api/internal/mcp` | ❌ 那是 Octop 的服务 |
| `stdio` | `npx` 拉厂商的 MCP 包 | ❌ 我们的目录只放远程地址 |

本仓已从 Octop 直迁过来 **10 个**（目录 11 → 21；再接厂商官方 MCP 的 3 个见 §4.11）：

| kind | 厂商 | 授权方式 | 关键配置 |
|---|---|---|---|
| `tencent-docs` | 腾讯文档 | personal_token | `Authorization: <token>` |
| `tencent-weiyun` | 腾讯微云 | personal_token | `WyHeader: mcp_token=<token>` |
| `tencent-meeting` | 腾讯会议 | personal_token | `X-Tencent-Meeting-Token` + 固定头 `X-Skill-Version` |
| `kdocs` | 金山文档 | personal_token | `Authorization: Bearer` + 固定头 `X-Skill-Version` |
| `tencent-lexiang` | 腾讯乐享 | api_key | `Authorization: Bearer` + `company_from` 走 query |
| `didi` | 滴滴 | api_key | 令牌走 query（`?key=`） |
| `tencent-ardot` | 腾讯设计 Ardot | oauth2 | 公开客户端（`token_auth_style=none`）+ RFC 8414 发现 |
| `openalex` | OpenAlex | oauth2 | 同上 |
| `dida365` | 滴答清单 | oauth2 | 同上 |
| `qcc` | 企查查 | oauth2 | 同上（Octop 标 `internal`，但端点是公网远程 MCP，元数据齐全，故判为可迁） |

为这次迁移补齐的四处能力（目录模型里早就声明了，但此前没人消费）：

- `extra_headers`：厂商要求的**固定**请求头（腾讯会议 / 金山文档的 `X-Skill-Version`）；
- `token_query_param`：令牌放在 query 而不是请求头（滴滴的 `?key=`）；
- `query_params_from_credentials`：其余凭证字段进 query（乐享的 `company_from`）；
- `token_auth_style=none`：**公开客户端**换 token 时不带 `client_secret`
  （Ardot / 滴答清单 / OpenAlex / 企查查的元数据只声明 `token_endpoint_auth_method=none`）。

四个 OAuth 连接器的端点不是抄来的：全部按 RFC 8414 实时核对过厂商元数据
（`https://<issuer>/.well-known/oauth-authorization-server`），并把 `oauth_discovery` 打开，
发现失败时回落到目录里的固定端点。

### 4.11 厂商后来自己出了官方远程 MCP（目录 21 → 24）

Octop 当年为这些厂商写的是**进程内 REST→MCP 适配器**；现在厂商自己提供了远程 MCP，
那就直接接官方的——适配成本转给厂商，我们一行适配器都不用维护。

| kind | 厂商 | Octop 当年的做法 | 我们现在接的 | 授权方式 |
|---|---|---|---|---|
| `baidu-map` | 百度地图 | `gateway/adapters/baidu_map.py` | `https://mcp.map.baidu.com/mcp` | api_key（AK 走 `?ak=`） |
| `feishu` | 飞书 | `gateway/adapters/…`（`larksuite/cli`） | `https://mcp.feishu.cn/mcp` | oauth2（公开客户端） |
| `dingtalk` | 钉钉 | `gateway/adapters/dingtalk_cli.py` | `mcp-gw.dingtalk.com`（端点按服务签发） | api_key |

三个端点都用**我们客户端的真实请求方式**探过（POST + `Accept: application/json, text/event-stream`
+ `initialize` JSON-RPC 体），不是看文档猜的：

| 端点 | 探针结果 |
|---|---|
| `mcp.map.baidu.com/mcp?ak=…` | HTTP 200 + 完整 initialize 响应（`protocolVersion 2025-06-18` + capabilities） |
| `mcp.feishu.cn/mcp` | HTTP 401 `{"code":-32010,"message":"oauth required"}` → 标准 MCP + OAuth |
| `mcp-gw.dingtalk.com/server/<服务>?key=…` | HTTP 200 + initialize，`serverInfo.name` 随服务标识变 |

> 探针方法要记牢：**GET 探 MCP 端点会得到 405 / 406，那恰恰说明端点活着**（streamable-http 只收 POST）；
> 只有 404 才是真的没有。目录里 24 条的**完整实测分级**见 §4.13。

**飞书走的是 RFC 9728 而不是 RFC 8414**：它的 `/.well-known/oauth-authorization-server` 不在
`mcp.feishu.cn` 下，而在 **路径作用域的 issuer** `https://accounts.feishu.cn/mcp` 下
（`https://accounts.feishu.cn/.well-known/oauth-authorization-server/mcp`）。
它发布的元数据是：

- `authorization_endpoint` = `https://accounts.feishu.cn/oauth/v2/mcp/authorize`
- `token_endpoint` = `https://accounts.feishu.cn/oauth/v3/token`
- `registration_endpoint` = `https://open.feishu.cn/open-apis/app/v1/dcr`（DCR）
- `token_endpoint_auth_methods_supported` = `["none"]` → **公开客户端**，换 token 不带 secret
- `code_challenge_methods_supported` = `["S256"]` → PKCE

入口是 protected-resource 元数据：`https://mcp.feishu.cn/.well-known/oauth-protected-resource/mcp`
里的 `authorization_servers` 指向 `https://accounts.feishu.cn/mcp`——我们的
`discover_oauth_metadata` 本来就走这条路（RFC 9728），所以飞书**零新增代码**接上。

飞书的 OAuth 两个端点也用我们客户端的真实请求方式验过：

| 请求 | 结果 |
|---|---|
| POST `accounts.feishu.cn/oauth/v3/token`（form 编码，`grant_type=authorization_code` + 假 code） | HTTP 400 `invalid_grant`「授权码不存在」→ **参数被正确解析**，格式可用 |
| GET `accounts.feishu.cn/oauth/v2/mcp/authorize`（带 `client_id` / `code_challenge`） | HTTP 302 → 飞书登录页 |

**平台超管要配的东西**：飞书是公开客户端（`token_auth_style=none`），换 token 不带 secret，
所以只需要在开放平台建一个**自建应用**、拿到 `client_id`（`cli_` 开头）、把本平台的回调地址
加进该应用的「重定向 URL」白名单，然后：

```bash
CONNECTOR_OAUTH_CLIENTS='{"feishu": {"client_id": "cli_xxx"}}'
```

`client_secret` 可以留空——我们不会把它发出去。

### 4.12 「端点由厂商按用户签发」怎么表达：模板 + 主机白名单

钉钉的 MCP 广场（`https://mcp.dingtalk.com`）按**企业 + 服务**签发端点，
形如 `https://mcp-gw.dingtalk.com/server/dingtalk-docs?key=…`——目录里放不了固定地址。

为此目录模型加了两个字段：

- `mcp_url_template`：端点模板，占位符 `{字段名}` 从凭证渲染（与 `mcp_url` 二选一）；
- `allowed_hosts`：渲染结果允许的主机名（精确或子域）。**模板条目必须声明它**——
  没有它就等于允许用户把 MCP 请求打到任意地址（SSRF）。主机名也不允许是占位符，
  否则白名单形同虚设。

钉钉这条因此长这样：模板 `https://mcp-gw.dingtalk.com/server/{service}`、
白名单 `["mcp-gw.dingtalk.com"]`、令牌走 `?key=`。用户填两个字段——
「服务标识」（从 `/server/` 后面取）与「Key」（从 `?key=` 后面取）。

没接的 23 个里绝大多数是 Octop 的 `gateway` 模式——那是厂商 REST API 的长期适配负担，
见 §5「不做 gateway 模式」。剩下的例外：

- `youdao-note`（有道云笔记）：厂商只提供**旧版 SSE 传输**，我们的 MCP 客户端是 streamable-http；
- `dify`：端点由用户自填且**主机不固定**——`mcp_url_template` 要求主机名固定且有白名单，
  自建实例（任意主机）不满足这个前提，要等「允许自填实例地址」另立项；
- `open-computer-use`：Octop 自托管的 `/api/internal/mcp`。

### 4.13 目录里这 24 条的端点，是不是真的 MCP

目录里每个 `kind` 都挂一个远端地址，但**「地址活着」不等于「它是个 MCP 服务器」**——
厂商完全可以给一个普通 REST API，我们也照样按 MCP 去 POST。所以要逐条实测。

**结论：24 条全部确证是 MCP 服务器端点**，证据分两档（A 档更硬）。

判定方法（可复现，三步）：

1. **协议层探测**：POST 端点，头带 `Accept: application/json, text/event-stream`，
   body 是 `initialize` 的 JSON-RPC。真 MCP 会回 `result.protocolVersion` / `result.serverInfo`；
   即使被鉴权挡住，也会把错误提到协议层（JSON-RPC `error` 对象）。
2. **RFC 9728 自证**：读 401 响应的 `WWW-Authenticate` 头里的 `resource_metadata=`，
   拉那份 protected-resource 元数据，看 `resource` 字段**是不是等于我们的端点**。
   服务器在元数据里自认「这个 resource 就是我」，等于按 MCP 规范声明了自己是 MCP 端点。
3. **占位凭证推进**：对被 HTTP 层鉴权挡在协议层之前的端点，填一个占位凭证再试
   （`?ak=` / `?key=`）。真 MCP 会把错误从「参数校验」推进到协议层的 JSON-RPC 错误；
   普通 REST 会一直停在参数校验。

| kind | 端点 | 档 | 实测证据 |
|---|---|---|---|
| `baidu-map` | `mcp.map.baidu.com/mcp` | **A** | 占位 ak → initialize 200，`protocolVersion 2025-06-18`，`server=mcp-server-baidu-maps` |
| `dingtalk` | `mcp-gw.dingtalk.com/server/{service}` | **A** | initialize 200，`serverInfo.name` 随服务标识变 |
| `kdocs` | `mcp-center.wps.cn/skill_hub/mcp` | **A** | initialize 200，`server=SkillHub MCP` |
| `context7` | `mcp.context7.com/mcp` | **A** | 畸形 `tools/call` → JSON-RPC `-32602 Invalid tools/call request` |
| `deepwiki` | `mcp.deepwiki.com/mcp` | **A** | 畸形 `tools/call` → JSON-RPC `-32602 Invalid request parameters` |
| `didi` | `mcp.didichuxing.com/mcp-servers` | **A** | 占位 key → HTTP 200 + JSON-RPC `-32002 鉴权失败` |
| `figma` | `mcp.figma.com/mcp` | **A** | 畸形 `tools/call` → JSON-RPC `-32601 Method not found` |
| `slack` | `mcp.slack.com/mcp` | **A** | 401 + JSON-RPC `-32001 missing_authorization_header` |
| `stripe` | `mcp.stripe.com` | **A** | 畸形 `tools/call` → JSON-RPC `-32600 body does not conform to the MCP schema` |
| `tencent-lexiang` | `mcp.lexiang-app.com/mcp` | **A** | 401 + JSON-RPC `41 invalid or expired token` |
| `feishu` | `mcp.feishu.cn/mcp` | **A** | 401 + JSON-RPC `-32010 oauth required` |
| `atlassian` | `mcp.atlassian.com/v2/mcp` | B | RFC 9728 `resource` == 端点，scopes 42 |
| `github` | `api.githubcopilot.com/mcp/` | B | RFC 9728 `resource` == 端点，scopes 10，AS = `github.com/login/oauth` |
| `gitlab` | `gitlab.com/api/v4/mcp` | B | RFC 9728 `resource` == 端点；且 MCP 官方 registry 登记了 `com.gitlab/mcp` |
| `notion` | `mcp.notion.com/mcp` | B | RFC 9728 `resource` == 端点 |
| `linear` | `mcp.linear.app/mcp` | B | RFC 9728 `resource` == 端点 |
| `sentry` | `mcp.sentry.dev/mcp` | B | RFC 9728 `resource` == 端点，scopes 9 |
| `tencent-docs` | `docs.qq.com/openapi/mcp` | B | RFC 9728 `resource` == 端点，scopes 3 |
| `tencent-weiyun` | `www.weiyun.com/api/v3/mcpserver` | B | RFC 9728 `resource` == 端点，scopes 3 |
| `tencent-meeting` | `mcp.meeting.tencent.com/mcp/wemeet-open/v1` | B | RFC 9728 `resource` == 端点 |
| `tencent-ardot` | `ardot.tencent.com/mcp` | B | RFC 9728 `resource` == 端点 |
| `openalex` | `mcp.openalex.org/mcp` | B | RFC 9728 `resource` == 端点 |
| `dida365` | `mcp.dida365.com` | B | RFC 9728 `resource` == 端点，scopes 2 |
| `qcc` | `agent.qcc.com/mcp/company/stream` | B | RFC 9728 `resource` == 端点，scopes 1 |

> A 档 11 条 · B 档 13 条 · **C 档（只探到「端点活着」）0 条**。

**我们的客户端能不能真连上**：用 `McpHttpClient`（`PROTOCOL_VERSION = 2024-11-05`，
不发 `MCP-Protocol-Version` 头）端到端握手 + 拉工具：

| 端点 | initialize | tools/list |
|---|---|---|
| `mcp.deepwiki.com/mcp` | OK，`server=DeepWiki 4.0.2` | 3 个 |
| `mcp-center.wps.cn/skill_hub/mcp` | OK，`server=SkillHub MCP` | 242 个 |
| `mcp.map.baidu.com/mcp`（占位 ak） | OK，`server=mcp-server-baidu-maps 1.28.0` | 14 个 |
| `mcp.context7.com/mcp` | OK，`server=Context7 4.9.19` | 2 个 |

所以「客户端还用 2024-11-05、不发 `MCP-Protocol-Version` 头」这点**没有造成兼容问题**：
厂商端点都回了自己支持的版本，`tools/list` 也正常。

**三个探针坑**（下次别再踩）：

- **GET 探 MCP 端点得到 405 / 406 恰恰说明端点活着**（streamable-http 只收 POST），只有 404 才是真没有；
- **元数据入口要读 `WWW-Authenticate` 头里的 `resource_metadata=`**，别去猜 `.well-known` 路径——
  `atlassian` / `tencent-docs` / `tencent-meeting` / `qcc` 这四条猜路径全都 404，头里却直接给了地址；
- **「HTTP 401 + 厂商自己的错误文案」不等于不是 MCP**：13 条 B 档里有一半是先在 HTTP 层鉴权、
  进不到协议层的，靠 RFC 9728 的 `resource` 字段才判得出来。

## 5. 边界（明确不做）

- **不做 gateway 模式**（进程内 Python 适配器转 MCP）。Octop 有 20+ 个
  （`gateway/adapters/baidu_map.py`、`qq_mail.py`、`ragflow.py`…），那是厂商 SDK 的长期维护负担。
  我们只支持 **remote MCP**（厂商自己托管）与**必要时 stdio**，适配成本转给厂商的官方 MCP。
- **不做 internal MCP 托管**（把 Prism 自己的能力经 `/api/internal/mcp` 暴露成 MCP）——单独立项。
- **不做连接器市场**（上架、审核、分成）。
- **不做每个连接器自带前端卡片**（Octop 那套 `octop_ui.renderer` 我们不跟）。
- **不做消费级连接器**（天气 / 番剧 / 音乐 / 表情包）。
- **不把第三方 token 写进 `Secret` 表**（理由见 §4.4）。

## 6. 验收

- 用一个真实 remote MCP 连接器（优先 GitHub 官方 MCP 或 Notion）走完 OAuth：授权 → 回跳 →
  工具出现在某 Agent 的工具列表 → 调用成功；
- 同一连接器两个用户各连一份，token 不串；A 租户的实例 B 租户访问 **404**（不是 403）；
- token 过期 → `status=expired`，工具调用返回可读错误（不是 500），点「重新授权」能恢复；
- 断开 → 工具从 Agent 可用列表消失，历史 `tool_invocations` 保留可查；
- 审计三条：`connector.created` / `connector.oauth.completed` / `connector.deleted`，
  含 actor 与 instance id，**不含 token**；
- **作用域（personal）**：两个用户各连一份 GitHub，各自调用只用自己的 token（在厂商侧看是两个身份）；
  cron 触发时用 **Agent 所有者** 的连接；所有者没连过 → 工具调用报「需要授权」，不静默跳过；
- **作用域（tenant）**：管理员建一个共享 GitHub，用户 A 没连个人连接 → 调用走共享实例；
  A 之后连了自己的 → **同一工具调用改走个人**，审计 `detail.instance` 能区分；A 断开个人 → 回落共享；
  非管理员提交 `scope=tenant` → **403**；建共享实例写审计 `connector.shared_granted`；
- **配额**：给 `conn:*` 配日配额 3 次，第 4 次返回 **429**，且厂商侧确认**没有**收到请求；
- `CONNECTORS_ENABLED=false` 时：`/connectors/*` 404，既有 `MCP_SERVERS` 路径全绿。

## 7. 分期

| 期 | 内容 | 前置 | 状态 |
|---|---|---|---|
| P0 | 目录 JSON（24 个）+ 实例 CRUD（**personal 与 tenant 两种 scope**）+ 加密凭证 + remote MCP + `sync-tools` + 状态 + 解析优先级 + 审计 | 无 | ✅ 后端已实现（默认关） |
| P1 | OAuth start/callback + 刷新 + 前端连接器页（共享实例二次确认） | P0 | ✅ 已实现 |
| P2 | 连接器级工具白名单、按 Agent 授权、CLI | P1 | ✅ 设置页的连接器卡片支持修改两类白名单，CLI 可管理 |

## 8. 实现位置

| 关注点 | 位置 |
|---|---|
| 目录（24 条元数据，随代码发布） | `backend/app/connector_catalog.json` |
| 目录加载与校验 | `backend/app/services/connectors/catalog.py` |
| 实例 / 作用域 / 凭证加解密 / 执行期解析 | `backend/app/services/connectors/instances.py` |
| OAuth：state / PKCE / 换码 / 刷新 | `backend/app/services/connectors/oauth.py` |
| 工具同步（与 MCP 市场共用） | `backend/app/services/integrations/mcp_sync.py` |
| HTTP 接口（实例） | `backend/app/api/v1/tools/connectors.py` |
| HTTP 接口（OAuth） | `backend/app/api/v1/tools/connectors_oauth.py` |
| 执行期接线（网关解析 → 执行层 `mcp_server`） | `backend/app/services/tooling/core/gateway.py`、`backend/app/services/tooling/core/executor.py` |
| 表结构 | `backend/app/models/entities.py` `ConnectorInstance`、`backend/alembic/versions/b3f92a1c7d54_add_connector_instances.py` |
| 前端 | `frontend/src/features/connectors/ConnectorsPanel.tsx`（设置页「连接器」分区） |
| CLI | `sdk/python/agent_platform/cli.py` 的 `connectors` 子命令（catalog / list / create / delete / test / sync / authorize） |
| 测试 | `backend/tests/integrations/test_connectors.py`、`backend/tests/platform/test_sdk_cli.py` |

四个实现细节值得记住：

1. **不新造执行链**：连接器的服务器名是 `conn:{instance_id}:{kind}`，执行期由网关
   按 `config.connector_instance_id` 解析成 `McpServerSpec` 传进 `execute_tool`；
   非连接器工具传 `None`，原有解析路径逐字节不变。
2. **个人连接会退化为凭据 id**：API Key 访问没有 `user_id`，`owner_user_id` 于是取
   `principal.user_id or principal.key_id`，与 `Agent.owner_id` 的口径保持一致——
   否则 CLI / API 场景根本建不出个人连接。
3. **OAuth 的 state 用 `SECRETS_KEY` 签名**，不复用登录 OAuth 的 client secret：
   「登录」与「连接器」两套授权互不牵连，任何一个没配都不影响另一个。
4. **`as_json=true` 的授权入口**：浏览器导航带不了 `Authorization` 头，所以前端先用
   带凭据的 `fetch` 拿 URL（返回 `{"url": ...}`），再 `window.location.assign`；
   默认仍是 302，直接用链接打开也能走。

## 9. 决策记录

| # | 问题 | 结论 |
|---|---|---|
| 1 | 凭证按人还是按租户共享 | **两种都支持，P0 同时交付**（`scope` 从第一版就有，见 §4.2） |
| 2 | OAuth 应用由谁注册 | **平台超管统一注册**；`client_id` 进 catalog，`client_secret` 走平台级配置（见 §4.3） |
| 3 | 连接器调用是否计入工具配额 | **计入**，按 `conn:{instance}:{tool}` 作为 `tool_name` 维度（见 §4.8） |
| 4 | 共享实例要不要二次确认 | **要**，建 `scope=tenant` 必须确认 + 审计 `connector.shared_granted`（见 §4.2） |

仍然开放（不阻塞 P0）：

1. **连接器是否允许按 Agent 限定？** 现在工具是租户级注册、Agent 用 `tool_names` 勾选；
   如果客户要求「这个连接器只给运维 Agent 用」，需要在 P2 加 `allowed_agent_ids`（知识库已有同款字段）。
2. **个人连接的用户离职怎么办？** `owner_user_id` 指向的用户被停用后，cron 走「Agent 所有者」
   解析会失败——需要一个「转交连接」的操作，P2。
