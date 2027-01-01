# Temporal 持久化工作流适配层 · 验收证据

- 验收结论：待验证
- 口径：适配层代码已落地，但没对着真实 Temporal 服务跑过一次前，文档里不得写「端到端验证通过」。

## real-temporal-service · 对着真实 Temporal 服务跑通一次工作流

- 状态：待验证
- 原因：本机没有 Temporal 服务，也没有 Docker 引擎可用；适配层只在进程内后端上被单测覆盖过。
- 前置：可用的 Temporal 服务（docker compose 或官方 dev server）、能连上它的网络、`TEMPORAL_*` 配置项、一次可恢复的失败节点。
- 复现命令：起 Temporal dev server，把工作流执行器切到 Temporal 后端，跑一条含 checkpoint 的工作流并在中途重启后端。
- 影响面：进程内后端（每步提交、幂等续跑）是主路径且已验证；Temporal 分支的「续跑语义与进程内后端等价」这一条还没有对照证据。
