# 模型目录与连通性检查

借鉴 Octop `3935f843` 的 `infra/agents/providers/probe.py`，管理员可在组织页检查 OpenAI-compatible 模型目录并查看模型 ID。

`GET /api/v1/models/discovery` 使用服务端已有的 `MODEL_BASE_URL`、`MODEL_API_KEY` 和超时配置访问上游 `GET /models`。调用方无需提供地址或凭据。成功意味着目录接口可访问并返回可解析的数据，检查过程中不发起聊天推理。目录为空也算成功。

模型 ID 去重后返回。上游错误映射为平台统一错误，响应不包含上游原始错误体或凭据。验收覆盖管理员权限、模型 ID 列表、空目录、超时和错误响应。Mock、Ollama 和预设目录留待后续接入。

## 本地模型供应商

平台超管在「组织 → 模型目录」中选择 MiniMax、DeepSeek 预设或新增供应商，填写 OpenAI 兼容 API 地址和密钥。保存后可测试该供应商的 `GET /models`，将返回的模型填入列表，也可手填模型 ID。选中「启用供应商」并保存后，在 Agent 编辑页加载模型列表即可选择。

本地配置默认保存在后端工作目录的 `.local/model-catalog.sqlite3`，加密密钥保存在同目录的 `model-catalog.key`。可用 `LOCAL_MODEL_CATALOG_PATH` 调整路径。限制该目录的本机访问权限，迁移时同时保管两个文件。API Key 留空会保留原密钥，更换 API 地址时需要重新填写密钥。

本地模型以 `local:<供应商 ID>:<模型 ID>` 路由。停用供应商或移除某个模型后，已绑定该模型的 Agent 需要改选可用模型。已有环境变量路由仍适用于原模型 ID。
