# 连接器（目录 + 用户级授权 + MCP 装配）

> 对标：Octop `infra/connectors`（45 文件、约 8.1k 行）、`api/routers/connectors.py`（20+ 端点）、
> `Octop/docs/connectors.md`（36 个内置连接器）。本仓此前没有这个概念，见
> [octop-feature-inventory.md](../planning/octop-feature-inventory.md) §9。
> 状态：**📋 设计稿（未动工）** —— 目标版本 V1.3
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
| 目录（36 条元数据：kind / 名称 / 分类 / `auth_kind` / 图标 / 凭证字段 / 是否支持 OAuth / MCP 模式） | **仓库里的 JSON**（计划新建 backend/app/connector_catalog.json），随代码发布 | 内容跟版本走，不需要迁移，也不该让运维在数据库里改 |
| 实例（一次具体连接） | 新表 `connector_instances(TenantScoped)` | 用户数据，要迁移、要审计、要跨租户隔离 |

```text
connector_instances
  id                 str(uuid)  PK
  tenant_id          str        必填（TenantScoped）
  owner_user_id      str        凭证归属人；为空表示「租户共享实例」（见 §8 未决 1）
  kind               str        目录里的 kind，如 "github"
  name               str        用户可改的显示名，租户内唯一
  auth_kind          str        oauth2 / api_key / personal_token
  status             str        connected / needs_auth / expired / error
  credentials_ct     bytes      AES-256-GCM 密文（见 §4.3）
  scopes             list[str]  OAuth scope（只用于展示与判断过期）
  expires_at         datetime?  可空
  last_checked_at    datetime?
  created_at / updated_at
```

**不新建凭证表**：一条实例一行密文，与 `Secret` 的「只存密文」立场一致，但**不复用 `Secret` 表**
（理由见 §4.3 末）。

### 4.2 接口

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

**OAuth state 复用登录那套**：`make_state()` 是 `base64(payload).hmac` 的无状态令牌，payload 里放
`instance_id + kind + ts + code_verifier`。好处是多副本不用存 session 表；`read_state()` 已经带
过期校验。**不要**在连接器这边另写一套 state（会漂移）。

### 4.3 凭证存储

- 加密沿用 `services/governance/secrets.py` 的 AES-256-GCM，但 **AAD 改绑 `租户 + 实例 id`**——
  把 A 租户的密文搬到 B 租户同名实例下必须解密失败。
- 读取接口只回 `status` / `last_checked_at`，**永不回显明文，也不回显 refresh_token 是否存在之外的细节**。
- **为什么不复用 `Secret` 表**：Secret 的语义是「模型可见参数里的占位符」，它最终会以
  `{{secret:NAME}}` 的形式进入工具参数（`tool_gateway` 在执行前替换）；连接器凭证是**传输层凭据**
  （MCP 的 `Authorization` 头或 OAuth token），永远不该进模型上下文、不进工具参数、不进审批详情。
  两个东西的曝光面完全不同，共用一张表迟早会被误用。

### 4.4 与现有 MCP 的关系（本次最危险的一处）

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

### 4.5 前端

- 「连接器」页：卡片（图标 / 名称 / 分类 / 状态徽标 / 连接或断开），网格 `minmax(320px, 1fr)`；
- 授权回跳：`/connectors/callback` 路由只负责提示「已连接，可关闭」，成功后回到连接器页并刷新状态；
- 凭证表单：由目录里的 `credential_fields` 驱动（`key / label / type / required / placeholder`），
  不手写每个连接器的表单。

### 4.6 开关与权限

- `CONNECTORS_ENABLED` 默认 **false**（仓库约定：新能力默认关，关闭时既有路径零影响）；
- 读：viewer 只能看**自己的**实例；写：developer 及以上；
- 目录里的 `kind` 必须在代码白名单里（防止目录 JSON 被替换后指向任意 URL）。

## 5. 边界（明确不做）

- **不做 gateway 模式**（进程内 Python 适配器转 MCP）。Octop 有 20+ 个
  （`gateway/adapters/baidu_map.py`、`qq_mail.py`、`ragflow.py`…），那是厂商 SDK 的长期维护负担。
  我们只支持 **remote MCP**（厂商自己托管）与**必要时 stdio**，适配成本转给厂商的官方 MCP。
- **不做 internal MCP 托管**（把 Prism 自己的能力经 `/api/internal/mcp` 暴露成 MCP）——单独立项。
- **不做连接器市场**（上架、审核、分成）。
- **不做每个连接器自带前端卡片**（Octop 那套 `octop_ui.renderer` 我们不跟）。
- **不做消费级连接器**（天气 / 番剧 / 音乐 / 表情包）。
- **不把第三方 token 写进 `Secret` 表**（理由见 §4.3）。

## 6. 验收

- 用一个真实 remote MCP 连接器（优先 GitHub 官方 MCP 或 Notion）走完 OAuth：授权 → 回跳 →
  工具出现在某 Agent 的工具列表 → 调用成功；
- 同一连接器两个用户各连一份，token 不串；A 租户的实例 B 租户访问 **404**（不是 403）；
- token 过期 → `status=expired`，工具调用返回可读错误（不是 500），点「重新授权」能恢复；
- 断开 → 工具从 Agent 可用列表消失，历史 `tool_invocations` 保留可查；
- 审计三条：`connector.created` / `connector.oauth.completed` / `connector.deleted`，
  含 actor 与 instance id，**不含 token**；
- `CONNECTORS_ENABLED=false` 时：`/connectors/*` 404，既有 `MCP_SERVERS` 路径全绿。

## 7. 分期

| 期 | 内容 | 前置 |
|---|---|---|
| P0 | 目录 JSON（先 10 个）+ 实例 CRUD + 加密凭证 + remote MCP + `sync-tools` + 状态 | 无 |
| P1 | OAuth start/callback + 刷新 + 前端连接器页 | P0 |
| P2 | 连接器级工具白名单（`allowed_tools`，Octop 有）、按 Agent 授权、CLI | P1 |

## 8. 未决（需要产品决定）

1. **凭证按人还是按租户共享？** 建议按人（`owner_user_id` 必填），租户管理员只能看状态；
   共享实例留成后续能力。
2. **OAuth 应用由谁注册？** 平台超管统一注册（catalog 里存 `client_id`，`client_secret` 走
   `SECRETS_KEY` 或环境变量），还是每个部署方自己注册（catalog 只存占位）？前者体验好，后者合规。
3. **连接器调用是否计入工具配额？** 建议计入，维度加 `instance`。
