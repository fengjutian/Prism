# Telegram 渠道

在 Prism 的「渠道」页添加 Telegram，绑定 Agent，填写 BotFather 签发的 Bot Token、随机生成的 Webhook Secret 和允许访问的数字 Telegram 用户 ID。多个用户 ID 用英文逗号分隔。

复制渠道的回调地址。该地址必须可由 Telegram 通过公网 HTTPS 访问。通过 Telegram Bot API 的 `setWebhook` 为同一个 Bot 设置以下参数：

- `url` 使用刚复制的回调地址。
- `secret_token` 使用渠道里填写的 Webhook Secret。
- `allowed_updates` 设为 `["message"]`。

渠道的连通性检查调用 `getMe` 验证 Bot Token。配置完 Webhook 后，用允许列表中的账号给 Bot 发送一条私聊文本消息，验证回调和 Agent 回复。

此适配器支持白名单用户的私聊文本、文本回复及主动推送。群聊、媒体附件和内联按钮暂不支持。参见 [Telegram Bot API](https://core.telegram.org/bots/api#setwebhook)。
