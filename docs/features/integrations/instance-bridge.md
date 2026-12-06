# 实例互联（Bridge：跨实例使用对端 Agent）

> 对标：Octop `infra/bridge`（10 文件：`transport` / `http_tunnel` / `peer_auth` / `peer_turn` /
> `tunnel_policy`）、`api/routers/bridge.py`、`Octop/docs/bridge.md`。
> 本仓此前完全没有这一层（`grep -i bridge` = 0），见
> [octop-feature-inventory.md](../planning/octop-feature-inventory.md) §9「连接器与实例互联」。
> 状态：**P0 + P1 + P2 已实现**（后端 / 前端连接页 / CLI / 按连接限流 / 远程审批），
> 默认关闭（`BRIDGE_ENABLED=false`）。目标版本 V1.4
> 关联：[ws-gateway.md](ws-gateway.md)（入站 WS 与鉴权，可复用）、
> [abac.md](../governance/abac.md)（资源级授权）、
> [audit-view.md](../governance/audit-view.md)（隧道调用审计）

## 1. 问题

今天的部署模型是**单实例**：一个 `docker compose` 一套数据库一套租户。现实里至少三种情况要跨实例：

| 场景 | 想要的效果 |
|---|---|
| 总部 + 分支 | 总部控制台里直接问分支那台上的运维 Agent，对话在分支那台跑、数据不出分支 |
| 云上 + 机房 | 云上实例管日常，机房那台接内网系统；两边都要用对方的 Agent |
| 一人多机 | 笔记本上一个轻量实例，家里那台装了大模型和浏览器 |

现在的临时办法是：把一把 API Key 发给对方，让对方直接 `POST` 我的 `/api/v1`。四个问题：

1. **颗粒度是整个租户**：那把 key 能列全部 Agent、读全部会话、改治理配置，收不回来；
2. **不能只授权一个 Agent**；
3. **审计只看到「某把 key」**，看不到「谁在什么时候用了哪个 Agent」；
4. **对端不可达就完全没办法**（家里的机器在 NAT 后面，没有公网入口）。

Octop 的答案：用户级连接 + 一台主动出站长连接 + 通用 HTTP 隧道 + agent 范围白名单，
对话只在 Agent 所在那一侧执行。

## 2. 现状（已核实）

| 事实 | 位置 | 含义 |
|---|---|---|
| 没有任何互联能力 | 全仓 `grep -i bridge` = **0** | 只有「同一实例内的团队 / 子代理」 |
| 鉴权三路已收口成一个函数 | `api/deps.py:52` `authenticate_credentials(raw, db) -> Principal` | API Key / JWT / `sess_` 会话都走它；Bridge 的对端鉴权可以直接复用，不用另写一套 |
| 租户隔离在 **ORM 层** | `db/tenancy.py:42` `with_loader_criteria` 读 `core/tenancy.py` 的 contextvar | 隧道进来的每个请求都必须先 `set_tenant()`，否则查不到数据或者串租户 |
| 入站 WS 已有 | `api/v1/integrations/ws.py:122` `/ws/stream`、`:300` `/ws/runs/{run_id}/events` | 只服务浏览器，**没有出站客户端**，也没有「机机」握手 |
| 出站 WS 依赖已有 | `backend/requirements.txt` 的 `uvicorn[standard]` 带 `websockets` | 不用加依赖 |
| 流式是进程内广播 | `services/execution/run_stream.py:81` `RunHub` | 跨实例转发流式事件时，**发起侧不能假设自己跑着运行** |
| 审计是哈希链 | `services/audit/chain.py` | 隧道调用必须写审计，否则跨实例动作不可追溯 |

## 3. 根因

跨实例不是「转发 HTTP」，是四个必须回答的问题——四个都是坑：

1. **身份映射**：对端请求进来时，「我」是谁？Octop 是单租户单用户模型，账号密码登录后直接映射；
   我们是多租户，对端 Principal 必须落到「**某租户下的某用户**」，否则 ORM 层过滤会直接串租户。
   这是本仓做这件事比 Octop 难的地方。
2. **能力边界**：隧道不是反向代理。必须按「连接」而不是按「key」做白名单，否则等于把整台实例
   的管理面暴露出去。
3. **执行归属**：对端执行、对端落库；发起侧只存「远程引用」。否则一份对话两个真相，
   两边的历史都会打架。
4. **故障语义**：断线、重连、重复请求。隧道请求要有 `request_id` 与幂等键，否则重连后同一条消息
   可能被投递两次。

## 4. 方案

### 4.1 拓扑与配对

```text
┌──────────────┐        Bridge WS（主动方出站，双向复用）        ┌──────────────┐
│ 发起方 Prism │◄──────────────────────────────────────────────►│ 对端 Prism   │
│ Dashboard    │   hello / tunnel_request / stream_chunk        │ 对端 API     │
│ 本地 API     │                                                │ 对端 Agent   │
└──────────────┘                                                └──────────────┘
```

- **谁主动**：`initiator` 出站建 WS。选这个拓扑是因为 NAT 后面的实例只能出站；
  「能互连」的前提是**至少一侧能出站**。
- **配对**：发起方填 `base_url` + **一把对端签发的 API Key**（不是账号密码）。
  理由：本仓的 key 可吊销、有角色、有审计；Octop 用账号密码是因为它没有 key 这个概念。
- **对端的租户**：配对时由**对端管理员**指定「这个连接落在哪个租户」，不是由发起方猜。
  这一步是 §3 第 1 条的答案。
- `connection_id`：ULID，双方各存一行，握手 `hello_ack` 后写库；两侧 id 必须相同。

数据模型：

```text
bridge_connections (TenantScoped)
  id                 str(uuid) PK
  tenant_id          str       连接所属租户（对端指定）
  owner_user_id      str       发起连接的人
  connection_id      str       双方一致的 ULID，UNIQUE
  peer_base_url      str       对端地址（https/wss）
  peer_instance_id   str       对端实例标识（hello 帧里给）
  peer_user_id       str       对端上代表「本连接」的用户（见 §4.4）
  direction          str       outbound / inbound
  status             str       connecting / connected / disconnected / error
  secret_ct          bytes     API Key 密文（AES-256-GCM，AAD 绑 tenant+connection_id）
  created_at / updated_at / last_seen_at
```

### 4.2 传输与帧

一条 WS 复用到所有业务：

| 帧 | 方向 | 说明 |
|---|---|---|
| `hello` / `hello_ack` | 双向 | 版本、实例 id、connection_id、能力清单 |
| `tunnel_request` | 发起方 → 对端 | `{request_id, method, path, query, headers, body}`，`headers` 只透传白名单内的（`Content-Type`、`Accept`、`Accept-Language`），**不透传 `Authorization`** |
| `tunnel_response` | 对端 → 发起方 | `{request_id, status, headers, body}` |
| `stream_chunk` / `stream_end` | 对端 → 发起方 | 对话流式，帧格式与 [ws-gateway.md](ws-gateway.md) §3.2 的 `delta / completed` **同构**，只多 `request_id` |
| `ping` / `pong` | 双向 | 心跳，30s |

限制：单帧 ≤ 1 MB，`body` 超限直接拒绝（**不做分片**，P2 再说）；单连接并发请求 ≤ 16；
对端不可达时 `tunnel_request` 失败要**快速失败**（5s），不能挂住前端。

### 4.3 能力白名单（tunnel_policy）

隧道只承载「用对端 Agent」，不承载「远程管理对端」。

| 允许 | 理由 |
|---|---|
| `GET /api/v1/agents`、`GET /api/v1/agents/{id}` | 列出的 Agent 要能选 |
| `GET /api/v1/conversations`、`GET /api/v1/conversations/{id}/messages` | 只读历史 |
| `POST /api/v1/conversations/{id}/messages`、`.../messages/stream` | 发消息（流式） |
| `GET /api/v1/runs/{id}`、`GET /api/v1/runs/{id}/events/stream` | 看运行状态 |
| `GET /api/v1/artifacts/...` | 取产物 |

| 拒绝（一律 403，不解释细节） | 理由 |
|---|---|
| `/api/v1/identity/*`、`/api/v1/admin/*`、`/api/v1/governance/*` | 人是人的事，治理是治理的事 |
| `/api/v1/api-keys/*`、`/api/v1/mcp/*`、`/api/v1/connector*` | 凭据与接入配置不能被远程改 |
| `POST/PATCH/DELETE` 任何 `/api/v1/agents/*` | 远程只能「用」，不能「改」 |
| `/api/v1/workflows/*` 定义类写操作 | 同上 |
| `/api/v1/bridge/*` | **禁止隧道里套隧道**（防跳板） |

实现方式：**前缀白名单 + 方法约束**，在隧道入口统一判，不在业务路由里散着判。

### 4.4 身份：给每个连接一个「对端用户」

对端为每条连接**建一个用户**（`User.subject = bridge:{connection_id}`），并给它一条
`Membership(role=developer)`。于是：

- `authenticate_credentials()` 走完后拿到的还是普通 `Principal`；
- 既有的 **RBAC / ABAC / 审计 / 配额**全部自动生效，**不用新造一套权限系统**；
- 撤销一个连接 = 停用这条 Membership，比「吊销一把能看全租户的 key」干净。

发起侧同理：`Principal.key_id = bridge:{connection_id}`，审计 actor 就是这个值。

> 这是整个方案里最重要的一条：**不要为 Bridge 发明第二套权限模型**。
> Octop 那边是单租户，可以随便映射；我们必须落到租户 + 成员，才能复用 `with_loader_criteria`。

### 4.5 命名与前端

- 远程 Agent 的 id：`bridge:{connection_id}:{agent_id}`，全局唯一；
- 前端 Agent 列表**单列分组**「远程」，不与本地混排；卡片上标对端实例名与连接状态；
- 远程 Agent 不可编辑、不可删除，只能「断开连接」；
- 连接管理页：新增 / 测试 / 断开 / 查看最近隧道调用（只显示 method + path + 状态码）。

### 4.6 安全

- 只允许 `https://` / `wss://`；`http://` 需要显式 `BRIDGE_ALLOW_INSECURE=true`（仅测试）；
- 对端 API Key 加密落库（复用 AES-256-GCM，AAD 绑 `tenant + connection_id`）；
- 每次隧道调用写审计：`action="bridge.tunnel"`、`actor=bridge:{connection_id}`、
  `resource=f"{method} {path}"`、`detail={status, duration_ms}`、**不记 body**；
- 单连接 QPS 与并发上限，超限 429 并断开重连（防止一端异常拖垮另一端）；
- 连接断开时取消所有在途请求，但**不取消对端已经开始的运行**。

## 5. 边界（明确不做）

- **不做联邦发现**：对端 Agent 不会自动出现在本地列表，必须显式「添加远程 Agent」。
- **不做双向历史同步 / 双写**：一份对话只有一个真相，在 Agent 所在侧。
- **不做浏览器直连对端**：浏览器只打本机 API，本机转发。
- **不做 Agent → Agent 跨实例**：`ask_agent` / 子代理不参与；先做人用对端的 Agent。
- **不做 NAT 打洞 / 中继服务器**：只支持「主动方出站」这一种拓扑，反向访问需要另一侧也发起连接。
- **不做多连接聚合**（把三台机器看成一个虚拟集群）。
- **不做跨实例的凭据共享**（发起侧永远拿不到对端的 Secret / API Key）。

## 6. 验收

- 建连 → 列表能看到对端 Agent → 发一条消息 → **流式返回** → 对端数据库里能看到这条会话；
- 断开连接 → 本地远程 Agent 立刻消失；在途运行在对端**跑完**（查对端 run 状态）；
- 对端重启 → 30s 内自动重连，重连后旧 `request_id` 不重放；
- 越权：用另一个租户的 key 调远程 Agent → **404**（不是 403，避免探测存在性）；
- 隧道白名单：`POST /api/v1/agents` 被拒 403；`/api/v1/bridge/*` 被拒（防跳板）；
- 审计：`bridge.connect` / `bridge.disconnect` / `bridge.tunnel` 三条都在，且哈希链可校验；
- `BRIDGE_ENABLED=false` 时：无出站连接、无新表读取、既有测试全绿。

## 7. 分期

| 期 | 内容 | 依赖 | 状态 |
|---|---|---|---|
| P0 | 单连接、只读：配对 + hello + 列对端 Agent + 读历史 | 无 | ✅ 后端已实现 |
| P1 | 对话（流式 `stream_chunk`）+ 断开/重连 + 审计 + 前端连接页 | P0 | ✅ 后端 / ❌ 前端 |
| P2 | 多连接、按连接限流、CLI（`prism bridge list/connect`）、对端在线状态 | P1 | 📋 未动工 |

## 8. 未决

1. **对端用户是「每连接一个」还是「共用一个 bridge 用户」？** 建议每连接一个，
   否则审计分不清是哪个连接。→ 已按「每连接一把 `bridge:<connection_id>` 密钥」落地。
2. **发起侧要不要落库存「远程会话」？** 建议只存引用（`connection_id + remote_conversation_id`），
   不存消息；否则删除对端会话后本地会留一堆孤儿。→ 已按「只存引用」落地（不存远程会话行）。
3. **对端 Agent 的 tool 审批怎么走？** 在对端走（审批人是对端的），发起侧只看到「等待审批」状态。
   → 仍在 P2：当前发起侧拿到的是对端 SSE 原文，`approval_pending` 事件能透传，但没有专门的交互入口。

## 9. 实现说明（P0 + P1 后端）

### 9.1 代码位置

| 层 | 文件 | 说明 |
|---|---|---|
| 配置 | `app/core/config.py` | `BRIDGE_*` 一组开关，默认全关 |
| 模型 | `app/models/entities.py` `BridgeConnection` | 双方各一行，`connection_id` UNIQUE |
| 迁移 | `alembic/versions/e2b7c4d9f1a3_add_bridge_connections.py` | 新表 |
| 帧协议 | `app/services/bridge/protocol.py` | 纯函数；body 一律 base64；单帧上限 |
| 白名单 | `app/services/bridge/policy.py` | `DENY_PREFIXES` 先拒、`ALLOWED_ROUTES` 再许 |
| 就地派发 | `app/services/bridge/dispatch.py` | 构造 ASGI scope 直接调 `app(...)`，跨块转发 |
| 对端身份 | `app/services/bridge/identity.py` | `User.subject=bridge:<id>` + developer 密钥 |
| 出站客户端 | `app/services/bridge/client.py` | 请求关联、流式、超时、断线失败在途请求 |
| 重连 | `app/services/bridge/manager.py` | 进程级连接表；1s→…→`BRIDGE_RECONNECT_MAX_SECONDS` |
| 限流 | `app/services/bridge/ratelimit.py` | 按连接的令牌桶：发起侧 429、对端连续超限断开 |
| 隧道端点 | `app/services/bridge/tunnel.py` | 握手、身份、逐帧派发、审计、断开清理 |
| 管理 API | `app/api/v1/integrations/bridge.py` | 连线/测试/断开 + 远程 Agent/消息代理 + `WS /bridge/ws` |
| 远程审批 API | `app/api/v1/integrations/bridge_approvals.py` | 聚合待批、按连接代理批/拒/答 |
| 前端 | `frontend/src/features/bridge/BridgePanel.tsx`、`pages/administration/BridgePage.tsx` | 连接管理 / 远程 Agent / 远程待审批 |
| CLI | `sdk/python/agent_platform/cli.py` | `bridge list/connect/disconnect/test/agents/approvals/approve/reject` |
| 测试 | `tests/integrations/test_bridge.py`、`tests/platform/test_sdk_cli.py` | 白名单、协议、QPS、对端端到端（含 SSE 流）、CLI 参数 |

### 9.2 与设计稿的四处偏离（都是主动取舍）

1. **`connection_id` 用 uuid4 的 32 位 hex，不是 ULID。** 仓库没有 ULID 依赖；
   唯一性要求与 ULID 等价，可读性差异不影响协议。
2. **对端身份不做 `Membership`，直接建一把 developer 密钥。** 设计稿 §4.4 想要
   `User.subject = bridge:<id>` + `Membership(role=developer)`；但 `resolve_membership`
   是按 `principal.key_id`（密钥 id）匹配 `Membership.subject` 的，而密钥 id 是 uuid，
   要让两者相等就得给 Bridge 开一条特例。改成「建一把名为 `bridge:<id>` 的 developer
   密钥」后，复用同一条鉴权链，撤销连接 = 删密钥，效果等价且少一处特例。
3. **派发不是反向代理到本机端口，而是就地调用 ASGI 应用。** 少一次网络往返，
   也不用知道自己的 `base_url`（反代/多 worker 下经常不知道）。代价是要自己构造
   scope —— 见 `dispatch.py` 的模块说明。
4. **入站配对密钥必须是 admin 角色。** 派生身份是 developer；如果不限制出示密钥的角色，
   一把 viewer 密钥就能换来 developer 权限（提权）。这是设计稿没写、但必须补的一条。

### 9.3 P2 已补：限流、心跳、前端、CLI、远程审批

- **限流（`BRIDGE_QPS` / `BRIDGE_QPS_BURST`）**：发起侧每条连接一个令牌桶，超限直接
  429，请求不排到对端；对端侧同样有桶，超限回 `tunnel_response 429`，**连续
  `BRIDGE_RATE_LIMIT_STRIKES` 次**后主动 `close(4429)`，让对端走退避重连——这就是
  设计稿 §4.6 的「超限 429 并断开重连」。
- **心跳与延迟（`BRIDGE_HEARTBEAT_SECONDS`）**：出站客户端每 N 秒发一次 `ping`，
  对端回 `pong` 并刷新 `last_seen_at`。没有这条循环，空闲连接会被对端
  「2×心跳无帧即判死」误杀——这是 P2 之前的行为，现在有回归用例
  （`test_outbound_client_heartbeats_and_measures_latency`）。
  连接页会显示最近一次 RTT（`latency_ms`）。
- **前端连接页**（侧边栏「互联」）：建连 / 测试 / 断开、**跨连接的远程 Agent 聚合表**
  （连接名 + 搜索）、远程待审批。配对密钥只写不读，建连后不再展示。
- **Agent 列表单列「远程」**：远程 Agent 只以标签形式出现在单独一张卡里，不与本地
  混排；它们不可编辑/删除——本地没有对端的写权限。
- **远程审批（含 `ask_user_question`）**：审批页「待审批」顶部多一块「远程待审批」，
  普通工具批/拒；`ask_user_question` 渲染问题与选项表单，提交走 `answer`。
  数据走 `GET /api/v1/bridge/approvals`，决定走
  `POST /api/v1/bridge/connections/{id}/approvals/{approval_id}/(approve|reject|answer)`。
  隧道只放行审批的「查」与「批/答」，审批流定义与策略仍不过隧道。
- **CLI**：`agent-platform bridge list|connect|disconnect|test|agents|approvals|
  approve|reject`，与 SDK 的 `list_bridge_connections` / `bridge_decide` 共用同一套
  端点。

### 9.4 明确不做（与设计稿 §5 一致，不是缺口）

- **不做多连接聚合调度**：前端只把多条连接的 Agent **展示**聚合（一屏可见、可搜索），
  不把它们当成一个虚拟集群做路由或负载均衡。
- **不做联邦发现**：对端 Agent 不会自动出现，必须先建连接。
- **不做浏览器直连对端**：浏览器只打本机 API，本机转发。
- **不做 Agent → Agent 跨实例**：`ask_agent` / 子代理不参与。
- **不做 NAT 打洞 / 中继**：只支持「主动方出站」这一种拓扑。
- **不做跨实例凭据共享**：发起侧永远拿不到对端的 Secret / API Key。
- **`BRIDGE_ENABLED=false` 时**：管理面一律 403、隧道端点直接 `close(1008)`、
  启动不读表、不建连；既有测试不受影响。



