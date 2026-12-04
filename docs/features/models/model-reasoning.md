# 模型能力与推理参数

从 Octop 本地快照 `3935f843` 的 `model_flags.py` 和 `reasoning.py` 移植模型能力标记和推理字段映射。模型网关按模型 ID 精确匹配运维配置。未配置的模型维持原请求形状。

`MODEL_CAPABILITIES` 是以模型 ID 为键的 JSON 对象。OpenAI-compatible 网关拒绝将标为 `embedding` 或 `rerank` 的模型用于聊天，`vision` 作为能力元数据保留。可显式配置 `openai_reasoning_effort`、`thinking` 或 `openrouter` 适配器。发送 `openai_reasoning_effort` 适配器生成的字段时省略默认 temperature。Mock 和 Ollama 的请求格式保持原样。

```dotenv
MODEL_CAPABILITIES='{"my-model":{"vision":true,"adapter":"openai_reasoning_effort","mode":"enabled","effort":"medium"}}'
```

验收检查实际发出的 JSON、未配置模型的兼容性，以及 embedding/rerank 模型无法进入聊天网关。

## Octop 许可

```text
MIT License

Copyright (c) 2026 Octop

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
