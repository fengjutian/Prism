# 本地模型：Ollama

> 状态：**已实现**
> 对标：Octop `api/routers/ollama_models`、`ollama_download_store`（模型管理）

## 1. 为什么单独做

Ollama 是**本地 HTTP 服务**，不需要云凭据——这是"完全自托管"场景里最现实的一条模型路径。
它的接口和 OpenAI 兼容层不同，不能直接复用：

| 差异 | OpenAI 兼容 | Ollama |
|---|---|---|
| 端点 | `/v1/chat/completions` | `/api/chat` |
| 流格式 | SSE（`data: {...}`） | **NDJSON**（每行一个 JSON） |
| 工具参数 | JSON **字符串** | JSON **对象** |
| 结束标记 | `finish_reason` | `done: true` |

## 2. 配置

```bash
MODEL_PROVIDER=ollama
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_MODEL=qwen2.5:7b          # Agent 的 model 字段为空时用它
```

Agent 的 `model` 字段优先；留空则用 `OLLAMA_MODEL`。

## 3. 实现要点

- **NDJSON 解析**：逐行 `json.loads`；遇到非 JSON 行（服务端混进来的日志）**跳过**，
  不因为一行脏数据让整次对话失败；
- **工具调用**：`arguments` 是对象就用，是字符串则尝试解析，解析失败按空对象处理
  （宁可让工具参数校验报错，也不让整个流崩掉）；
- **错误映射**：HTTP 4xx/5xx → `model_provider_error` 502，带上响应体前 500 字节；
  连接失败 → 同样 502，消息里带 base_url 便于排查"服务没起来"；
- **空回复** → 502（与 OpenAI 兼容实现一致的行为）；
- `OLLAMA_BASE_URL` 为空 → `model_not_configured` 424，而不是发一个空地址的请求。

## 4. 边界

- **不做模型下载/管理**：`ollama pull` 是用户的事，平台只负责调用。Octop 有
  `ollama_models` / `onnx_models` 一整套下载与目录管理，这里没有做；
- 不做**ONNX 本地推理**（那是另一条路，需要 onnxruntime 与模型文件管理）；
- 不支持 Ollama 的 embeddings 接口（知识库仍用本地哈希向量）。

## 5. 测试

用 `httpx.MockTransport` 打桩，不需要真的跑 Ollama：

- NDJSON 文本流拼接正确、请求体 `stream=true` 与 model 正确；
- 工具调用（对象参数）被正确解析成 `ToolCall`；
- 非 JSON 行被跳过而不是报错；
- HTTP 404 → 502 且消息含状态码；连接异常 → 502 且消息含 base_url；
- 空回复 → 502；`OLLAMA_BASE_URL` 为空 → 424；
- `get_model_provider()` 在 `MODEL_PROVIDER=ollama` 时返回 `OllamaProvider`。
