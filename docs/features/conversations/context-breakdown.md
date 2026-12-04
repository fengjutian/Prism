# 模型请求的上下文占用分解

借鉴 Octop `3935f843` 的 `context_breakdown.py`，按类别记录每轮模型请求的上下文占用。本项目按字符计量，直接统计交给模型提供商的消息与工具定义。

`model.request` 事件的 `context_breakdown` 包含以下分项，`total_chars` 是分项之和。

- `system` 包含系统消息以及已合并到其中的技能、记忆、知识库或摘要。
- `conversation` 包含用户和助手消息正文。
- `tool_calls` 统计助手工具调用结构的紧凑 JSON 字符数。
- `tool_results` 统计工具消息正文。
- `tool_definitions` 统计工具定义列表的紧凑 JSON 字符数。

边界以 Unicode 字符数为单位，不包含 HTTP 请求封套及消息结构开销。这与用于裁剪历史的内部预算是不同口径。事件只保存计数。普通、流式和审批恢复后的模型请求均记录分项。运行页展示最近一轮带统计的请求，既有事件兼容原样读取。
