"""实例互联（Bridge）：跨实例使用对端 Agent。

入口：`docs/features/integrations/instance-bridge.md`。

模块分工：

| 模块 | 职责 |
|---|---|
| `protocol` | 帧形状、base64 body、大小上限（纯函数） |
| `policy` | 隧道能力白名单（先拒后许） |
| `dispatch` | 把隧道请求就地派发给本进程 ASGI 应用（支持流式） |
| `identity` | 对端为每条连接准备的「人 + developer 密钥」 |
| `client` | 出站 WS 客户端与请求关联 |
| `manager` | 进程级连接表、重连、状态落库 |
| `service` | 连接配置的持久化、URL 校验、审计 |
"""
