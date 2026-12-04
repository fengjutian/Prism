# 通用 webhook 通道

> 状态：**已实现（平台无关层）**
> 对标：Octop `infra/gateway/channels` + `bot_creators`

## 1. 做到哪一层

Octop 的渠道层包含：事件接入、平台签名校验、消息格式转换、回执、机器人创建器、
渠道推送。其中**只有"平台无关的那一层"能在没有凭据的环境里被真正验证**，
所以这里只做那一层，其余留给具体平台适配：

| 能力 | 状态 |
|---|---|
| 入站消息接入（HTTP） | ✅ |
| 外部用户 ↔ 会话绑定 | ✅ |
| 鉴权 / 租户 / 配额复用现有机制 | ✅ |
| 同步回复 | ✅ |
| 平台签名（钉钉/微信/Slack） | ✅ 钉钉 / 企业微信 / 微信公众号，见 [multi-channel-gateway.md](multi-channel-gateway.md) |
| 主动推送（outbound push） | ✅ 渠道回复走主动推送（同上） |
| 机器人创建器 | ❌ |

不做的部分没有假实现——需要真实凭据才能验证。平台适配层（验签、解密、去重、
主动回复）后来落在 [multi-channel-gateway.md](multi-channel-gateway.md)，本文只描述
平台无关的 webhook 入口。

## 2. 用法

```bash
curl -X POST -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"agent_id":"<id>","external_user_id":"staff-001","text":"今天有什么安排"}' \
  localhost:8000/api/v1/channels/webhook/messages

# => {"conversation_id":"...","run_id":"run_...","reply":"..."}
```

- `external_user_id` 是**外部平台里的用户标识**（钉钉 staffId、Slack user id…）；
- 同一个人在同一个渠道里始终落在**同一个会话**，上下文连续；
- 不同人、或同一个人在不同 Agent 下，会话互相隔离；
- 传入 `conversation_id` 可跳过绑定（外部系统自己管会话时用）；
- `channel` 字段默认 `webhook`，接入具体平台时填平台名，绑定按渠道区分。

## 3. 为什么同步返回

大多数 IM 平台要求即时回执。同步返回最简单，代价是**模型慢时这个请求就慢**——
调用方要自己设超时；需要异步的话应该改用 cron / 轮询运行记录，而不是在这里做长连接。

## 4. 会话绑定

表 `channel_links`：`(tenant_id, agent_id, channel, external_user_id) → conversation_id`，
**唯一约束**保证并发下不会给同一个人建出两个会话。

如果绑定的会话被删了，下次入站会清掉失效绑定并重建会话——不会因为一次手滑让用户永远收不到回复。

## 5. 边界

- 鉴权用标准 API Key（需要 `write:agents`），不另造一套密钥体系；
- 计入**每日运行配额**（按密钥统计）；
- 审计记录 `channel.inbound`（含渠道与外部用户标识，不含消息内容）；
- 消息长度受 `text` 字段限制（30000 字符）；
- 没有做**消息去重/幂等**：平台重试会导致同一条消息被处理两次（需要幂等键时再加）。

## 6. 测试

首次消息建会话与绑定；同一用户复用会话（消息累计）；不同用户/不同 Agent 隔离；
显式 `conversation_id` 跳过绑定；外部会话必须属于该 Agent；未知 Agent 404；
空文本与超长文本 422；自定义渠道名；viewer 403；跨租户 404；审计留痕；
Agent 删除后绑定失效。
