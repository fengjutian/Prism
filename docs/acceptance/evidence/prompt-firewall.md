# Prompt 防火墙 / 内容审核 · 验收证据

- 验收结论：已实现
- 验收时间：2026-01-01
- 依据：租户级 policies + events；input 在调模型前、output 在落库前检查；存在 output 策略时流式先缓冲，拦截不会先漏出文本。规则引擎之外已接入模型 rail 与 grounding rail。测试见 `backend/tests/governance/test_guardrails.py` 与 `backend/tests/governance/test_rails_pipeline.py`，设计见 [guardrails.md](../../features/governance/guardrails.md)。
- 已知缺口：**第三方 HTTP 分类器未接**（规则引擎与模型 rail 两档可用）。这一条不改变「已落地」的判定，但它意味着可插拔分类器那一档能力还空着。
- 文档口径：网关文档里「本版不做 prompt 防火墙 / 内容审核网关」这句旧口径已删除，`scripts/check_acceptance.py` 会拦住它再出现。
