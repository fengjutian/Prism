# Executor 持久化任务与容器加固

## 任务生命周期

`POST /api/v1/executor-jobs` 把任务写入 `executor_jobs`，立即返回 `202` 和稳定 job ID。
`python -m app.executor_worker` 是独立常驻 worker；也可设置
`EXECUTOR_JOB_WORKER_ENABLED=true` 让 Web lifespan 启动同一 worker loop。

状态机：

```text
queued -> running -> succeeded / failed
             |-> cancel_requested -> cancelled
```

- 多 worker 通过数据库条件更新原子认领；每次认领写入唯一 owner、lease 和 heartbeat。
- worker 崩溃后，租约过期任务回到队列；过多失败进入 `lease_exhausted`，避免无限重复副作用。
- `POST /api/v1/executor-jobs/{id}/cancel` 幂等设置取消标志；运行 worker 在心跳周期内取消
  `ExecutorClient`，后者会杀掉 Rust 子进程，Rust 再回收对应容器。
- 提交时 `disconnect_policy=continue|cancel`。配合 `wait_seconds` 等待时，HTTP 客户端断开可保留
  后台任务或请求取消。
- worker 周期调用 `agent-executor --cleanup`，只清除带执行器标签且已过 deadline 的孤儿容器。

任务 API 不接受任意宿主机 input 路径，避免绕过产物授权直接挂载宿主文件。异步任务结束后临时
workspace 会被删除；当前 API 返回产物 manifest 并标记 `artifacts_discarded`，需要长期保存产物的
工具调用仍走原有同步工具执行链及 `ArtifactStore`。

## 容器强制策略

Docker/gVisor 后端现在固定包含：

- `seccomp=builtin`、`no-new-privileges=true`、`cap-drop=ALL`；
- 只读根、独立 IPC、受限 `/tmp`/`shm`、PID/内存/CPU/nofile/core 上限；
- workspace 与输入挂载均为 `rprivate`，输入只读；workspace 中的 Unix socket、FIFO、块/字符
  设备在运行前被拒绝；
- 默认要求 Docker/Podman daemon 报告 rootless，检查失败即拒绝执行。兼容环境只能显式设置
  `AGENT_EXECUTOR_REQUIRE_ROOTLESS=false`；
- 可选 AppArmor/SELinux profile，明确拒绝 `unconfined`/`disable`；
- 可选 storage size、blkio weight、设备 IOPS/BPS 限额；
- bind workspace 另有字节数与文件数（inode 近似）运行时监控，默认 512 MiB/10000 文件，超限
  杀容器。

设备 IOPS/BPS 参数需要运维提供宿主设备和速率，例如 `/dev/nvme0n1:1000`；不同 Docker 存储
驱动对 `--storage-opt size` 的支持不同，因此配置后若运行时不支持会 fail closed，而不是忽略。
