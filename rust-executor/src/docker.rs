//! Docker 执行后端。
//!
//! 隔离全部由 Docker 提供，Rust 进程只负责拼参数、看超时、收输出。
//! **不要**把这里换成 `std::process::Command` 直接跑用户命令——那没有安全边界。
//!
//! 关键参数（缺一不可）：
//!
//! - `--network none`：默认禁网；
//! - `--read-only` + `--tmpfs /tmp`：根文件系统只读，只留一个可写的临时区；
//! - `--cap-drop ALL` + `--security-opt no-new-privileges`：去掉特权；
//! - `--pids-limit` / `--memory` / `--cpus`：资源上限；
//! - `--user`：默认非 root（Windows 上 Docker Desktop 的 uid 映射不可靠，见
//!   `protocol::default_user`）；
//! - 只挂载本次调用的 workspace 到 `/workspace`，不挂 docker socket、不挂宿主机目录。

use std::fs::File;
use std::io::Read;
use std::path::Path;
use std::process::{ExitStatus, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use tokio::process::Command;
use tokio::time::{sleep, timeout};

use crate::artifacts;
use crate::protocol::{
    decode_output, Artifact, ExecError, ExecutionResult, Job, BINARY_OUTPUT_NOTICE,
    LOG_TRUNCATED_NOTICE, SCHEMA_VERSION, STATUS_FAILED, STATUS_REJECTED, STATUS_SUCCEEDED,
    STATUS_TIMEOUT,
};
use crate::sandbox::EGRESS_TOKEN_ENV;

const DOCKER_BIN_ENV: &str = "AGENT_EXECUTOR_DOCKER_BIN";
/// 超时后等 `docker kill` 收尾的上限。
const KILL_TIMEOUT: Duration = Duration::from_secs(10);

/// 执行期间的日志出口。
///
/// 抽成 trait 是为了让「流式输出」这件事可以被测试：
/// 单测里用一个收集器接住所有行，断言收到了什么。
///
/// 实现必须能跨线程移动（`Send`）：读取 stdout/stderr 的任务是多线程运行时上的。
pub trait LogSink: Send {
    /// 收到一段输出。`stream` 是 `stdout` 或 `stderr`。
    fn push(&mut self, stream: &str, text: &str);
}

/// 让装箱后的 sink 也能直接用（否则 `Box<dyn LogSink>` 不满足 trait bound）。
impl LogSink for Box<dyn LogSink> {
    fn push(&mut self, stream: &str, text: &str) {
        (**self).push(stream, text)
    }
}

/// 日志出口的共享句柄。stdout 与 stderr 两个读取任务要同时往同一个出口写，
/// 所以用互斥量串行化写入。
pub type LogSinkRef = Arc<Mutex<dyn LogSink>>;

/// 包一层互斥量，让 sink 可以被多个读取任务共享。
pub fn shared_sink(sink: Box<dyn LogSink>) -> LogSinkRef {
    Arc::new(Mutex::new(sink))
}

/// 本次执行的临时容器名。`--rm` 会在正常退出时清理，超时路径用它兜底。
pub fn container_name_for(job_id: &str) -> String {
    format!("agent-exec-{}", &job_id[..job_id.len().min(48)])
}

fn expired_container_ids(output: &str, now: u64) -> Vec<&str> {
    output
        .lines()
        .filter_map(|line| {
            let (id, deadline) = line.split_once('\t')?;
            let deadline = deadline.trim().parse::<u64>().ok()?;
            (!id.trim().is_empty() && deadline <= now).then_some(id.trim())
        })
        .collect()
}

/// Remove executor containers whose labelled deadline has elapsed.
/// Containers without a valid deadline label are left untouched for manual inspection.
pub async fn cleanup_expired_containers() -> Result<Vec<String>, String> {
    let docker = docker_command();
    let listed = timeout(
        KILL_TIMEOUT,
        Command::new(&docker[0])
            .args(&docker[1..])
            .args([
                "ps",
                "-a",
                "--filter",
                "label=agent-executor=1",
                "--format",
                "{{.ID}}\t{{.Label \"agent-executor.deadline-unix\"}}",
            ])
            .output(),
    )
    .await
    .map_err(|_| "列出过期 executor 容器超时".to_string())?
    .map_err(|err| format!("列出 executor 容器失败: {err}"))?;
    if !listed.status.success() {
        return Err(format!(
            "列出 executor 容器失败: {}",
            String::from_utf8_lossy(&listed.stderr).trim()
        ));
    }

    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs();
    let stdout = String::from_utf8_lossy(&listed.stdout);
    let ids = expired_container_ids(&stdout, now);
    let mut removed = Vec::with_capacity(ids.len());
    for id in ids {
        let result = timeout(
            KILL_TIMEOUT,
            Command::new(&docker[0])
                .args(&docker[1..])
                .args(["rm", "-f", id])
                .output(),
        )
        .await
        .map_err(|_| format!("回收 executor 容器 {id} 超时"))?
        .map_err(|err| format!("回收 executor 容器 {id} 失败: {err}"))?;
        if !result.status.success() {
            return Err(format!(
                "回收 executor 容器 {id} 失败: {}",
                String::from_utf8_lossy(&result.stderr).trim()
            ));
        }
        removed.push(id.to_string());
    }
    Ok(removed)
}

/// 读取 `AGENT_EXECUTOR_DOCKER_BIN`，允许带参数（例如 `python fake_docker.py`、
/// `sudo -n docker`、podman 兼容包装脚本）。默认是 `docker`。
pub fn docker_command() -> Vec<String> {
    let raw = std::env::var(DOCKER_BIN_ENV).unwrap_or_else(|_| "docker".to_string());
    split_command(&raw)
}

fn env_bool(name: &str, default: bool) -> bool {
    std::env::var(name).map_or(default, |value| {
        matches!(
            value.trim().to_ascii_lowercase().as_str(),
            "1" | "true" | "yes" | "on"
        )
    })
}

fn daemon_reports_rootless(output: &[u8]) -> bool {
    String::from_utf8_lossy(output)
        .to_ascii_lowercase()
        .contains("rootless")
}

fn is_podman(binary: &str) -> bool {
    std::path::Path::new(binary)
        .file_stem()
        .is_some_and(|name| name.eq_ignore_ascii_case("podman"))
}

/// Enforce a rootless daemon when requested by deployment policy.
pub fn validate_daemon_security() -> Result<(), String> {
    if std::env::var("AGENT_EXECUTOR_APPARMOR_PROFILE")
        .ok()
        .is_some_and(|value| value.trim() == "unconfined")
    {
        return Err("禁止使用 unconfined AppArmor profile".to_string());
    }
    if std::env::var("AGENT_EXECUTOR_SELINUX_LABEL")
        .ok()
        .is_some_and(|value| value.trim() == "disable")
    {
        return Err("禁止关闭 SELinux label confinement".to_string());
    }
    if !env_bool("AGENT_EXECUTOR_REQUIRE_ROOTLESS", true) {
        return Ok(());
    }
    let docker = docker_command();
    let podman = is_podman(&docker[0]);
    let format = if podman {
        "{{.Host.Security.Rootless}}"
    } else {
        "{{json .SecurityOptions}}"
    };
    let output = std::process::Command::new(&docker[0])
        .args(&docker[1..])
        .args(["info", "--format", format])
        .output()
        .map_err(|err| format!("无法检查容器运行时 rootless 状态: {err}"))?;
    let rootless = if podman {
        String::from_utf8_lossy(&output.stdout).trim() == "true"
    } else {
        daemon_reports_rootless(&output.stdout)
    };
    if !output.status.success() || !rootless {
        return Err(
            "执行器策略要求 rootless Docker/Podman，但运行时未报告 rootless 安全选项".to_string(),
        );
    }
    Ok(())
}

/// 极简命令拆分：支持单/双引号，够覆盖路径里带空格的场景。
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
        parts.push("docker".to_string());
    }
    parts
}

/// 把宿主机路径转成 Docker 能接受的挂载源。
///
/// Windows 上 `/` 和 `\` 都能被 Docker Desktop 识别，但统一用 `/` 可以避免
/// `-v C:\x:/workspace` 里的冒号歧义；`\\?\` 前缀是 Rust canonicalize 的产物，
/// Docker 不认识，需要去掉。
pub fn mount_path(path: &Path) -> String {
    let raw = path.to_string_lossy();
    let raw = raw.strip_prefix(r"\\?\").unwrap_or(&raw);
    raw.replace('\\', "/")
}

/// 将 HTTP 代理地址转换为同一监听端的 SOCKS5 URL。
fn socks_proxy_url(proxy: &str) -> Option<String> {
    let rest = proxy
        .strip_prefix("http://")
        .or_else(|| proxy.strip_prefix("https://"))?;
    Some(format!("socks5h://{rest}"))
}

fn encode_userinfo(value: &str) -> String {
    let mut encoded = String::with_capacity(value.len());
    for byte in value.as_bytes() {
        if byte.is_ascii_alphanumeric() || matches!(*byte, b'-' | b'.' | b'_' | b'~') {
            encoded.push(*byte as char);
        } else {
            encoded.push_str(&format!("%{byte:02X}"));
        }
    }
    encoded
}

fn proxy_env_url(proxy: &str, username: &str, token: Option<&str>) -> String {
    let Some(token) = token.filter(|value| !value.is_empty()) else {
        return proxy.to_string();
    };
    let Some((scheme, rest)) = proxy.split_once("://") else {
        return proxy.to_string();
    };
    let authority = rest.split('/').next().unwrap_or(rest);
    if authority.contains('@') {
        return proxy.to_string();
    }
    format!(
        "{scheme}://{}:{}@{rest}",
        encode_userinfo(username),
        encode_userinfo(token)
    )
}

/// 拼出 `docker run ...` 的参数（不含 docker 自身）。
///
/// 单独暴露出来是为了能在没有 Docker 的环境里用单元测试锁住隔离参数。
#[cfg(test)]
pub fn build_args(job: &Job, name: &str) -> Vec<String> {
    let mut args = build_isolation_args(job, name);
    args.extend([
        "-w".to_string(),
        "/workspace".to_string(),
        job.image.clone(),
    ]);
    args.extend(job.argv.iter().cloned());
    args
}

/// 隔离与运行参数（不含 image 与命令）。
///
/// 拆成两段是因为沙箱后端要在 image 之前插入自己的参数
/// （例如 gVisor 的 `--runtime=runsc`），见 `sandbox.rs`。
pub fn build_isolation_args(job: &Job, name: &str) -> Vec<String> {
    isolation_args_for(job, name, is_podman(&docker_command()[0]))
}

fn isolation_args_for(job: &Job, name: &str, podman: bool) -> Vec<String> {
    let memory = format!("{}m", job.memory_mb);
    let mut args: Vec<String> = vec![
        "run".into(),
        "--rm".into(),
        "--init".into(),
        "--name".into(),
        name.to_string(),
    ];
    // 网络：禁网是默认；allowlist 模式把容器指向受控的出口代理。
    match job.network.mode.as_str() {
        "allowlist" => {
            args.push("--network".into());
            args.push(
                job.egress_network
                    .clone()
                    .expect("validated allowlist network"),
            );
        }
        _ => {
            args.push("--network".into());
            args.push("none".into());
        }
    }
    // Podman rejects a shared-memory size when the IPC namespace is disabled.
    if !podman {
        args.extend(["--shm-size".into(), "16m".into()]);
    }
    args.extend([
        "--read-only".into(),
        "--ipc".into(),
        "none".into(),
        "--tmpfs".into(),
        "/tmp:rw,nosuid,nodev,size=64m,mode=1777".into(),
        "--cap-drop".into(),
        "ALL".into(),
        "--security-opt".into(),
        "no-new-privileges=true".into(),
        "--security-opt".into(),
        if podman {
            "seccomp=/usr/share/containers/seccomp.json".into()
        } else {
            "seccomp=builtin".into()
        },
        "--ulimit".into(),
        "core=0:0".into(),
        "--ulimit".into(),
        "nofile=1024:1024".into(),
        "--pids-limit".into(),
        job.pids_limit.to_string(),
        "--memory".into(),
        memory.clone(),
        "--memory-swap".into(),
        memory,
        "--cpus".into(),
        format!("{}", job.cpus),
        "--user".into(),
        job.user.clone(),
        "-e".into(),
        "HOME=/tmp".into(),
        "-e".into(),
        "PYTHONDONTWRITEBYTECODE=1".into(),
        "--label".into(),
        "agent-executor=1".into(),
        "--label".into(),
        format!("agent-executor.job-id={}", job.job_id),
        "--label".into(),
        format!(
            "agent-executor.deadline-unix={}",
            SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .unwrap_or_default()
                .as_secs()
                .saturating_add(job.timeout.as_secs())
                .saturating_add(KILL_TIMEOUT.as_secs())
        ),
    ]);
    if let Ok(profile) = std::env::var("AGENT_EXECUTOR_APPARMOR_PROFILE") {
        let profile = profile.trim();
        if !profile.is_empty() && profile != "unconfined" {
            args.push("--security-opt".into());
            args.push(format!("apparmor={profile}"));
        }
    }
    if let Ok(label) = std::env::var("AGENT_EXECUTOR_SELINUX_LABEL") {
        let label = label.trim();
        if !label.is_empty() && label != "disable" {
            args.push("--security-opt".into());
            args.push(format!("label={label}"));
        }
    }
    if let Ok(size) = std::env::var("AGENT_EXECUTOR_STORAGE_SIZE") {
        let size = size.trim();
        if !size.is_empty() {
            args.push("--storage-opt".into());
            args.push(format!("size={size}"));
        }
    }
    if let Ok(weight) = std::env::var("AGENT_EXECUTOR_BLKIO_WEIGHT") {
        let weight = weight.trim();
        if !weight.is_empty() {
            args.push("--blkio-weight".into());
            args.push(weight.to_string());
        }
    }
    for (environment, flag) in [
        ("AGENT_EXECUTOR_DEVICE_READ_IOPS", "--device-read-iops"),
        ("AGENT_EXECUTOR_DEVICE_WRITE_IOPS", "--device-write-iops"),
        ("AGENT_EXECUTOR_DEVICE_READ_BPS", "--device-read-bps"),
        ("AGENT_EXECUTOR_DEVICE_WRITE_BPS", "--device-write-bps"),
    ] {
        if let Ok(limit) = std::env::var(environment) {
            let limit = limit.trim();
            if !limit.is_empty() {
                args.push(flag.into());
                args.push(limit.to_string());
            }
        }
    }
    // allowlist 模式：让容器内的 HTTP(S) 客户端走出口代理。
    // 不设 NO_PROXY——容器里没有需要绕过的内网地址。
    if job.network.mode == "allowlist" {
        if let Some(proxy) = &job.network.proxy {
            let token = std::env::var(EGRESS_TOKEN_ENV)
                .ok()
                .filter(|value| !value.is_empty());
            let client_proxy = proxy_env_url(proxy, &job.job_id, token.as_deref());
            for key in ["HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"] {
                args.push("-e".into());
                args.push(format!("{key}={client_proxy}"));
            }
            if let Some(socks) = socks_proxy_url(&client_proxy) {
                for key in ["ALL_PROXY", "all_proxy"] {
                    args.push("-e".into());
                    args.push(format!("{key}={socks}"));
                }
            }
            // 容器内 DNS 走 Docker 内置解析器即可，不需要额外指定。
        }
    }
    // 输入文件以**只读**方式挂到 /workspace 下。放在 workspace 挂载之后，
    // 更具体的路径才会覆盖同名路径（Docker 按出现顺序处理挂载）。
    args.push("-v".into());
    args.push(format!(
        "{}:/workspace:rw,rprivate",
        mount_path(&job.workspace)
    ));
    for item in &job.inputs {
        args.push("-v".into());
        args.push(format!(
            "{}:/workspace/{}:ro,rprivate",
            mount_path(Path::new(&item.source)),
            item.target
        ));
    }
    args
}

#[derive(Debug)]
pub(crate) enum Outcome {
    Succeeded(Option<i32>),
    Failed(Option<i32>),
    TimedOut,
    Rejected(&'static str, String),
}

/// 执行一次任务并组装完整结果（用请求里指定的后端）。
///
/// `sink` 用于把执行期间的输出**边跑边**送出去（流式日志）。
/// `None` 表示调用方只要最终结果。
#[cfg(test)]
pub async fn run(job: &Job, name: &str, sink: Option<LogSinkRef>) -> ExecutionResult {
    let backend = crate::sandbox::backend_for(&job.sandbox);
    match backend {
        Some(backend) => run_with_backend(job, name, &backend, sink).await,
        None => ExecutionResult::rejected(
            "invalid_request",
            format!("未知的沙箱后端：{}", job.sandbox.backend),
        ),
    }
}

/// 用指定后端执行一次任务。
///
/// 这里是**两类执行模型的分岔点**：容器后端把参数交给 docker 执行流程，
/// 微虚拟机交给 `firecracker.rs` 自己的 VM 驱动。分岔之后两者共享的只有
/// 「结果契约」与「`<workspace>/output/` 是产物目录」这两件事。
pub async fn run_with_backend(
    job: &Job,
    name: &str,
    backend: &crate::sandbox::Backend,
    sink: Option<LogSinkRef>,
) -> ExecutionResult {
    let started = Instant::now();
    let violation_snapshot = crate::egress_events::snapshot();
    let log_dir = std::env::temp_dir().join(format!("agent-executor-logs-{name}"));
    if let Err(err) = std::fs::create_dir_all(&log_dir) {
        return ExecutionResult::rejected("executor_error", format!("无法创建日志目录: {err}"));
    }
    let stdout_path = log_dir.join("stdout.log");
    let stderr_path = log_dir.join("stderr.log");

    let outcome = if let Some(container) = backend.container() {
        execute(job, name, &stdout_path, &stderr_path, container, sink).await
    } else if let Some(light) = backend.light() {
        crate::light::execute(job, name, &stdout_path, &stderr_path, light, sink)
    } else {
        crate::firecracker::execute(job, name, &stdout_path, &stderr_path, sink).await
    };

    let (stdout, stdout_truncated, stdout_binary) = read_capped(&stdout_path, job.max_output_bytes);
    let (stderr, stderr_truncated, stderr_binary) = read_capped(&stderr_path, job.max_output_bytes);

    let (status, exit_code, error) = match outcome {
        Outcome::Succeeded(code) => (STATUS_SUCCEEDED, code, None),
        Outcome::Failed(code) => (STATUS_FAILED, code, None),
        Outcome::TimedOut => (STATUS_TIMEOUT, None, None),
        Outcome::Rejected(code, message) => {
            let message = if message.is_empty() {
                summarize(&stderr)
            } else {
                message
            };
            (
                STATUS_REJECTED,
                None,
                Some(ExecError {
                    code: code.to_string(),
                    message,
                }),
            )
        }
    };

    let artifacts: Vec<Artifact> = artifacts::collect_with_total(
        &job.workspace.join("output"),
        job.max_artifacts,
        job.max_artifact_bytes,
        job.max_total_artifact_bytes,
    );
    let violations = violation_snapshot
        .as_ref()
        .map(|snapshot| crate::egress_events::violations_since(snapshot, &job.job_id))
        .unwrap_or_default();

    let result = ExecutionResult {
        schema_version: SCHEMA_VERSION.to_string(),
        job_id: job.job_id.clone(),
        status: status.to_string(),
        exit_code,
        stdout,
        stderr,
        stdout_truncated,
        stderr_truncated,
        stdout_binary,
        stderr_binary,
        duration_ms: started.elapsed().as_millis() as u64,
        artifacts,
        violations,
        error,
    };

    let _ = std::fs::remove_dir_all(&log_dir);
    result
}

async fn execute(
    job: &Job,
    name: &str,
    stdout_path: &Path,
    stderr_path: &Path,
    backend: &dyn crate::sandbox::SandboxBackend,
    sink: Option<LogSinkRef>,
) -> Outcome {
    let docker = docker_command();
    let display = docker.join(" ");
    // stdout/stderr 走管道而不是文件：这样能边跑边把内容送出去（流式日志）。
    // 文件只作为「最终结果」的兜底快照——管道读到的内容同时写进文件，
    // 这样最终结果里的 stdout/stderr 与流式看到的内容是同一份。
    let mut child = match Command::new(&docker[0])
        .args(&docker[1..])
        .args(backend.build_run_args(job, name))
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
    {
        Ok(child) => child,
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => {
            return Outcome::Rejected(
                "executor_unavailable",
                format!("找不到 docker 可执行文件（{display}）"),
            )
        }
        Err(err) => return Outcome::Rejected("executor_error", format!("启动 docker 失败: {err}")),
    };

    // 两个管道并发读：谁先读完谁先结束。写文件与送日志都在各自的任务里做。
    let stdout_pipe = child.stdout.take();
    let stderr_pipe = child.stderr.take();
    let stdout_file = File::create(stdout_path).ok();
    let stderr_file = File::create(stderr_path).ok();

    let stdout_task = spawn_reader(
        stdout_pipe,
        stdout_file,
        "stdout",
        sink.clone(),
        job.max_output_bytes,
    );
    let stderr_task = spawn_reader(
        stderr_pipe,
        stderr_file,
        "stderr",
        sink,
        job.max_output_bytes,
    );

    let started = Instant::now();
    let max_workspace_bytes = env_u64("AGENT_EXECUTOR_MAX_WORKSPACE_BYTES", 512 * 1024 * 1024);
    let max_workspace_files = env_u64("AGENT_EXECUTOR_MAX_WORKSPACE_FILES", 10_000);
    let outcome = loop {
        match child.try_wait() {
            Ok(Some(status)) => break classify(status),
            Ok(None) => {}
            Err(err) => {
                break Outcome::Rejected("executor_error", format!("等待 docker 退出失败: {err}"));
            }
        }
        if started.elapsed() >= job.timeout {
            kill_container(&docker, name).await;
            let _ = child.kill().await;
            let _ = timeout(Duration::from_secs(5), child.wait()).await;
            break Outcome::TimedOut;
        }
        let (bytes, files) = workspace_usage(&job.workspace);
        if (max_workspace_bytes > 0 && bytes > max_workspace_bytes)
            || (max_workspace_files > 0 && files > max_workspace_files)
        {
            kill_container(&docker, name).await;
            let _ = child.kill().await;
            let _ = timeout(Duration::from_secs(5), child.wait()).await;
            break Outcome::Rejected(
                "resource_limit",
                format!(
                    "workspace 配额超限: {bytes} bytes/{files} files（上限 {max_workspace_bytes}/{max_workspace_files}）"
                ),
            );
        }
        sleep(Duration::from_millis(250)).await;
    };
    let _ = stdout_task.await;
    let _ = stderr_task.await;
    outcome
}

pub(crate) fn env_u64(name: &str, default: u64) -> u64 {
    std::env::var(name)
        .ok()
        .and_then(|value| value.trim().parse().ok())
        .unwrap_or(default)
}

pub(crate) fn workspace_usage(root: &Path) -> (u64, u64) {
    let mut bytes = 0u64;
    let mut files = 0u64;
    let mut pending = vec![(root.to_path_buf(), 0usize)];
    while let Some((dir, depth)) = pending.pop() {
        if depth > 16 {
            continue;
        }
        let Ok(entries) = std::fs::read_dir(dir) else {
            continue;
        };
        for entry in entries.flatten() {
            let Ok(metadata) = std::fs::symlink_metadata(entry.path()) else {
                continue;
            };
            if metadata.file_type().is_symlink() {
                continue;
            }
            if metadata.is_dir() {
                pending.push((entry.path(), depth + 1));
            } else if metadata.is_file() {
                files = files.saturating_add(1);
                bytes = bytes.saturating_add(metadata.len());
            }
        }
    }
    (bytes, files)
}

/// 启动一个读取管道的后台任务：把读到的内容写进快照文件，并（可选）送去流式日志。
///
/// 返回的 JoinHandle 在管道读完后结束。内容按**行**切分送去日志——
/// 半行的输出留给最终结果，不进流式帧，避免前端看到乱码片段。
fn truncate_at_char_boundary(text: &str, max_bytes: usize) -> &str {
    if text.len() <= max_bytes {
        return text;
    }
    let mut end = max_bytes;
    while end > 0 && !text.is_char_boundary(end) {
        end -= 1;
    }
    &text[..end]
}

pub(crate) fn emit_log_line(
    sink: &Option<LogSinkRef>,
    stream: &str,
    line: &str,
    logged: &mut usize,
    announced: &mut bool,
    max_bytes: usize,
) {
    let Some(sink) = sink else {
        return;
    };
    if *logged >= max_bytes {
        if !*announced {
            if let Ok(mut sink) = sink.lock() {
                sink.push(stream, LOG_TRUNCATED_NOTICE);
            }
            *announced = true;
        }
        return;
    }
    let remaining = max_bytes - *logged;
    let text = truncate_at_char_boundary(line, remaining);
    if let Ok(mut sink) = sink.lock() {
        sink.push(stream, text);
    }
    *logged += text.len();
    if text.len() < line.len() && !*announced {
        if let Ok(mut sink) = sink.lock() {
            sink.push(stream, LOG_TRUNCATED_NOTICE);
        }
        *announced = true;
    }
}

fn spawn_reader<R>(
    pipe: Option<R>,
    file: Option<File>,
    stream: &'static str,
    sink: Option<LogSinkRef>,
    max_bytes: usize,
) -> tokio::task::JoinHandle<()>
where
    R: tokio::io::AsyncRead + Unpin + Send + 'static,
{
    let mut pipe = match pipe {
        Some(pipe) => pipe,
        None => {
            // 没有管道（例如子进程没开 stdout）：返回已完成的任务。
            return tokio::spawn(async {});
        }
    };
    let mut file = file;
    tokio::spawn(async move {
        use tokio::io::AsyncReadExt;
        let mut buffer = vec![0u8; 8192];
        let mut decoder = StreamDecoder::with_limit(max_bytes);
        let file_cap = max_bytes.saturating_add(1);
        let mut written = 0usize;
        let mut logged = 0usize;
        let mut announced = false;
        loop {
            let read = match pipe.read(&mut buffer).await {
                Ok(0) => break,
                Ok(n) => n,
                Err(_) => break,
            };
            let chunk = &buffer[..read];
            if let Some(file) = file.as_mut() {
                use std::io::Write;
                if written < file_cap {
                    let slice = &chunk[..chunk.len().min(file_cap - written)];
                    let _ = file.write_all(slice);
                    let _ = file.flush();
                    written += slice.len();
                }
            }
            if sink.is_none() {
                continue;
            }
            for line in decoder.push(chunk) {
                emit_log_line(&sink, stream, &line, &mut logged, &mut announced, max_bytes);
            }
        }
        for line in decoder.finish() {
            if sink.is_some() {
                emit_log_line(&sink, stream, &line, &mut logged, &mut announced, max_bytes);
            }
        }
    })
}

/// 流式输出的解码器：按 UTF-8 边界拼接，并把整行送进日志。
///
/// **为什么不能逐 chunk 有损解码**：管道会把一个多字节字符切成两半（半个在
/// chunk 末尾、另一半在下一个 chunk 开头）。`String::from_utf8_lossy` 逐块
/// 解码会把这种合法输出打成 U+FFFD 乱码——用户看到的是「输出坏了」，
/// 而实际输出完全正常。
///
/// 所以这里把没解码完的尾部字节留着，等下一个 chunk 再接；只有真的出现非法
/// 字节才判定为二进制。
pub(crate) struct StreamDecoder {
    /// 上一 chunk 末尾没解码完的字节（不完整的多字节字符）。
    carry: Vec<u8>,
    /// 已经解出来、但还没凑够一行的文本。
    pending: String,
    /// 已经确认是二进制：之后的字节全部丢弃。
    binary: bool,
    /// 单行/日志预算已经用尽：之后不再吐日志。
    truncated: bool,
    /// 未换行文本允许积累到的最大字节数，防止超长单行拖垮内存。
    max_line_bytes: usize,
}

impl StreamDecoder {
    /// 只有测试用得到（生产路径一律走 `with_limit`），
    /// 所以标 `cfg(test)`：否则非测试构建里它是死代码，
    /// 而 CI 的 `RUSTFLAGS=-D warnings` 会因此构建失败。
    #[cfg(test)]
    fn new() -> Self {
        Self::with_limit(usize::MAX)
    }

    pub(crate) fn with_limit(max_line_bytes: usize) -> Self {
        Self {
            carry: Vec::new(),
            pending: String::new(),
            binary: false,
            truncated: false,
            max_line_bytes,
        }
    }

    /// 喂一段原始字节，返回可以送进日志的完整行（不含换行）。
    pub(crate) fn push(&mut self, chunk: &[u8]) -> Vec<String> {
        let mut lines = Vec::new();
        if self.binary || self.truncated {
            // 已经是二进制或已超日志上限：后续内容一律丢弃，绝不把字节带进日志。
            return lines;
        }
        self.carry.extend_from_slice(chunk);
        match std::str::from_utf8(&self.carry) {
            Ok(text) => {
                self.pending.push_str(text);
                self.carry.clear();
            }
            Err(err) => {
                if err.error_len().is_none() {
                    // 末尾是不完整的多字节字符：留着等下一个 chunk。
                    let valid = err.valid_up_to();
                    if let Ok(text) = std::str::from_utf8(&self.carry[..valid]) {
                        self.pending.push_str(text);
                    }
                    self.carry.drain(..valid);
                } else {
                    // 中间出现非法字节：二进制内容。丢掉这一行，改为提示。
                    self.binary = true;
                    self.carry.clear();
                    self.pending.clear();
                    lines.push(BINARY_OUTPUT_NOTICE.to_string());
                    return lines;
                }
            }
        }
        lines.extend(self.take_lines());
        if self.pending.len() > self.max_line_bytes {
            self.truncated = true;
            self.pending.clear();
            lines.push(LOG_TRUNCATED_NOTICE.to_string());
        }
        lines
    }

    /// 流结束：冲掉剩下的内容（可能还有半行、半个字符）。
    pub(crate) fn finish(&mut self) -> Vec<String> {
        let mut lines = Vec::new();
        if self.binary || self.truncated {
            return lines;
        }
        if !self.carry.is_empty() {
            // 末尾是不完整的多字节字符：按 valid_up_to 截断（不是二进制）。
            if let Err(err) = std::str::from_utf8(&self.carry) {
                let valid = err.valid_up_to();
                if let Ok(text) = std::str::from_utf8(&self.carry[..valid]) {
                    self.pending.push_str(text);
                }
            }
            self.carry.clear();
        }
        lines.extend(self.take_lines());
        // 管道关闭时可能还剩半行
        let rest = self.pending.trim_end_matches(['\n', '\r']);
        if !rest.is_empty() {
            lines.push(rest.to_string());
        }
        self.pending.clear();
        lines
    }

    /// 从待发文本里取出所有完整的行。
    fn take_lines(&mut self) -> Vec<String> {
        let mut lines = Vec::new();
        while let Some(index) = self.pending.find('\n') {
            let line: String = self.pending.drain(..=index).collect();
            let trimmed = line.trim_end_matches(['\n', '\r']);
            if !trimmed.is_empty() {
                lines.push(trimmed.to_string());
            }
        }
        lines
    }
}

fn classify(status: ExitStatus) -> Outcome {
    // 125 是 Docker CLI 自身的错误（镜像不存在、daemon 没起来等），
    // 和「容器里的命令失败」是两回事，必须分开报。
    if status.code() == Some(125) {
        return Outcome::Rejected("executor_unavailable", String::new());
    }
    if status.success() {
        Outcome::Succeeded(status.code())
    } else {
        Outcome::Failed(status.code())
    }
}

async fn kill_container(docker: &[String], name: &str) {
    let _ = timeout(
        KILL_TIMEOUT,
        Command::new(&docker[0])
            .args(&docker[1..])
            .args(["kill", name])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status(),
    )
    .await;
    // `--rm` 通常已经清掉了，这里兜底处理 kill 失败（容器已退出等）的情况。
    let _ = timeout(
        KILL_TIMEOUT,
        Command::new(&docker[0])
            .args(&docker[1..])
            .args(["rm", "-f", name])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status(),
    )
    .await;
}

/// 读日志文件的前 `max` 字节，并标记是否被截断、内容是不是二进制。
///
/// 返回 `(文本, 是否截断, 是否二进制)`。
///
/// 二进制判定用**严格 UTF-8 校验**（见 `protocol::decode_output`），不用
/// `from_utf8_lossy`：有损解码会把二进制变成 U+FFFD 乱码文本，那正是
/// 二进制守卫要拦的东西。
fn read_capped(path: &Path, max: usize) -> (String, bool, bool) {
    let mut buffer = Vec::new();
    if let Ok(file) = File::open(path) {
        // 多读 1 字节用来判断是否截断；内存占用被 max 限制住。
        let _ = file.take(max as u64 + 1).read_to_end(&mut buffer);
    }
    let truncated = buffer.len() > max;
    buffer.truncate(max);
    let decoded = decode_output(&buffer);
    (decoded.text, truncated, decoded.binary)
}

fn summarize(text: &str) -> String {
    let compact = text.split_whitespace().collect::<Vec<_>>().join(" ");
    if compact.is_empty() {
        return "docker 拒绝了执行请求（无 stderr 输出）".to_string();
    }
    let mut chars = compact.chars();
    let head: String = chars.by_ref().take(300).collect();
    if chars.next().is_some() {
        format!("{head}…")
    } else {
        head
    }
}

/// 供运维判断本机是否具备执行条件（`agent-executor --check`）。
pub fn docker_available() -> bool {
    let docker = docker_command();
    std::process::Command::new(&docker[0])
        .args(&docker[1..])
        .args(["version", "--format", "{{.Server.Version}}"])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .map(|status| status.success())
        .unwrap_or(false)
}

/// 某个容器运行时是否已注册（用于检查 gVisor 的 runsc）。
///
/// 读 `docker info` 的 `Runtimes` 字段——那里列出了本机可用的运行时。
pub fn runtime_available(name: &str) -> bool {
    let docker = docker_command();
    let output = std::process::Command::new(&docker[0])
        .args(&docker[1..])
        .args(["info", "--format", "{{json .Runtimes}}"])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .output();
    match output {
        Ok(output) => {
            let text = String::from_utf8_lossy(&output.stdout);
            // 形如 {"io.containerd.runc.v2": {...}, "runsc": {...}}
            text.contains(&format!("\"{name}\""))
        }
        Err(_) => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::protocol::{InputMount, Job, NetworkPolicy, SandboxSpec};
    use std::path::PathBuf;
    use std::time::Duration;

    fn job() -> Job {
        Job {
            job_id: "test-job".to_string(),
            tool: "shell".to_string(),
            image: "python:3.12-slim".to_string(),
            argv: vec!["sh".into(), "-lc".into(), "echo hi".into()],
            workspace: PathBuf::from("C:/tmp/agent-workspace"),
            timeout: Duration::from_secs(10),
            memory_mb: 512,
            cpus: 1.0,
            pids_limit: 128,
            max_output_bytes: 65536,
            max_artifact_bytes: 5 * 1024 * 1024,
            max_total_artifact_bytes: 20 * 1024 * 1024,
            max_artifacts: 20,
            user: "65534:65534".to_string(),
            inputs: Vec::new(),
            network: NetworkPolicy::default(),
            egress_network: None,
            sandbox: SandboxSpec {
                backend: "docker".to_string(),
            },
        }
    }

    #[test]
    fn cleanup_parser_only_selects_expired_labelled_containers() {
        let output = "old-id\t99\nfuture-id\t101\nmissing\t\ninvalid\tnope\n";
        assert_eq!(expired_container_ids(output, 100), vec!["old-id"]);
    }

    #[test]
    fn rootless_detection_is_fail_closed() {
        assert!(daemon_reports_rootless(
            br#"["name=seccomp","name=rootless"]"#
        ));
        assert!(!daemon_reports_rootless(br#"["name=seccomp"]"#));
        assert!(!daemon_reports_rootless(b""));
    }

    #[test]
    fn workspace_usage_counts_regular_files_without_following_symlinks() {
        let root = std::env::temp_dir().join(format!(
            "agent-executor-workspace-quota-{}",
            uuid::Uuid::new_v4().simple()
        ));
        std::fs::create_dir_all(root.join("nested")).unwrap();
        std::fs::write(root.join("a.txt"), b"1234").unwrap();
        std::fs::write(root.join("nested/b.txt"), b"56").unwrap();
        assert_eq!(workspace_usage(&root), (6, 2));
        std::fs::remove_dir_all(root).ok();
    }

    #[test]
    fn container_args_include_recovery_labels_and_isolated_network() {
        let mut job = job();
        job.network = NetworkPolicy {
            mode: "allowlist".to_string(),
            allowlist: vec!["api.example.com".to_string()],
            proxy: Some("http://proxy.internal:3128".to_string()),
        };
        job.egress_network = Some("agent-egress".to_string());
        let args = build_args(&job, "agent-exec-test");
        let joined = args.join(" ");

        assert!(joined.contains("--network agent-egress"));
        assert!(!joined.contains("--network bridge"));
        assert!(joined.contains("agent-executor=1"));
        assert!(joined.contains("agent-executor.job-id=test-job"));
        assert!(joined.contains("agent-executor.deadline-unix="));
    }

    /// 收集流式日志的测试替身。
    ///
    /// 自己带锁，这样测试可以直接读内容——外层的 `Arc<Mutex<dyn LogSink>>`
    /// 里装不下具体类型，取不出来。
    #[derive(Default)]
    struct CollectSink {
        lines: std::sync::Mutex<Vec<(String, String)>>,
    }

    impl LogSink for CollectSink {
        fn push(&mut self, stream: &str, text: &str) {
            if let Ok(mut lines) = self.lines.lock() {
                lines.push((stream.to_string(), text.to_string()));
            }
        }
    }

    /// 把 `Arc<CollectSink>` 包成 trait 对象，好放进共享 sink。
    struct CollectSinkHandle(std::sync::Arc<CollectSink>);

    impl LogSink for CollectSinkHandle {
        fn push(&mut self, stream: &str, text: &str) {
            // CollectSink 内部自带锁，通过 &self 也能写入
            if let Ok(mut lines) = self.0.lines.lock() {
                lines.push((stream.to_string(), text.to_string()));
            }
        }
    }

    #[test]
    fn build_args_contains_isolation_flags() {
        let args = build_args(&job(), "agent-exec-test");
        let joined = args.join(" ");
        for flag in [
            "--network none",
            "--read-only",
            "--cap-drop ALL",
            "--security-opt no-new-privileges=true",
            "--security-opt seccomp=builtin",
            "--ipc none",
            "--ulimit core=0:0",
            "--ulimit nofile=1024:1024",
            "--pids-limit 128",
            "--memory 512m",
            "--memory-swap 512m",
            "--cpus 1",
            "--user 65534:65534",
            "-w /workspace",
        ] {
            assert!(joined.contains(flag), "missing {flag}: {joined}");
        }
        assert!(!joined.contains("docker.sock"));
    }

    #[test]
    fn build_args_mounts_only_workspace_and_keeps_argv_order() {
        let args = build_args(&job(), "agent-exec-test");
        let volume = args.iter().position(|arg| arg == "-v").expect("missing -v");
        assert_eq!(
            args[volume + 1],
            "C:/tmp/agent-workspace:/workspace:rw,rprivate"
        );
        // image 之后紧跟 argv，Docker 不会再把它们当选项解析
        let image = args
            .iter()
            .position(|arg| arg == "python:3.12-slim")
            .expect("missing image");
        assert_eq!(&args[image + 1..], &["sh", "-lc", "echo hi"]);
    }

    #[test]
    fn build_args_mounts_inputs_read_only_under_workspace() {
        let mut job = job();
        job.inputs = vec![InputMount {
            source: r"C:\data\report.csv".to_string(),
            target: "input/report.csv".to_string(),
        }];
        let args = build_args(&job, "agent-exec-test");
        let joined = args.join(" ");

        // 输入文件必须只读挂载，且落在 /workspace 下
        assert!(
            joined.contains("C:/data/report.csv:/workspace/input/report.csv:ro,rprivate"),
            "input mount missing: {joined}"
        );
        // 不能出现可写挂载
        assert!(!joined.contains(":/workspace/input/report.csv:rw"));
        // workspace 仍是可写的（产物要写进去）
        assert!(joined.contains("C:/tmp/agent-workspace:/workspace:rw,rprivate"));
        // 只挂这一个输入，不该出现宿主机目录
        assert!(!joined.contains("docker.sock"));
    }

    #[test]
    fn mount_path_normalizes_windows_paths() {
        assert_eq!(
            mount_path(Path::new(r"C:\Users\dev\workspace")),
            "C:/Users/dev/workspace"
        );
        assert_eq!(
            mount_path(Path::new(r"\\?\C:\Users\dev\workspace")),
            "C:/Users/dev/workspace"
        );
    }

    // ------------------------------------------------------------------
    // 网络白名单
    // ------------------------------------------------------------------

    #[test]
    fn none_mode_keeps_network_isolated() {
        let joined = build_args(&job(), "agent-exec-test").join(" ");
        assert!(joined.contains("--network none"), "missing: {joined}");
        // 禁网时不能有任何代理环境变量
        assert!(!joined.contains("HTTP_PROXY"), "unexpected proxy: {joined}");
    }

    #[test]
    fn allowlist_mode_sets_proxy_env_and_drops_none_network() {
        let mut job = job();
        job.network = NetworkPolicy {
            mode: "allowlist".to_string(),
            allowlist: vec!["api.example.com".to_string()],
            proxy: Some("http://proxy.internal:3128".to_string()),
        };
        job.egress_network = Some("agent-egress".to_string());
        let joined = build_args(&job, "agent-exec-test").join(" ");

        // allowlist 模式下不再是 --network none
        assert!(!joined.contains("--network none"), "unexpected: {joined}");
        // 代理地址要注入容器环境变量（大写小写都给，部分工具只认小写）
        assert!(
            joined.contains("HTTP_PROXY=http://proxy.internal:3128"),
            "{joined}"
        );
        assert!(
            joined.contains("HTTPS_PROXY=http://proxy.internal:3128"),
            "{joined}"
        );
        assert!(
            joined.contains("http_proxy=http://proxy.internal:3128"),
            "{joined}"
        );
        assert!(
            joined.contains("ALL_PROXY=socks5h://proxy.internal:3128"),
            "{joined}"
        );
        // 隔离参数不能因为开了网就消失
        for flag in [
            "--read-only",
            "--cap-drop ALL",
            "--security-opt no-new-privileges=true",
            "--security-opt seccomp=builtin",
        ] {
            assert!(joined.contains(flag), "missing {flag}: {joined}");
        }
    }

    #[test]
    fn proxy_env_url_injects_job_credentials() {
        assert_eq!(
            proxy_env_url("http://proxy.internal:3128", "job-1", Some("s3:cr@t")),
            "http://job-1:s3%3Acr%40t@proxy.internal:3128"
        );
        assert_eq!(
            proxy_env_url("http://proxy.internal:3128", "job-1", None),
            "http://proxy.internal:3128"
        );
        assert_eq!(
            proxy_env_url(
                "http://user:existing@proxy.internal:3128",
                "job-1",
                Some("secret")
            ),
            "http://user:existing@proxy.internal:3128"
        );
    }

    #[test]
    fn allowlist_mode_does_not_expose_allowlist_to_container() {
        let mut job = job();
        job.network = NetworkPolicy {
            mode: "allowlist".to_string(),
            allowlist: vec!["api.example.com".to_string()],
            proxy: Some("http://proxy.internal:3128".to_string()),
        };
        job.egress_network = Some("agent-egress".to_string());
        let joined = build_args(&job, "agent-exec-test").join(" ");
        // 白名单由出口代理执行，不该以明文塞进容器环境
        assert!(!joined.contains("api.example.com"), "leaked: {joined}");
    }

    #[test]
    fn summarize_is_bounded_and_single_line() {
        let text = format!("  line one\n\nline two {}", "x".repeat(1000));
        let summary = summarize(&text);
        assert!(summary.starts_with("line one line two"));
        assert!(summary.chars().count() <= 301);
    }

    // ------------------------------------------------------------------
    // 流式日志
    // ------------------------------------------------------------------

    /// 写一个假的 docker：按参数打印几行 stdout 与 stderr。
    #[cfg(not(windows))]
    fn write_fake_docker(name: &str, body: &str) -> PathBuf {
        let path = std::env::temp_dir().join(name);
        std::fs::write(&path, body).unwrap();
        // Unix 上直接 spawn 需要可执行位；少了这一步 spawn 会 EACCES，
        // 结果被记成 rejected，测试在 CI 上必挂。
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o755)).unwrap();
        }
        path
    }

    #[tokio::test]
    async fn streaming_sink_receives_container_output() {
        // 假 docker：先写 stdout 两行，再写 stderr 一行。
        #[cfg(not(windows))]
        let command = write_fake_docker(
            "agent-executor-fake-docker-stream.sh",
            "#!/bin/sh\nprintf 'line one\\nline two\\n'\nprintf 'oops\\n' >&2\nexit 0\n",
        );
        #[cfg(windows)]
        let command = {
            let path = std::env::temp_dir().join("agent-executor-fake-docker-stream.bat");
            std::fs::write(
                &path,
                "@echo off\r\necho line one\r\necho line two\r\necho oops 1>&2\r\nexit /b 0\r\n",
            )
            .unwrap();
            path
        };

        unsafe {
            std::env::set_var(DOCKER_BIN_ENV, command.to_string_lossy().to_string());
        }

        let sink = std::sync::Arc::new(CollectSink::default());
        let shared = shared_sink(Box::new(CollectSinkHandle(sink.clone())));
        let result = run(&job(), "agent-exec-stream", Some(shared)).await;
        // 读取任务在容器退出后才结束，等它把最后一段内容写进收集器
        let collected = sink.lines.lock().unwrap().clone();

        assert_eq!(result.status, STATUS_SUCCEEDED);
        let streams: Vec<&str> = collected.iter().map(|(s, _)| s.as_str()).collect();
        assert!(
            streams.contains(&"stdout"),
            "no stdout frames: {collected:?}"
        );
        assert!(
            streams.contains(&"stderr"),
            "no stderr frames: {collected:?}"
        );
        let all: Vec<&str> = collected.iter().map(|(_, t)| t.as_str()).collect();
        assert!(all.contains(&"line one"), "missing line one: {collected:?}");
        assert!(all.contains(&"line two"), "missing line two: {collected:?}");
        // stderr 的内容可能带尾随空格（Windows 批处理的 echo 行为），按前缀比。
        assert!(
            all.iter().any(|text| text.starts_with("oops")),
            "missing stderr: {collected:?}"
        );
        // 最终结果里也要有 stdout（快照文件）
        assert!(
            result.stdout.contains("line one"),
            "stdout: {}",
            result.stdout
        );
    }

    #[test]
    fn split_command_supports_quoted_paths() {
        assert_eq!(split_command("docker"), vec!["docker"]);
        assert_eq!(
            split_command(r#""C:/Program Files/Python/python.exe" fake_docker.py"#),
            vec!["C:/Program Files/Python/python.exe", "fake_docker.py"]
        );
        assert_eq!(
            split_command("  sudo   -n docker "),
            vec!["sudo", "-n", "docker"]
        );
        assert_eq!(split_command("   "), vec!["docker"]);
    }

    #[test]
    fn read_capped_marks_truncation() {
        let path = std::env::temp_dir().join(format!(
            "agent-executor-capped-{}.log",
            uuid::Uuid::new_v4().simple()
        ));
        std::fs::write(&path, b"0123456789").unwrap();
        let (text, truncated, binary) = read_capped(&path, 4);
        assert_eq!(text, "0123");
        assert!(truncated);
        assert!(!binary);
        std::fs::remove_file(&path).ok();
    }

    // ------------------------------------------------------------------
    // 二进制守卫
    // ------------------------------------------------------------------

    /// 在临时目录里造一个日志文件路径。
    fn temp_log_path(tag: &str) -> PathBuf {
        std::env::temp_dir().join(format!(
            "agent-executor-{tag}-{}.log",
            uuid::Uuid::new_v4().simple()
        ))
    }

    #[test]
    fn read_capped_detects_binary_content() {
        let path = temp_log_path("binary");
        std::fs::write(&path, [0x89, 0x50, 0x4e, 0x47, 0x00, 0x01]).unwrap();
        let (text, truncated, binary) = read_capped(&path, 1024);
        assert!(binary, "二进制内容必须被判定出来");
        assert_eq!(text, "", "二进制内容不能被带出去");
        assert!(!truncated);
        std::fs::remove_file(&path).ok();
    }

    #[test]
    fn read_capped_truncated_tail_character_is_not_binary() {
        let path = temp_log_path("tail");
        // "ok" + 半个「世」（3 字节里的前 2 字节）
        std::fs::write(&path, [b'o', b'k', 0xe4, 0xb8]).unwrap();
        let (text, _truncated, binary) = read_capped(&path, 1024);
        assert!(!binary, "末尾半个字符不是二进制");
        assert_eq!(text, "ok", "应按 valid_up_to 截断");
        std::fs::remove_file(&path).ok();
    }

    #[test]
    fn read_capped_keeps_clean_text_unchanged() {
        let path = temp_log_path("clean");
        std::fs::write(&path, "hello 世界\n").unwrap();
        let (text, truncated, binary) = read_capped(&path, 1024);
        assert!(!binary);
        assert!(!truncated);
        assert_eq!(text, "hello 世界\n");
        std::fs::remove_file(&path).ok();
    }

    #[test]
    fn stream_decoder_joins_multibyte_char_across_chunks() {
        // 多字节字符被管道切成两半：逐 chunk 有损解码会把它打成 U+FFFD 乱码。
        let mut decoder = StreamDecoder::new();
        let text = "héllo 世界\n";
        let bytes = text.as_bytes();
        let split = text.find('世').expect("测试文本里要有「世」") + 1;

        let mut lines = decoder.push(&bytes[..split]);
        assert!(lines.is_empty(), "半个字符不该产生整行：{lines:?}");
        lines.extend(decoder.push(&bytes[split..]));

        assert_eq!(lines, vec!["héllo 世界".to_string()]);
        assert!(!lines[0].contains('\u{fffd}'), "不该出现 U+FFFD 乱码");
    }

    #[test]
    fn stream_decoder_drops_binary_content() {
        let mut decoder = StreamDecoder::new();
        assert_eq!(decoder.push(b"text\n"), vec!["text".to_string()]);

        let lines = decoder.push(&[0x00, 0x01, 0xff]);
        assert_eq!(lines, vec![BINARY_OUTPUT_NOTICE.to_string()]);
        assert!(!lines[0].contains('\u{fffd}'), "二进制内容不能变成乱码");

        // 判定为二进制之后，后续字节一律丢弃
        assert!(decoder.push(b"more text\n").is_empty());
        assert!(decoder.finish().is_empty());
    }

    #[test]
    fn stream_decoder_caps_unterminated_line() {
        let mut decoder = StreamDecoder::with_limit(4);
        assert_eq!(
            decoder.push(b"123456789"),
            vec![LOG_TRUNCATED_NOTICE.to_string()]
        );
        assert!(decoder.push(b"more\n").is_empty());
        assert!(decoder.finish().is_empty());
    }

    #[test]
    fn emit_log_line_stops_at_budget() {
        let sink = std::sync::Arc::new(CollectSink::default());
        let shared = shared_sink(Box::new(CollectSinkHandle(sink.clone())));
        let option = Some(shared);
        let mut logged = 0usize;
        let mut announced = false;

        emit_log_line(&option, "stdout", "1234", &mut logged, &mut announced, 4);
        emit_log_line(&option, "stdout", "more", &mut logged, &mut announced, 4);

        let lines = sink.lines.lock().unwrap().clone();
        assert_eq!(
            lines,
            vec![
                ("stdout".to_string(), "1234".to_string()),
                ("stdout".to_string(), LOG_TRUNCATED_NOTICE.to_string())
            ]
        );
    }

    #[test]
    fn stream_decoder_flushes_trailing_partial_line() {
        let mut decoder = StreamDecoder::new();
        assert_eq!(decoder.push(b"first\nsecond"), vec!["first".to_string()]);
        assert_eq!(decoder.finish(), vec!["second".to_string()]);
    }
}
