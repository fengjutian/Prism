use std::ffi::OsString;
use std::path::{Path, PathBuf};
#[cfg(target_os = "linux")]
use std::process::{Command, Stdio};

use crate::backend::{Availability, Capabilities, LaunchPlan, SandboxBackend};
use crate::error::SandboxError;
use crate::spec::{Limits, NetworkMode, SandboxRequest};

/// Environment variable that overrides the `bwrap` executable.
pub const BWRAP_ENV: &str = "PRISM_SANDBOX_BWRAP";
/// Environment variable that overrides the `systemd-run` executable.
#[cfg(target_os = "linux")]
pub const SYSTEMD_RUN_ENV: &str = "PRISM_SANDBOX_SYSTEMD_RUN";
#[cfg(target_os = "linux")]
static SYSTEMD_RUNNER: std::sync::OnceLock<Result<SystemdRunner, String>> =
    std::sync::OnceLock::new();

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
        let limits = systemd_runner().is_ok();
        Capabilities {
            memory_limit: limits,
            cpu_limit: limits,
            pids_limit: limits,
            network_none: true,
            network_allowlist: false,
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
        if request.network.mode != NetworkMode::None {
            return Err(SandboxError::Unsupported(
                "bubblewrap 后端 v1 只支持禁网，不支持网络白名单".to_string(),
            ));
        }

        let bwrap_args = build_args(request);
        let wants_limits = request.limits.memory_mb.is_some()
            || request.limits.cpus.is_some()
            || request.limits.pids_limit.is_some();
        let (program, args) = if wants_limits {
            let runner = systemd_runner().map_err(|reason| {
                SandboxError::Unsupported(format!(
                    "bubblewrap 后端需要 systemd-run 才能强制内存/CPU/PID 上限：{reason}"
                ))
            })?;
            (
                runner.program.clone(),
                systemd_wrapper_args(&runner, &request.limits, &self.program, bwrap_args),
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
        })
    }
}

fn program_from_env(key: &str, default: &str) -> PathBuf {
    std::env::var_os(key)
        .filter(|value| !value.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(default))
}

#[derive(Debug, Clone)]
struct SystemdRunner {
    program: PathBuf,
    user: bool,
}

fn systemd_runner() -> Result<SystemdRunner, String> {
    #[cfg(target_os = "linux")]
    {
        SYSTEMD_RUNNER.get_or_init(probe_systemd_runner).clone()
    }
    #[cfg(not(target_os = "linux"))]
    {
        Err("bubblewrap 只在 Linux 上支持资源上限".to_string())
    }
}

#[cfg(target_os = "linux")]
fn probe_systemd_runner() -> Result<SystemdRunner, String> {
    let program = program_from_env(SYSTEMD_RUN_ENV, "systemd-run");
    let user = unsafe { libc::geteuid() } != 0;
    let mut command = Command::new(&program);
    if user {
        command.arg("--user");
    }
    command.args([
        "--scope",
        "--quiet",
        "--collect",
        "-p",
        "MemoryMax=64M",
        "-p",
        "MemorySwapMax=0",
        "-p",
        "TasksMax=64",
        "-p",
        "CPUQuota=100%",
        "--",
        "/bin/sh",
        "-c",
        "true",
    ]);
    let output = command
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .output()
        .map_err(|err| format!("无法执行 systemd-run：{err}"))?;
    if output.status.success() {
        Ok(SystemdRunner { program, user })
    } else {
        Err(format!(
            "systemd-run 探测失败：{}",
            String::from_utf8_lossy(&output.stderr).trim()
        ))
    }
}

fn push(args: &mut Vec<OsString>, value: impl Into<OsString>) {
    args.push(value.into());
}

fn systemd_wrapper_args(
    runner: &SystemdRunner,
    limits: &Limits,
    program: &Path,
    program_args: Vec<OsString>,
) -> Vec<OsString> {
    let mut args: Vec<OsString> = Vec::new();
    if runner.user {
        push(&mut args, "--user");
    }
    for arg in ["--scope", "--quiet", "--collect"] {
        push(&mut args, arg);
    }
    if let Some(memory_mb) = limits.memory_mb {
        push(&mut args, "-p");
        push(
            &mut args,
            format!("MemoryMax={}", u64::from(memory_mb) * 1024 * 1024),
        );
        push(&mut args, "-p");
        push(&mut args, "MemorySwapMax=0");
    }
    if let Some(pids) = limits.pids_limit {
        push(&mut args, "-p");
        push(&mut args, format!("TasksMax={pids}"));
    }
    if let Some(cpus) = limits.cpus {
        push(&mut args, "-p");
        push(&mut args, format!("CPUQuota={}%", cpu_percent(cpus)));
    }
    push(&mut args, "--");
    push(&mut args, program.as_os_str());
    args.extend(program_args);
    args
}

fn cpu_percent(cpus: f32) -> u64 {
    let percent = (f64::from(cpus) * 100.0).round();
    percent.max(1.0) as u64
}

fn build_args(request: &SandboxRequest) -> Vec<OsString> {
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
    fn plan_rejects_inputs_and_allowlist() {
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

        let mut network = request();
        network.network = NetworkPolicy::allowlist("egress", "http://proxy:3128");
        assert!(matches!(
            backend.plan(&network),
            Err(SandboxError::Unsupported(_))
        ));
    }

    #[test]
    fn wraps_limits_with_systemd_run() {
        let runner = SystemdRunner {
            program: PathBuf::from("systemd-run"),
            user: true,
        };
        let limits = Limits {
            timeout_secs: 60,
            memory_mb: Some(512),
            cpus: Some(1.5),
            pids_limit: Some(128),
            max_output_bytes: 1024,
        };
        let args = systemd_wrapper_args(
            &runner,
            &limits,
            Path::new("/usr/bin/bwrap"),
            vec![OsString::from("--unshare-all")],
        );
        let joined = args
            .iter()
            .map(|arg| arg.to_string_lossy())
            .collect::<Vec<_>>()
            .join(" ");
        for expected in [
            "--user",
            "--scope",
            "--quiet",
            "--collect",
            "MemoryMax=536870912",
            "MemorySwapMax=0",
            "TasksMax=128",
            "CPUQuota=150%",
            "-- /usr/bin/bwrap --unshare-all",
        ] {
            assert!(joined.contains(expected), "missing {expected}: {joined}");
        }
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn plan_uses_systemd_runner_when_limits_are_available() {
        if systemd_runner().is_err() {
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
