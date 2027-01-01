# IM 渠道网关独立包（prism-gateway）

<!-- acceptance: im-gateway-compose status: implemented_pending_env -->
验收状态：**真实 compose 双容器闭环未跑通**（[验收证据](../../acceptance/evidence/im-gateway-compose.md)）

<!-- acceptance: im-gateway-media status: planned -->
验收状态：**语音/文件/视频解析未做**（[验收证据](../../acceptance/evidence/im-gateway-media.md)）

> 状态：**P0 已实现，P1 部分落地，P2 独立进程已接，P3 飞书/mention/注册已接**（`packages/gateway/` 独立包 + 三个平台迁移 + backend 接线；
> P1 已做：非文本消息以 `unsupported_parts` 降级、宿主回可解释提示、媒体落盘接口/实现与边界测试；
> P1 已做：非文本降级、媒体落盘接口/实现、四平台入站图片下载 + Agent 图片输入（L1 与 L2，`CHANNEL_MEDIA_ENABLED=true`）；
> P1 未做：语音/文件/视频解析；P2 已做：`prism-gateway serve` + 服务签名内部接口 + 单测，
> 未跑 compose 双容器实链路；P3 已做：飞书适配器、群聊 mention 策略、`register_channel_kind`，
> 飞书真实应用联调未做，见 §8）
> 对标：[octop-gateway](https://github.com/TencentCloud/octop-gateway)（TencentCloud，MIT）——
> 它把 10 个 IM 平台收敛成 `BaseChannel` + `ChannelManager` + 统一 `InboundMessage` / `MessageEvent`
> 的**独立 pip 包**，宿主只写一个 async processor。
> 起点：[multi-channel-gateway.md](multi-channel-gateway.md)（本仓现有多渠道网关：文本 / 验签 / 去重 /
> 主动推送，31 个用例）、[webhook-channel.md](webhook-channel.md)（平台无关的通用 webhook 通道）。

## 0. 先正名：这是本仓第三个“网关”

| 名字 | 代码位置 | 管什么 | 本文关系 |
|---|---|---|---|
| AI 网关 | `backend/app/services/model_providers/gateway.py` | 出站调模型：选路、重试、熔断、token 配额 | 无关 |
| 工具网关 | `backend/app/services/tooling/core/gateway.py` | 受控执行链：Schema → 策略 → 审计 → 执行 | 无关 |
| **IM 渠道网关** | **本文，新增 `packages/gateway/` 独立包** | **入站 IM 平台：验签、解析、调度、回复、推送** | 就是它 |

为了避免和 `GATEWAY_*`（AI 网关的熔断/路由开关）撞车，本包的**包名**与**环境变量前缀**都和它分开：

- 发行名 `prism-gateway`，导入名 `prism_gateway`，CLI `prism-gateway`；
- 环境变量前缀 `CHANNEL_GATEWAY_*` / `CHANNEL_MEDIA_*`。

## 1. 问题

现有的多渠道网关是**做在 backend 内部**的一层（`backend/app/services/channels/`），能力已经对：
平台签名、AES 解密、事件去重、先 200 再推送、主动推送、连接检查。但它的形状限制了三件事：

1. **复用不了**。适配器契约直接依赖宿主的运行时：`from fastapi.responses import PlainTextResponse`
   （`adapters/base.py:14`）、`from app.core.errors import AppError`、`pydantic` 配置模型、
   `app.services.channels.delivery`（httpx + `app.core.config.settings`）。
   想把这三个适配器装进另一个 Python 服务，得先把 FastAPI 和整个 `app` 包一起搬过去。
   它现在**不是库，是应用的一部分**。
2. **只认文本**。`InboundEvent` 只有 `event_id / external_user_id / text / reply_data` 四个字段
   （`types.py:25`）；非文本事件在 `parse` 里统一返回 `None`（表示“合法但不需要回复”），
   回调照样 200。对平台侧用户来说就是**已读不回**，而我们在日志里也看不出丢了什么。
3. **调度是 FastAPI 的 `BackgroundTasks`**。没有并发上限、没有单条超时、没有优雅停机；
   进程在“已 200、未处理”之间崩溃时事件停在 `received` 永不续跑——
   [multi-channel-gateway.md](multi-channel-gateway.md) §6 自己把这条列为已知边界。

另外两处是“想加就得改后端”的结构性问题：

4. **加一个平台 = 发一个后端版本**。注册表 `_ADAPTERS` 在 backend 进程里（`adapters/base.py:107`），
   第三方没法以插件形式接入，飞书、QQ、Telegram 都只能进主干。
5. **没有“一个 Agent 对多个渠道实例”的广播概念**。`push` 只能拿 `channel_id` 一个个发，
   定时提醒要推给 5 个群就得在业务层循环。

## 2. 根因

平台协议（验签 / 解密 / 收发）与平台无关的治理（租户、去重、审计、配额、会话绑定、跑 Agent）
**被放在了同一层，而且这一层是 FastAPI + SQLAlchemy 的进程内代码**。所以：

- 协议部分无法单独测试、单独发布、单独扩容；
- 想换一种宿主导航（CLI、独立服务、别的框架），协议部分跟着整个应用走；
- 平台适配的“能力差异”（文本长度、是否支持流式、是否支持媒体）没有地方声明，
  只能散落在各适配器的 `clip_reply` 与 `return None` 里。

正确的切分是两层，且**包不知道宿主存在**：

```text
宿主（backend 进程 / 独立 gateway 进程）
  ├─ 治理层：租户、去重（DB 唯一约束）、审计、配额、会话绑定、AgentRuntime
  │     只认 InboundMessage / MessageEvent，不知道钉钉和微信的区别
  ▼
prism_gateway（独立 pip 包，无 DB、无 FastAPI、无 app.*）
  ├─ ChannelManager：有界队列、worker、超时、限流、切分、广播
  ├─ BaseChannel   ：verify / parse_inbound / send / push / probe
  ├─ MediaBackend  ：附件落盘（接口先留）
  └─ channels/*    ：平台适配器（只依赖 stdlib + httpx + pydantic + defusedxml）
```

这条边界的检验方式很土但有效：**`pip install prism-gateway` 之后，不装 FastAPI、不连数据库，
也能对着真实平台跑通验签与解析**。

## 3. 方案

### 3.1 包的硬约束（CI 卡住，不靠自觉）

| 约束 | 检查方式 |
|---|---|
| `prism_gateway` 不得导入 `fastapi` / `sqlalchemy` / `app.*` | `packages/gateway/tests/test_boundary.py` 用 AST 扫全部源码 |
| 包内不出现租户语义 | 只有不透明 `ChannelRef`，没有 `tenant_id` 字段 |
| 包不读环境变量、不读配置文件 | 配置对象全部由宿主构造后注入 |
| 包不做去重 / 审计 / 配额 | 这些必须留在宿主（多副本时只有数据库说了算） |
| 顶层依赖只有 `httpx` / `pydantic` / `defusedxml` | `pyproject.toml`；`[server]` extra 才允许 `uvicorn` |

`fastapi` 只在 `prism_gateway.server`（P2 的独立进程模式）里出现，且是 extra。

### 3.2 目录

```text
packages/gateway/                # 独立包，自带 pyproject 与测试
  pyproject.toml                # name = "prism-gateway", src layout, setuptools
  README.md                     # 安装 + 最小 echo 示例（照 octop-gateway 的 README 结构）
  src/prism_gateway/
    __init__.py                 # 只导出公共契约，不导出适配器实现
    models.py                   # ChannelRef / Subject / ContentPart / InboundMessage
                                #   / MessageEvent / OutboundContent / ChannelCapabilities
    channel.py                  # BaseChannel 抽象基类
    manager.py                  # ChannelManager：队列、worker、超时、切分、广播
    registry.py                 # register_channel_kind / get_channel_kind / channel_kinds
    media.py                    # MediaBackend 协议 + FileSystemMediaBackend
    constraints.py              # TokenBucket / with_timeout / typing 心跳
    signing.py                  # 纯函数：HMAC-SHA256、SHA1 签名、AES-256-CBC + PKCS7
    errors.py                   # GatewayError / ConfigError / DeliveryError / BusyError
    transports.py               # 统一 httpx.AsyncClient（超时、代理、不自动重试）
    channels/
      dingtalk.py               # 从 backend 迁移
      wecom.py                  # 从 backend 迁移
      wechat.py                 # 从 backend 迁移
      feishu.py                 # P3
    server/                     # [server] extra，P2
      app.py                    # ASGI：/channels/{id}/webhook、/healthz、/metrics
      relay.py                  # 调后端内部 API 的客户端（服务签名）
  tests/
```

迁移原则：**搬的是代码，不是复制**。backend 侧的 `adapters/` 在同一个 PR 里删掉，
不留“开关切回旧实现”的 fallback——两套实现并存是这类重构最常见的烂尾方式。

### 3.3 核心契约

```python
@dataclass(frozen=True)
class ChannelRef:                     # 宿主的不透明句柄，包不解释 tenant
    channel_id: str
    kind: str
    label: str = ""

@dataclass(frozen=True)
class Subject:                        # 平台侧的发件人 / 群
    external_id: str
    is_group: bool = False
    display_name: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

@dataclass(frozen=True)
class ContentPart:                    # 统一的内容部件，先支持这五种
    kind: Literal["text", "image", "file", "audio", "video"]
    text: str = ""
    url: str = ""
    filename: str = ""
    media_type: str = ""
    size: int = 0

@dataclass(frozen=True)
class InboundMessage:
    channel: ChannelRef
    event_id: str                     # 平台事件 id，宿主用它做去重键
    subject: Subject
    text: str
    parts: tuple[ContentPart, ...] = ()
    reply_context: Mapping[str, Any] = field(default_factory=dict)  # 钉钉 sessionWebhook 之类
    received_at: datetime = ...
    unsupported_parts: tuple[str, ...] = ()   # 明确告诉宿主“这条里有我处理不了的东西”

class MessageEvent:                   # 处理器 yield 的东西
    @classmethod
    def delta(cls, text: str) -> MessageEvent: ...
    @classmethod
    def text(cls, text: str) -> MessageEvent: ...          # 一段完整文本
    @classmethod
    def completed(cls) -> MessageEvent: ...
    @classmethod
    def error(cls, message: str) -> MessageEvent: ...      # 终止事件
```

处理器签名与 octop-gateway 一致：

```python
Processor = Callable[[InboundMessage], AsyncIterator[MessageEvent]]
```

`ERROR` 是**失败的终止事件**：消费者读到就立即停止并显式关闭生产者；清理写在生产者的
`finally` 里，超时 5 秒、失败只记日志。持久化的失败历史必须在 yield `ERROR` 之前写好，
因为之后不会再有事件（这条语义照抄 octop-gateway，它比“静默结束”好排查）。

`BaseChannel` 的方法表：

| 方法 | 用途 | 必需 |
|---|---|---|
| `validate(config) -> dict` | 校验并归一化配置（密码字段不参与回显） | ✅ |
| `verify(query, headers)` | URL 验证（企业微信 / 公众号的 GET） | 可选 |
| `parse_inbound(headers, query, body)` | 验签 + 解析 → `InboundMessage` / `VerificationChallenge` / `None` | ✅ |
| `send(message, content)` | 回复入站事件（可用 `reply_context` 里的临时路由） | ✅ |
| `push(subject_id, content)` | 主动消息（只能用应用级凭据） | 可选 |
| `probe()` | 连通性检查 | 可选 |
| `capabilities` | `streaming / media / max_chars / max_bytes / typing` | ✅（有默认值） |
| `start()` / `stop()` | 长连接类平台（飞书 WS、QQ WS）用 | 可选 |

与现状的差别只有两处，但都很关键：入站从 `InboundEvent`（只有 text）变成 `InboundMessage`
（带 parts 与能力标记）；出站从 `send(config, event, text)` 变成 `send(message, content)`，
配置不再作为参数层层传递——**渠道实例自己持有配置**，由 `manager.attach(channel)` 注入。

### 3.4 一次入站消息的完整路径

```text
平台 POST /api/v1/channels/{id}/webhook
  → 宿主路由：按 id 取渠道（跨租户显式声明）+ 切租户上下文
  → channel.parse_inbound(headers, query, body)      # 包：验签/解密/归一化
  → 宿主：渠道级限流 → channel_events 插入（唯一约束 = 幂等）
  → 立即 200
  → manager.dispatch(channel, message)               # 包：有界队列 + worker
  → 宿主 processor：AgentRuntime().respond(...) → yield text/completed
  → manager：聚合 delta（能力不允许流式时）→ 按 max_chars 切分 → channel.send(...)
  → 宿主回写 channel_events.status
```

四条不变量：

1. **先 200 再跑 Agent 不变**。变的只是“后台”从 `BackgroundTasks` 换成 manager 的 worker：
   有并发上限、有单条超时、能优雅停机。
2. **幂等仍由数据库唯一约束裁决**。manager 内部只有一个进程内 LRU 快路径，
   多副本时各自不一致是正常的——正确性不建立在内存上。
3. **队列满 = 503 + `Retry-After`**，不是 200 丢弃。平台会重试，丢消息比慢更糟；
   这与现有“重复事件回 200”不冲突：那是**已经处理过**，这是**还没排上队**。
4. **超时不是静默**。单条超过 `CHANNEL_GATEWAY_MESSAGE_TIMEOUT_SECONDS` 时
   yield `ERROR`，宿主把 `channel_events.status` 写 `failed` 并记原因摘要——
   崩溃时最多停在 `received`，但运行中的卡死能被看见。

### 3.5 出站：能力声明驱动，而不是每个适配器各写一遍

```python
@dataclass(frozen=True)
class ChannelCapabilities:
    streaming: bool = False      # 平台能否边生成边发（飞书卡片才可能为 True）
    media: bool = False          # 能否发图片/文件
    max_chars: int = 4000        # 按字符
    max_bytes: int = 0           # 按字节（企微是字节口径）；0 = 不限制
    typing: bool = False         # 是否有“正在输入”
```

- v1 四个平台全部 `streaming=False`：宿主只在 `completed` 时调一次 `send`，
  `delta` 由 manager 聚合，**不会**把半截文本发出去。
- 超长切分收归 manager：适配器不再各自 `clip_reply`（现在 `MAX_REPLY_CHARS = 4000`
  写死在 `adapters/base.py:21`，而企微与微信的正文上限都是 2048 **字节**量级——
  一刀切 4000 字符对它们其实已经超限）。
- `typing` 四个平台都没有，接口留好，manager 每 4 秒打一次、结束即取消。

### 3.6 媒体：接口先立，实现后补

照 octop-gateway 的 `MediaBackend` 三方法：

```python
class MediaBackend(Protocol):
    async def save(self, part: ContentPart, ref: ChannelRef) -> StoredMedia: ...
    def open(self, stored: StoredMedia) -> AsyncIterator[bytes]: ...
    async def delete(self, stored: StoredMedia) -> None: ...
```

默认 `FileSystemMediaBackend`：路径 `CHANNEL_MEDIA_DIR/<channel_id>/<yyyy-mm>/<ulid>`，
**文件名不用平台给的**（路径穿越 + 重名 + 编码问题一次解决），扩展名由 `media_type` 白名单映射。

v1 只落“接口 + 落盘实现”，入站图片/文件的下载与解析在 P1 之后单独排期。在此之前行为不是静默丢弃，而是
`parse_inbound` 返回带 `unsupported_parts=("image",)` 的消息，宿主可以回一句
“暂不支持图片”——这是**能解释的降级**，不是已读不回。

### 3.7 约束：限流 / 超时 / typing

| 约束 | 默认 | 归属 |
|---|---|---|
| 每渠道令牌桶 | 60 次/分钟 | 包（`constraints.TokenBucket`），宿主可覆盖 |
| 单条处理超时 | 120 秒 | 包（`asyncio.wait_for`），超时 → `ERROR` |
| 队列深度 | 100 / 渠道 | 包，满 → `BusyError` → 宿主回 503 |
| worker 数 | 2 / 渠道 | 包，`CHANNEL_GATEWAY_WORKERS` |
| typing 心跳 | 4 秒 | 包，能力为真才启用 |
| 出站重试 | 0（除 token 失效重取一次） | 包，这已是现状语义 |

### 3.8 群聊策略：只做两项，其余明确不做

octop-gateway 的 `group_context`（visibility / activation / history / owner 限制）解决的是
“群里什么时候该回、谁能用命令”，但其中一半依赖它的 harness。本仓现状是**群里每句都回**，
P3 只补两项：

- `activation: mention | always`：群聊默认 `mention`（被 @ 才触发），私聊恒为 `always`。
  已落地：适配器把 `is_group` / `mentioned` 放进 `Subject.metadata`，宿主按
  `CHANNEL_GROUP_ACTIVATION` 在写 `channel_events` 之前丢弃；飞书按 `mentions` 判断，
  钉钉群消息本身就是 @ 触发，固定 `mentioned=true`。
- `owner_ids` 限制斜杠命令：复用现有 `slash.py` 的判定，非 owner 的命令静默丢弃。
  **未做**，留到有具体客户需求时再接。

`history` 被动上下文缓冲、`owner_tools_only`（工具白名单下沉到运行时）**不做**：
它们必须由 `agent_runtime` 配合，一个网关包单独做不到，硬做就是假承诺。

### 3.9 两种宿主

**L1 进程内（P0–P1，默认形态）**

```python
# backend/app/services/channels/runtime.py（新增，很薄）
manager = ChannelManager(
    processor=agent_processor,              # 跑 AgentRuntime，yield MessageEvent
    workers=settings.channel_gateway_workers,
    queue_size=settings.channel_gateway_queue_size,
)
manager.attach(build_channel(channel_row, decrypted_config))
await manager.dispatch(ref, message)
```

部署零变化：仍然是 `backend` + `frontend` 两个容器。

**L2 独立进程（P2，按需）**

```bash
prism-gateway serve --listen 0.0.0.0:8090 \
  --backend http://backend:8000 \
  --service-key "$CHANNEL_GATEWAY_SERVICE_KEY"
```

回调打到网关进程，网关通过**内部 API**问后端要渠道配置、把入站消息交给后端：

```text
GET  /api/v1/internal/channels/{id}                 # 配置（含解密凭据，仅内网）
POST /api/v1/internal/channels/{id}/messages        # InboundMessage → 会话 → Agent → 回复
POST /api/v1/internal/channels/{id}/events/{eid}    # 回写投递状态
```

鉴权用专用服务凭据 + `X-Gateway-Signature`（HMAC-SHA256 over `method + path + timestamp + body`，±60 秒），
只在内网 compose 网络里可达，**不挂公网路由**；签名与威胁模型见
[服务凭据安全评审](im-gateway-security-review.md)。

L2 的价值只有一句话：**把回调流量与 Agent 运行解耦**——平台重试风暴、大促瞬时回调
不会打满 FastAPI 的 worker，也不会因为一次长运行拖慢对话接口。
代价是**凭据在网关进程里解密**（见 §9 风险 3）。不需要这个价值就停在 L1，不要为了“架构好看”上 L2。

### 3.10 与 octop-gateway 的取舍

| 维度 | octop-gateway | 本包 | 为什么 |
|---|---|---|---|
| 统一消息模型 | `InboundMessage` / `MessageEvent` / `ContentPart` | **对齐** | 这套抽象是对的，直接照形状写 |
| 调度 | `ChannelManager` + async 队列 + worker | **对齐**，加有界队列与超时 | 它的队列无界，IM 重试风暴会吃光内存 |
| 媒体 | `MediaBackend` + FS 默认实现 | **对齐接口**，实现后补 | 接口先立住，后面加不用改契约 |
| 约束 | rate limit / timeout / typing | **对齐** | — |
| 推送 | `push_text` / `push_content` / `push_to_all` | **对齐** | 补上我们现在缺的广播 |
| 平台数 | 10 个 | **v1 只做已有 3 个 + 飞书** | 元宝/小艺/MQTT/Discord 没有客户场景，也没有可测凭据；多一个平台是多一份长期维护 |
| 群聊上下文 | `group_context` 全套 | **只做 activation + owner 命令** | 其余依赖它的 harness，见 §3.8 |
| 命令系统 | 内置斜杠命令与 owner 校验 | **不做**，复用宿主 `slash.py` | 两套命令语义必然分叉 |
| 机器人创建器 / 扫码绑定 | 有（QQ Bot QR） | **不做** | 需要平台开放接口与真实账号，且是一次性运维动作 |
| 部署形态 | 纯库 | 库 + 可选独立进程 | 我们的宿主是 FastAPI 应用，不是人家的 bot 脚本 |

许可：octop-gateway 是 MIT。本包**按形状自己写**；如果整段搬运（比如某家的签名算法），
必须在文件头保留 MIT 与版权声明——本仓已有先例（`docs/features/tools/git-integration.md` §9）。

## 4. 配置

库本身不读环境变量；只有显式启动的 `prism-gateway serve` CLI 会读 `CHANNEL_GATEWAY_*`。下面这些是**宿主**（backend）侧的配置，由宿主组装成构造函数参数。

| 变量 | 默认 | 说明 |
|---|---|---|
| `CHANNEL_GATEWAY_WORKERS` | `2` | 每渠道 worker 数 |
| `CHANNEL_GATEWAY_QUEUE_SIZE` | `100` | 每渠道队列深度；满 → 503 |
| `CHANNEL_GATEWAY_MESSAGE_TIMEOUT_SECONDS` | `120` | 单条消息处理上限 |
| `CHANNEL_GATEWAY_RATE_LIMIT_PER_MINUTE` | `60` | 与现有渠道限流一致，0 = 关 |
| `CHANNEL_MEDIA_DIR` | `./channel-media` | 附件落盘根目录 |
| `CHANNEL_MEDIA_MAX_BYTES` | `10485760` | 单文件上限 |
| `CHANNEL_GROUP_ACTIVATION` | `mention` | 群聊触发策略：`mention` 只处理被 @ 的消息，`always` 全部处理；私聊恒为 always |

L2 独有（P2）：

| 变量 | 说明 |
|---|---|
| `CHANNEL_GATEWAY_LISTEN` | 网关监听地址，默认 `0.0.0.0:8090` |
| `CHANNEL_GATEWAY_BACKEND_URL` | 网关访问的后端基址，`http://backend:8000` |
| `CHANNEL_GATEWAY_SERVICE_KEY` | 服务凭据（与 `SECRETS_KEY` 同级敏感，只进环境变量）；**两边必须一致** |
| `CHANNEL_GATEWAY_SERVICE_KEY_PREVIOUS` | 轮换期保留的上一把后端凭据；网关只用当前 key |
| `CHANNEL_GATEWAY_INTERNAL_MAX_BYTES` | 内部接口请求体上限，默认 1 MiB，超限 413 |
| `CHANNEL_GATEWAY_SERVICE_SKEW_SECONDS` | 后端校验签名的时间窗，默认 `60` |

启动方式（compose 默认不启用，加 profile 才起网关容器）：

```bash
export CHANNEL_GATEWAY_SERVICE_KEY="$(openssl rand -hex 32)"
docker compose --profile channel-gateway up -d
```

平台回调地址从 `http://<backend>:8000/api/v1/channels/<id>/webhook` 改为
`http://<gateway>:8090/channels/<id>/webhook`；`GET` URL 验证与 `POST` 消息都走同一个路径。
网关不直接访问数据库，租户/会话/Agent 全部由后端内部接口完成。

## 5. 代码改动清单

| 位置 | 改动 |
|---|---|
| `packages/gateway/pyproject.toml` | **新增**：`prism-gateway` 0.1.0，src layout，setuptools，extras `[dev]` |
| `packages/gateway/src/prism_gateway/models.py` | **新增**：`ChannelRef` / `Subject` / `ContentPart` / `InboundMessage` / `MessageEvent` / `OutboundContent` / `ChannelCapabilities` / `GatewayResponse` |
| `packages/gateway/src/prism_gateway/channel.py` | **新增**：`BaseChannel`（`validate_config` / `verify` / `parse_inbound` / `ack` / `send` / `push` / `probe` / `start` / `stop`）与 `ConfigField` |
| `packages/gateway/src/prism_gateway/registry.py` | **新增**：`register` / `get_channel_class` / `channel_classes` / `channel_kinds` / `build` |
| `packages/gateway/src/prism_gateway/manager.py` | **新增**：`ChannelManager` + `Admission` + `ProcessResult`（超时、闸门、聚合、切分） |
| `packages/gateway/src/prism_gateway/constraints.py` | **新增**：`ConcurrencyGate` 与 `split_text`（字符 / 字节两种口径） |
| `packages/gateway/src/prism_gateway/signing.py` | **新增**：微信签名与 AES-256-CBC（原 `channels/wework.py`，名实不符，一并正名） |
| `packages/gateway/src/prism_gateway/transports.py` | **新增**：出站 HTTP 与 access_token 缓存（原 `channels/delivery.py`） |
| `packages/gateway/src/prism_gateway/media.py` | **新增**：`MediaBackend` 协议 + `FileSystemMediaBackend`（接口与落盘已在，P1 才接线） |
| `packages/gateway/src/prism_gateway/channels/*` | **新增**：钉钉 / 企业微信 / 微信公众号三个适配器，按新契约重写 |
| `packages/gateway/src/prism_gateway/server/*` | **P2 新增**：`prism-gateway serve`、带服务签名的 `BackendClient`、L2 FastAPI 回调应用 |
| `packages/gateway/src/prism_gateway/channels/feishu.py` | **P3 新增**：飞书事件订阅（签名/AES/URL 验证/文本/群聊 @/回复与主动推送） |
| `packages/gateway/src/prism_gateway/channels/feishu_crypto.py` | **P3 新增**：飞书签名与 AES-256-CBC 解密纯函数 |
| `backend/app/services/channels/core.py` | **P3 改**：`should_ignore_group` 群聊 mention 策略；飞书/钉钉上报 `is_group` / `mentioned` |
| `backend/app/api/v1/integrations/internal_gateway.py` | **P3 改**：内部消息接口同样执行群聊 mention 策略 |
| `packages/gateway/src/prism_gateway/registry.py` | **P3 改**：新增 `register_channel_kind` 别名 |
| `backend/app/api/v1/integrations/internal_gateway.py` | **P2 新增**：内部配置 / 消息 / 事件回写接口，服务签名鉴权，不进 OpenAPI |
| `backend/app/services/channels/webhook.py` | P2：`_mark_event` 提升为 `mark_event`，供内部事件接口复用 |
| `packages/gateway/tests/*` | **新增**：58 个用例（契约、调度、切分、签名向量、适配器解析、媒体边界、L2 回调、签名客户端、包边界） |
| `packages/gateway/pyproject.toml` 的类型配置 | **新增**：`[tool.mypy]` + `py.typed` 的 `package-data` |
| `backend/app/services/channels/adapters/*` | **删除**：逻辑迁入 `prism_gateway.channels.*`（同一 PR 删干净，不留双实现） |
| `channels/wework.py`（已删除） | AES 与签名进 `signing.py` |
| `channels/delivery.py`（已删除） | HTTP 与 token 缓存进 `transports.py` |
| `channels/types.py`（已删除） | `InboundEvent` 由 `InboundMessage` 取代，`ChannelDeliveryError` 由 `DeliveryError` 取代 |
| `backend/app/services/channels/runtime.py` | **新增**：manager 单例、`channel_from_row`、`GatewayError → AppError` 翻译 |
| `backend/app/services/channels/webhook.py` | 改：验签 → 去重 → 闸门 → 后台任务；调度交给 manager |
| `backend/app/services/channels/service.py` | 改：元数据与校验改用 `prism_gateway` 注册表 |
| `backend/app/api/v1/integrations/channel_webhook.py` | 改：把 `GatewayResponse` 翻成 `PlainTextResponse` |
| `backend/app/api/v1/integrations/channel_admin.py` | 改：类型清单来自 `channel_classes()`，推送失败捕 `DeliveryError` |
| `backend/app/core/config.py` | 加 `CHANNEL_GATEWAY_TIMEOUT_SECONDS` / `CHANNEL_GATEWAY_MAX_INFLIGHT` |
| `backend/requirements.txt` | 加 `-e ../packages/gateway`（pip 按**当前目录**解析，所以要在 `backend/` 下执行；镜像里 `/app` → `/packages/gateway` 正好命中） |
| `backend/Dockerfile` | 改：构建上下文改仓库根，先 `COPY packages/gateway /packages/gateway` 再装依赖 |
| `docker-compose.yml` | 改：backend 与 egress-proxy 的 `context: .` + `dockerfile: backend/Dockerfile` |
| `.dockerignore` | **新增**：上下文变大后挡住 `Octop/`、`node_modules`、`.venv` 等 |
| `backend/tests/integrations/test_channel_gateway.py` | 31 条原断言**不改**（只改 import），另补 3 条调度/非文本用例 |
| `backend/tests/integrations/test_channel_gateway_service.py` | **P2 新增**：服务签名、配置下发、消息幂等、事件状态回写 |
| `docker-compose.yml` | **P2 改**：新增 `channel-gateway` profile 服务，后端注入 `CHANNEL_GATEWAY_SERVICE_KEY` |
| `backend/tests/integrations/test_channel_slash.py` | 同上 |
| `.github/workflows/ci.yml` | 加一步：`cd packages/gateway && ruff check . && mypy && pytest` |
| `docs/features/README.md` | 索引加一行 |
| `docs/features/integrations/multi-channel-gateway.md` | 加一段指向本文 |
| `packages/gateway/src/prism_gateway/py.typed` | **新增**：类型标记随包发布，下游 mypy 才认得出 |

## 6. 验收

| 期 | 内容 | 验收（可执行） |
|---|---|---|
| **P0** 抽取 ✅ | 包骨架、契约、三个适配器搬迁、backend 切到包 | `pytest backend/tests/integrations/test_channel_gateway.py` 34/34（原 31 条断言未改 + 3 条新增）；`pytest packages/gateway/tests` 77/77；`mypy` 与 `ruff` 在包内全过；`pip show prism-gateway` 依赖里没有 fastapi/sqlalchemy（`[server]` extra 才装 Web 框架） |
| **P1** 内容与媒体 | parts、能力声明、切分、媒体落盘 | 🚧 非文本 `unsupported_parts` + 宿主降级 + 媒体落盘边界已落地；四平台入站图片下载并交给视觉模型（L1 与 L2）已接；语音/文件/视频解析未做 |
| **P2** 独立进程 | `prism-gateway serve` + 内部 API + 服务签名 | 🚧 代码与单测已完成（`server/`、`/api/v1/internal/*`、compose profile）；真实 compose 双容器闭环未实跑 |
| **P3** 扩展 | 飞书、群聊 mention、运行时注册 | 🚧 飞书适配器（签名/解密/URL 验证/文本/回复）、`CHANNEL_GROUP_ACTIVATION`、`register_channel_kind` 已实现并有单测；飞书真实应用联调未做 |

P0 最重要的一条验收是**“31 个用例断言零改动”**——它证明这是搬迁不是重写。
一旦需要改断言，说明行为变了，就要在本文里写清楚变了什么、为什么。

## 7. 测试

**包内（`packages/gateway/tests/`，无网络、无 DB）**

- 契约：`MessageEvent` 四种构造；`ChannelCapabilities` 默认值；`InboundMessage` 不可变；
- 调度：闸门满 → `BusyError`；单条超时 → 失败且 `finally` 清理被执行；`stop()` 停掉长连接渠道；
- 切分：按 `max_chars` 与 `max_bytes`（UTF-8 中文 3 字节）各一组边界；
- 签名：钉钉 HMAC-SHA256、企微/公众号 SHA1 排序、AES-CBC 解密，**各留一组固定向量**；
- 媒体：钉钉 `downloadCode`、企微 `MediaId`、微信 `PicUrl`/`MediaId`、飞书 `image_key` 都解析成 `parts` 并可下载；路径逃逸（`..`、绝对路径）拒绝、声明与流式两种超限拒绝、扩展名映射与未知类型不加扩展名；
- 非文本：钉钉 `picture`、企微 `image`、微信 `voice` 都解析成 `unsupported_parts` 而不是 `None`；
- 飞书：加密 URL 验证、签名/Token 错拒绝、私聊文本、群聊 @ 置 `mentioned`、未 @ 保留事件但标记、图片解析出 `ref` 并按 `image_key` 下载、回复走 `messages/{id}/reply`；
- 飞书加密：签名拼接顺序、AES 加解密往返、篡改密文拒绝；
- 边界：AST 扫描核心包禁止 `fastapi` / `sqlalchemy` / `app.`；`server/` 允许 fastapi / starlette / uvicorn，但仍禁止 SQLAlchemy 与 `app.*`；
- L2：`prism-gateway serve` 的回调 → 内部接口 → 回复闭环、重复事件不重发、闸门满 503、平台签名错 401、后端不可达 404、请求体 HMAC 固定向量、图片下载后 base64 回传；
- 类型：`mypy`（`check_untyped_defs`）在 19 个源文件上全过。

**宿主（`backend/tests/`）**

- `test_channel_gateway.py`：**34 个用例**——原有 31 条断言一字未改（只把 `delivery` / `wework`
  的 import 指向包），另补 3 条宿主侧用例：闸门满返回 503 + `Retry-After`、
  超时把 `channel_events.status` 写 `failed` 且名额被归还、非文本消息回可解释提示且不跑 Agent；
- `test_channel_gateway_service.py`：**11 个用例**——无服务凭据 404、签名错/过期 401、方法与路径绑定、轮换期旧 key、body 上限 413、配置解密下发、消息执行与幂等、图片 base64 透传、群聊未 @ 忽略、事件状态回写；
- `test_channel_feishu.py`：**2 个用例**——飞书 URL 验证回 challenge、群聊未 @ 在 L1 就被忽略（不落 `channel_events`）；
- `test_channel_slash.py`：11 个用例同样只改 import；
- 夹具（`channel_crypto`）在每个用例前后 `runtime.reset_manager()`，避免在飞计数跨用例串味。

**不做的事**：平台侧真实联调（可信 IP、公众号权限、真实凭据）仍需人工，和今天一致——
出站 HTTP 继续用 monkeypatch 模拟，不为测试引入真实账号。

## 8. 分期

| 期 | 范围 | 依赖 |
|---|---|---|
| **P0** | 包 + 迁移 + backend 接线 | 无（纯重构） |
| **P1** | parts / 能力 / 切分 / 媒体接口 | P0 |
| **P2** | 独立进程 + 内部 API | P1；安全评审已完成第一轮，见 [评审记录](im-gateway-security-review.md) |
| **P3** | 飞书 / mention / 运行时注册 | P0；飞书需要真实应用凭据 |

## 9. 风险

1. **搬迁期双实现漂移**。缓解：一个 PR 内删旧实现；**不设**兼容开关
   （与 AI 网关的 `GATEWAY_ROUTING_ENABLED` 不同——那里是给灰度留的，这里没有兼容必要）。
2. **`BackgroundTasks` → 内存队列仍有丢失面**。进程崩溃时 in-flight 消息还是丢。
   v1 只保证“不会无声卡在 `received`”（超时写 `failed`）；要真正不丢得上 Redis/持久队列，
   那是另一个决定，写在这里而不是假装已经解决。
3. **L2 把凭据解密前移到网关进程**。新的攻击面：谁能进这个进程谁就能拿到明文凭据。
   缓解：只在内网、服务签名 ±60s、日志不打印配置、凭据不进 URL。
   **默认不上 L2**，除非确有流量隔离需求。
4. **包与后端的版本耦合**。backend 固定 `prism-gateway==0.1.x`；改契约必须同时升 minor
   并改 backend，否则运行时才炸。CI 里 `pip install -e packages/gateway` 能挡住“忘了升”。
5. **切分口径不统一**。企微与微信按**字节**、钉钉按字符，一刀切 `max_chars` 会让企微超限。
   所以能力里同时有 `max_chars` 与 `max_bytes`，实现时按平台各算各的。
6. **移植的许可**。见 §3.10 末段。

## 10. 不做什么

1. **不做 10 平台全覆盖**：先把已有 3 个搬干净，加飞书验证扩展性，其余按客户需求 PR。
2. **入站媒体下载按平台分批**：四个平台的图片都能下载并作为 data URL 交给视觉模型，
   L1 在本进程、L2 由网关下载后 base64 回传；语音/文件/视频解析仍未做。
3. **不做持久队列 / 跨副本 worker**：见风险 2。
4. **不做渠道 CRUD 的后台**：管理面仍在 backend（租户、密文、审计都在那边），包不碰数据库。
5. **不做被动回复**：企业微信/公众号要求 5 秒内返回，统一“先 200 再主动推送”。
6. **不做个人微信逆向**：没有官方机器人协议（沿用现有判断）。
7. **不做“网关自己调模型”**：模型选路、配额、重试都在 AI 网关，IM 网关只调宿主。
8. **不在包里做命令系统与群聊历史缓冲**：见 §3.7 / §3.8。
## 11. 与初稿的出入（实现时定的）

| 项 | 初稿 | 实现 | 为什么 |
|---|---|---|---|
| 调度模型 | `ChannelManager` 内有界队列 + worker 池 | **闸门**（`ConcurrencyGate`）：满了在 `ingest_webhook` 阶段就回 503 | 每条 IM 回调本身就是一次 HTTP 请求，已经是一个天然队列；进程内队列只会让背压变不可见（要么丢、要么静默延迟）。队列留给 P2 的独立进程形态 |
| 渠道限流 | 包内 `constraints.TokenBucket`（60/min） | **留在宿主**，复用现有 `rate_limit`（memory / redis 两种后端） | 包内再做一份就是双限流，而且 Redis 后端是宿主才有的能力 |
| `ack()` | 返回框架的 `PlainTextResponse` | 返回 `GatewayResponse`（status / body / media_type） | 库核心不能 import FastAPI；翻译放在 `channel_webhook_routes.py`（L2 的 `server/` 自己翻） |
| `types.py` | 未提 | **删除**：`InboundEvent` → `InboundMessage`，`ChannelDeliveryError` → `DeliveryError` | 一个类型只该有一个名字，留着旧名等于两套词汇 |
| 媒体 | P1 落「接口 + 落盘」 | 接口与 `FileSystemMediaBackend` 已实现，补了路径穿越 / 绝对路径 / 大小上限 / 扩展名测试；**仍未接后端**；`CHANNEL_MEDIA_*` 配置也没加 | 没接线的配置项是死配置，读的人会以为已经生效 |
| `server/` | §3.2 目录里列了 | **已创建（P2）**：FastAPI 回调应用、带服务签名的 `BackendClient`、`prism-gateway serve` CLI；核心库仍不依赖 Web 框架 | 独立进程模式要配套内部 API 与服务签名，半成品比没有更危险 |
| 镜像 | 未提 | `backend/Dockerfile` 的构建上下文改成仓库根，compose 两个服务同步改 | 包在 `packages/gateway/`，原上下文 `./backend` 根本看不到它；不改的话镜像起来了也会 `ImportError` |
| 名字 | `oaos-gateway` | `prism-gateway` / `prism_gateway` | 项目改名，包名跟随 || 名额释放 | 初稿没写 | 后台任务用 `handed_off` 标记 + `finally` 兜底释放 | 渠道停用、建实例失败、DB 抛错都不经过 `manager.run` 的 `finally`；漏一次就永久少一个名额，症状是「这个渠道突然全是 503」 |
| 类型检查 | 只说「fully typed」 | `py.typed` + `[tool.mypy]` + CI 跑 `mypy`（`check_untyped_defs`） | 没有机器校验的「全类型」等于没有；`py.typed` 让下游 mypy 也认得出这个包 |

补两件初稿没写、但不做功能就不完整的事：

1. **`GatewayError → AppError` 的翻译层**（`backend/app/services/channels/runtime.py`）。
   没有它，`ConfigError` 会以 500 冒出来——`test_invalid_config_is_rejected_without_echoing_secret`
   抓到的就是这个。
2. **`_channel_class()` / `_validate()` 两个包装**（`service.py`）。类型不认识、配置不合法
   都必须是 422，而不是未捕获异常。

## 12. P2 实现记录（独立进程）

**代码落点**

- 网关：`packages/gateway/src/prism_gateway/server/{app,backend,config,cli}.py`；`[server]` extra 装
  fastapi / uvicorn，`prism-gateway serve` 是唯一入口。
- 后端：`backend/app/api/v1/integrations/internal_gateway.py`，三个内部接口全部
  `include_in_schema=False`，不进 OpenAPI / 前端契约。

**鉴权与边界**

- 服务凭据为空时整组接口 404，默认部署行为不变；
- `X-Gateway-Timestamp` + `X-Gateway-Signature = HMAC-SHA256(key, timestamp + "\\n" + body)`，
  时间窗 `CHANNEL_GATEWAY_SERVICE_SKEW_SECONDS=60`，签名用常量时间比较；
- 配置接口返回**解密后的凭据**，只在内网可达；网关不落库、不写日志；
- 消息接口先写 `channel_events` 唯一约束做幂等，重复事件返回 `duplicate=true`，网关不再重发；
- 事件接口复用宿主的 `mark_event`，状态与审计口径与 L1 一致。

**已验证 / 未验证**

- 已过：网关侧 L2 回调 → 假后端 → 切分发送闭环、重复不重发、闸门满 503、平台签名错 401、
  请求体 HMAC 固定向量；后端侧服务签名、配置下发、消息幂等、事件回写；`docker compose config`。
- 未跑：真实 compose 双容器 + 真实平台回调闭环（本机 Docker daemon 不可用）；
  安全评审已完成第一轮（方法与路径绑定、body 上限、no-store、轮换双 key），
  残留项见 [评审记录](im-gateway-security-review.md) §5（网络策略/mTLS/重放缓存）。
- 已知取舍：消息接口是同步跑 Agent，网关 HTTP 超时 150s、manager 120s；网关在“后端已跑完、
  回复未发出”之间崩溃时，事件会停在 `received`，与 L1 的丢失面一致（见风险 2）。
