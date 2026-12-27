# 沙箱后端可切换（Sandbox backend trait）

> 对标对象：Octop「沙箱运行时可替换（gVisor / Firecracker）」（V0.3 Execution 补齐项）
> 状态：**已实现**（Docker 与 gVisor 两个容器后端；microVM 后端 Firecracker
> 走另一条执行模型，见 [executor-firecracker.md](executor-firecracker.md)；
> Linux 轻量后端 bwrap 与 OCI runtime（crun/runc/runsc）由独立沙箱包提供，见
> [sandbox-package.md](sandbox-package.md)；默认 `auto` 按任务选择 OCI/bwrap/Docker）
> 目标版本：V0.3

## 1. 问题

隔离执行器此前把「怎么起容器」**硬编码在 `docker.rs` 里**：

```rust
Command::new("docker").args(["run", "--rm", "--init", ...])
```

这意味着：

1. **换隔离机制 = 改 Rust 代码 = 重新发版**。后端、工具定义、运维配置
   都无法选择用哪种沙箱。
2. **Docker 不是最强的隔离**。容器共享宿主机内核，
   内核漏洞可以直接逃逸。对「跑用户给的代码」这种场景，
   gVisor（用户态内核）比裸 Docker 强一个量级——
   但平台没有开关能切过去。

## 2. 根因

执行器里其实混着**两件不同的事**：

| 职责 | 内容 |
|---|---|
| **执行流程** | 超时、杀容器、产物收集、日志流、退出码分类 |
| **起容器的方式** | `docker run` 的参数长什么样 |

前者跟隔离机制无关（gVisor 容器一样要超时、要收产物），
后者才是会变的部分。它们混在一个文件里，换后端就得重写前者。

所以要拆的不是「容器怎么跑」，而是「**参数怎么拼**」。

> gVisor 特别适合这个拆法：runsc 是**替代 runc 的容器运行时**，
> 用法就是 `docker run --runtime=runsc ...`——
> 隔离机制换掉了，容器模型没换，执行流程可以原样复用。

## 3. 方案

### 3.1 trait 只管参数，不管执行

`rust-executor/src/sandbox.rs:21`：

```rust
pub trait SandboxBackend {
    fn name(&self) -> &'static str;
    fn build_args(&self, job: &Job, name: &str) -> Vec<String>;
    fn build_run_args(&self, job: &Job, name: &str) -> Vec<String> { /* 默认实现 */ }
    fn available(&self) -> bool;
    fn preflight(&self) -> Result<(), String> { Ok(()) }
}
```

**刻意做得很窄**：后端只负责「拼参数」，不负责执行。

> **不要**把这个 trait 扩大成「能执行任意命令」——那样每个后端都要自己实现
> 超时、杀进程、产物收集、日志流，代码会立刻失控，
> 而且每加一个后端就要重测一遍执行流程。

执行流程留在 `docker.rs` 的 `run_with_backend`（`docker.rs:242`），
它只认一个 `&dyn SandboxBackend`。

### 3.2 两个后端

| 后端 | 实现 | 差异 |
|---|---|---|
| `docker` | `DockerBackend`（`sandbox.rs:71`） | 显式选项、auto 的最后兜底；隔离靠 Docker 本身 |
| `gvisor` | `GvisorBackend`（`sandbox.rs:85`） | 额外插入 `--runtime=runsc` |

gVisor 的实现只有三行有效内容：

```rust
fn build_args(&self, job: &Job, name: &str) -> Vec<String> {
    let mut args = crate::docker::build_isolation_args(job, name);
    // --runtime 必须在 image 之前，docker 才会把它当成运行时选择而不是镜像名。
    args.insert(1, "--runtime=runsc".to_string());
    args
}
```

**其余隔离参数完全不变**——`--read-only`、`--cap-drop ALL`、
`--security-opt no-new-privileges`、内存/CPU/PID 限制照旧。
换后端不意味着放松隔离。

`--runtime` 必须排在 image 之前：docker 是从左往右扫参数的，
`--runtime=runsc` 出现在 image 后面会被当成传给容器的参数。
`sandbox.rs:166` 的单测专门锁住了这个顺序。

### 3.3 后端选择：两道关卡，都显式拒绝

| 关卡 | 位置 | 行为 |
|---|---|---|
| 协议层 | `check_sandbox`（`protocol.rs:379`） | 未知后端 → `invalid_request` |
| 装配层 | `backend_for`（`sandbox.rs:63`） | 未知后端 → `None` → `invalid_request` |

**未知后端绝不悄悄退回 Docker。** 那会让运维以为自己在用 gVisor，
实际跑的是普通容器——这是**比报错严重得多**的失败模式。
错误信息会直接写出「只支持 docker / gvisor / bwrap / oci / firecracker」。

### 3.4 preflight：只给「错误发生在 docker 之外」的后端用

`sandbox.rs:48` 的默认实现什么都不做：

```rust
fn preflight(&self) -> Result<(), String> { Ok(()) }
```

只有 gVisor 覆写它（`sandbox.rs:101`）：runsc 没注册时，
docker 会报一句不好懂的 `unknown runtime`。所以提前查一次
`docker info` 的 `Runtimes` 字段（`docker.rs:516`），
给出能看懂的提示：

> 沙箱后端 gvisor 不可用：gVisor 运行时 runsc 未注册（docker runtimes 里没有 runsc）

**Docker 本身不做预检。** 这是刻意改掉的：
先前版本会先调一次 `docker version` 探测可用性，但那样会把
「docker daemon 没起」误报成别的错误，而且多一次 docker 调用。
现在 Docker 不可用时由 `docker run` 自己返回 125，
`classify` 映射成 `executor_unavailable`——那才是准确的错误语义
（`main.rs:96`）。

### 3.5 后端由服务端配置决定

`EXECUTOR_SANDBOX_BACKEND`（`backend/app/core/config.py:145`），
默认 `auto`。后端把它带进请求：

```python
"sandbox": {"backend": settings.executor_sandbox_backend},
```

**模型与工具定义不能自带后端。** 和网络策略同一个道理：
「用哪种隔离」是宿主级权限，不是可协商的参数。

### 3.6 `--check` 告诉运维有哪些后端可用

`rust-executor/src/main.rs:115`：

```json
{
  "schema_version": "2",
  "docker_available": true,
  "default_image": "python:3.12-slim",
  "default_user": "0:0",
  "sandbox_backends": [
    {"backend": "docker", "available": true},
    {"backend": "gvisor", "available": false},
    {"backend": "bwrap", "available": false},
    {"backend": "firecracker", "available": false},
    {"backend": "oci", "available": false},
    {"backend": "auto", "available": true}
  ]
}
```

`gvisor` 的 `available` 走的是 `preflight` 判定——
运维不用自己去猜「runsc 到底装没装」。`bwrap` 的 `available` 由独立沙箱包探测：既看 `bwrap` 二进制，也真的创建一个
最小沙箱（`--unshare-all --ro-bind / / -- /bin/sh -c true`），因此非特权 user
namespace 或 AppArmor/seccomp 拦截会被识别为不可用，而不是只看见文件存在。
资源上限能力另看 `systemd-run`，
请求限额但 systemd-run 不可用时会显式失败。`oci` 由独立沙箱包探测
runtime、rootfs 清单以及 rootless 下的 systemd-run 限额能力。
`auto` 的 `available` 表示当前至少有一个 auto 可选后端（docker / bwrap / oci）可用；真正的选择按任务进行：
镜像在 OCI rootfs 清单中登记优先 OCI，其次可用的 bwrap，最后 Docker。

## 4. 边界（不做什么）

- **这个 trait 不覆盖 Firecracker**。它不是「换个 docker 参数」——它是完全不同的
  进程模型（microVM），没有 `docker run` 参数可拼。后续已单独实现
  [executor-firecracker.md](executor-firecracker.md)：`Backend` 枚举分派，
  微虚拟机走自己的 vsock 驱动，容器 trait 保持窄。
- **这个 trait 也不覆盖 bwrap / oci**。它们不是 Docker 参数，而是独立沙箱包
  （`prism-sandbox`）里的其他后端；执行器通过 `Backend::Light` 分支接入，
  超时、日志、产物与工作区配额语义保持不变。
- **显式后端不自动降级**。gVisor 不可用就报错，**不退回 Docker**。
  `auto` 是服务级的显式策略，不是对显式后端的静默降级。
- **不做按工具/按租户选后端**。后端是**服务级**配置；`auto` 只按服务端配置的
  策略和任务能力（OCI rootfs、输入挂载）选择。混成租户级就等于让调用方决定隔离强度。
- **不按后端改隔离参数**。gVisor 后端**继承全部** Docker 隔离参数，
  不因为「反正有 gVisor」就放松 `--cap-drop`、`--read-only`。
- **不自动安装 runsc**。执行器只检查它在不在，不去改宿主机。
- **不改执行流程**。超时、杀容器、产物收集这些逻辑对所有后端一样。

## 5. 验证

- `rust-executor/src/sandbox.rs` 单测覆盖：后端选择跟随请求
  （含未知后端返回 `None`）、gVisor 加 `--runtime=runsc` 且排在 image 之前、
  gVisor 保留全部 Docker 隔离参数、Docker 后端不带 `--runtime`、`auto`
  （OCI rootfs 优先、allowlist 缺 socket 时落到 Docker、损坏清单显式失败）。
- `rust-executor/src/protocol.rs` 单测：未知后端被拒、`auto` 被接受。
- `backend/tests/execution/test_executor_v03.py`：请求里确实带上了 `sandbox` 字段。

> **本机没有 Docker 引擎，也没有装 gVisor**。以上都是参数层面的验证，
> 没有跑过真实的 gVisor 容器。

## 6. 部署注意

### 孤儿容器回收

执行容器带有 `agent-executor=1`、任务 ID 和截止时间标签。worker 异常退出后，运维可安全执行：

```bash
agent-executor --cleanup
```

该命令只强制删除带执行器标签且截止时间已到的容器；标签缺失、格式非法或尚未到期的容器
保持不动。命令输出 JSON，失败时返回非零退出码，适合由 systemd timer、CronJob 或启动脚本调用。

**升级顺序同协议 v2**：先升 Rust 二进制，再升后端。
新后端会发 `sandbox` 字段，旧二进制不认识（`deny_unknown_fields`），
会直接拒绝请求。

**开 gVisor 之前**：

1. 装好 runsc 并注册成 docker runtime
   （`docker runtimes` 里能看到 `runsc`）；
2. `agent-executor --check` 确认 `sandbox_backends` 里 gvisor 是 `available: true`；
3. 再把 `EXECUTOR_SANDBOX_BACKEND` 改成 `gvisor`。

三步没做完就改配置，执行会**显式失败**（`sandbox_unavailable`），
不会退回到 Docker 悄悄跑。
