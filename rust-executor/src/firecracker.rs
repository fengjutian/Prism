//! Firecracker 微虚拟机后端。
//!
//! 与容器后端的关系：**没有关系**。Docker 后端是「拼一段 `docker run` 参数」，
//! 而 microVM 是「拉起一个 VMM、等 guest 里的 agent 就绪、走 vsock 收发帧、
//! 最后把整个 VM 杀掉」。两者共享的只有结果契约（`ExecutionResult`）与
//! 产物约定（`<workspace>/output/`）。
//!
//! # 控制通道
//!
//! 宿主与 guest 之间只走 **vsock**，不共享文件系统、不挂网络：
//!
//! ```text
//! 宿主                          Firecracker                       guest (initramfs)
//!  │── spawn ─────────────────────▶ │                                  │
//!  │                               │ ── boot kernel + initrd ───────▶ │ /init
//!  │                               │                                  │ /agent --guest-agent
//!  │                               │                                  │ bind(AF_VSOCK, :52)
//!  │── CONNECT 52 (unix socket) ──▶ │ ── virtio-vsock 连接 ──────────▶ │ accept()
//!  │ ── {"schema_version":"1",…} ─▶ │ ───────────────────────────────▶ │ 执行 argv
//!  │ ◀── {"kind":"log",…} ──────── │ ◀─────────────────────────────── │ stdout/stderr
//!  │ ◀── {"kind":"result",…} ───── │ ◀─────────────────────────────── │ 退出码 + 产物
//!  │── SIGKILL ──────────────────▶ │                                  │ poweroff
//! ```
//!
//! 选 vsock 而不是「把 workspace 做成块设备挂进去」，原因是块设备方案要求宿主
//! 有 `mkfs.ext4`、要能（或不能）`mount` 回来，还要处理 ext4 的完整性；
//! 而 vsock 只需要一个控制通道，产物在 guest 里按同一套规则（只收 `output/`、
//! 不跟随软链、大小上限）收集后回传，宿主再落盘成普通文件——复用既有产物逻辑。
//!
//! # 安全边界
//!
//! - 不给 VM 配 virtio-net：**默认就是断网**，没有「配错网卡」这种失败模式；
//! - 网络白名单（出口代理）**显式拒绝**，见 [`check_network`]——宁可报错，
//!   也不让运维以为 microVM 走了代理；
//! - 只从宿主向 guest 建连（Firecracker 的 vsock 不支持 guest 主动连宿主），
//!   所以 guest 里跑的用户代码**没有**回连宿主的通道；
//! - 产物只在 `output/` 下、相对路径、不跟随软链，且受大小与数量上限约束。
//!
//! # 部署前提
//!
//! 需要 Linux + 可读写的 `/dev/kvm`、`firecracker` 二进制、内核镜像、
//! 以及一个含 `/agent` 的 initramfs（`scripts/build-firecracker-initramfs.sh` 生成）。
//! 缺任何一样，`preflight` 都会给出能直接照做的错误信息。

use std::path::{Component, Path, PathBuf};
use std::time::Duration;

use serde::{Deserialize, Serialize};

use crate::docker::{LogSinkRef, Outcome};
use crate::hex;
use crate::protocol::{Job, NetworkPolicy};

/// `firecracker` 二进制路径；允许带参数（与 `AGENT_EXECUTOR_DOCKER_BIN` 同规则）。
pub const ENV_BIN: &str = "AGENT_EXECUTOR_FC_BIN";
/// 内核镜像（vmlinux）路径。必填。
pub const ENV_KERNEL: &str = "AGENT_EXECUTOR_FC_KERNEL";
/// initramfs 路径（内含 busybox 与 `/agent`）。必填。
pub const ENV_INITRD: &str = "AGENT_EXECUTOR_FC_INITRD";
/// 覆盖内核启动参数（一般不需要改）。
pub const ENV_BOOT_ARGS: &str = "AGENT_EXECUTOR_FC_BOOT_ARGS";
/// guest 里 agent 监听的 vsock 端口。
pub const ENV_VSOCK_PORT: &str = "AGENT_EXECUTOR_FC_VSOCK_PORT";

/// guest 侧 agent 的监听端口（与 `guest.rs` 保持一致）。
pub const DEFAULT_VSOCK_PORT: u32 = 52;
/// Firecracker 要求 guest CID ≥ 3；2 是宿主。
pub const GUEST_CID: u32 = 3;
/// 串口控制台。`reboot=k panic=1` 让 guest 出错时尽快退出，避免宿主白等。
pub const DEFAULT_BOOT_ARGS: &str = "console=ttyS0 reboot=k panic=1 pci=off rdinit=/init";
/// 输入文件通过 vsock 内联传输，总量必须封顶（否则一次请求就能把宿主内存打满）。
pub const MAX_INPUT_BYTES: u64 = 8 * 1024 * 1024;
/// 回传产物的线路上限（解码后字节数之和）。
pub const MAX_ARTIFACT_WIRE_BYTES: u64 = 64 * 1024 * 1024;
/// 等 guest 起来（vsock 可连）的上限。
const BOOT_TIMEOUT: Duration = Duration::from_secs(20);
/// guest 主动 poweroff 后，等进程退出的上限；超时直接杀。
const SHUTDOWN_TIMEOUT: Duration = Duration::from_secs(5);
/// 一次执行最多给几个 vCPU：vCPU 数来自请求里的 `cpus`，但 VM 只接受整数。
const MAX_VCPUS: u32 = 8;

/// Firecracker 的运行参数，全部来自宿主环境变量。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FirecrackerConfig {
    pub binary: String,
    pub kernel: PathBuf,
    pub initrd: PathBuf,
    pub boot_args: String,
    pub vsock_port: u32,
    pub guest_cid: u32,
}

impl FirecrackerConfig {
    /// 从进程环境读取。缺失必填项时返回可直接展示给运维的错误。
    pub fn from_env() -> Result<Self, String> {
        Self::from_lookup(|key| std::env::var(key).ok())
    }

    /// 从任意查找函数读取（单测用，避免改进程环境）。
    pub fn from_lookup<F>(lookup: F) -> Result<Self, String>
    where
        F: Fn(&str) -> Option<String>,
    {
        let kernel = lookup(ENV_KERNEL)
            .filter(|value| !value.trim().is_empty())
            .ok_or_else(|| format!("未设置 {ENV_KERNEL}（Firecracker 需要内核镜像 vmlinux）"))?;
        let initrd = lookup(ENV_INITRD)
            .filter(|value| !value.trim().is_empty())
            .ok_or_else(|| {
                format!("未设置 {ENV_INITRD}（需要含 /agent 的 initramfs，见 scripts/build-firecracker-initramfs.sh）")
            })?;
        let boot_args = lookup(ENV_BOOT_ARGS)
            .filter(|value| !value.trim().is_empty())
            .unwrap_or_else(|| DEFAULT_BOOT_ARGS.to_string());
        let vsock_port = match lookup(ENV_VSOCK_PORT) {
            Some(raw) => raw.trim().parse::<u32>().map_err(|_| {
                format!("{ENV_VSOCK_PORT} 必须是 1..=4294967294 的整数，实际收到 {raw:?}")
            })?,
            None => DEFAULT_VSOCK_PORT,
        };
        if vsock_port == 0 {
            return Err(format!("{ENV_VSOCK_PORT} 不能是 0"));
        }
        Ok(Self {
            binary: lookup(ENV_BIN)
                .filter(|value| !value.trim().is_empty())
                .unwrap_or_else(|| "firecracker".to_string()),
            kernel: PathBuf::from(kernel),
            initrd: PathBuf::from(initrd),
            boot_args,
            vsock_port,
            guest_cid: GUEST_CID,
        })
    }
}

// ---------------------------------------------------------------------------
// 预检
// ---------------------------------------------------------------------------

/// 当前环境能不能跑 Firecracker（`--check` 用）。
pub fn preflight() -> Result<(), String> {
    let config = FirecrackerConfig::from_env()?;
    check_config(&config)?;
    check_kvm()?;
    check_binary(&config.binary)?;
    Ok(())
}

/// 检查内核与 initramfs。
///
/// 用 `metadata` 而不是 `exists`：目录、坏链接、无读权限都会在这里被拦下，
/// 而不是等到 firecracker 启动时报一句看不懂的 io 错误。
pub fn check_config(config: &FirecrackerConfig) -> Result<(), String> {
    for (label, path, env) in [
        ("内核镜像", &config.kernel, ENV_KERNEL),
        ("initramfs", &config.initrd, ENV_INITRD),
    ] {
        let meta = std::fs::metadata(path)
            .map_err(|err| format!("{label}不可用（{env}={}）：{err}", path.display()))?;
        if !meta.is_file() {
            return Err(format!(
                "{label}不是普通文件（{env}={}）",
                path.display()
            ));
        }
        if meta.len() == 0 {
            return Err(format!("{label}是空文件（{env}={}）", path.display()));
        }
    }
    if !Path::new("/dev/kvm").exists() {
        // 这里只是提前给提示；真正的检查在 check_kvm。
        return Ok(());
    }
    Ok(())
}

/// 检查 `/dev/kvm`。
pub fn check_kvm() -> Result<(), String> {
    let path = Path::new("/dev/kvm");
    let meta = std::fs::metadata(path).map_err(|_| {
        "Firecracker 需要 /dev/kvm：当前环境没有 KVM（虚拟机里的嵌套虚拟化需要宿主机开启）".to_string()
    })?;
    if meta.is_dir() {
        return Err("/dev/kvm 是个目录，不是 KVM 设备节点".to_string());
    }
    // 以读写方式打开：Firecracker 创建 VM 时要用 KVM_CREATE_VM，只读的设备节点没用。
    std::fs::OpenOptions::new()
        .read(true)
        .write(true)
        .open(path)
        .map_err(|err| format!("没有 /dev/kvm 的读写权限（{err}）：把执行器进程加进 kvm 组"))?;
    Ok(())
}

/// 检查 `firecracker --version`。
pub fn check_binary(binary: &str) -> Result<(), String> {
    let parts = split_command(binary);
    let program = parts.first().cloned().unwrap_or_else(|| "firecracker".to_string());
    match std::process::Command::new(&program)
        .args(&parts[1..])
        .arg("--version")
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .status()
    {
        Ok(status) if status.success() => Ok(()),
        Ok(status) => Err(format!(
            "{program} --version 退出码 {:?}：这不是可用的 Firecracker 二进制",
            status.code()
        )),
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => Err(format!(
            "找不到 firecracker 可执行文件（{ENV_BIN}={binary}）：装好 firecracker 或指向它的绝对路径"
        )),
        Err(err) => Err(format!("无法执行 firecracker（{program}）：{err}")),
    }
}

/// 极简命令拆分（与 docker.rs 同规则，支持路径带空格与引号）。
fn split_command(raw: &str) -> Vec<String> {
    let mut parts = Vec::new();
    let mut current = String::new();
    let mut quote: Option<char> = None;
    let mut has_token = false;
    for ch in raw.chars() {
        match quote {
            Some(expected) if ch == expected => quote = None,
            Some(_) => {
                current.push(ch);
                has_token = true;
            }
            None if ch == '"' || ch == '\'' => {
                quote = Some(ch);
                has_token = true;
            }
            None if ch.is_whitespace() => {
                if has_token {
                    parts.push(std::mem::take(&mut current));
                    has_token = false;
                }
            }
            None => {
                current.push(ch);
                has_token = true;
            }
        }
    }
    if has_token {
        parts.push(current);
    }
    if parts.is_empty() {
        parts.push("firecracker".to_string());
    }
    parts
}

/// 网络策略检查：microVM 没有 virtio-net，白名单模式必须**显式拒绝**。
///
/// 静默忽略 `allowlist` 会让运维以为「工具经代理受控出网」，实际是断网；
/// 静默改成 bridge 更糟——那等于给 microVM 开了一张不受控的网卡。
pub fn check_network(policy: &NetworkPolicy) -> Result<(), String> {
    match policy.mode.as_str() {
        "" | "none" => Ok(()),
        "allowlist" => Err(
            "Firecracker 后端没有 virtio-net，暂不支持网络白名单（出口代理）；请改用 docker / gvisor，或把网络策略改回 none"
                .to_string(),
        ),
        other => Err(format!(
            "Firecracker 后端不认识网络策略 {other}（只支持 none）"
        )),
    }
}

// ---------------------------------------------------------------------------
// VM 配置
// ---------------------------------------------------------------------------

/// 把请求翻译成 Firecracker 的 machine config（JSON）。
///
/// 只暴露资源与引导信息；**任何与宿主路径/设备相关的东西都不来自请求**，
/// 否则调用方就能让 VM 引导别的内核或挂别的设备。
pub fn vm_config(
    config: &FirecrackerConfig,
    vcpus: u32,
    memory_mb: u32,
    run_dir: &Path,
) -> serde_json::Value {
    serde_json::json!({
        "boot-source": {
            "kernel_image_path": absolute(&config.kernel),
            "initrd_path": absolute(&config.initrd),
            "boot_args": config.boot_args,
        },
        "machine-config": {
            "vcpu_count": vcpus,
            "mem_size_mib": memory_mb.max(64),
            "smt": false,
        },
        // 不挂任何块设备：workspace 走 vsock 传，产物走 vsock 回。
        "drives": [],
        "vsock": {
            "guest_cid": config.guest_cid,
            "uds_path": absolute(&run_dir.join("vsock.sock")),
        },
    })
}

/// 把请求里的 `cpus` 换成 vCPU 数。
///
/// 容器可以接受小数 CPU（cfs quota），VM 不行；四舍五入到最近的整数，
/// 并夹到 `1..=MAX_VCPUS`。0.4 核至少给 1 个 vCPU——给 0 个就没法执行。
pub fn vcpu_count(cpus: f64) -> u32 {
    let rounded = if cpus.is_finite() { cpus.round() } else { 1.0 };
    (rounded as i64).clamp(1, MAX_VCPUS as i64) as u32
}

/// 相对路径转绝对路径（不要求文件存在）。
fn absolute(path: &Path) -> String {
    let absolute = std::path::absolute(path).unwrap_or_else(|_| path.to_path_buf());
    absolute.to_string_lossy().to_string()
}

// ---------------------------------------------------------------------------
// guest 协议（宿主与 guest 共用同一份结构体）
// ---------------------------------------------------------------------------

/// 宿主发给 guest 的一次执行请求。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct GuestRequest {
    /// guest 协议版本，与执行器协议的 `schema_version` 无关（两者可以独立演进）。
    pub schema_version: String,
    /// 要执行的命令，逐项传递，不经过 guest 的 shell。
    pub argv: Vec<String>,
    /// guest 内的工作目录，固定 `/workspace`。
    pub cwd: String,
    /// 输入文件（只读，落在 workspace 下的相对路径）。
    #[serde(default)]
    pub inputs: Vec<GuestFile>,
}

/// guest 回传的一帧。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum GuestFrame {
    /// 执行期间的一行输出（文本）。
    Log { stream: String, text: String },
    /// 执行期间的一行输出（原始字节，十六进制编码）。
    ///
    /// guest 侧发现这一行不是合法 UTF-8 时用它：原始字节原样传回宿主，宿主
    /// 写进快照文件后再做严格判定——这样「是不是二进制」只有一个判据
    /// （`protocol::decode_output`），guest 与宿主不会各判各的。
    ///
    /// 十六而不是 base64 是为了不引入依赖，理由见 `hex.rs`。
    LogBytes { stream: String, data_hex: String },
    /// 最终结果。
    Result {
        exit_code: Option<i32>,
        #[serde(default)]
        timed_out: bool,
        #[serde(default)]
        artifacts: Vec<GuestFile>,
        #[serde(default)]
        error: Option<String>,
    },
}

/// 一个「路径 + 内容」的文件：请求里是输入，结果里是产物。
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct GuestFile {
    /// 相对 `/workspace` 的 POSIX 路径（例如 `input/data.csv`、`output/report.md`）。
    pub path: String,
    /// 文件内容的十六进制编码。
    pub data_hex: String,
}

/// guest 协议版本。
pub const GUEST_SCHEMA_VERSION: &str = "1";

/// 组装 guest 请求（读取输入文件内容）。
pub fn guest_request(job: &Job) -> Result<GuestRequest, String> {
    let mut total: u64 = 0;
    let mut inputs = Vec::with_capacity(job.inputs.len());
    for item in &job.inputs {
        let meta = std::fs::metadata(&item.source)
            .map_err(|err| format!("读取输入文件失败（{}）：{err}", item.source))?;
        total += meta.len();
        if total > MAX_INPUT_BYTES {
            return Err(format!(
                "输入文件总量超过上限（{} MiB），Firecracker 后端需要把输入内联传进 guest",
                MAX_INPUT_BYTES / 1024 / 1024
            ));
        }
        let bytes = std::fs::read(&item.source)
            .map_err(|err| format!("读取输入文件失败（{}）：{err}", item.source))?;
        inputs.push(GuestFile {
            path: item.target.clone(),
            data_hex: hex::encode(&bytes),
        });
    }
    Ok(GuestRequest {
        schema_version: GUEST_SCHEMA_VERSION.to_string(),
        argv: job.argv.clone(),
        cwd: "/workspace".to_string(),
        inputs,
    })
}

/// 校验并落盘一条 guest 产物。
///
/// 安全要点：路径必须是 `output/` 下的相对 POSIX 路径，不允许 `..`、盘符、
/// 反斜杠或绝对路径——guest 里跑的是用户代码，它可以构造任意 `path` 字段。
pub fn write_artifact(
    workspace: &Path,
    file: &GuestFile,
    max_artifact_bytes: u64,
) -> Result<(), String> {
    let target = artifact_target(workspace, &file.path)?;
    let bytes = hex::decode(&file.data_hex)?;
    if max_artifact_bytes > 0 && bytes.len() as u64 > max_artifact_bytes {
        return Err(format!(
            "产物 {} 超过单文件上限（{} 字节 > {}）",
            file.path,
            bytes.len(),
            max_artifact_bytes
        ));
    }
    if let Some(parent) = target.parent() {
        std::fs::create_dir_all(parent)
            .map_err(|err| format!("创建产物目录失败（{}）：{err}", parent.display()))?;
    }
    std::fs::write(&target, &bytes)
        .map_err(|err| format!("写入产物失败（{}）：{err}", target.display()))?;
    Ok(())
}

/// 把产物相对路径解析成宿主上的绝对路径。
pub fn artifact_target(workspace: &Path, relative: &str) -> Result<PathBuf, String> {
    if relative.is_empty() || relative.len() > 512 {
        return Err("产物路径为空或过长".to_string());
    }
    if relative.contains('\\') || relative.starts_with('/') || relative.contains(':') {
        return Err(format!("产物路径必须是 POSIX 相对路径：{relative}"));
    }
    let path = Path::new(relative);
    let mut parts = Vec::new();
    // 先按 `/` 逐段检查：`Path::components` 会把 `.` 和空段吃掉，
    // 那样 `output/./a.txt` 会被「悄悄规范化」成合法路径。这里宁可变严格。
    for segment in relative.split('/') {
        if segment.is_empty() || segment == "." || segment == ".." {
            return Err(format!("产物路径含有非法片段：{relative}"));
        }
    }
    for component in path.components() {
        match component {
            Component::Normal(part) => parts.push(part.to_string_lossy().to_string()),
            _ => return Err(format!("产物路径含有非法片段：{relative}")),
        }
    }
    // 只收 output/ 下的文件——与 docker 后端的产物约定保持一致。
    if parts.first().map(String::as_str) != Some("output") || parts.len() < 2 {
        return Err(format!("产物路径必须位于 output/ 下：{relative}"));
    }
    let mut target = workspace.to_path_buf();
    for part in &parts {
        target.push(part);
    }
    Ok(target)
}

// ---------------------------------------------------------------------------
// 执行
// ---------------------------------------------------------------------------

/// 用 Firecracker 执行一次任务。
///
/// 阻塞式 vsock 与进程管理放在 `spawn_blocking` 里：这条路径的每一步都是
/// 顺序的「连上、发、收、杀」，用异步 IO 只会让状态机更难读。
pub async fn execute(
    job: &Job,
    name: &str,
    stdout_path: &Path,
    stderr_path: &Path,
    sink: Option<LogSinkRef>,
) -> Outcome {
    if let Err(reason) = check_network(&job.network) {
        return Outcome::Rejected("sandbox_unavailable", reason);
    }
    let config = match FirecrackerConfig::from_env() {
        Ok(config) => config,
        Err(reason) => return Outcome::Rejected("sandbox_unavailable", reason),
    };
    if let Err(reason) = check_config(&config) {
        return Outcome::Rejected("sandbox_unavailable", reason);
    }
    if let Err(reason) = check_kvm() {
        return Outcome::Rejected("sandbox_unavailable", reason);
    }

    let request = match guest_request(job) {
        Ok(request) => request,
        Err(reason) => return Outcome::Rejected("invalid_request", reason),
    };
    let workspace = job.workspace.clone();
    let limits = VmLimits {
        vcpus: vcpu_count(job.cpus),
        memory_mb: job.memory_mb,
        max_artifacts: job.max_artifacts,
        max_artifact_bytes: job.max_artifact_bytes,
        timeout: job.timeout,
        max_output_bytes: job.max_output_bytes,
    };
    let job_name = name.to_string();
    let stdout_path = stdout_path.to_path_buf();
    let stderr_path = stderr_path.to_path_buf();

    let result = tokio::task::spawn_blocking(move || {
        run_vm(
            &config,
            &job_name,
            &workspace,
            &request,
            limits,
            &stdout_path,
            &stderr_path,
            sink,
        )
    })
    .await;

    match result {
        Ok(outcome) => outcome,
        Err(err) => Outcome::Rejected("executor_error", format!("Firecracker 执行线程失败: {err}")),
    }
}

/// 一次执行的全部限制。
///
/// 单独造结构体而不是元组：字段多起来以后，
/// `(usize, u64, Duration, usize)` 这种签名没人看得懂，也容易传错顺序。
#[derive(Debug, Clone, Copy)]
pub struct VmLimits {
    pub vcpus: u32,
    pub memory_mb: u32,
    pub max_artifacts: usize,
    pub max_artifact_bytes: u64,
    pub timeout: Duration,
    pub max_output_bytes: usize,
}

#[cfg(not(unix))]
fn run_vm(
    _config: &FirecrackerConfig,
    _name: &str,
    _workspace: &Path,
    _request: &GuestRequest,
    _limits: VmLimits,
    _stdout_path: &Path,
    _stderr_path: &Path,
    _sink: Option<LogSinkRef>,
) -> Outcome {
    Outcome::Rejected(
        "executor_unavailable",
        "Firecracker 后端只能在 Linux 上运行（需要 /dev/kvm 与 firecracker 二进制）".to_string(),
    )
}

#[cfg(unix)]
fn run_vm(
    config: &FirecrackerConfig,
    name: &str,
    workspace: &Path,
    request: &GuestRequest,
    limits: VmLimits,
    stdout_path: &Path,
    stderr_path: &Path,
    sink: Option<LogSinkRef>,
) -> Outcome {
    unix::run(config, name, workspace, request, limits, stdout_path, stderr_path, sink)
}

#[cfg(unix)]
mod unix {
    use super::*;
    use crate::protocol::{decode_output, BINARY_OUTPUT_NOTICE};
    use std::io::{BufRead, Read, Write};
    use std::process::{Child, Command, Stdio};
    use std::time::Instant;

    /// VM 进程守卫：任何提前返回都要把 firecracker 杀掉，否则会留下跑飞的 microVM。
    struct VmProcess {
        child: Child,
    }

    impl Drop for VmProcess {
        fn drop(&mut self) {
            let _ = self.child.kill();
            let _ = self.child.wait();
        }
    }

    pub fn run(
        config: &FirecrackerConfig,
        _name: &str,
        workspace: &Path,
        request: &GuestRequest,
        limits: VmLimits,
        stdout_path: &Path,
        stderr_path: &Path,
        sink: Option<LogSinkRef>,
    ) -> Outcome {
        let deadline = Instant::now() + limits.timeout;

        // UDS 路径有 ~108 字节上限，所以目录名要短：/tmp/fc-<12 hex>
        let run_dir = std::env::temp_dir().join(format!(
            "fc-{}",
            &uuid::Uuid::new_v4().simple().to_string()[..12]
        ));
        if let Err(err) = std::fs::create_dir_all(&run_dir) {
            return Outcome::Rejected("executor_error", format!("无法创建 VM 工作目录: {err}"));
        }
        let _cleanup = RunDir(run_dir.clone());

        let config_path = run_dir.join("vm.json");
        let payload = vm_config(config, limits.vcpus, limits.memory_mb, &run_dir);
        if let Err(err) = std::fs::write(
            &config_path,
            serde_json::to_vec_pretty(&payload).unwrap_or_default(),
        ) {
            return Outcome::Rejected("executor_error", format!("写入 VM 配置失败: {err}"));
        }

        let mut command = Command::new(&split_command(&config.binary)[0]);
        command.args(&split_command(&config.binary)[1..]);
        command
            .arg("--no-api")
            .arg("--config-file")
            .arg(&config_path)
            .current_dir(&run_dir)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());

        let mut child = match command.spawn() {
            Ok(child) => child,
            Err(err) if err.kind() == std::io::ErrorKind::NotFound => {
                return Outcome::Rejected(
                    "executor_unavailable",
                    format!("找不到 firecracker 可执行文件（{ENV_BIN}={}）", config.binary),
                )
            }
            Err(err) => {
                return Outcome::Rejected("executor_error", format!("启动 firecracker 失败: {err}"))
            }
        };

        // 串口控制台：guest 的 boot 日志与 panic 都在这里，启动失败时要靠它解释原因。
        let console_path = run_dir.join("console.log");
        let console = spawn_console(child.stdout.take(), child.stderr.take(), &console_path);
        let mut vm = VmProcess { child };

        // 等 guest 的 agent 起来：vsock 能被 CONNECT 通就说明 init 跑到了 agent。
        let stream = match connect_guest(&run_dir, config, deadline) {
            Ok(stream) => stream,
            Err(reason) => {
                drop(vm);
                let _ = console.join();
                return Outcome::Rejected(
                    "sandbox_unavailable",
                    format!("{reason}；串口日志：{}", console_tail(&console_path)),
                );
            }
        };

        match converse(
            stream,
            request,
            workspace,
            deadline,
            limits.max_artifacts,
            limits.max_artifact_bytes,
            stdout_path,
            stderr_path,
            sink,
        ) {
            Ok(outcome) => {
                // 正常路径 guest 会自己 poweroff；等一小会儿，等不到就杀。
                let _ = wait_or_kill(&mut vm.child, SHUTDOWN_TIMEOUT);
                outcome
            }
            Err(reason) => Outcome::Rejected("executor_error", reason),
        }
    }

    fn spawn_console(
        stdout: Option<std::process::ChildStdout>,
        stderr: Option<std::process::ChildStderr>,
        path: &Path,
    ) -> std::thread::JoinHandle<()> {
        let path = path.to_path_buf();
        std::thread::spawn(move || {
            let mut file = match std::fs::File::create(&path) {
                Ok(file) => file,
                Err(_) => return,
            };
            if let Some(mut pipe) = stdout {
                let _ = std::io::copy(&mut pipe, &mut file);
            }
            if let Some(mut pipe) = stderr {
                let _ = std::io::copy(&mut pipe, &mut file);
            }
        })
    }

    fn console_tail(path: &Path) -> String {
        let mut bytes = Vec::new();
        if let Ok(mut file) = std::fs::File::open(path) {
            let _ = file.read_to_end(&mut bytes);
        }
        // 串口日志会进错误消息，所以按严格语义解码：含二进制时只给占位说明，
        // 绝不把原始字节带出去。
        let decoded = decode_output(&bytes);
        let text = if decoded.binary {
            BINARY_OUTPUT_NOTICE.to_string()
        } else {
            decoded.text
        };
        let trimmed = text.trim();
        if trimmed.is_empty() {
            return "（无输出）".to_string();
        }
        let tail: String = trimmed
            .chars()
            .rev()
            .take(1200)
            .collect::<String>()
            .chars()
            .rev()
            .collect();
        tail
    }

    /// 轮询 UDS 直到能连上（或超时）。
    fn connect_guest(
        run_dir: &Path,
        config: &FirecrackerConfig,
        deadline: Instant,
    ) -> Result<std::os::unix::net::UnixStream, String> {
        use std::os::unix::net::UnixStream;
        let socket = run_dir.join("vsock.sock");
        loop {
            let remaining = deadline
                .checked_duration_since(Instant::now())
                .unwrap_or_default();
            if remaining.is_zero() {
                return Err("等待 guest 启动超时（vsock 一直连不上）".to_string());
            }
            if socket.exists() {
                if let Ok(stream) = UnixStream::connect(&socket) {
                    let handshake_timeout = BOOT_TIMEOUT.min(remaining);
                    stream.set_read_timeout(Some(handshake_timeout)).ok();
                    let mut writer = stream.try_clone().map_err(|err| err.to_string())?;
                    let _ = writer.write_all(format!("CONNECT {}\n", config.vsock_port).as_bytes());
                    let _ = writer.flush();
                    let mut reader = std::io::BufReader::new(
                        stream.try_clone().map_err(|err| err.to_string())?,
                    );
                    let mut line = String::new();
                    match reader.read_line(&mut line) {
                        Ok(0) => return Err("vsock 代理在握手时关闭了连接".to_string()),
                        Ok(_) if line.starts_with("OK") => return Ok(stream),
                        Ok(_) => {
                            // guest 还没监听：等下一轮重试，不要立刻判死。
                            std::thread::sleep(Duration::from_millis(50));
                            continue;
                        }
                        Err(_) => {
                            std::thread::sleep(Duration::from_millis(50));
                            continue;
                        }
                    }
                }
            }
            std::thread::sleep(Duration::from_millis(50));
        }
    }

    /// 发请求、收帧、落盘日志与产物。
    #[allow(clippy::too_many_arguments)]
    fn converse(
        stream: std::os::unix::net::UnixStream,
        request: &GuestRequest,
        workspace: &Path,
        deadline: Instant,
        max_artifacts: usize,
        max_artifact_bytes: u64,
        stdout_path: &Path,
        stderr_path: &Path,
        sink: Option<LogSinkRef>,
    ) -> Result<Outcome, String> {
        use std::io::BufRead;
        let mut writer = stream.try_clone().map_err(|err| err.to_string())?;
        // 读超时要在同一个 socket 上反复设置；BufReader 会拿走 stream，
        // 所以留一个 dup 出来的句柄专门改超时（dup 共享同一份 socket 选项）。
        let control = stream.try_clone().map_err(|err| err.to_string())?;
        let line = serde_json::to_string(request).map_err(|err| err.to_string())?;
        writer
            .write_all(line.as_bytes())
            .and_then(|_| writer.write_all(b"\n"))
            .and_then(|_| writer.flush())
            .map_err(|err| format!("向 guest 发送请求失败: {err}"))?;

        let mut reader = std::io::BufReader::new(stream);
        let mut stdout_file = std::fs::File::create(stdout_path)
            .map_err(|err| format!("创建 stdout 快照失败: {err}"))?;
        let mut stderr_file = std::fs::File::create(stderr_path)
            .map_err(|err| format!("创建 stderr 快照失败: {err}"))?;
        let mut artifact_entries: Vec<GuestFile> = Vec::new();
        let mut artifact_bytes: u64 = 0;

        loop {
            let remaining = deadline.checked_duration_since(Instant::now());
            let Some(remaining) = remaining else {
                return Ok(Outcome::TimedOut);
            };
            let timeout = remaining.min(Duration::from_secs(5));
            // 每次读之前刷新超时：整体预算与「读不到就再等」是两件事。
            if control.set_read_timeout(Some(timeout)).is_err() {
                return Err("无法设置 vsock 读超时".to_string());
            }
            let mut line = String::new();
            match reader.read_line(&mut line) {
                Ok(0) => return Err("guest 在返回结果前关闭了 vsock 连接".to_string()),
                Ok(_) => {}
                Err(err)
                    if matches!(
                        err.kind(),
                        std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut
                    ) =>
                {
                    if Instant::now() >= deadline {
                        return Ok(Outcome::TimedOut);
                    }
                    continue;
                }
                Err(err) => return Err(format!("读取 guest 帧失败: {err}")),
            }
            let frame: GuestFrame = serde_json::from_str(line.trim())
                .map_err(|err| format!("guest 帧不是合法 JSON: {err}"))?;
            match frame {
                GuestFrame::Log { stream: which, text } => {
                    let file = if which == "stderr" {
                        &mut stderr_file
                    } else {
                        &mut stdout_file
                    };
                    let _ = writeln!(file, "{text}");
                    let _ = file.flush();
                    if let Some(sink) = &sink {
                        if let Ok(mut sink) = sink.lock() {
                            sink.push(if which == "stderr" { "stderr" } else { "stdout" }, &text);
                        }
                    }
                }
                GuestFrame::LogBytes { stream: which, data_hex } => {
                    let file = if which == "stderr" {
                        &mut stderr_file
                    } else {
                        &mut stdout_file
                    };
                    // 原始字节原样落盘：是不是二进制由宿主侧的严格解码统一判定。
                    // 十六进制坏了就当二进制处理——内容一样不能进协议。
                    match hex::decode(&data_hex) {
                        Ok(bytes) => {
                            let _ = file.write_all(&bytes);
                            let _ = file.flush();
                        }
                        Err(_) => {
                            let _ = file.write_all(BINARY_OUTPUT_NOTICE.as_bytes());
                            let _ = file.write_all(b"\n");
                            let _ = file.flush();
                        }
                    }
                    // 流式日志里只放占位说明，绝不把字节带出去。
                    if let Some(sink) = &sink {
                        if let Ok(mut sink) = sink.lock() {
                            sink.push(
                                if which == "stderr" { "stderr" } else { "stdout" },
                                BINARY_OUTPUT_NOTICE,
                            );
                        }
                    }
                }
                GuestFrame::Result {
                    exit_code,
                    timed_out,
                    artifacts,
                    error,
                } => {
                    if let Some(message) = error {
                        return Ok(Outcome::Rejected("executor_error", message));
                    }
                    for file in artifacts {
                        artifact_bytes += file.data_hex.len() as u64 / 2;
                        if artifact_bytes > MAX_ARTIFACT_WIRE_BYTES {
                            return Ok(Outcome::Rejected(
                                "executor_error",
                                format!(
                                    "产物总量超过上限（{} MiB）",
                                    MAX_ARTIFACT_WIRE_BYTES / 1024 / 1024
                                ),
                            ));
                        }
                        artifact_entries.push(file);
                    }
                    if artifact_entries.len() > max_artifacts {
                        artifact_entries.truncate(max_artifacts);
                    }
                    for file in &artifact_entries {
                        write_artifact(workspace, file, max_artifact_bytes)?;
                    }
                    if timed_out {
                        return Ok(Outcome::TimedOut);
                    }
                    return Ok(match exit_code {
                        Some(0) => Outcome::Succeeded(Some(0)),
                        Some(code) => Outcome::Failed(Some(code)),
                        None => Outcome::Rejected(
                            "executor_error",
                            "guest 没有返回退出码".to_string(),
                        ),
                    });
                }
            }
        }
    }

    fn wait_or_kill(child: &mut Child, budget: Duration) -> Option<std::process::ExitStatus> {
        let deadline = Instant::now() + budget;
        loop {
            match child.try_wait() {
                Ok(Some(status)) => return Some(status),
                Ok(None) => {
                    if Instant::now() >= deadline {
                        let _ = child.kill();
                        let _ = child.wait();
                        return None;
                    }
                    std::thread::sleep(Duration::from_millis(20));
                }
                Err(_) => return None,
            }
        }
    }

    /// 运行目录守卫：执行结束就删，避免 /tmp 里堆 VM 配置与串口日志。
    struct RunDir(PathBuf);

    impl Drop for RunDir {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::protocol::SandboxSpec;
    use std::path::PathBuf;
    use std::time::Duration;

    fn config() -> FirecrackerConfig {
        FirecrackerConfig {
            binary: "firecracker".to_string(),
            kernel: PathBuf::from("/var/lib/fc/vmlinux.bin"),
            initrd: PathBuf::from("/var/lib/fc/agent.initramfs.cpio.gz"),
            boot_args: DEFAULT_BOOT_ARGS.to_string(),
            vsock_port: DEFAULT_VSOCK_PORT,
            guest_cid: GUEST_CID,
        }
    }

    fn job() -> Job {
        Job {
            tool: "shell".to_string(),
            image: "firecracker-rootfs".to_string(),
            argv: vec!["/bin/sh".into(), "-lc".into(), "echo hi".into()],
            workspace: PathBuf::from("/tmp/agent-workspace"),
            timeout: Duration::from_secs(10),
            memory_mb: 512,
            cpus: 1.0,
            pids_limit: 128,
            max_output_bytes: 65536,
            max_artifact_bytes: 5 * 1024 * 1024,
            max_artifacts: 20,
            user: "65534:65534".to_string(),
            inputs: Vec::new(),
            network: NetworkPolicy::default(),
            sandbox: SandboxSpec::default(),
        }
    }

    #[test]
    fn config_requires_kernel_and_initrd() {
        let err = FirecrackerConfig::from_lookup(|_| None).unwrap_err();
        assert!(err.contains(ENV_KERNEL), "{err}");

        let err = FirecrackerConfig::from_lookup(|key| match key {
            ENV_KERNEL => Some("/k".to_string()),
            _ => None,
        })
        .unwrap_err();
        assert!(err.contains(ENV_INITRD), "{err}");
    }

    #[test]
    fn config_reads_optional_values_with_defaults() {
        let config = FirecrackerConfig::from_lookup(|key| match key {
            ENV_KERNEL => Some("/k".to_string()),
            ENV_INITRD => Some("/i".to_string()),
            _ => None,
        })
        .unwrap();
        assert_eq!(config.binary, "firecracker");
        assert_eq!(config.vsock_port, DEFAULT_VSOCK_PORT);
        assert_eq!(config.guest_cid, 3);
        assert_eq!(config.boot_args, DEFAULT_BOOT_ARGS);
    }

    #[test]
    fn config_rejects_bad_port() {
        let err = FirecrackerConfig::from_lookup(|key| match key {
            ENV_KERNEL => Some("/k".to_string()),
            ENV_INITRD => Some("/i".to_string()),
            ENV_VSOCK_PORT => Some("0".to_string()),
            _ => None,
        })
        .unwrap_err();
        assert!(err.contains(ENV_VSOCK_PORT), "{err}");
    }

    #[test]
    fn vm_config_carries_resources_and_no_block_devices() {
        let vm = vm_config(&config(), 2, 384, Path::new("/tmp/fc-abc"));
        assert_eq!(vm["machine-config"]["vcpu_count"], 2);
        assert_eq!(vm["machine-config"]["mem_size_mib"], 384);
        assert_eq!(vm["machine-config"]["smt"], false);
        assert_eq!(vm["boot-source"]["boot_args"], DEFAULT_BOOT_ARGS);
        assert_eq!(vm["vsock"]["guest_cid"], 3);
        assert!(vm["vsock"]["uds_path"]
            .as_str()
            .unwrap()
            .ends_with("vsock.sock"));
        // 不挂块设备：workspace 不走磁盘
        assert_eq!(vm["drives"].as_array().unwrap().len(), 0);
        // 绝不从请求里取出任一宿主机路径
        let text = vm.to_string();
        assert!(!text.contains("firecracker-rootfs"), "{text}");
    }

    #[test]
    fn vcpus_are_clamped() {
        assert_eq!(vcpu_count(0.2), 1);
        assert_eq!(vcpu_count(1.0), 1);
        assert_eq!(vcpu_count(1.6), 2);
        assert_eq!(vcpu_count(64.0), MAX_VCPUS);
        assert_eq!(vcpu_count(f64::NAN), 1);
    }

    #[test]
    fn allowlist_network_is_rejected_explicitly() {
        let policy = NetworkPolicy {
            mode: "allowlist".to_string(),
            allowlist: vec!["example.com".to_string()],
            proxy: Some("http://127.0.0.1:3128".to_string()),
        };
        let err = check_network(&policy).unwrap_err();
        assert!(err.contains("网络白名单"), "{err}");
        assert!(check_network(&NetworkPolicy::default()).is_ok());
    }

    #[test]
    fn artifacts_must_stay_under_output() {
        let workspace = Path::new("/tmp/ws");
        assert!(artifact_target(workspace, "output/a.txt").is_ok());
        assert!(artifact_target(workspace, "output/nested/b.txt").is_ok());

        for bad in [
            "a.txt",
            "output/../etc/passwd",
            "../output/a.txt",
            "/output/a.txt",
            "output",
            "output\\a.txt",
            "C:/output/a.txt",
            "output/./a.txt",
        ] {
            assert!(
                artifact_target(workspace, bad).is_err(),
                "应当拒绝产物路径 {bad}"
            );
        }
    }

    #[test]
    fn guest_frames_round_trip() {
        let frame = GuestFrame::Log {
            stream: "stdout".to_string(),
            text: "hello".to_string(),
        };
        let line = serde_json::to_string(&frame).unwrap();
        assert!(line.contains("\"kind\":\"log\""));
        assert_eq!(serde_json::from_str::<GuestFrame>(&line).unwrap(), frame);

        let result = GuestFrame::Result {
            exit_code: Some(0),
            timed_out: false,
            artifacts: vec![GuestFile {
                path: "output/a.txt".to_string(),
                data_hex: "6869".to_string(),
            }],
            error: None,
        };
        let line = serde_json::to_string(&result).unwrap();
        assert!(line.contains("\"kind\":\"result\""));
        assert_eq!(serde_json::from_str::<GuestFrame>(&line).unwrap(), result);
    }

    #[test]
    fn split_command_handles_quoted_paths() {
        assert_eq!(
            split_command("\"/opt/Fire cracker/fc\" --flag"),
            vec!["/opt/Fire cracker/fc", "--flag"]
        );
    }

    /// 白名单模式必须在**启动 VM 之前**被拒：不能先花 20 秒引导，
    /// 再告诉调用方「其实这个后端不支持白名单」。
    #[tokio::test]
    async fn allowlist_is_rejected_before_starting_a_vm() {
        let mut job = job();
        job.network = NetworkPolicy {
            mode: "allowlist".to_string(),
            allowlist: vec!["example.com".to_string()],
            proxy: Some("http://127.0.0.1:3128".to_string()),
        };
        let outcome = execute(
            &job,
            "test",
            Path::new("/tmp/fc-stdout.log"),
            Path::new("/tmp/fc-stderr.log"),
            None,
        )
        .await;
        match outcome {
            Outcome::Rejected(code, message) => {
                assert_eq!(code, "sandbox_unavailable");
                assert!(message.contains("网络白名单"), "{message}");
            }
            _ => panic!("应当被拒绝"),
        }
    }

    /// 没有配置内核/initramfs 时给出可照做的错误，而不是 panic 或空结果。
    #[test]
    fn missing_configuration_is_reported_as_actionable_error() {
        let err = FirecrackerConfig::from_lookup(|_| None).unwrap_err();
        assert!(err.contains("AGENT_EXECUTOR_FC_KERNEL"), "{err}");
    }
}
