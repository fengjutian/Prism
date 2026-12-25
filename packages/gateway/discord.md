# Discord 渠道

在 Prism「渠道」页添加 Discord、绑定 Agent，填写 Bot Token 和至少 32 字符的随机 Bridge Secret。复制渠道回调地址。

在 Discord 应用的 Bot 设置中开启 Message Content Intent。需要在服务器使用时，将 Bot 邀请至允许的频道并授予查看频道和发送消息权限。

使用单独的 Python 环境安装 Octop 锁定的依赖版本：

```sh
pip install "octop-gateway==1.0.7"
```

在桥接进程的环境中配置以下变量，然后从仓库根目录运行 `python packages/gateway/discord_bridge.py`：

| 环境变量 | 值 |
|---|---|
| `DISCORD_BOT_TOKEN` | 与 Prism 渠道相同的 Bot Token |
| `PRISM_DISCORD_BRIDGE_SECRET` | 与 Prism 渠道相同的 Bridge Secret |
| `PRISM_DISCORD_WEBHOOK_URL` | Prism 渠道回调地址。支持 HTTPS 或本机 HTTP |
| `DISCORD_ALLOWED_CHANNEL_IDS` | 允许的服务器频道数字 ID，用逗号分隔 |
| `DISCORD_ALLOWED_USER_IDS` | 允许私聊的用户数字 ID，用逗号分隔 |

两类允许列表至少配置一项。一个 Bot 运行一份桥接进程。允许的用户可以私聊 Bot，服务器频道中通过直接 @Bot 发起对话。Prism 的连接检查验证 Bot 凭据，桥接连接由独立进程管理。

首版支持文本聊天与回复。媒体、主动推送和移动客户端未包含。
