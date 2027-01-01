# 执行器网络限额的 rootful / systemd-run 组合 · 验收证据

- 验收结论：待验证
- 口径：runc/crun 的 rootless + network namespace 路径已手工验证过；rootful 与 `systemd-run` 限额组合是另一条路径。

## rootful-systemd-run · rootful 与 systemd-run 限额组合单独验证

- 状态：待验证
- 原因：**rootful 与 `systemd-run` 限额组合尚未单独验证**；这两条路径与 rootless 的 socket 中继行为不同。
- 前置：一台可用 rootful 运行沙箱的 Linux 主机、已安装 `socat`（OCI 路径需要 rootfs 里有 `/bin/sh` 与 `socat`）、`systemd-run` 可用。
- 复现步骤：用 rootful 后端跑一条会出网的工具调用 → 确认出网走 `127.0.0.1:3128` 中继 → 确认非白名单主机被拒 → 用 `systemd-run` 的限额组合重复一遍 → 确认 CPU/内存/PID 限额生效。
- 影响面：缺少这些工具时 OCI allowlist 会**显式失败**（已有行为），但 rootful + 限额这一组合的连通性没有被验证过。
