# 按工具调用次数配额与人工审批 · 验收证据

- 验收结论：已实现
- 验收时间：2026-01-01
- 依据：人工审批（含多级审批链与超时自动拒绝）与按工具调用次数配额均已落地，带审计。设计见 [hitl.md](../../features/workflows/hitl.md) 与 [tool-call-quota.md](../../features/governance/tool-call-quota.md)。
- 文档口径：`docs/requirements.md` 里「人工审批与调用配额仍待做」这句旧口径已删除，`scripts/check_acceptance.py` 会拦住它再出现。
