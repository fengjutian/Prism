use std::ffi::OsString;
use std::path::{Path, PathBuf};
#[cfg(target_os = "linux")]
use std::process::{Command, Stdio};

use crate::spec::Limits;

#[cfg(target_os = "linux")]
const SYSTEMD_RUN_ENV: &str = "PRISM_SANDBOX_SYSTEMD_RUN";
#[cfg(target_os = "linux")]
static SYSTEMD_RUNNER: std::sync::OnceLock<Result<SystemdRunner, String>> =
    std::sync::OnceLock::new();

#[derive(Debug, Clone)]
pub(crate) struct SystemdRunner {
    pub(crate) program: PathBuf,
    pub(crate) user: bool,
}

pub(crate) fn limits_requested(limits: &Limits) -> bool {
    limits.memory_mb.is_some() || limits.cpus.is_some() || limits.pids_limit.is_some()
}

pub(crate) fn runner() -> Result<SystemdRunner, String> {
    #[cfg(target_os = "linux")]
    {
        SYSTEMD_RUNNER.get_or_init(probe_systemd_runner).clone()
    }
    #[cfg(not(target_os = "linux"))]
    {
        Err("systemd-run 只在 Linux 上可用".to_string())
    }
}

#[cfg(target_os = "linux")]
fn probe_systemd_runner() -> Result<SystemdRunner, String> {
    let program = std::env::var_os(SYSTEMD_RUN_ENV)
        .filter(|value| !value.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("systemd-run"));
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

/// Wrap a program with `systemd-run --scope` so the scope cgroup enforces
/// memory / CPU / PID limits.
pub(crate) fn wrap(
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

#[cfg(test)]
mod tests {
    use super::*;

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
        let args = wrap(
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
}
