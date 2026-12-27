//! Rust Executor —— V0.3 Docker 执行后端。
//!
//! 从 stdin 读一个 JSON `ExecutionRequest`，交给沙箱后端隔离执行，向 stdout 写结果。
//! 协议版本固定在 `schema_version = "2"`。
//!
//! **输出是 NDJSON**：执行期间先写若干条 `log` 帧（每行一条 JSON），
//! 最后一条是 `ExecutionResult`。Python 侧按行读，因此容器输出能边跑边看。
//!
//! 退出码约定：
//!
//! - `0`：产出了合法结果（即使工具本身失败/超时——那属于结果，不是执行器故障）；
//! - `1`：请求无法解析或校验失败（stdout 里仍会有一条 `rejected` 结果）。
//!
//! 安全边界由沙箱后端提供（见 `sandbox.rs`）；本进程不直接执行用户命令。

mod artifacts;
mod docker;
mod egress_events;
mod firecracker;
#[cfg(target_os = "linux")]
mod guest;
mod hex;
#[cfg(target_os = "linux")]
mod landlock;
mod light;
mod protocol;
mod sandbox;

use std::io::{self, Read, Write};
use std::process::ExitCode;

use serde_json::Value;

use docker::LogSink;
use protocol::{ExecutionRequest, ExecutionResult, LogFrame, MAX_REQUEST_BYTES, SCHEMA_VERSION};

/// 把流式日志写成 NDJSON 帧。
struct StdoutSink {
    stdout: io::Stdout,
}

impl LogSink for StdoutSink {
    fn push(&mut self, stream: &str, text: &str) {
        let frame = LogFrame::new(stream, text);
        let mut out = self.stdout.lock();
        let _ = writeln!(out, "{}", frame.to_ndjson());
        let _ = out.flush();
    }
}

#[tokio::main]
async fn main() -> ExitCode {
    #[cfg(target_os = "linux")]
    if std::env::args().nth(1).as_deref() == Some("--landlock-helper") {
        return landlock::run_helper();
    }
    // guest 侧入口：同一个二进制被 initramfs 当成 /agent 调用。
    // 放在最前面，因为它不读 stdin、不解析 ExecutionRequest。
    if std::env::args().any(|arg| arg == "--guest-agent") {
        return run_guest_agent();
    }
    if std::env::args().any(|arg| arg == "--check") {
        return check();
    }
    if std::env::args().any(|arg| arg == "--cleanup") {
        return cleanup().await;
    }

    #[cfg(target_os = "linux")]
    landlock::configure_helper();

    let mut raw = String::new();
    if let Err(err) = io::stdin().take(MAX_REQUEST_BYTES).read_to_string(&mut raw) {
        return emit_rejected("invalid_request", format!("读取 stdin 失败: {err}"));
    }
    if raw.trim().is_empty() {
        return emit_rejected("invalid_request", "未在 stdin 收到 ExecutionRequest");
    }

    let value: Value = match serde_json::from_str(&raw) {
        Ok(value) => value,
        Err(err) => return emit_rejected("invalid_request", format!("请求不是合法 JSON: {err}")),
    };

    let version = value
        .get("schema_version")
        .and_then(Value::as_str)
        .unwrap_or("");
    if version != SCHEMA_VERSION {
        return emit_rejected(
            "unsupported_schema_version",
            format!("期望 schema_version \"{SCHEMA_VERSION}\"，实际收到 \"{version}\""),
        );
    }

    let request: ExecutionRequest = match serde_json::from_value(value) {
        Ok(request) => request,
        Err(err) => return emit_rejected("invalid_request", format!("请求字段不合法: {err}")),
    };

    let job = match request.into_job() {
        Ok(job) => job,
        Err(err) => return emit_rejected("invalid_request", err.0),
    };

    // 后端选择：未知后端在协议层已拦，这里再兜一层。
    let backend = match job.sandbox.backend.as_str() {
        "oci" => match sandbox::oci_backend_for_job(&job) {
            Ok(backend) => backend,
            Err(reason) => return emit_rejected("sandbox_unavailable", reason),
        },
        "auto" => match sandbox::auto_backend_for_job(&job) {
            Ok(backend) => backend,
            Err(reason) => return emit_rejected("sandbox_unavailable", reason),
        },
        _ => match sandbox::backend_for(&job.sandbox) {
            Some(backend) => backend,
            None => {
                return emit_rejected(
                    "invalid_request",
                    format!("未知的沙箱后端：{}", job.sandbox.backend),
                )
            }
        },
    };
    // **不预先探测 Docker 是否可用**：Docker 不可用时 `docker run` 自己会返回 125，
    // 由 `classify` 映射成 `executor_unavailable`——那才是准确的错误语义。
    // 预先探测会多一次 docker 调用，还可能把「镜像不存在」这类问题误报成「后端不可用」。
    if let Err(reason) = backend.preflight() {
        return emit_rejected(
            "sandbox_unavailable",
            format!("沙箱后端 {} 不可用：{reason}", backend.name()),
        );
    }
    if backend.container().is_some() {
        if let Err(reason) = docker::validate_daemon_security() {
            return emit_rejected("sandbox_unavailable", reason);
        }
    }

    let name = docker::container_name_for(&job.job_id);
    let sink = docker::shared_sink(Box::new(StdoutSink {
        stdout: io::stdout(),
    }));
    let result = docker::run_with_backend(&job, &name, &backend, Some(sink)).await;
    emit(&result, ExitCode::SUCCESS)
}

/// `agent-executor --check`：给运维一个不执行任何东西的健康检查。
async fn cleanup() -> ExitCode {
    let payload = match docker::cleanup_expired_containers().await {
        Ok(removed) => serde_json::json!({
            "schema_version": SCHEMA_VERSION,
            "status": "succeeded",
            "removed": removed,
        }),
        Err(message) => serde_json::json!({
            "schema_version": SCHEMA_VERSION,
            "status": "failed",
            "error": {"code": "cleanup_failed", "message": message},
        }),
    };
    let success = payload["status"] == "succeeded";
    let stdout = io::stdout();
    let mut out = stdout.lock();
    let _ = serde_json::to_writer(&mut out, &payload);
    let _ = writeln!(out);
    let _ = out.flush();
    if success {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(1)
    }
}

fn check() -> ExitCode {
    let available = docker::docker_available();
    // 逐个后端给出可用性；`firecracker` 还要看 /dev/kvm 与 guest 镜像，
    // 所以它自己走 preflight，而不是复用 docker 的探测结果。
    let mut backends: Vec<serde_json::Value> = ["docker", "gvisor", "bwrap", "firecracker"]
        .iter()
        .filter_map(|name| {
            let spec = protocol::SandboxSpec {
                backend: (*name).to_string(),
            };
            sandbox::check_backend(&spec)
                .map(|(name, ok)| serde_json::json!({"backend": name, "available": ok}))
        })
        .collect();
    backends.push(serde_json::json!({
        "backend": "oci",
        "available": sandbox::oci_available(),
    }));
    let auto_ready = backends.iter().any(|item| {
        matches!(item["backend"].as_str(), Some("docker" | "bwrap" | "oci"))
            && item["available"] == serde_json::Value::Bool(true)
    });
    backends.push(serde_json::json!({
        "backend": "auto",
        "available": auto_ready,
    }));
    let any_ready = backends
        .iter()
        .any(|item| item["available"] == serde_json::Value::Bool(true));
    let payload = serde_json::json!({
        "schema_version": SCHEMA_VERSION,
        "docker_available": available,
        "default_image": std::env::var("AGENT_EXECUTOR_DEFAULT_IMAGE")
            .unwrap_or_else(|_| "python:3.12-slim".to_string()),
        "default_user": protocol::default_user(),
        "sandbox_backends": backends,
    });

    let stdout = io::stdout();
    let mut out = stdout.lock();
    if serde_json::to_writer(&mut out, &payload).is_ok() {
        let _ = writeln!(out);
        let _ = out.flush();
    }

    if any_ready {
        ExitCode::SUCCESS
    } else {
        ExitCode::from(1)
    }
}

/// guest 侧入口：见 `guest.rs`。
#[cfg(target_os = "linux")]
fn run_guest_agent() -> ExitCode {
    guest::run()
}

#[cfg(not(target_os = "linux"))]
fn run_guest_agent() -> ExitCode {
    eprintln!("--guest-agent 只能在 Linux guest 里运行（当前宿主不是 Linux）");
    ExitCode::from(2)
}

fn emit_rejected(code: &str, message: impl Into<String>) -> ExitCode {
    emit(&ExecutionResult::rejected(code, message), ExitCode::from(1))
}

fn emit(result: &ExecutionResult, code: ExitCode) -> ExitCode {
    let stdout = io::stdout();
    let mut out = stdout.lock();
    if serde_json::to_writer(&mut out, result).is_err() {
        return ExitCode::from(1);
    }
    let _ = writeln!(out);
    let _ = out.flush();
    code
}
