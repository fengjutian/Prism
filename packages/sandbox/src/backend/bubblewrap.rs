use std::ffi::OsString;
use std::path::{Path, PathBuf};
#[cfg(target_os = "linux")]
use std::process::Command;

use crate::backend::net;
use crate::backend::systemd;
use crate::backend::{Availability, Capabilities, LaunchPlan, SandboxBackend};
use crate::error::SandboxError;
use crate::spec::{NetworkMode, SandboxRequest};

/// Environment variable that overrides the `bwrap` executable.
pub const BWRAP_ENV: &str = "PRISM_SANDBOX_BWRAP";
/// Optional in-sandbox helper that applies Landlock before the command runs.
pub const LANDLOCK_HELPER_ENV: &str = "PRISM_SANDBOX_LANDLOCK_HELPER";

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
            inputs: true,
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
                Ok(output) if !output.status.success() => {
                    return Availability::Missing(format!(
                        "bwrap --version 执行失败：{}",
                        String::from_utf8_lossy(&output.stderr).trim()
                    ))
                }
                Err(err) => return Availability::Missing(format!("找不到 bwrap：{err}")),
                Ok(_) => {}
            }
            // 仅有二进制不够：宿主可能禁用了非特权 user namespace，
            // 或 AppArmor/seccomp 拦截了 clone/unshare。用一次最小沙箱探测，
            // 让 auto 在选择前就知道 bwrap 是否真的可用。
            match Command::new(&self.program)
                .args([
                    "--unshare-all",
                    "--ro-bind",
                    "/",
                    "/",
                    "--",
                    "/bin/sh",
                    "-c",
                    "true",
                ])
                .output()
            {
                Ok(output) if output.status.success() => Availability::Ready,
                Ok(output) => Availability::Missing(format!(
                    "bwrap 无法创建沙箱：{}",
                    String::from_utf8_lossy(&output.stderr).trim()
                )),
                Err(err) => Availability::Missing(format!("无法执行 bwrap 探测：{err}")),
            }
        }
    }

    fn plan(&self, request: &SandboxRequest) -> Result<LaunchPlan, SandboxError> {
        let bridge: Option<PathBuf> = if request.network.mode == NetworkMode::Allowlist {
            #[cfg(not(target_os = "linux"))]
            {
                return Err(SandboxError::Unsupported(
                    "bubblewrap 后端只支持 Linux 的网络白名单".to_string(),
                ));
            }
            #[cfg(target_os = "linux")]
            {
                let socket = net::validate_proxy_socket(request)?;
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

        let wants_limits = systemd::limits_requested(&request.limits);
        let runner = if wants_limits {
            Some(systemd::runner().map_err(|reason| {
                SandboxError::Unsupported(format!(
                    "bubblewrap 后端需要 systemd-run 才能强制内存/CPU/PID 上限：{reason}"
                ))
            })?)
        } else {
            None
        };
        let seccomp_path: Option<PathBuf> = {
            #[cfg(all(
                target_os = "linux",
                any(target_arch = "x86_64", target_arch = "aarch64")
            ))]
            {
                Some(crate::seccomp::write_filter()?)
            }
            #[cfg(not(all(
                target_os = "linux",
                any(target_arch = "x86_64", target_arch = "aarch64")
            )))]
            {
                None
            }
        };
        let landlock_helper = landlock_helper()?;
        let bwrap_args = build_args(
            request,
            bridge.as_deref(),
            seccomp_path.is_some(),
            landlock_helper.as_deref(),
        );
        let (bwrap_program, bwrap_args) = if let Some(path) = &seccomp_path {
            with_seccomp_filter(path, &self.program, bwrap_args)
        } else {
            (self.program.clone(), bwrap_args)
        };
        let (program, args) = if let Some(runner) = runner {
            (
                runner.program.clone(),
                systemd::wrap(&runner, &request.limits, &bwrap_program, bwrap_args),
            )
        } else {
            (bwrap_program, bwrap_args)
        };

        Ok(LaunchPlan {
            program,
            args,
            env: Vec::new(),
            cwd: None,
            cleanup: Vec::new(),
            cleanup_paths: seccomp_path.into_iter().collect(),
        })
    }
}

/// Open the BPF file as fd 3 and exec bubblewrap. Opening the file in a shell
/// after `systemd-run` has started avoids relying on systemd-run preserving an
/// extra inherited descriptor.
fn with_seccomp_filter(
    bpf: &Path,
    bwrap: &Path,
    bwrap_args: Vec<OsString>,
) -> (PathBuf, Vec<OsString>) {
    let mut args = vec![
        OsString::from("-c"),
        OsString::from(r#"exec 3< "$1"; shift; exec "$@""#),
        OsString::from("prism-seccomp"),
        bpf.as_os_str().to_os_string(),
        bwrap.as_os_str().to_os_string(),
    ];
    args.extend(bwrap_args);
    (PathBuf::from("/bin/sh"), args)
}

fn landlock_helper() -> Result<Option<PathBuf>, SandboxError> {
    #[cfg(target_os = "linux")]
    {
        let Some(value) = std::env::var_os(LANDLOCK_HELPER_ENV) else {
            return Ok(None);
        };
        if value.is_empty() {
            return Ok(None);
        }
        let path = std::fs::canonicalize(PathBuf::from(value)).map_err(|err| {
            SandboxError::Unsupported(format!("bubblewrap Landlock helper 不可用：{err}"))
        })?;
        if !path.is_file() {
            return Err(SandboxError::Unsupported(
                "bubblewrap Landlock helper 不是文件".to_string(),
            ));
        }
        Ok(Some(path))
    }
    #[cfg(not(target_os = "linux"))]
    {
        let _ = LANDLOCK_HELPER_ENV;
        Ok(None)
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

fn build_args(
    request: &SandboxRequest,
    bridge: Option<&Path>,
    seccomp: bool,
    landlock_helper: Option<&Path>,
) -> Vec<OsString> {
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
    if seccomp {
        args.push(OsString::from("--seccomp"));
        args.push(OsString::from("3"));
    }
    if let Some(socket) = bridge {
        let http_proxy = net::http_proxy_url(request);
        let socks_proxy = net::socks_proxy_url(request);
        for key in ["HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"] {
            args.push(OsString::from("--setenv"));
            args.push(OsString::from(key));
            args.push(OsString::from(http_proxy.clone()));
        }
        for key in ["ALL_PROXY", "all_proxy"] {
            args.push(OsString::from("--setenv"));
            args.push(OsString::from(key));
            args.push(OsString::from(socks_proxy.clone()));
        }
        args.push(OsString::from("--dir"));
        args.push(OsString::from("/run/prism"));
        args.push(OsString::from("--ro-bind"));
        args.push(socket.as_os_str().to_os_string());
        args.push(OsString::from(net::EGRESS_SOCKET_GUEST));
    }
    if let Some(helper) = landlock_helper {
        if bridge.is_none() {
            args.push(OsString::from("--dir"));
            args.push(OsString::from("/run/prism"));
        }
        args.push(OsString::from("--ro-bind"));
        args.push(helper.as_os_str().to_os_string());
        args.push(OsString::from("/run/prism/landlock-helper"));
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
    for input in &request.inputs {
        args.push(OsString::from("--ro-bind"));
        args.push(input.source.as_os_str().to_os_string());
        args.push(OsString::from(format!("/workspace/{}", input.target)));
    }
    args.push(OsString::from("--chdir"));
    args.push(OsString::from("/workspace"));
    args.push(OsString::from("--"));
    if landlock_helper.is_some() {
        args.push(OsString::from("/run/prism/landlock-helper"));
        args.push(OsString::from("--landlock-helper"));
        args.push(OsString::from("--"));
    }
    if bridge.is_some() {
        args.push(OsString::from("/bin/sh"));
        args.push(OsString::from("-c"));
        args.push(OsString::from(net::relay_script("socat")));
        args.push(OsString::from("prism-sandbox"));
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

    fn remove_plan_files(plan: &LaunchPlan) {
        for path in &plan.cleanup_paths {
            let _ = std::fs::remove_file(path);
        }
    }

    #[test]
    fn build_args_wraps_command_with_landlock_helper() {
        let helper = Path::new("/usr/local/bin/prism-landlock");
        let args = build_args(&request(), None, false, Some(helper));
        let joined = args
            .iter()
            .map(|arg| arg.to_string_lossy())
            .collect::<Vec<_>>()
            .join(" ");
        assert!(
            joined.contains("--ro-bind /usr/local/bin/prism-landlock /run/prism/landlock-helper"),
            "{joined}"
        );
        assert!(
            joined.contains("-- /run/prism/landlock-helper --landlock-helper -- sh -c echo hi"),
            "{joined}"
        );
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
        #[cfg(all(
            target_os = "linux",
            any(target_arch = "x86_64", target_arch = "aarch64")
        ))]
        {
            assert_eq!(plan.program, PathBuf::from("/bin/sh"));
            assert!(joined.contains("--seccomp 3"), "missing seccomp: {joined}");
            assert_eq!(plan.cleanup_paths.len(), 1);
            assert!(plan.cleanup_paths[0].exists());
        }
        #[cfg(not(all(
            target_os = "linux",
            any(target_arch = "x86_64", target_arch = "aarch64")
        )))]
        assert_eq!(plan.program, PathBuf::from("bwrap"));
        assert!(plan.cleanup.is_empty());
        remove_plan_files(&plan);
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

    #[cfg(all(
        target_os = "linux",
        any(target_arch = "x86_64", target_arch = "aarch64")
    ))]
    #[test]
    fn seccomp_denies_nested_user_namespace() {
        if !Path::new("/usr/bin/python3").exists() {
            return;
        }
        let backend = BubblewrapBackend::new();
        if backend.probe() != Availability::Ready {
            return;
        }
        let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("tmp")
            .join(format!("bwrap-seccomp-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let script = r#"
import errno, os
try:
    os.unshare(os.CLONE_NEWUSER)
except OSError as exc:
    assert exc.errno == errno.EPERM, exc.errno
    print('denied')
else:
    raise SystemExit('unshare unexpectedly allowed')
"#;
        let request = SandboxRequest {
            argv: vec![
                "/usr/bin/python3".to_string(),
                "-c".to_string(),
                script.to_string(),
            ],
            workspace: dir.clone(),
            ..request()
        };
        let execution = crate::execute(&backend, &request, None).unwrap();
        assert_eq!(
            execution.status,
            crate::Status::Succeeded,
            "{:?}",
            execution.stderr
        );
        assert_eq!(execution.stdout, b"denied\n");
        let _ = std::fs::remove_dir_all(dir);
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn mounts_inputs_when_bwrap_is_available() {
        let backend = BubblewrapBackend::new();
        if backend.probe() != Availability::Ready {
            return;
        }
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("tmp")
            .join(format!("bwrap-input-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        let workspace = root.join("workspace");
        std::fs::create_dir_all(&workspace).unwrap();
        let source = root.join("source.csv");
        std::fs::write(&source, "input-ok\n").unwrap();
        let request = SandboxRequest {
            argv: vec![
                "/bin/sh".to_string(),
                "-c".to_string(),
                "cat /workspace/input/input.csv".to_string(),
            ],
            workspace: workspace.clone(),
            inputs: vec![InputMount {
                source: source.clone(),
                target: "input/input.csv".to_string(),
            }],
            ..request()
        };
        let execution = crate::execute(&backend, &request, None).unwrap();
        assert_eq!(execution.status, crate::Status::Succeeded);
        assert_eq!(execution.stdout, b"input-ok\n");
        let _ = std::fs::remove_dir_all(root);
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn relays_allowlisted_traffic_when_bwrap_and_socat_are_available() {
        use std::io::{Read, Write};
        use std::os::unix::net::UnixListener;
        use std::sync::mpsc;
        use std::thread;
        use std::time::{Duration, Instant};

        let backend = BubblewrapBackend::new();
        if backend.probe() != Availability::Ready || !backend.capabilities().network_allowlist {
            return;
        }
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("tmp")
            .join(format!("bwrap-network-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&root);
        let workspace = root.join("workspace");
        std::fs::create_dir_all(&workspace).unwrap();
        let socket = root.join("egress.sock");
        let listener = UnixListener::bind(&socket).unwrap();
        listener.set_nonblocking(true).unwrap();
        let (tx, rx) = mpsc::channel();
        let server = thread::spawn(move || {
            let deadline = Instant::now() + Duration::from_secs(5);
            loop {
                match listener.accept() {
                    Ok((mut stream, _)) => {
                        let _ = stream.set_nonblocking(false);
                        let _ = stream.set_read_timeout(Some(Duration::from_secs(2)));
                        let mut buffer = [0u8; 16];
                        let _ = stream.read(&mut buffer);
                        let _ = stream.write_all(b"pong\n");
                        let _ = stream.flush();
                        let _ = tx.send(());
                        return;
                    }
                    Err(err) if err.kind() == std::io::ErrorKind::WouldBlock => {
                        if Instant::now() >= deadline {
                            return;
                        }
                        thread::sleep(Duration::from_millis(20));
                    }
                    Err(_) => return,
                }
            }
        });
        let mut request = request();
        request.argv = vec![
            "/bin/sh".to_string(),
            "-c".to_string(),
            "for i in 1 2 3 4 5; do printf ping | socat - TCP4:127.0.0.1:3128 && exit 0; sleep 0.1; done; exit 1".to_string(),
        ];
        request.workspace = workspace.clone();
        request.network = NetworkPolicy {
            proxy_socket: Some(socket),
            ..NetworkPolicy::allowlist("egress", "http://proxy:3128")
        };
        let execution = crate::execute(&backend, &request, None).unwrap();
        let received = rx.recv_timeout(Duration::from_secs(3)).is_ok();
        server.join().unwrap();
        assert!(received, "relay did not reach the host socket");
        assert_eq!(execution.status, crate::Status::Succeeded);
        assert_eq!(execution.stdout, b"pong\n");
        let _ = std::fs::remove_dir_all(root);
    }

    #[test]
    fn plan_binds_inputs_read_only() {
        let backend = BubblewrapBackend::with_program("bwrap");
        let mut inputs = request();
        inputs.inputs.push(InputMount {
            source: PathBuf::from("/tmp/input.csv"),
            target: "input/input.csv".to_string(),
        });
        let plan = backend.plan(&inputs).unwrap();
        let joined = plan
            .args
            .iter()
            .map(|arg| arg.to_string_lossy())
            .collect::<Vec<_>>()
            .join(" ");
        assert!(
            joined.contains("--ro-bind /tmp/input.csv /workspace/input/input.csv"),
            "{joined}"
        );
        remove_plan_files(&plan);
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
        request.id = Some("job-1".to_string());
        request.network = NetworkPolicy {
            proxy_socket: Some(socket.clone()),
            proxy_auth: Some("secret".to_string()),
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
        assert!(
            joined.contains("HTTP_PROXY http://job-1:secret@127.0.0.1:3128"),
            "{joined}"
        );
        assert!(joined.contains("socat TCP4-LISTEN:3128"), "{joined}");
        assert!(joined.contains("socat TCP4-LISTEN:1080"), "{joined}");
        assert!(
            joined.contains("ALL_PROXY socks5h://job-1:secret@127.0.0.1:1080"),
            "{joined}"
        );
        assert!(joined.contains("/bin/sh -c"), "{joined}");
        remove_plan_files(&plan);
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
        remove_plan_files(&plan);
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
