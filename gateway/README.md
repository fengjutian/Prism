# prism-gateway

IM 渠道网关：把钉钉 / 企业微信 / 微信公众号收敛成一套**宿主无关**的协议层。

```text
宿主（Prism 后端 / 独立进程）
  ├─ 治理：租户、去重、审计、配额、会话、Agent 运行
  └─ prism_gateway：验签、解析、调度、发送
```

包不知道租户、数据库和 FastAPI 的存在，所以可以单独安装、单独测试：

```bash
pip install -e gateway
pytest gateway/tests
```

## 最小用法

```python
import asyncio

from prism_gateway import ChannelManager, MessageEvent, registry


async def processor(message):
    yield MessageEvent.text(f"收到：{message.text}")
    yield MessageEvent.completed()


async def main():
    manager = ChannelManager(timeout_seconds=120, max_inflight=100)
    channel = registry.build(
        "dingtalk",
        {"client_id": "dingxxxx", "client_secret": "…"},
        channel_id="c-1",
    )
    manager.attach(channel)

    message = channel.parse_inbound(
        headers={"timestamp": "…", "sign": "…"},
        query={},
        body=b'{"msgtype":"text","text":{"content":"你好"},"senderStaffId":"staff-1"}',
    )
    admission = manager.admission("c-1")
    result = await manager.run(admission, message, processor)
    if result.ok:
        await manager.deliver(message, result.reply)


asyncio.run(main())
```

## 不变量

- **拒绝不自作主张**：解析失败抛 `GatewayError`（401/403/400/422），
  由宿主翻译成自己的错误类型；
- **入站不重试**：平台会重试，网关重复调用只会重复跑 Agent；
- **先 200 再处理**：平台只等几秒，回复一律走主动推送；
- **出站不静默截断**：按 `max_chars` / `max_bytes` 切分，切点优先落在换行处；
- **首 token 之后的失败不掩盖**：处理器 yield `MessageEvent.error(...)`，
  宿主据此把事件状态写 `failed`。

## 边界（P0）

- 只搬了本仓已有的三个平台；飞书、QQ、Telegram 按需加，不做 10 平台全覆盖；
- 只处理文本；`ContentPart` 与 `MediaBackend` 已立住形状，媒体下载在 P1；
- 不碰数据库：去重、审计、配额都在宿主；
- 不做被动回复、群聊历史缓冲、斜杠命令（宿主已有 `slash`）。
