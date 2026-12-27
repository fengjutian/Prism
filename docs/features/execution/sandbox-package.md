# 独立沙箱包（prism-sandbox）

> 状态：**M0 / M1 已落地，M2 进行中**（`bwrap` 与 `oci` 已接入 `rust-executor`；
> 桌面受管环境默认 `native`；bwrap 与 OCI 已支持宿主 Unix socket 网络白名单；
> executor 默认 `auto`，按任务优先 OCI → bwrap → Docker）
> 计划位置：`packages/sandbox`（Rust crate，发行名 `prism-sandbox`，导入名 `prism_sandbox`）
> 关联文档：[执行器沙箱后端](executor-sandbox-backends.md)、[网络白名单](executor-network-allowlist.md)、
> [Firecracker 后端](executor-firecracker.md)、[桌面 Shell 沙箱](../operations/shell-execution.md)

## 1. 问题

沙箱能力和它的宿主混在一起：

- `rust-executor` 里同时有 Docker 参数、执行流程、超时、日志、产物收集、
  Firecracker 的 vsock 驱动，以及桌面端的 bwrap / Seatbelt / AppContainer 实现；
- 换一个隔离方式要改执行器本体，测试也只能在完整执行器里做；
- Docker 长期是默认执行路径，桌面和轻量部署被迫接受一个 daemon +
  容器引擎的重量；
- 桌面 Shell 与 executor 各自维护「起隔离进程」的代码，超时、流式输出、
  进程树清理、能力探测重复实现。

因此把**隔离与启动**抽成一个独立包，让「在哪跑」和「怎么执行任务」分开。
包提供统一的沙箱接口，执行器只负责协议、策略和任务编排。

## 2. 目标与非目标

### 2.1 目标

1. 新建可独立构建、测试、复用的 Rust crate `prism-sandbox`；
2. 统一「请求 → 启动计划 → 执行结果」的契约，包住启动、超时、输出上限、
   进程树清理和能力探测；
3. 默认走轻量方案：Linux 上不依赖 Docker daemon 也能起沙箱；
   Docker 保留为一个显式后端选项；
4. 对不可用的后端显式失败，不自动降级、不悄悄放宽隔离；
5. 为后续 OCI runtime（crun/runsc）、桌面原生沙箱、microVM 留出统一接口。

### 2.2 非目标

- **不自研隔离引擎**：不实现内核命名空间、cgroup、VMM 或容器运行时；
  只用成熟组件（bubblewrap、crun/runc/runsc、Docker/Podman、Seatbelt、
  AppContainer 等）。bwrap 的 seccomp 过滤器只是通过 bubblewrap 官方
  `--seccomp` 入口注入的最小 denylist，不构成通用 seccomp 策略引擎。
- **不负责宿主治理**：租户、审批、审计、策略、任务队列、产物数据库、
  HTTP/JSON 协议都留在 backend / `rust-executor`。
- **不实现网络代理**：出口代理和规则判定仍在 backend；本包只接收
  「禁网 / 指向代理」这类策略，并负责把它落到启动参数上。
- **v1 不承诺 macOS / Windows 上运行隔离的 Linux 工具链**：
  桌面 Shell 继续用各平台的原生沙箱；跨平台执行 Linux 工具链仍需要
  VM（Docker Desktop、Podman machine、WSL2 或远端 Linux 执行器）。

## 3. 包边界

### 3.1 为什么是 Rust crate

- 沙箱启动发生在 `rust-executor` 和 `prism-shell` 两个 Rust 二进制里，
  共享一个 crate 比让 Python 再实现一遍更直接；
- 进程组/Job Object、文件描述符、OCI bundle、信号和超时逻辑离系统层近；
- 包不依赖 Python、FastAPI、数据库或执行器协议，可以在没有 backend 的
  机器上独立 `cargo test`。

backend 不直接 `import` 本包；它继续通过 `agent-executor` 使用沙箱能力。
如果以后需要 Python 直接调用，再单独加薄绑定，不在 v1 引入 Python 依赖。

### 3.2 依赖方向

```text
backend ──(JSON 协议)──▶ agent-executor ──▶ prism-sandbox
                              │
桌面 shell ──(请求)──▶ prism-shell ────────▶ prism-sandbox
```

`prism-sandbox` 不依赖 `agent-executor`、`app.*` 或任何数据库。
反过来，执行器和桌面 Shell 通过路径依赖使用它。

### 3.3 包负责 / 不负责

| 归包 | 不归包 |
|---|---|
| 请求校验（路径、挂载、参数、后端能力） | 租户、权限、审批、审计 |
| 后端选择、可用性探测、启动计划 | 任务队列、协议版本、JSON 编解码 |
| 启动子进程、输出流、超时、杀进程树 | 产物登记、内容索引、下载链接 |
| 只读输入 / 可写 workspace 的挂载契约 | 输入/产物的数据库记录 |
| 资源上限参数与能力声明 | 网络白名单规则解析与代理实现 |
| 清理与孤儿资源约定 | 镜像构建、分发与运行时拉取 |

## 4. 核心模型

包的核心对象是 `SandboxRequest`、`BackendSpec`、`LaunchPlan`、`Execution`。
后端（backend）负责把「业务任务」翻译成 `SandboxRequest`；包不猜业务。

### 4.1 请求

```rust
pub struct SandboxRequest {
    pub id: Option<String>,             // 可选的宿主标识，用于标签/命名
    pub argv: Vec<String>,              // 程序与参数，逐项传递，不经过 shell
    pub workspace: PathBuf,             // 宿主上的工作目录，挂到 /workspace
    pub inputs: Vec<InputMount>,        // 只读输入：source -> 沙箱内相对路径
    pub limits: Limits,                 // 超时、内存、CPU、PID、输出上限
    pub network: NetworkPolicy,         // 默认禁网；后续接代理
}

pub enum BackendSpec {                  // 宿主级配置，不在请求里，也不来自模型
    Bubblewrap,
    Docker { image: String, user: Option<String>, runtime: Option<String> },
    Oci { runtime: String, rootfs: PathBuf, user: Option<String> },
}
```

约束：

- `argv` 非空；不拼接 shell 字符串；参数原样传递。
- `workspace` 必须是绝对路径的存在的目录；`inputs.target` 必须是
  `/workspace` 下的安全相对路径，拒绝 `..`、绝对路径、盘符、反斜杠和
  `output` 首段（与既有执行器规则保持一致）。
- 镜像、rootfs、内核、initramfs 等**宿主资源路径只能由宿主解析**，
  不能来自模型参数。
- 每个后端声明自己的能力（镜像、内存上限、CPU 上限、网络白名单等）；
  请求要求了后端做不到的能力时返回 `InvalidRequest` / `Unsupported`，
  不忽略。

### 4.2 启动计划与执行结果

```rust
pub struct LaunchPlan {
    pub program: PathBuf,               // 例如 bwrap、crun、docker
    pub args: Vec<OsString>,
    pub env: Vec<(OsString, OsString)>,
    pub cwd: Option<PathBuf>,
    pub cleanup: Vec<CommandSpec>,      // 超时/退出后的清理命令（如 docker rm -f）
    pub cleanup_paths: Vec<PathBuf>,    // 清理后删除的临时路径（OCI bundle 等）
}

pub struct Execution {
    pub status: Status,                 // Succeeded / Failed / TimedOut / Aborted
    pub exit_code: Option<i32>,
    pub stdout: Vec<u8>,
    pub stderr: Vec<u8>,
    pub stdout_truncated: bool,
    pub stderr_truncated: bool,
    pub duration: Duration,
}
```

`stdout` / `stderr` 保留原始字节，**二进制判断、文本解码和展示截断仍留给宿主**
（既有执行器的 binary guard 规则不变）。输出上限由包在读取管道时执行，
达到上限后继续排空管道但不再累积，避免子进程因管道写满而卡死。

### 4.3 后端接口

```rust
pub trait SandboxBackend {
    fn name(&self) -> &'static str;
    fn capabilities(&self) -> Capabilities;
    fn probe(&self) -> Availability;          // Ready / Missing(reason)
    fn plan(&self, request: &SandboxRequest) -> Result<LaunchPlan, SandboxError>;
}

pub fn execute(
    backend: &dyn SandboxBackend,
    request: &SandboxRequest,
    sink: Option<Arc<dyn OutputSink>>,
) -> Result<Execution, SandboxError>;

pub fn run(                             // 便捷入口：按 BackendSpec 选 driver 再 execute
    spec: &BackendSpec,
    request: &SandboxRequest,
    sink: Option<Arc<dyn OutputSink>>,
) -> Result<Execution, SandboxError>;
```

`execute` 是同步 API：`agent-executor` 可以在自己的异步运行时里
`spawn_blocking`，`prism-shell` 可以直接用。包不绑 tokio，避免把运行时
选择带进独立包。

`execute` 返回 `Err(Unavailable)` 表示后端不可用，返回
`Ok(Execution { status: TimedOut, .. })` 表示进程已启动但超时被终止；
两者由宿主分别映射到既有的 `sandbox_unavailable` 和超时结果。

需要流式输出之外的钩子时使用 `execute_with` / `run_with` 和
`ExecutionOptions { sink, cancel }`。`CancelToken` 由宿主主动触发（例如
工作区配额监控），supervisor 在两次 `try_wait` 之间检查并杀掉进程树，
返回 `Status::Aborted`；原因由宿主自己保存。

## 5. 后端与默认策略

### 5.1 目标后端

| 后端 | 组件 | 需要 Docker | 隔离模型 | 定位 |
|---|---|---|---|---|
| `bwrap` | bubblewrap | 否 | namespaces + 只读挂载 + 最小 seccomp denylist + 可选 Landlock helper | Linux 宿主工具链、轻量 |
| `oci` | crun / runc / runsc | 否（无 daemon） | OCI 容器；runsc 时为用户态内核 | **Linux executor 的默认轻量档** |
| `docker` | Docker / Podman CLI | 是（或 Podman） | 沿用现有容器隔离参数 | **显式选项**：兼容现有部署、跨平台 |
| `native` | Seatbelt / AppContainer / bwrap | 否 | 各平台系统沙箱 | 桌面 Shell |
| `microvm` | Firecracker / Kata | 否（需 KVM） | 硬件虚拟化 | 服务端强隔离，后续迁移 |

这张表不是「v1 全部实现」，而是包要容纳的边界。v1 先落地核心契约和
bwrap / Docker 两个驱动；OCI runtime 是紧接着的 P1，因为它是去掉
Docker daemon 又保留容器隔离语义的关键路径。

### 5.2 默认策略

- **桌面 Shell**：默认 `native`；`local` 只在用户明确信任项目时选择；
  Docker 不是桌面默认前提。
- **Linux executor**：默认 `auto`。每个任务按以下顺序选择：
  1. 镜像在 OCI rootfs 清单中登记 → OCI（配置了却没配好时显式失败）；
  2. bwrap 可用（allowlist 还需要 socket/socat）→ bwrap；
  3. 否则 → Docker。
  显式配置 `docker` / `bwrap` / `oci` / `gvisor` 时不走 auto，也不会回退。
  Docker 因此成为显式选项或 auto 的最后兜底。需要强隔离时由部署策略要求
  `runsc` 或 microVM，不静默降级。
- **macOS / Windows**：桌面 Shell 用原生沙箱；要运行隔离的 Linux 工具链
  仍需 VM（Docker/Podman/WSL2）或远端 Linux 执行器。包不会假装本地有
  轻量的 Linux 工具链。
- **兼容性**：现有 `docker` / `gvisor` / `firecracker` 行为保持不变，
  直到对应驱动迁移到包并通过契约测试。

### 5.3 bwrap 驱动

- `probe()` 不只检查 `bwrap --version`，还会运行一次最小沙箱探测
  （`--unshare-all --ro-bind / / -- /bin/sh -c true`）；宿主禁用非特权
  user namespace 或被 AppArmor/seccomp 拦截时报告不可用；
- 只读绑定系统目录，workspace 以可写绑定挂到 `/workspace`，清空环境变量；
- 用 `--unshare-all` 建立独立命名空间，因此默认没有网络；需要白名单时
  把宿主 egress proxy 的 Unix socket 只读 bind 进沙箱，并用沙箱内 `socat`
  把 `127.0.0.1:3128`（HTTP）与 `127.0.0.1:1080`（SOCKS5）转发过去，
  环境变量 `HTTP(S)_PROXY` 与 `ALL_PROXY` 分别指向它们；设置
  `EXECUTOR_EGRESS_TOKEN` 时 URL 以 job id 为用户名、token 为密码，见
  [srt 借鉴](sandbox-runtime-reference.md)；
- `--die-with-parent`、丢弃 capability；进程以当前非特权用户运行；
- **最小 seccomp denylist**：在 x86_64/aarch64 上默认启用，按启动计划写入
  权限为 `0600` 的 BPF 临时文件，由 shell 包装器打开为 fd 3 后交给
  `bwrap --seccomp 3`。`mount`、`ptrace`、`bpf`、`unshare`、`setns`、`kexec`、
  `keyctl`、`userfaultfd` 等危险 syscall 返回 `EPERM`；普通进程行为保持不变。
  这是 denylist，不是完整 allowlist，也不替代 Landlock；其他架构目前不注入该过滤器；
  native x86_64/aarch64 之外，x86_64 下的 i386 compat 有独立的 syscall 拒绝表，不会
  因架构校验被终止；包装器依赖宿主 `/bin/sh`；
- **Landlock（可选，由宿主 helper 提供）**：executor 在 Linux 且内核支持时把自身
  路径写入 `PRISM_SANDBOX_LANDLOCK_HELPER`；bwrap 把该可执行文件只读绑定为
  `/run/prism/landlock-helper`，并在挂载完成后先执行
  `/run/prism/landlock-helper --landlock-helper -- <command>`。helper 施加只读 `/`、
  可写 `/workspace`/`/tmp`/`/dev`/`/run/prism` 和只读 `/proc` 的 Landlock 规则，
  再 exec 原命令。未设置该环境变量时不启用 Landlock；设置了但文件不可用会显式失败；
  Landlock 的规则实现不在包内，由 executor 的 helper 模式提供；
- 输入文件用 `--ro-bind` 挂到 `/workspace/<target>`；bwrap 会在宿主 workspace
  中创建缺失的父目录和空占位文件（OCI 也有同样的挂载点副作用），调用方应使用
  受控的每任务 workspace；
- **资源上限通过 `systemd-run --scope` 强制**（MemoryMax / MemorySwapMax /
  TasksMax / CPUQuota）。systemd-run 不可用时，请求要求这些上限时后端返回
  `Unsupported`，不忽略；`Capabilities` 会随探测结果变化。seccomp 包装器位于
  systemd-run 内层，由 shell 打开 BPF 文件，因此不依赖 systemd-run 传递额外 fd。


### 5.4 OCI 驱动

- 宿主预先准备只读 rootfs（可用 `skopeo` / `umoci` 离线解包），执行时
  不拉镜像、不依赖 daemon；执行器用 `EXECUTOR_OCI_ROOTFS_MANIFEST` 把
  `image` 映射到 rootfs 目录，模型不能指定宿主路径；
- 每次 job 生成 OCI bundle（`config.json`），直接调用
  `crun` / `runc` / `runsc`（`EXECUTOR_OCI_RUNTIME`，默认 `crun`）；
- 只读根文件系统、只读输入、空 capability、`noNewPrivileges`、只读/屏蔽
  的 `/proc` 路径由配置提供；支持 `memory` / `cpu` / `pids` 资源上限；
- rootless 时配置 user namespace，将容器 uid/gid 0 映射到宿主执行器用户；
  rootful 时使用宿主传入的 `uid:gid`。**rootless 下资源上限放在
  `systemd-run --scope` 上**，OCI 配置不写 `linux.resources`，避免无
  cgroup 权限时 runtime 创建 cgroup 失败；
- runtime 可切换为 `runsc` 以获得 gVisor 级隔离，不需要另起 Docker；
- seccomp 由宿主 profile 提供：执行器可用 `EXECUTOR_OCI_SECCOMP` 指定，
  未指定时探测 `/usr/share/containers/seccomp.json` 等宿主文件；都不可用则
  不启用 seccomp（由部署策略决定是否接受）；
- 网络白名单使用宿主 egress proxy 的 Unix socket：OCI 配置挂 tmpfs
  `/run/prism` 并只读 bind socket，沙箱内用 `socat` 监听
  `127.0.0.1:3128`（HTTP）与 `127.0.0.1:1080`（SOCKS5）；rootfs 必须自带
  `socat` 和 `/bin/sh`，否则显式拒绝。`EXECUTOR_EGRESS_TOKEN` 会把 job id 与
  token 写入沙箱内代理 URL，供代理做认证和日志归属。
- OCI allowlist 已在 runc 与 crun 的 rootless + network namespace 路径手工验证；
  rootful 已在 WSL 用 crun + python:3.12-slim rootfs 验证，包含资源上限配置；rootful
  不需要 `systemd-run`。rootful 下容器进程仍丢弃全部 capability，因此显式把进程
  user 设为 root 时，workspace 需由 root 拥有或具备写权限（默认使用宿主执行器用户
  时与现有 workspace ACL 一致），否则会得到 EACCES。rootless 下的 `systemd-run` 组合
  受当前 WSL 损坏的 user bus 影响，仍依赖 fake runner 的集成测试。

### 5.5 Docker 驱动

- 行为与当前执行器一致：`--network none`、`--read-only`、
  `--cap-drop ALL`、`no-new-privileges`、seccomp、资源上限、仅挂 workspace
  与只读输入；
- 保留为显式选项；不因为是「旧后端」就删掉，跨平台和现有部署仍需要它；
- 超时与清理仍遵守现有语义（`docker kill` + `--rm` / 标签清理）。

## 6. 执行与安全契约

### 6.1 能力探测

- 每个后端实现 `probe()`：返回 `Ready` 或可读的 `Missing(reason)`；
- `--check` / UI 应报告实际可用后端，不靠猜；
- 配置了一个不可用后端时，执行前失败，错误信息给出缺什么；
- 不自动换到更弱的后端。`fallback` 只能由运维显式配置，且必须先声明。

### 6.2 启动流程

1. 校验请求（参数、路径、输入目标、能力要求）；
2. `probe()` 后端；
3. `plan()` 生成启动计划；
4. 启动子进程，stdin 为空或按约定关闭，stdout/stderr 分别读取；
5. 有界累积输出并通知 `OutputSink`；
6. 到时间杀**整个进程树/容器**，不是只杀直接子进程；
7. 正常退出或超时后执行清理（临时目录、容器名、孤儿资源）；
8. 返回 `Execution`，由宿主映射成既有的 `ExecutionResult` 与错误码。

### 6.3 资源与清理

- 超时以「总预算」计：启动、执行、收尾都算在内；
- 读取管道要有退出条件，避免孙子进程持有管道导致挂死；
- Unix 用独立进程组/会话 + `kill`；Windows 用 Job Object；容器用
  `docker kill` 或 runtime 的 `delete --force`；
- 清理必须是幂等的，drop 时也要兜底；
- 包不负责产物登记，但保证 `<workspace>/output` 在退出后可读。

### 6.4 网络

- 默认 `none`；不因为宿主有网就让沙箱有网；
- 后续的白名单用**后端无关的 Unix socket 代理**：沙箱内只挂代理 socket，
  规则与 DNS 判定在宿主代理（继续沿用现有 egress proxy 的判定链）；
- 在代理通道完成前，`allowlist` 仍只由现有 Docker/gVisor 路径承担，
  轻量后端请求 `allowlist` 时应明确拒绝，而不是当作禁网成功执行。

### 6.5 输入、workspace 与产物

- 输入来源只能是宿主登记的产物或受控文件，路径在宿主侧解析；
- 目标路径双端校验（宿主 + 包），只读挂载，不允许覆盖产物目录；
- workspace 挂载方式与产物目录约定沿用现有执行器；
- 软链接/挂载点检查继续放在宿主侧（已有 `checked_root` 规则），
  包只消费已经校验过的宿主路径。

## 7. 与现有执行器的集成

1. `rust-executor/Cargo.toml` 增加路径依赖；包先独立存在，再逐个接入
   后端，避免一次性重写 Docker/Firecracker 逻辑；
2. 执行器保留 JSON 协议和结果映射；`bwrap` 与 `oci` 已作为新后端接入
   （`sandbox.backend = "bwrap"` / `"oci"`），并支持 `auto` 策略。bwrap 与 OCI
   都支持只读输入和网络白名单（OCI 的 rootfs 需含 `socat` 与 `/bin/sh`）；
   `docker` 驱动与现有 `docker.rs` 做行为对照；
3. `Job.image` 的语义由宿主解析：Docker 用容器镜像，OCI 用
   `EXECUTOR_OCI_ROOTFS_MANIFEST` 中登记的 rootfs；模型不能指定宿主路径；
4. 协议层新增后端名时沿用两道校验：未知后端拒绝、不可用后端拒绝；
   需要能力协商，避免 `deny_unknown_fields` 式的强耦合升级；
5. 默认值：桌面 Shell 默认 `native`；executor 默认 `auto`。已有 Agent 和
   部署的显式 backend 配置保留，不静默改写。
6. Python 侧的 `offline_executor_available` / `require_offline` 已把 `bwrap`
   与 `oci` 纳入离线后端集合（docker / gvisor / bwrap / oci / auto）；插件隔离与
   受目录保护的 workspace shell 不再强制依赖 Docker。同时需要输入、allowlist
   和命令级策略的任务仍应使用 docker / gvisor。
7. 后端 Settings 会把 `EXECUTOR_EGRESS_SOCKET`、`EXECUTOR_OCI_RUNTIME`、
   `EXECUTOR_OCI_ROOTFS_MANIFEST`、`EXECUTOR_OCI_SECCOMP` 显式传给 executor
   子进程；只写在 `backend/.env` 也能生效，不依赖 Pydantic 自动导出环境变量。

## 8. 分期

| 阶段 | 内容 | 退出条件 |
|---|---|---|
| M0 ✅ | 包骨架、核心类型、校验、supervisor、bwrap / Docker 的启动计划生成 | 包内单测通过（Windows 30 条；Linux 另有 bwrap 冒烟）；不接执行器 |
| M1 ✅ | `agent-executor` 接入 bwrap；`--check` 报告 bwrap；桌面 shell 默认改 native | bwrap 接入与桌面受管默认 native 已完成；服务器保留 isolated |
| M2 🚧 | OCI 驱动（crun/runc/runsc）与 rootfs 解析；rootless 资源上限；后端无关代理通道；auto 选择 | OCI 与 rootfs 解析已接入；bwrap/OCI 白名单已接入；auto 已接入；契约测试待补 |
| M3 | 桌面原生驱动迁移进包；统一超时/输出/清理 | 两个二进制共用一套 supervisor |
| M4 | microVM 视角的驱动整理；强隔离后端能力声明 | 现有 firecracker 回归通过；不要求重写 |

## 9. 验证

- **包内单测**：请求校验、输入目标逃逸、能力不足拒绝、bwrap/Docker
  启动参数、输出截断、超时杀进程组、清理幂等；
- **auto 选择**：OCI rootfs 优先；allowlist 缺少宿主 socket 时 bwrap 不可用并
  落到 Docker；损坏的 OCI 清单显式失败；
- **真实环境**：Linux runner 上跑 bwrap（无 Docker）与 OCI runtime；
  Docker 可选；macOS/Windows 只做编译和桌面原生测试。当前开发已在 WSL 用
  `runc` 1.3 与 `crun` 对同构 OCI 配置做过 rootless + `systemd-run --scope` 的
  手动冒烟（含只读输入与资源上限）；bwrap 只读输入绑定已用 bubblewrap 0.9
  验证（目标父目录缺失时 bwrap 会在宿主 workspace 创建占位目录/文件）；bwrap
  网络白名单已用 bubblewrap 0.9 + socat 1.8 做过 Unix socket bind + 沙箱内转发
  + loopback 连通的手动冒烟；bwrap 最小 seccomp denylist 已在 WSL（Fedora 44，
  bubblewrap 0.12）用真实 bwrap 验证：42 个单元测试、1 个 fake
  `systemd-run` 集成测试和 1 个真实 `systemd-run` 集成测试通过（当前环境无可用
  user bus 时该真实测试自行跳过），沙箱内 `unshare(CLONE_NEWUSER)` 返回 EPERM；
  Landlock helper 已验证 `/tmp` 可写、允许根之外的目录写入被拒绝；
  OCI allowlist 已用 runc/crun 的 rootless + network namespace 路径验证 tmpfs
  `/run/prism` + socket 文件 bind + 容器内 socat 中继；rootful 已在 WSL 上用 crun +
  python:3.12-slim rootfs 验证（含资源上限），rootful 不依赖 systemd-run；
  CI 的 rust-executor job（固定 `ubuntu-24.04`）已安装 `bubblewrap` 和 `socat`，
  包内真实 bwrap 执行、输入挂载、白名单中继与 seccomp 测试会实际运行；并在
  `cargo build` 后运行 `scripts/e2e_bwrap_proxy.py`：真实 `agent-executor` +
  bwrap + 出口代理 + Unix socket 中继 + 每任务规则 + 事件归属，使用 fake
  `systemd-run` 以避免依赖 CI 的 user bus。真实 `systemd-run` + rootless 仍待可用
  user bus 环境验证；
- **契约测试**：同一个 SandboxRequest 在不同后端下验证
  workspace 可写、输入只读、网络默认断开、超时返回、输出上限、
  `/workspace/output` 可读；
- **失败语义**：缺 bwrap/crun/runc、缺 userns、缺 cgroup、runtime 未注册
  都要有可读错误，且不得退回更弱后端；
- 当前 Windows 开发机不能运行 Linux 后端，真实环境用例必须在 CI 或
  Linux 机器上补跑；未跑过的不写成「已验证」。

## 10. 边界与风险

- **bwrap 的资源与 seccomp 能力有限**：资源上限依赖 `systemd-run --scope`，
  没有 systemd-run 时请求限额会被拒绝；seccomp 只是最小 denylist，Landlock 通过
  executor helper 可选启用，但仍没有完整 allowlist profile。输入挂载和网络白名单
  已支持，但网络白名单仍依赖宿主代理和 `socat`。这些能力仍不足以承载多租户不可信
  代码；强隔离场景仍应指向 OCI+runsc 或 microVM。
- **OCI runtime 的 rootfs 供应链**：rootfs 的构建、digest、分发和清理是
  新的一层运维责任，不能从模型请求直接取路径。
- **跨平台差异**：本包的核心 API 可以跨平台编译，但 Linux 轻量后端在
  macOS/Windows 上不可用是事实，UI 和错误信息要说清楚。
- **包与执行器版本耦合**：包独立发版后，执行器需固定版本范围；协议仍由
  执行器负责，避免把 JSON schema 演进带进包。
- **不重新造轮子**：bwrap/crun/runsc/Docker/Firecracker 是隔离的提供者；
  包只负责选择、启动、约束和清理。任何「自己实现 namespace/VMM/容器运行时」
  的提议都不在本设计范围内；seccomp 只作为 bwrap 参数注入最小 denylist。
