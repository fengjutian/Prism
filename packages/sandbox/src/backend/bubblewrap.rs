use std::ffi::OsString;
use std::path::{Path, PathBuf};
#[cfg(target_os = "linux")]
use std::os::unix::fs::FileTypeExt;
#[cfg(target_os = "linux")]
use std::process::Command;

use crate::backend::systemd;
use crate::backend::{Availability, Capabilities, LaunchPlan, SandboxBackend};
use crate::error::SandboxError;
use crate::spec::{NetworkMode, SandboxRequest};

/// Environment variable that overrides the `bwrap` executable.
pub const BWRAP_ENV: &str = "PRISM_SANDBOX_BWRAP";

const EGRESS_SOCKET_GUEST: &str = "/run/prism/egress.sock";
const EGRESS_PROXY_URL: &str = "http://127.0.0.1:3128";
const EGRESS_RELAY_SCRIPT: &str = r#"socat TCP4-LISTEN:3128,reuseaddr,fork UNIX-CONNECT:/run/prism/egress.sock </dev/null >/dev/null 2>&1 & exec "$@""#;

const SYSTEM_RO_BINDS: &[&str] = &[
    "/usr",
    "/bin",
    "/lib",
    "/lib64",
    "/sbin",
    "/etc/ld.so.cache",
];

/// Linux lightweight backend backed by bubblewrap.
#[derive(Debug, Clone)]
pub struct BubblewrapBackend {
    program: PathBuf,
}

impl Default for BubblewrapBackend {
    fn default() -> Self {
        Self::new()
    }
}

impl BubblewrapBackend {
    pub fn new() -> Self {
        Self {
            program: program_from_env(BWRAP_ENV, "bwrap"),
        }
    }

    pub fn with_program(program: impl Into<PathBuf>) -> Self {
        Self {
            program: program.into(),
        }
    }
}

impl SandboxBackend for BubblewrapBackend {
    fn name(&self) -> &'static str {
        "bwrap"
    }

    fn capabilities(&self) -> Capabilities {
        let limits = systemd::runner().is_ok();
        Capabilities {
            memory_limit: limits,
            cpu_limit: limits,
            pids_limit: limits,
            network_none: true,
            network_allowlist: cfg!(target_os = "linux") && socat_available(),
            inputs: false,
        }
    }

    fn probe(&self) -> Availability {
        #[cfg(not(target_os = "linux"))]
        {
            Availability::Missing("bubblewrap 后端只支持 Linux".to_string())
        }
        #[cfg(target_os = "linux")]
        {
            match Command::new(&self.program).arg("--version").output() {
                Ok(output) if output.status.success() => Availability::Ready,
                Ok(output) => Availability::Missing(format!(
                    "bwrap --version 执行失败：{}",
                    String::from_utf8_lossy(&output.stderr).trim()
                )),
                Err(err) => Availability::Missing(format!("找不到 bwrap：{err}")),
            }
        }
    }

    fn plan(&self, request: &SandboxRequest) -> Result<LaunchPlan, SandboxError> {
        if !request.inputs.is_empty() {
            return Err(SandboxError::Unsupported(
                "bubblewrap 后端 v1 不支持输入文件挂载，请改用 OCI/Docker 后端".to_string(),
            ));
        }
        let bridge: Option<PathBuf> = if request.network.mode == NetworkMode::Allowlist {
            #[cfg(not(target_os = "linux"))]
            {
                return Err(SandboxError::Unsupported(
                    "bubblewrap 后端只支持 Linux 的网络白名单".to_string(),
                ));
            }
            #[cfg(target_os = "linux")]
            {
                let socket = validate_proxy_socket(request)?;
                if !socat_available() {
                    return Err(SandboxError::Unsupported(
                        "bubblewrap 网络白名单需要宿主安装 socat".to_string(),
                    ));
                }
                Some(socket)
            }
        } else {
            None
        };

        let bwrap_args = build_args(request, bridge.as_deref());
        let wants_limits = systemd::limits_requested(&request.limits);
        let (program, args) = if wants_limits {
            let runner = systemd::runner().map_err(|reason| {
                SandboxError::Unsupported(format!(
                    "bubblewrap 后端需要 systemd-run 才能强制内存/CPU/PID 上限：{reason}"
                ))
            })?;
            (
                runner.program.clone(),
                systemd::wrap(&runner, &request.limits, &self.program, bwrap_args),
            )
        } else {
            (self.program.clone(), bwrap_args)
        };

        Ok(LaunchPlan {
            program,
            args,
            env: Vec::new(),
            cwd: None,
            cleanup: Vec::new(),
            cleanup_paths: Vec::new(),
        })
    }
}

fn program_from_env(key: &str, default: &str) -> PathBuf {
    std::env::var_os(key)
        .filter(|value| !value.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(default))
}

#[cfg(target_os = "linux")]
fn socat_available() -> bool {
    Command::new("socat")
        .arg("-V")
        .output()
        .map(|output| output.status.success())
        .unwrap_or(false)
}

#[cfg(not(target_os = "linux"))]
fn socat_available() -> bool {
    false
}

#[cfg(target_os = "linux")]
fn validate_proxy_socket(request: &SandboxRequest) -> Result<PathBuf, SandboxError> {
    let socket = request.network.proxy_socket.as_ref().ok_or_else(|| {
        SandboxError::Unavailable(
            "bubblewrap 网络白名单需要宿主提供 Unix socket（proxy_socket）".to_string(),
        )
    })?;
    let metadata = std::fs::metadata(socket).map_err(|err| {
        SandboxError::Unavailable(format!(
            "bubblewrap 网络白名单的代理 socket 不可用：{}（{err}）",
            socket.display()
        ))
    })?;
    if !metadata.file_type().is_socket() {
        return Err(SandboxError::Unavailable(format!(
            "bubblewrap 网络白名单的代理路径不是 Unix socket：{}",
            socket.display()
        )));
    }
    Ok(socket.to_path_buf())
}

fn build_args(request: &SandboxRequest, bridge: Option<&Path>) -> Vec<OsString> {
    let mut args: Vec<OsString> = Vec::new();
    for arg in [
        "--die-with-parent",
        "--unshare-all",
        "--clearenv",
        "--setenv",
        "PATH",
        "/usr/local/bin:/usr/bin:/bin",
        "--setenv",
        "HOME",
        "/tmp",
        "--setenv",
        "PYTHONDONTWRITEBYTECODE",
        "1",
        "--cap-drop",
        "ALL",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        "--tmpfs",
        "/tmp",
    ] {
        args.push(OsString::from(arg));
    }
    if let Some(socket) = bridge {
        for key in ["HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"] {
            args.push(OsString::from("--setenv"));
            args.push(OsString::from(key));
            args.push(OsString::from(EGRESS_PROXY_URL));
        }
        args.push(OsString::from("--dir"));
        args.push(OsString::from("/run/prism"));
        args.push(OsString::from("--ro-bind"));
        args.push(socket.as_os_str().to_os_string());
        args.push(OsString::from(EGRESS_SOCKET_GUEST));
    }
    for path in SYSTEM_RO_BINDS {
        if Path::new(path).exists() {
            args.push(OsString::from("--ro-bind"));
            args.push(OsString::from(path));
            args.push(OsString::from(path));
        }
    }
    args.push(OsString::from("--bind"));
    args.push(request.workspace.as_os_str().to_os_string());
    args.push(OsString::from("/workspace"));
    args.push(OsString::from("--chdir"));
    args.push(OsString::from("/workspace"));
    args.push(OsString::from("--"));
    if bridge.is_some() {
        for arg in [
            "/bin/sh",
            "-c",
            EGRESS_RELAY_SCRIPT,
            "prism-sandbox",
        ] {
            args.push(OsString::from(arg));
        }
    }
    args.extend(request.argv.iter().map(OsString::from));
    args
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::spec::{InputMount, Limits, NetworkPolicy};

    fn request() -> SandboxRequest {
        SandboxRequest {
            id: None,
            argv: vec!["sh".to_string(), "-c".to_string(), "echo hi".to_string()],
            workspace: std::env::temp_dir(),
            inputs: Vec::new(),
            limits: Limits::default(),
            network: NetworkPolicy::none(),
        }
    }

    #[test]
    fn plan_contains_isolation_flags() {
        let backend = BubblewrapBackend::with_program("bwrap");
        let plan = backend.plan(&request()).unwrap();
        let joined = plan
            .args
            .iter()
            .map(|arg| arg.to_string_lossy())
            .collect::<Vec<_>>()
            .join(" ");
        for flag in [
            "--die-with-parent",
            "--unshare-all",
            "--clearenv",
            "--cap-drop ALL",
            "--dev /dev",
            "--proc /proc",
            "--tmpfs /tmp",
            "--bind",
            "/workspace",
            "--chdir",
            "--",
        ] {
            assert!(joined.contains(flag), "missing {flag}: {joined}");
        }
        assert_eq!(plan.program, PathBuf::from("bwrap"));
        assert!(plan.cleanup.is_empty());
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn runs_a_command_when_bwrap_is_available() {
        let backend = BubblewrapBackend::new();
        if backend.probe() != Availability::Ready {
            return;
        }
        let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("tmp")
            .join(format!("bwrap-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let request = SandboxRequest {
            argv: vec![
                "/bin/sh".to_string(),
                "-c".to_string(),
                "printf hi".to_string(),
            ],
            workspace: dir.clone(),
            ..request()
        };
        let execution = crate::execute(&backend, &request, None).unwrap();
        assert_eq!(execution.status, crate::Status::Succeeded);
        assert_eq!(execution.stdout, b"hi");
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn plan_rejects_inputs() {
        let backend = BubblewrapBackend::with_program("bwrap");

        let mut inputs = request();
        inputs.inputs.push(InputMount {
            source: PathBuf::from("/tmp/input.csv"),
            target: "input/input.csv".to_string(),
        });
        assert!(matches!(
            backend.plan(&inputs),
            Err(SandboxError::Unsupported(_))
        ));
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn allowlist_requires_a_host_proxy_socket() {
        let backend = BubblewrapBackend::with_program("bwrap");
        let mut network = request();
        network.network = NetworkPolicy::allowlist("egress", "http://proxy:3128");
        assert!(matches!(
            backend.plan(&network),
            Err(SandboxError::Unavailable(_))
        ));
    }

    #[cfg(not(target_os = "linux"))]
    #[test]
    fn allowlist_is_rejected_off_linux() {
        let backend = BubblewrapBackend::with_program("bwrap");
        let mut network = request();
        network.network = NetworkPolicy::allowlist("egress", "http://proxy:3128");
        assert!(matches!(
            backend.plan(&network),
            Err(SandboxError::Unsupported(_))
        ));
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn allowlist_plan_adds_socket_bind_and_relay() {
        if !socat_available() {
            return;
        }
        let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("tmp")
            .join(format!("bwrap-bridge-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let socket = dir.join("egress.sock");
        let _listener = std::os::unix::net::UnixListener::bind(&socket).unwrap();
        let backend = BubblewrapBackend::with_program("bwrap");
        let mut request = request();
        request.network = NetworkPolicy {
            proxy_socket: Some(socket.clone()),
            ..NetworkPolicy::allowlist("egress", "http://proxy:3128")
        };
        let plan = backend.plan(&request).unwrap();
        let joined = plan
            .args
            .iter()
            .map(|arg| arg.to_string_lossy())
            .collect::<Vec<_>>()
            .join(" ");
        assert!(
            joined.contains(&format!(
                "--ro-bind {} /run/prism/egress.sock",
                socket.display()
            )),
            "{joined}"
        );
        assert!(joined.contains("HTTP_PROXY http://127.0.0.1:3128"), "{joined}");
        assert!(joined.contains("socat TCP4-LISTEN:3128"), "{joined}");
        assert!(joined.contains("/bin/sh -c"), "{joined}");
        let _ = std::fs::remove_dir_all(dir);
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn plan_uses_systemd_runner_when_limits_are_available() {
        if systemd::runner().is_err() {
            return;
        }
        let backend = BubblewrapBackend::with_program("bwrap");
        let mut request = request();
        request.limits.memory_mb = Some(64);
        let plan = backend.plan(&request).unwrap();
        let joined = plan
            .args
            .iter()
            .map(|arg| arg.to_string_lossy())
            .collect::<Vec<_>>()
            .join(" ");
        assert!(joined.contains("MemoryMax=67108864"), "{joined}");
        assert!(joined.contains("--unshare-all"), "{joined}");
    }

    #[cfg(not(target_os = "linux"))]
    #[test]
    fn plan_rejects_limits_without_a_runner() {
        let backend = BubblewrapBackend::with_program("bwrap");
        let mut request = request();
        request.limits.memory_mb = Some(64);
        assert!(matches!(
            backend.plan(&request),
            Err(SandboxError::Unsupported(_))
        ));
    }
}
