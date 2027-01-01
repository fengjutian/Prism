# 通用流程引擎（http / form / delay / subflow 节点） · 验收证据

- 验收结论：已实现
- 验收时间：2026-01-01
- 依据：`http` / `form` / `delay` / `subflow` 四类节点已落地并与脚本节点共用同一个 checkpoint/续跑模型；HTTP 默认拒绝私网、不跟随跳转；form/delay/subflow 复用挂起-续跑模型。测试见 `backend/tests/workflows/test_workflow_general_nodes.py`，设计见 [workflow-general-nodes.md](../../features/workflows/workflow-general-nodes.md)。
- 文档口径：旧文档里「通用引擎待做」「明确不做 HTTP / 脚本 / 人工填表节点」等表述已按登记要求删除，`scripts/check_acceptance.py` 会拦住它们再出现。
