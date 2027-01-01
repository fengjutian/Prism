# 跨租户管理员视图（平台超管控制台） · 验收证据

- 验收结论：已实现
- 验收时间：2026-01-01
- 依据：平台超管视图已落地，覆盖跨租户的成本与用量口径；配合 impersonation（限时、只读/读写、全程审计、UI 横幅）与审计锚定。设计见 [admin-console.md](../../features/governance/admin-console.md) 与 [cost-accounting.md](../../features/operations/cost-accounting.md)。
- 文档口径：`docs/security.md` 里「没有跨租户管理员视图」这句旧口径已删除，`scripts/check_acceptance.py` 会拦住它再出现。
