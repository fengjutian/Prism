# WebSocket 网关（后端）

> 对标：Octop 的 `infra/gateway`（WS 网关；本仓此前只有 SSE，见
> [octop-feature-inventory.md](../planning/octop-feature-inventory.md) §8「网关与多渠道」）
> 状态：**已实现（默认关闭）** —— 开关 `WS_ENABLED`（`backend/app/core/config.py:517`）；
> 后端与**前端接入**都已落地：前端有 WS 客户端与传输层，**SSE 仍是主通道**
> （WS 要服务端开关打开**且**前端手里有 token 才启用）
> 目标版本：V0.3（半成品缺口补齐计划 W3 第 18 项，见 [gap-closing-plan.md](../planning/gap-closing-plan.md)）
> 关联：[multi-channel-gateway.md](multi-channel-gateway.md)（多渠道主动推送）、
> [slash-commands.md](../conversations/slash-commands.md)（命令目录）

## 1. 问题

SSE 是**单向**的：服务端 → 客户端。要发一条消息，客户端必须另开一个 HTTP 请求。
于是前端一次对话要同时维护两条通道：

- `frontend/src/api.ts:765` 的 `streamMessage` —— POST 消息、读 SSE 流；
- `frontend/src/api.ts:783` 的 `resumeRunStream` —— GET 回放、读 SSE 流。

具体代价有四处：

1. **两条连接、两套错误处理**：发消息的失败是 HTTP 状态码，收事件的失败是流里的
   `error` 事件，两边的失败路径不一样，前端得分开写。
2. **帧格式要手工解析**：SSE 的事件名在 `event:` 行里、数据在 `data:` 行里，
   `frontend/src/api.ts:732` 的 `consumeSse` 得自己切块、拼行、再交给
   `frontend/src/api.ts:705` 的 `handleSseChunk` 解析 `type`。
3. **断线续传拿不回增量文本**：增量文本不落库（`backend/app/services/execution/run_stream.py:12`
   的模块说明），所以重连只能拿到生命周期事件与最终消息，断流前已经流出的那段文字
   永远拿不回来。
4. **没有一条「服务端能主动推给浏览器」的长连接**：多渠道网关能主动推送，
   但那条通道通向 IM 平台，不通向浏览器。

## 2. 根因

四件事叠在一起，每一件都挡住了「加一条 WS 路由」这件事：

1. **中间件不覆盖 WS。** `backend/app/api/middleware.py:38` 的
   `RequestContextMiddleware` 是**纯 ASGI**，`scope["type"] != "http"` 直接透传。
   → WS 连接**没有** request_id、**没有**访问日志、**租户 contextvar 不会被 reset**。
   租户不 reset 是最危险的一条：`backend/app/core/tenancy.py:20` 的
   `set_tenant()` 写的是 contextvar，漏掉 `reset_tenant()` 就会把上一条连接的租户
   带给下一条，而 ORM 层的过滤（`backend/app/db/tenancy.py:42` 的
   `with_loader_criteria`）正是读这个 contextvar —— **会串租户**。
2. **CORS 也不覆盖 WS。** `CORSMiddleware` 同样只管 http scope → **WS 握手不受
   CORS 保护**，任意站点都能对本机 WS 发起连接，必须自己校验 `Origin`。
3. **鉴权是 HTTP 形状。** `backend/app/api/deps.py:77` 的 `get_principal` 从
   `Authorization` / `X-API-Key` 头取凭据，而浏览器的 `WebSocket` API
   **不能自定义请求头** → 只剩 query、子协议、Cookie 三条路。
4. **事件总线默认在进程内。** `backend/app/services/execution/run_stream.py` 的 `RunHub`
   默认仍是内存总线；配置 `RUN_STREAM_BACKEND=redis` 后才启用 Redis pub/sub 跨副本扇出。
   运行结束时会 `discard`，回放端点通过 `RunHub.attach()` 订阅在途 run。

## 3. 方案

### 3.1 两个端点

| 端点 | 作用 | 需要的权限 |
|---|---|---|
| `WS /api/v1/ws/stream?token=<凭据>&conversation_id=<id>` | 发消息 + 收事件的主通道 | `write:agents` |
| `WS /api/v1/ws/runs/{run_id}/events?token=<凭据>&after=<游标>` | 订阅**已存在**的运行 | `read` |

实现分别在 `backend/app/api/v1/integrations/ws.py:164` 与 `backend/app/api/v1/integrations/ws.py:319`。

### 3.2 帧格式：平铺，与 SSE 事件字典一致

服务端 → 客户端：

```json
{"type": "delta", "text": "你好", "seq": 3}
```

**与 SSE 的事件字典同构**，只多一个 `seq`。前端只需把「从 SSE 文本帧解析 type」
换成「从 WS JSON 帧读 type」，其余分发逻辑一行不改。

`seq` 是**自造**的续传游标（WS 没有 SSE 的 `id:` / `Last-Event-ID` 语义），
两个端点的口径不同，且必须说清楚：

- 主通道 `/ws/stream`：`seq` 是**连接内自增**。增量文本不落库，没有全局序号可用，
  只能按连接计数。
- 回放通道 `/ws/runs/{id}/events`：`seq` 是**落库序号**（`RunEvent.seq`），
  与 `after` 游标同一口径，可以直接拿去续传。

客户端 → 服务端：

```json
{"type": "message", "content": "你好", "mode": "ask"}
```

`attachments` 与 SSE 的 `MessageCreate` 同构（同样的 base64 附件格式）。
非 `message` 类型的帧、非法 JSON、空内容，都会回一帧
`{"type": "error", "code": "validation_error", "message": "..."}`，**连接保持打开**。

### 3.3 握手三道闸

按顺序过，任何一道不过都直接 `close()`，**不抛异常**：

1. **开关**：`settings.ws_enabled` 为假 → `close(1008)`。
2. **Origin**：`backend/app/services/identity/ws_auth.py:53` 的 `origin_allowed()` 用
   `settings.cors_origins`（`backend/app/core/config.py:101`）与
   `settings.cors_origin_regex`（`backend/app/core/config.py:112`）校验
   `websocket.headers["origin"]` —— **与 HTTP 的 CORS 同一份配置**，免得两处白名单
   各说各话。不过 → `close(1008)`。
   *没有 `Origin` 头则放行*：浏览器发起的 WS 握手一定带 `Origin`，没有它的只可能是
   CLI、桌面壳、服务端调用这类非浏览器客户端。
3. **凭据**：query 上的 `token` → `backend/app/services/identity/ws_auth.py:86` 的
   `authenticate_ws()` → 复用 `backend/app/api/deps.py:33` 的
   `authenticate_credentials()`（session token / JWT / API Key 三路分流，
   与 HTTP 同一份逻辑，不写第二遍）。不过 → `close(1008)`。

### 3.4 租户、request_id、访问日志：自己写

`backend/app/api/v1/integrations/ws_observability.py` 的 `_ws_context()` 是 WS 自己的请求上下文：

- 起一个 `req_<hex>` 的 request_id，写进 `request_id_var`；
- `set_tenant(None)` 起手、`reset_tenant()` 收尾 —— **必须成对**；
- `principal_key_id_var` / `run_id_var` 一并起收。

访问日志由同一模块的 `_log_connection()` 写入：
中间件不覆盖 WS，结构化日志里的 `request_id` 由日志格式化器从 contextvar 取，
所以只要 contextvar 在位，日志就能和 HTTP 的日志对上。

### 3.5 权限：viewer 被拒，跨租户 404

WS 路由没有 `Depends(require_permission)`，权限点要自己判
（`backend/app/services/identity/ws_auth.py:111` 的 `require_ws_permission`）：

- 主通道要 `write:agents`，**viewer 直接被拒**（`close(4403)`）——发消息会写会话、
  会花 token，本来就需要写权限；
- 回放通道要 `read`。

**跨租户的会话 / run 按「不存在」处理**（`close(4404)`，不是 403）：
`backend/app/db/tenancy.py:6` 说明 ORM 的租户过滤会作用到 `Session.get()`，
所以别的租户的会话根本查不出来，也**不泄露「这个 id 是否存在」**。

### 3.6 编排抽成一份，SSE 与 WS 共用

`backend/app/services/execution/run_stream.py:139` 的 `start_run_stream(...)` 把原先长在
`backend/app/api/v1/conversations/messages.py` 的 SSE 路由里那套编排搬了出来：

```
hub.create(run_id) → subscribe() → create_task() → publish() → close() → discard()
```

**先 `subscribe()` 再 `create_task()`** 这个顺序必须保留：Mock provider 可能在
响应开始迭代前就跑完，届时事件会被发进「还不存在的订阅者」而丢失。

回放侧对应 `backend/app/services/execution/run_stream.py:223` 的 `replay_run_events(...)`，
与 `backend/app/api/v1/execution/run.py:94` 的 SSE 回放同一套口径（游标、轮询间隔
`run_stream_poll_seconds`、最长跟随 `run_stream_max_seconds`）。

### 3.7 断开只退订，不取消运行

沿用现有 SSE 语义：客户端断开 → 退订 → **运行照样跑完并落库**，之后用
`/runs/{id}/events/stream` 回放。WS 侧靠两点保证：

- 运行跑在独立的 `asyncio.Task` 里，自带数据库会话；
- 主通道的生成器在 `finally` 里 `aclose()`（显式关闭，不是等 GC），
  保证退订及时发生。

### 3.8 ⚠️ 凭据走 query 的泄漏面

**这是本方案最需要被看见的代价。** 浏览器的 `WebSocket` API 不能自定义请求头，
所以凭据只能落在 URL 的 query 上。这会带来：

| 泄漏面 | 说明 |
|---|---|
| 浏览器历史 | URL 进地址栏、前进后退历史；关掉标签页也不等于清掉 |
| 代理 / Web 服务器 access log | nginx 的 `$request` 默认**带 query**；反代与应用日志同理 |
| Referer | 页面之后跳到别的站点时，完整 URL（含 query）会作为 Referer 发出去 |
| 开发者工具 / 抓包 | 网络面板里明文可见 |
| 截图 / 录屏 / 工单 | 复制链接就带上了凭据 |

对应的处置：

- **生产环境应走一次性票据**（短时效、一次性、只能用一次）。**本批不做**，
  留作后续；做的时候票据应当取代 query 上的长期凭据。
- 过渡期：只把**短时效**的 session token 放进 query；关掉反向代理 access log 里的
  query 记录；把 WS 部署在受信网络后面。
- **不要**把长期 API Key（`oak_` 前缀）放进 query —— 它没有过期时间，泄漏即长期有效。
- 前端不得把带 token 的 WS URL 写进日志、埋点或错误上报。

### 3.9 接线

`backend/app/main.py` 里加一行即可（FastAPI 的 WebSocket 路由**不进 OpenAPI**，
`backend/tests/platform/test_openapi.py` 不受影响）：

```python
from app.api.v1.integrations.ws import router as ws_router
app.include_router(ws_router)
```

### 3.10 前端接入（SSE 仍是主通道）

三个新文件 + 两处接线：

| 文件 | 职责 |
| --- | --- |
| `frontend/src/features/chat/transport/wsClient.ts` | WS 客户端：URL 构造、连接状态机、帧收发。17 条用例 |
| `frontend/src/features/chat/transport/wsTransport.ts` | 帧 → `StreamHandlers` 的适配层（与 SSE 一一对应） |
| `frontend/src/features/chat/transport/wsTransport.test.ts` | 6 条用例：映射、结束信号、异常关闭 |

**启用条件（两个都要满足）**：

1. 服务端 `WS_ENABLED=true` —— 前端从 `GET /api/v1/version` 的 `ws_enabled` 读
   （部署属性，单一事实源，不用前端另配一个开关）；
2. 前端手里**有 token**——WS 握手的凭据只能走 query，而 **cookie 会话模式下前端
   故意不把 token 存进 sessionStorage**（那正是 cookie 会话要消掉的 XSS 窃取面）。

第 2 条不满足时**自动走 SSE**，用户不需要做任何选择。

**为什么不重连**：后端「断开只退订、不取消运行」，重连策略由上层决定。
连接异常关闭 → `sendMessageOverWs` **抛错** → 上层沿用既有的 SSE 回放兜底
（`resumeRunStream`），语义与 SSE 路径完全一致。

**脏帧只丢自己**：收到非法 JSON 只忽略这一帧，不把整条连接打死。

## 4. 边界

- **默认关闭**：`WS_ENABLED` 不开时，握手直接 `close(1008)`，对现有回归零影响。
- **双通道并存**：服务端是广播语义，不会「抢事件」；重复只发生在客户端同时订阅
  两条通道时。前端要用 store 的 `busy` 状态二选一。前端**一次只走一条通道**
  （`stores/chat/index.ts` 的 `send` 里二选一，不同时开）。
- **WS 与 cookie 会话模式不兼容**：握手凭据只能走 query，而 cookie 模式下前端
  没有 token。此时自动回落 SSE（见 §3.10）。
- **事件总线可切换**：默认 `RunHub` 在进程内；开启 `RUN_STREAM_BACKEND=redis` 后，
  WS 回放通道可跨副本收到在途增量文本。
- **增量文本不落库**：断线拿不回断流前那段文字，WS 与 SSE 在这一点上完全一样。
- **`seq` 口径按端点不同**：主通道是连接内自增，回放通道是落库序号。
- **回放通道是 DB 轮询**：轮询间隔与最长跟随时间沿用 `run_stream_poll_seconds`
  与 `run_stream_max_seconds`，超时以 `stream.end(reason="timeout")` 收尾。
- **关闭码**：`1008` 策略拒绝（开关关闭 / Origin 不可信 / 凭据无效）、
  `4403` 权限不足、`4404` 资源不存在（含跨租户）、`4429` 触发限流。

## 5. 测试

`backend/tests/integrations/test_ws_gateway.py`（17 个用例）覆盖：

- 无 token / 无效 token 握手被拒；开关关闭时被拒；
- Origin 校验：陌生站点被拒、白名单站点放行；
- 带 token 握手成功并收到 `run.started`；
- 发消息后依次收到 `delta` / `completed`，`seq` 逐帧自增；
- 非法帧回 `validation_error` 且连接保持可用；
- **断开后运行仍跑完**（查 run 最终状态，口径同
  `backend/tests/conversations/test_sse_resume.py:73`）；
- viewer 被拒（`4403`）；跨租户会话 `4404`；
- 回放通道：已落库事件回放、`after` 游标生效、未知 run `4404`。

## 6. 明确不做

- **不做一次性票据**：query token 的泄漏面如实写在 §3.8，但票据本身留作后续。
- **不做自动重连**：断线由上层走 SSE 回放兜底，不做指数退避重连。
- **默认不走 Redis**：进程内总线仍是默认行为；Redis 扇出需显式开启。
- **不提供跨租户/无鉴权的任意订阅**：回放通道仍要求 run 存在并通过鉴权；
  已落库事件按游标回放，在途增量文本由 hub 补发。
- **不改 SSE 路由**（现在是 `backend/app/api/v1/conversations/messages.py`）：它改用
  `start_run_stream(...)` 是主线的一处改动；本批只把共用逻辑抽出来，不动那个文件。
- **不碰 `docs/api-contract.md`**：FastAPI 的 WebSocket 路由不进 OpenAPI，
  接口契约里没有 WS 端点。
- **不做二进制帧**：只接受文本帧（二进制帧回 `validation_error`）。
- **不做心跳 / ping-pong 保活**：靠 TCP 与反向代理的空闲超时。
