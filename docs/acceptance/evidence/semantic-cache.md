# 语义缓存 · 验收证据

- 验收结论：已实现
- 验收时间：2026-01-01
- 依据：按 Agent opt-in + 全局开关；只缓存无工具/无记忆/无附件/无图片的运行；配置指纹（模型 + 实际 system prompt）保证改提示词/技能后自然失效；跨租户永不命中。测试见 `backend/tests/agents/test_semantic_cache.py`，设计见 [semantic-cache.md](../../features/models/semantic-cache.md)。
- 文档口径：网关文档里「本版不做语义缓存」这句旧口径已删除，`scripts/check_acceptance.py` 会拦住它再出现。
