# prism-sandbox

Prism 的独立沙箱包（Rust crate）：负责把「一条执行请求」变成隔离环境里的一个进程，
并统一超时、输出上限、进程树清理和后端能力探测。隔离本身由成熟组件提供，
本包不实现 namespace、cgroup 或 VMM；bwrap 后端只通过 bubblewrap 的 `--seccomp`
入口注入一份最小 denylist，并可调用宿主提供的 in-sandbox Landlock helper，不自行
编写通用隔离引擎。

设计文档见 [docs/features/execution/sandbox-package.md](../../docs/features/execution/sandbox-package.md)。

## 状态（0.1.0 / M0 + 执行器接入 + OCI）

- 统一请求模型：`SandboxRequest` / `Limits` / `NetworkPolicy` / `InputMount`
- 同步 supervisor：超时、stdout/stderr 流式回调与截断、整组进程清理、清理命令兜底；
  `ExecutionOptions` 支持 `CancelToken`（宿主可按工作区配额等信号主动中止）
- 后端启动计划：
  - `BubblewrapBackend`：Linux、无 daemon；内存/CPU/PID 上限通过
    `systemd-run --scope` 强制（需要可用的 systemd-run）；网络白名单通过宿主
    Unix socket + 沙箱内 `socat` 中继支持（需要 `EXECUTOR_EGRESS_SOCKET` 与宿主
    `socat`）；中继同时暴露 `127.0.0.1:3128`（HTTP）和 `127.0.0.1:1080`（SOCKS5）；
    支持只读输入挂载；x86_64/aarch64 下默认启用最小 seccomp denylist（危险
    syscall 返回 EPERM，`--seccomp` 由 shell 包装器打开 BPF 文件；x86_64 下
    i386 compat 进程使用独立的 syscall 拒绝表，不会因架构校验被终止）；设置
    `PRISM_SANDBOX_LANDLOCK_HELPER` 时把该
    可执行文件绑定到沙箱内，在挂载完成后先施加 Landlock 再 exec 命令；未设置时
    不启用 Landlock
  - `DockerBackend`：Docker/Podman 作为显式选项；保留现有容器隔离参数，
    支持只读输入、资源上限、网络白名单和 `--runtime=runsc`
  - `OciBackend`：直接调用 `crun` / `runc` / `runsc` 运行宿主预置的 rootfs，
    无 daemon；支持只读输入、资源上限、只读根与网络白名单。rootless 下资源上限
    通过 `systemd-run --scope` 强制；seccomp profile 可由宿主提供（未提供则不启用）；
    allowlist 需要 rootfs 内 `socat` 与 `/bin/sh`，通过宿主 Unix socket 中继

`rust-executor` 已通过路径依赖接入本包，并把 `bwrap` 与 `oci` 注册为新后端
（`sandbox.backend = "bwrap"` / `"oci"`）；默认 `auto` 按任务优先 OCI → bwrap →
Docker。OCI 的 `image -> rootfs` 映射由宿主清单提供，见执行器 README。
设置 `EXECUTOR_EGRESS_TOKEN` 时，bwrap/OCI 的代理 URL 以 `request.id` 为用户名、
token 为密码。桌面原生后端迁移仍在后续。

## 构建与测试

```bash
cargo test --manifest-path packages/sandbox/Cargo.toml
```

Linux 上如果安装了 `bwrap`，测试会额外验证真实启动；没有安装时只跑参数与守护进程测试。
资源上限的 systemd-run 参数有单元测试；真实 `bwrap + systemd-run` 冒烟依赖 Linux 环境。
bwrap 最小 seccomp denylist 的 BPF 参数和 shell 包装器有单元/集成测试；开发时已在
WSL 用 bubblewrap 0.12 真实验证普通命令成功、沙箱内 `unshare` 返回 EPERM，以及 fake
`systemd-run` 外层包装下的启动。x86_64 下另用最小 i386 静态程序验证 32-bit compat
不会因架构校验被终止，且 `unshare` 返回 EPERM。`tests/systemd_real.rs` 会在宿主有
可用 systemd user/system bus 时执行真实 `systemd-run --scope` + bwrap 限额组合，
否则显式跳过。Landlock helper 在 WSL 真实验证了 `/tmp` 可写、允许根之外的目录
写入被拒绝。
bwrap 白名单的中继参数有单元测试；开发时已在 WSL 用 bubblewrap 0.9 + socat 1.8
验证 Unix socket bind、沙箱内转发和 loopback 连通。
OCI 配置有单元测试；本机（Windows）不运行真实 runtime。仓库开发时已在 WSL 用
`runc` 1.3 与 `crun` 对同构配置做过 rootless + systemd scope 的手动冒烟，
OCI allowlist 还额外用 runc/crun 的 rootless + network namespace 验证了 tmpfs
`/run/prism`、socket 文件 bind 和容器内 socat 中继。WSL 还用 crun + python:3.12-slim
rootfs 验证了 rootful OCI 配置和资源上限；rootful 不经过 `systemd-run`。CI 目前只跑单测。
Docker 运行时用例不会自动启动容器，避免在开发机上依赖 daemon。

## 最小用法

```rust
use std::sync::Arc;
use prism_sandbox::{
    run, BackendSpec, Limits, NetworkPolicy, OutputSink, SandboxRequest, Stream,
};

struct Logs;

impl OutputSink for Logs {
    fn push(&self, _stream: Stream, bytes: &[u8]) {
        eprint!("{}", String::from_utf8_lossy(bytes));
    }
}

let request = SandboxRequest {
    id: Some("demo".into()),
    argv: vec!["sh".into(), "-c".into(), "echo hello".into()],
    workspace: std::env::temp_dir(),
    inputs: Vec::new(),
    limits: Limits::default(),
    network: NetworkPolicy::none(),
};

let sink: Arc<dyn OutputSink> = Arc::new(Logs);
let execution = run(&BackendSpec::Bubblewrap, &request, Some(sink))?;
assert!(execution.status == prism_sandbox::Status::Succeeded);
```

切换到 Docker 只改后端配置和镜像：

```rust
let spec = BackendSpec::Docker {
    image: "python:3.12-slim".into(),
    user: Some("65534:65534".into()),
    runtime: None,
};
```

## 边界

- 本包不读取租户、审批、数据库或 HTTP 协议；这些仍由 backend / `agent-executor` 负责。
- 后端不可用、缺能力时返回错误，**不自动降级**。
- 镜像、rootfs、内核等宿主路径必须由宿主解析，不能来自模型参数。
- 跨平台：核心 API 可在 Windows/macOS 编译；Linux 轻量后端在非 Linux 上按不可用处理。
