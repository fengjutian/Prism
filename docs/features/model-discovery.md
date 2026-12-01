# 模型目录与连通性检查

借鉴 Octop `3935f843` 的 `infra/agents/providers/probe.py`，管理员可在组织页检查 OpenAI-compatible 模型目录并查看模型 ID。

`GET /api/v1/models/discovery` 使用服务端已有的 `MODEL_BASE_URL`、`MODEL_API_KEY` 和超时配置访问上游 `GET /models`。调用方无需提供地址或凭据。成功意味着目录接口可访问并返回可解析的数据，检查过程中不发起聊天推理。目录为空也算成功。

模型 ID 去重后返回。上游错误映射为平台统一错误，响应不包含上游原始错误体或凭据。验收覆盖管理员权限、模型 ID 列表、空目录、超时和错误响应。Mock、Ollama 和预设目录留待后续接入。
