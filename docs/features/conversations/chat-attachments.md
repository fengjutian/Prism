# 聊天文本附件

在聊天输入框选择文件后，可以查看文件名和大小、移除文件，再随消息发送。支持 TXT、Markdown、CSV、LOG、HTML、PDF、DOCX、XLSX。最多 3 个附件，每个最多 1 MiB，提取出的附件文本合计最多 12,000 字符。

有附件时，输入框里的斜杠文字随附件一起作为普通消息发送。

普通消息和 SSE 接口都可在现有 JSON 中加入 `attachments`，每项包含 `filename` 和 `data_base64`。可以只发附件。服务端在启动运行前解析，解析失败时返回原有 HTTP 错误信封。发送成功后，文件名和提取文本作为用户消息的一部分保存到当前会话，并受现有上下文预算约束。原始文件不会入库。

文本附件复用知识库解析器。OCR、独立文件下载和跨会话附件引用留待后续。

## 图片附件

聊天框支持预览和发送 PNG、JPEG、WebP，与文档共用附件数量及体积限制。当前 Agent 必须使用 OpenAI-compatible 提供商，且其模型在 `MODEL_CAPABILITIES` 中配置了 `"vision": true`。例如 `MODEL_CAPABILITIES='{"my-vision-model":{"vision":true}}'`。

Agent API 返回布尔字段 `supports_image_input`。聊天框据此提示附件类型并筛选文件选择器。图片能力关闭时仍可发送文档，消息接口会独立复核图片权限与模型配置。

服务端按文件头核对格式，将图片作为 Chat Completions 的 `image_url` 内容块发送。聊天历史只保存图片名称，原始图片不入库。图片在本次运行的工具循环中可用。人工审批恢复后及后续消息只保留文件名。
