# 多渠道网关（钉钉 / 企业微信 / 微信公众号 / 飞书）

> 状态：**已实现（文本消息；P3 新增飞书与群聊 mention）**
> 对标：Octop `infra/gateway`（channel 配置与运行时）+ `api/routers/channels`
> 测试：`backend/tests/integrations/test_channel_gateway*.py`（43 个用例，含 L2 内部接口与飞书）
>
> 本文描述的渠道协议与调度已抽到独立包 `prism-gateway`。租户、去重、审计和配额留在宿主，
> 详见 [网关拆分设计](im-gateway-package.md)。群聊默认只有被 @ 才触发，由
> `CHANNEL_GROUP_ACTIVATION` 控制；L2 独立进程见该文 §12。

## 1. 问题

平台已经有一个"平台无关"的 webhook 通道：外部系统用 API Key 把消息发进来，
同步拿回 Agent 的回复。它解决的是"接得进来"，但没有解决**真实 IM 平台怎么接**：

- 钉钉/微信的请求没有我们的 API Key，只有平台签名；
- 事件格式是各家自己的 JSON / XML（企业微信还要 AES 解密）；
- 平台只等几秒，Agent 一次运行可能几十秒；
- 平台会重试，同一条消息不能跑两次 Agent。

这些都不是"再加一个 webhook 参数"能解决的，需要在网关里增加**平台适配层**。

## 2. 根因

把 IM 接入当成"一个 HTTP 端点"会同时踩三个坑：

| 坑 | 后果 |
|---|---|
| 用 API Key 当平台鉴权 | 平台根本不会带我们的 Key；关掉鉴权又等于公开执行入口 |
| 同步跑 Agent 再回复 | 超过平台回执窗口 → 平台重试 → 同一条消息跑多次 |
| 按 kind 绑定会话 | 同一 Agent 接两个钉钉组织时，同名 staffId 共享上下文 |

所以正确的分层是：**平台协议（验签/解密/投递）→ 事件去重 → 平台无关会话层**。
Octop 的 `channel.config` + `BaseChannel.parse_inbound` + `GlobalProcessor` 也是这个分层；
本实现借用了这个形状，但按本仓的租户/审计/配额模型重写，没有引入它的 gateway 运行时。

## 3. 方案

### 3.1 数据模型

`channels`：一个渠道实例。

| 字段 | 说明 |
|---|---|
| `agent_id` | 消息最终交给哪个 Agent |
| `kind` | `dingtalk` / `wecom` / `wechat` |
| `name` | 同一 Agent 下唯一，便于人区分两个钉钉组织 |
| `config_json` | 平台配置；**敏感字段是 AES-GCM 密文** |
| `enabled` | 停用后回调 404，不再接收 |

`channel_events`：入站事件去重与投递状态。

- 唯一约束 `(tenant_id, channel_id, event_id)`：平台重试时第二条插入失败，
  直接回 200，不再跑 Agent；
- `status` 取 `received / succeeded / failed / delivery_failed`；
- `error` 只存安全摘要，不存消息正文，也不存带 access_token 的 URL。

### 3.2 凭据只写不读

与 Secret 共用 `SECRETS_KEY`（AES-256-GCM），但 AAD 绑定
`channel:租户:渠道:字段`。把密文从 A 渠道搬到 B 渠道会解密失败，而不是悄悄生效。

- 创建/更新渠道要求先配置 `SECRETS_KEY`，否则 503，不降级成明文；
- 读接口只返回非敏感字段，以及 `secrets_set`（哪些密码字段已设置）；
- 更新时密码字段传空字符串 = 保持原值。

敏感字段：

| kind | 密码字段 |
|---|---|
| dingtalk | `client_secret` |
| wecom | `corp_secret`、`token`、`encoding_aes_key` |
| wechat | `app_secret`、`token`、`encoding_aes_key` |

### 3.3 一次消息的完整路径

```text
平台 POST /api/v1/channels/{id}/webhook
  → 适配器验签/解密，取出 text + external_user_id + event_id
  → 按渠道实例限流（默认 60 次/分钟）
  → channel_events 插入（唯一约束 = 幂等）
  → 立即 200
  → BackgroundTasks：开新 session → Agent 运行 → 平台接口主动推送回复
```

回复不走被动应答（企业微信/公众号被动回复要求 5 秒内返回），而是：

| kind | 回复通道 |
|---|---|
| dingtalk | 事件自带的 `sessionWebhook`（不需要额外的 access_token） |
| wecom | `cgi-bin/gettoken` → `message/send` |
| wechat | `cgi-bin/token` → `message/custom/send` |

access_token 进程内缓存，提前 5 分钟过期；发送遇到 `40014/42001` 失效一次后
清缓存重取并重试一次。

### 3.4 会话隔离

`ChannelLink.channel` 使用 `"{kind}:{channel_id 前 16 位}"`：

- 同一渠道里的同一个人 → 同一个会话，上下文连续；
- 两个钉钉组织 / 两个公众号即使 external id 相同，也互不串话；
- 不同 Agent 之间本来就隔离（`agent_id` 在唯一约束里）。

### 3.5 主动推送与连接检查

除了回复入站消息，渠道还可以**不运行 Agent** 直接给某个外部用户发文本：

| kind | 主动消息通道 |
|---|---|
| dingtalk | `oauth2/accessToken` → `robot/oToMessages/batchSend`（`robotCode` = AppKey） |
| wecom | `cgi-bin/gettoken` → `message/send`（`agentid` 来自配置） |
| wechat | `cgi-bin/token` → `message/custom/send`（48 小时交互窗口） |

这条路径适合定时提醒、审批通知一类的系统消息；它**不会**创建会话，也不消耗模型。
平台拒绝（用户不在可见范围、凭据失效）返回 502 `channel_delivery_failed`。

连接检查则用凭据换一次 access_token：

- 已保存渠道：`POST /agents/{id}/channels/{cid}/probe`；
- 保存前草稿：`POST /agents/{id}/channels/probe`，密码字段留空并带 `channel_id`
  时复用已保存密文；
- 结果 `{ok, detail, latency_ms}`；凭据错误是 `ok=false`，不泄露 secret。


## 4. 平台配置

### 4.1 钉钉（企业内部机器人，HTTP 回调）

1. 钉钉开放平台创建应用 → 添加机器人 → 消息接收模式选 **HTTP 回调**；
2. 回调地址填 `https://<你的域名>/api/v1/channels/<channel_id>/webhook`；
3. 在「渠道」页新建钉钉渠道，填 **AppKey / AppSecret**。

回调签名：

```text
sign = Base64(HMAC-SHA256(key=AppSecret, msg=timestamp + "\n" + AppSecret))
```

请求头 `timestamp`（秒或毫秒都接受）与 `sign` 必须同时正确，
时间戳偏离服务器 1 小时以上直接 401。

**不支持**：Stream 模式（长连接）、加密事件（`encrypt` 字段）、图片/文件。

### 4.2 企业微信（自建应用）

1. 企业微信管理后台 → 应用 → 接收消息 → 设置 API 接收；
2. URL 填 `https://<你的域名>/api/v1/channels/<channel_id>/webhook`，
   填一个 Token 与 43 位 EncodingAESKey；
3. 渠道页新建企业微信渠道，填 **CorpID、应用 Secret、AgentID、Token、EncodingAESKey**
   （必须与后台完全一致，否则保存时的 URL 验证会失败）；
4. 企业微信调用接口有可信 IP 限制：把服务器出口 IP 加到应用的「企业可信 IP」。

验签与解密：

```text
msg_signature = sha1(sort(Token, timestamp, nonce, Encrypt))
明文 = AES-256-CBC-Decrypt(EncodingAESKey, Encrypt)
       = random(16) + msg_len(4) + msg + CorpID
```

**不支持**：智能机器人（aibot）回调、群机器人入站、图片/文件。

### 4.3 微信公众号（服务号 / 订阅号）

1. 公众号后台 → 开发 → 基本配置 → 服务器配置；
2. URL 同上；Token 与 EncodingAESKey 与渠道配置一致；
3. 消息加解密方式可选**明文模式**或**安全模式**：
   - 明文：`signature = sha1(sort(Token, timestamp, nonce))`；
   - 安全：`msg_signature` + AES，`receive_id` 是 AppID；
4. 渠道页填 **AppID、AppSecret、Token、EncodingAESKey（可选）**。

回复走客服消息接口，需要用户最近 48 小时内与公众号有交互；未认证订阅号可能没有该权限。

**不支持**：模板消息、网页授权、个人微信（没有官方协议，本仓不做逆向接入）。

## 5. 接口

管理面（需要 `write:agents`；读需要 `read`）：

```bash
# 类型 / 表单字段
GET /api/v1/channel-kinds

# 列表 / 创建 / 读取 / 更新 / 删除
GET    /api/v1/agents/{agent_id}/channels
POST   /api/v1/agents/{agent_id}/channels
GET    /api/v1/agents/{agent_id}/channels/{channel_id}
PATCH  /api/v1/agents/{agent_id}/channels/{channel_id}
DELETE /api/v1/agents/{agent_id}/channels/{channel_id}

# 最近的回调记录（排障：平台有没有打进、回复有没有发出）
GET    /api/v1/agents/{agent_id}/channels/{channel_id}/events?limit=50

# 连接检查：保存前用草稿配置 / 保存后用已存凭据
POST   /api/v1/agents/{agent_id}/channels/probe
POST   /api/v1/agents/{agent_id}/channels/{channel_id}/probe

# 主动推送（不运行 Agent，204）
POST   /api/v1/agents/{agent_id}/channels/{channel_id}/messages
```

主动推送 body：

```json
{"external_user_id": "staff-001", "text": "部署已完成"}
```

- 钉钉填 staffId，企业微信填 UserID，公众号填 OpenID；
- 平台拒绝返回 502 `channel_delivery_failed`；
- 不创建会话、不写 `channel_events`，审计只记 `channel.pushed`（不含正文）。

连接检查会用凭据换一次平台 access_token，返回 `{ok, detail, latency_ms}`：

- 凭据错误是 `ok=false` + 平台安全摘要，不是 5xx；
- 保存前检查可以只传明文非敏感字段，密码字段留空并带上 `channel_id`，
  服务端复用已保存的密文；
- 结果写审计 `channel.probed`（只记成功/耗时，不记凭据）。

创建示例：

```bash
curl -X POST -H "Authorization: Bearer $API_KEY" -H "Content-Type: application/json" \
  -d '{"kind":"dingtalk","name":"客服钉钉","config":{"client_id":"dingxxx","client_secret":"***"}}' \
  localhost:8000/api/v1/agents/$AGENT_ID/channels
```

响应：

```json
{
  "id": "…",
  "kind": "dingtalk",
  "name": "客服钉钉",
  "enabled": true,
  "config": {"client_id": "dingxxx"},
  "secrets_set": ["client_secret"],
  "webhook_path": "/api/v1/channels/…/webhook"
}
```

公开回调（无 API Key，安全性由验签保证）：

```text
GET  /api/v1/channels/{channel_id}/webhook   # 企业微信/公众号 URL 验证
POST /api/v1/channels/{channel_id}/webhook   # 消息回调
```

## 6. 边界（不做什么）

- **只做文本**：图片、文件、语音、卡片消息直接忽略（回调仍回 200），不假装能处理；
- **不做被动回复**：统一"先 200 再主动推送"，避免 5 秒窗口；
- **不做失败重试**：`channel_events.status` 记录失败，运维可查；自动重试需要队列，
  当前是进程内 BackgroundTasks；
- **不做事件表清理**：去重记录会持续增长，按 `channel_events.created_at` 手工归档即可；
- **不做个人微信**：没有官方机器人协议，扫码登录依赖逆向客户端，稳定性和合规都不成立；
- **不做钉钉 Stream 模式**：需要长连接与协议帧，HTTP 回调已覆盖同一能力；
- **不做多渠道斜杠命令、媒体上传、机器人创建器**：这些是 Octop gateway 的下一层能力，
  依赖平台开放接口与真实凭据，单独排期；
- **不支持多实例内重放**：去重是数据库级（多实例有效），但后台任务只在接收请求的实例里跑；
  实例在"已 200、未处理"之间崩溃时事件会停在 `received`，不会自动续跑。

## 7. 安全

- 所有回调先验签/解密，再看 JSON/XML；签名失败 401/403，且不执行 Agent；
- 时间戳窗口 1 小时（钉钉），企业微信/公众号的 `timestamp` 由签名覆盖，不做额外窗口；
- 钉钉 `sessionWebhook` 只接受 `https://*.dingtalk.com`，避免把回复发到任意地址；
- 配置读取只返回非敏感字段；错误信息不回显凭据与消息正文；
- 审计 `channel.inbound` 只记渠道、事件 id、会话/运行 id 与状态，不记文本；
- 回调按渠道限流（默认 60 次/分钟），防止回调地址泄露后被刷；
- 回调体积上限 1 MiB。

## 8. 测试

`backend/tests/integrations/test_channel_gateway.py`（31 个用例）：

- 渠道 CRUD：密文落库、响应不含明文、密码字段留空保持原值、重名 409、删除；
- 未配置 `SECRETS_KEY` → 503；配置不合法 → 422 且不回显提交的 secret；
- RBAC：viewer 可读不可写；跨租户访问 404；
- 钉钉：正确签名跑 Agent 并调用 `sessionWebhook`、错误签名 401、重复 msgId 只跑一次、
  非文本事件忽略、停用渠道 404、审计不含正文、事件排障接口只返回状态；
- 企业微信：URL 验证解密 echostr、加密消息验签 → token → `message/send`、
  错误签名 403、receive_id 不匹配 400；
- 微信公众号：明文 URL 验证、明文消息回复、安全模式解密 + 回复、错误签名 403；
- 连接检查：已保存渠道换 token、凭据错误 `ok=false` 且不回显 secret、草稿检查复用
  已保存密码、viewer 无权检查；
- 主动推送：钉钉走 oAuth + batchSend、企微走应用消息、停用渠道 409、平台错误映射
  502，且不创建会话。

出站 HTTP 用 monkeypatch 模拟，不需要真实平台凭据；真实网络、企业可信 IP、
公众号权限仍需按第 4 节人工联调。
