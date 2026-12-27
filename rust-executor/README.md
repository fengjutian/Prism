# Rust Executor — V0.3 沙箱执行器

把一条 `ExecutionRequest` 放进沙箱执行，返回结构化的 `ExecutionResult`。
它**不是** Sandbox 本身：隔离由沙箱后端提供（Docker / gVisor / bwrap / OCI /
Firecracker），Rust 只负责拼参数、看超时、收输出、扫产物。

## 用法

```bash
cargo build --release

# 健康检查：不执行任何东西，探测后端可用性与默认值
./target/release/agent-executor --check

# 执行：stdin 一个 JSON，stdout 一串 NDJSON
echo '{
  "schema_version": "2",
  "tool": "run_python",
  "image": "python:3.12-slim",
  "argv": ["python", "-I", "-B", "-c", "print(1+1)"],
  "workspace_dir": "/tmp/agent-ws-1",
  "timeout_seconds": 10,
  "memory_mb": 256,
  "cpus": 1,
  "pids_limit": 64,
  "network": {"mode": "none"},
  "sandbox": {"backend": "docker"}
}' | ./target/release/agent-executor
```

`workspace_dir` 必须是已存在的绝对路径，会被挂载到容器 `/workspace`；
命令写到 `/workspace/output/` 下的普通文件会出现在结果的 `artifacts` 里
（只报告 `path` 与 `size`，SHA-256 由 Python 侧重算）。

## 协议（schema_version = "2"）

> v1 → v2 是**破坏性变更**：输出从「单个 JSON」变成「NDJSON 流」，
> 请求多了 `network` / `sandbox` 两个字段。Python 侧必须同步升级。
> 见 `docs/features/execution/executor-streaming-logs.md`。

请求：

```json
{
  "schema_version": "2",
  "tool": "run_python",
  "image": "python:3.12-slim",
  "argv": ["python", "-I", "-B", "-c", "..."],
  "workspace_dir": "/abs/path",
  "timeout_seconds": 10,
  "memory_mb": 512,
  "cpus": 1.0,
  "pids_limit": 128,
  "max_output_bytes": 65536,
  "max_artifact_bytes": 5242880,
  "max_artifacts": 20,
  "user": "65534:65534",
  "inputs": [],
  "network": {"mode": "none", "allowlist": [], "proxy": null},
  "sandbox": {"backend": "docker"}
}
```

除 `schema_version` / `image` / `argv` / `workspace_dir` 外都可省略，省略时用默认值；
越界的值会被夹到允许区间。未知字段会被拒绝（严格模式）。

### 网络策略（`network`）

| mode | 行为 | 必填字段 |
|---|---|---|
| `none`（默认） | `--network none`，完全断网 | — |
| `allowlist` | 隔离 egress 网络 + 注入 `HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY` | `allowlist`（非空）与 `proxy`（`http://host:port`） |

`allowlist` 模式下**两个字段都必须给**：只给白名单不给代理 = 「允许出网但没有把关」，
这种配置要显式失败，不能默默放行。

白名单规则的语义（精确主机名、`.后缀`、CIDR、`主机名:端口`）由**出口代理**统一解释。
协议层只拒绝空条目、过长、通配符 `*` 和控制字符——CIDR 与端口规则会原样透传给代理，
执行器不再重复实现一套可能分叉的语义。

Docker 本身没有域名级放行能力，所以「白名单」实际由**出口代理**执行：
执行器把容器的 HTTP(S) 流量指向代理，并用同一监听的 SOCKS5 设置 `ALL_PROXY`，
并且**不把白名单明文注入容器**（容器里能看到的东西就等于模型能看到的东西）。

若设置 `EXECUTOR_EGRESS_TOKEN`，执行器会用 job id 作为用户名、token 作为密码写入
代理 URL；HTTP 走 Basic 认证，SOCKS5 走用户名/密码认证。后端需要把这个变量同时
传给执行器和出口代理进程。若同时设置 `EXECUTOR_EGRESS_EVENT_LOG`，执行器会读取
本任务期间新增的拒绝事件，并把按 job id 归属的条目放进结果 `violations`（最多
100 条，需要 token 才能可信归属）。见 `docs/features/execution/executor-network-allowlist.md`。

### 沙箱后端（`sandbox`）

`backend` 取值 `auto`（默认）、`docker`、`gvisor`、`bwrap`、`oci` 或 `firecracker`。
**未知后端直接拒绝**，不会悄悄退回 Docker——那会让运维以为自己在用更强的隔离。

`auto` 是服务级策略，按任务选择：镜像在 `EXECUTOR_OCI_ROOTFS_MANIFEST` 中登记
时使用 OCI（配置不可用时显式失败，不回退）；否则 bwrap 可用时用 bwrap
（allowlist 还需要 `EXECUTOR_EGRESS_SOCKET`/`socat`）；否则落到 Docker。
显式指定的后端不会经过 auto，也不会自动降级。

`bwrap` 与 `oci` 由独立包 [`packages/sandbox`](../packages/sandbox/) 提供：

- `bwrap`：Linux、无 daemon，内存/CPU/PID 上限依赖 `systemd-run --scope`；
  支持只读输入挂载；网络白名单通过 `EXECUTOR_EGRESS_SOCKET`（宿主 egress proxy
  的 Unix socket）与宿主 `socat` 在沙箱内转发；x86_64/aarch64 下默认注入最小
  seccomp denylist（危险 syscall 返回 EPERM）。Linux 且内核支持 Landlock 时，
  executor 把自身注册为 `PRISM_SANDBOX_LANDLOCK_HELPER`，由 bwrap 绑定进沙箱；
  helper 在挂载完成后施加只读根和可写 workspace/tmp/dev 规则再 exec 目标命令；
- `oci`：直接调用 `crun` / `runc` / `runsc`，需要宿主预置 rootfs：
  - `EXECUTOR_OCI_RUNTIME`：runtime 可执行文件，默认 `crun`；
  - `EXECUTOR_OCI_ROOTFS_MANIFEST`：JSON 对象，`{"镜像": "/abs/rootfs"}`；
    镜像未登记或 rootfs 不存在时返回 `sandbox_unavailable`；
  - 支持只读输入、资源上限和网络白名单；rootless 下资源上限依赖
    `systemd-run --scope`；
  - seccomp：`EXECUTOR_OCI_SECCOMP` 可指定 profile；未指定时自动探测
    `/usr/share/containers/seccomp.json` 等宿主文件，找不到则不启用；
  - 网络白名单使用 `EXECUTOR_EGRESS_SOCKET` 指定的宿主 Unix socket；
    rootfs 必须包含 `socat` 和 `/bin/sh`，否则显式拒绝。

rootfs 由运维离线准备（例如用 `skopeo` / `umoci` 解包镜像），清单示例：

```json
{
  "python:3.12-slim": "/var/lib/prism/rootfs/python-3.12-slim",
  "office-tools:1": "/var/lib/prism/rootfs/office-tools-1"
}
```

需要这些能力时仍用 docker/gvisor。旧版执行器不认识 `bwrap`/`oci`，升级时先升
Rust 二进制，再改 `EXECUTOR_SANDBOX_BACKEND`。

### 输出（NDJSON）

stdout 是一串 NDJSON，**每行一个 JSON**：

```json
{"schema_version":"2","kind":"log","stream":"stdout","text":"hello"}
{"schema_version":"2","kind":"log","stream":"stderr","text":"warning: ..."}
{"schema_version":"2","status":"succeeded","exit_code":0,"stdout":"2\n","stderr":"", ...}
```

- 带 `kind: "log"` 的是**执行期间**流出的日志帧，先到；
- **最后一行**是 `ExecutionResult`，没有 `kind` 字段；
- 日志帧按行切分，不含换行；容器没输出的那一半写进结果里的 `stdout`/`stderr`。

### 响应（最后一行的 `ExecutionResult`）

```json
{
  "schema_version": "2",
  "status": "succeeded",
  "exit_code": 0,
  "stdout": "2\n",
  "stderr": "",
  "stdout_truncated": false,
  "stderr_truncated": false,
  "duration_ms": 412,
  "artifacts": [{"path": "report.txt", "size": 14}]
}
```

可选字段 `violations` 只在配置了出口代理 token、事件日志且本任务有拒绝事件时出现；
没有事件时字段省略。每条包含 `time`、`protocol`、`method`、`user`、`host`、`port`、
`reason`，最多 100 条。

| status | 含义 |
|---|---|
| `succeeded` | 容器退出码为 0 |
| `failed` | 容器正常退出但退出码非 0 |
| `timeout` | 超过 `timeout_seconds`，已杀容器 |
| `rejected` | 请求非法、Docker 不可用或 Docker 自身报错（`error` 字段带 code/message） |

退出码：`0` 表示产出了合法结果（包括工具本身失败/超时）；`1` 表示请求无法解析或校验失败。

`error.code` 取值：`invalid_request`、`unsupported_schema_version`、
`executor_unavailable`、`executor_error`、`sandbox_unavailable`。

## 隔离参数

```
docker run --rm --init --name agent-exec-<uuid>
  --network none --read-only --tmpfs /tmp:rw,nosuid,nodev,size=64m,mode=1777
  --cap-drop ALL --security-opt no-new-privileges
  --pids-limit <n> --memory <n>m --memory-swap <n>m --cpus <n>
  --user <uid:gid> -e HOME=/tmp -e PYTHONDONTWRITEBYTECODE=1
  -v <workspace>:/workspace:rw -w /workspace
  <image> <argv...>
```

`network.mode = allowlist` 时改成 `--network bridge`，并追加
`-e HTTP_PROXY=... -e HTTPS_PROXY=... -e http_proxy=... -e https_proxy=...`。

`gvisor` 后端额外在 **image 之前**插入 `--runtime=runsc`（runsc 是替代 runc 的
容器运行时，其余隔离参数不变）。

- 只挂载本次 workspace，不挂宿主目录、不挂 docker socket；
- 超时会先 `docker kill <name>` 再 `docker rm -f`，避免容器残留；
- 镜像名必须是合法引用且不能以 `-` 开头，防止被 Docker 当成命令行选项；
- `AGENT_EXECUTOR_DOCKER_BIN` 可改成 `podman`、rootless docker 包装脚本等，
  支持带参数（按单/双引号拆分）。

## 容器用户

- Python 侧总是显式传 `user`：POSIX 用后端进程的 `uid:gid`（workspace 因此可以保持
  0700，不必对宿主放开权限），Windows 用 `0:0`；
- 直接调用本二进制且省略 `user` 时：Linux/macOS 默认 `65534:65534`（nobody），
  Windows 默认 `0:0`；
- 可以用请求里的 `user` 或 Python 侧的 `EXECUTOR_USER` 覆盖。

**不要**在普通 Rust 子进程里执行不可信代码并称之为 Sandbox。容器共享宿主机内核，
真正需要独立内核时用 `sandbox.backend = "firecracker"`（microVM，见
`docs/features/execution/executor-firecracker.md`）。

## 开发与测试

```bash
cargo test    # 协议、沙箱后端、Docker 参数、产物扫描的单元测试，不需要 Docker
cargo build   # Python 侧的端到端测试会使用 target/debug/agent-executor
```

Python 侧用 `backend/tests/fixtures/fake_docker.py` 模拟 docker CLI，所以 CI 不需要
容器运行时也能验证「超时 → 杀容器 → 返回 timeout」这条链路（见
`backend/tests/execution/test_executor.py`）。协议 v2 的假执行器在
`backend/tests/fixtures/fake_executor.py`（带 `streaming` 模式，可回放日志帧）。

Linux CI 在构建后还会运行 `python3 scripts/e2e_bwrap_proxy.py`：真实
`agent-executor` + bwrap + 出口代理 + Unix socket 中继 + 每任务规则 + 拒绝事件
归属，外层用 fake `systemd-run`，因此不依赖 runner 的 user systemd bus。
Landlock helper 已在 WSL 验证：允许根之外的目录写入被拒绝，`/tmp` 可写。

## 后续

- ~~Firecracker 后端~~（已实现：`src/firecracker.rs` + `src/guest.rs`，
  需要 Linux + `/dev/kvm`；镜像用 `scripts/build-firecracker-initramfs.sh` 生成）；
- 出口代理的容器化部署与端口策略细化；
- 镜像预热与快照；
- 容器级配额与并发调度（当前并发限制在 Python 侧）。
