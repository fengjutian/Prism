use std::path::{Path, PathBuf};

#[cfg(any(target_os = "linux", test))]
use serde_json::{json, Value};

#[cfg(target_os = "linux")]
use crate::backend::systemd;
use crate::backend::{Availability, Capabilities, LaunchPlan, SandboxBackend};
use crate::error::SandboxError;
#[cfg(any(target_os = "linux", test))]
use crate::spec::NetworkMode;
use crate::spec::SandboxRequest;

/// OCI runtime backend that runs a prepared rootfs without a container daemon.
///
/// The rootfs is resolved by the host (image -> rootfs). This backend never
/// pulls images and never creates rootfs directories; it only generates an
/// OCI bundle and invokes the configured runtime.
#[derive(Debug, Clone)]
pub struct OciBackend {
    runtime: PathBuf,
    rootfs: PathBuf,
    user: Option<String>,
    seccomp: Option<PathBuf>,
}

impl OciBackend {
    pub fn new(
        runtime: impl Into<PathBuf>,
        rootfs: impl Into<PathBuf>,
        user: Option<String>,
        seccomp: Option<PathBuf>,
    ) -> Self {
        Self {
            runtime: runtime.into(),
            rootfs: rootfs.into(),
            user,
            seccomp,
        }
    }
}

#[cfg(any(target_os = "linux", test))]
#[derive(Debug, Clone)]
pub(crate) struct OciNetworkRelay {
    pub(crate) socket: PathBuf,
    pub(crate) socat: &'static str,
}

fn socat_in_rootfs(rootfs: &Path) -> Option<&'static str> {
    ["/usr/bin/socat", "/usr/local/bin/socat", "/bin/socat"]
        .into_iter()
        .find(|path| rootfs.join(path.trim_start_matches('/')).is_file())
}

fn oci_allowlist_supported(rootfs: &Path) -> bool {
    socat_in_rootfs(rootfs).is_some() && rootfs.join("bin/sh").is_file()
}

impl SandboxBackend for OciBackend {
    fn name(&self) -> &'static str {
        "oci"
    }

    fn capabilities(&self) -> Capabilities {
        let limits = limits_supported();
        Capabilities {
            memory_limit: limits,
            cpu_limit: limits,
            pids_limit: limits,
            network_none: true,
            network_allowlist: cfg!(target_os = "linux") && oci_allowlist_supported(&self.rootfs),
            inputs: true,
        }
    }

    fn probe(&self) -> Availability {
        #[cfg(not(target_os = "linux"))]
        {
            let _ = (&self.rootfs, &self.runtime, &self.user, &self.seccomp);
            Availability::Missing("OCI 后端只支持 Linux".to_string())
        }
        #[cfg(target_os = "linux")]
        {
            if let Some(seccomp) = &self.seccomp {
                if !seccomp.is_file() {
                    return Availability::Missing(format!(
                        "OCI seccomp profile 不存在或不是文件：{}",
                        seccomp.display()
                    ));
                }
                if let Err(err) = read_seccomp_profile(seccomp) {
                    return Availability::Missing(err.to_string());
                }
            }
            if !self.rootfs.is_dir() {
                return Availability::Missing(format!(
                    "OCI rootfs 不存在或不是目录：{}",
                    self.rootfs.display()
                ));
            }
            match std::process::Command::new(&self.runtime)
                .arg("--version")
                .output()
            {
                Ok(output) if output.status.success() => {}
                Ok(output) => {
                    return Availability::Missing(format!(
                        "{} --version 执行失败：{}",
                        self.runtime.display(),
                        String::from_utf8_lossy(&output.stderr).trim()
                    ))
                }
                Err(err) => {
                    return Availability::Missing(format!(
                        "找不到 OCI runtime {}：{err}",
                        self.runtime.display()
                    ))
                }
            }
            if !limits_supported() {
                return Availability::Missing(
                    "OCI rootless 需要 systemd-run --scope 才能强制内存/CPU/PID 上限".to_string(),
                );
            }
            Availability::Ready
        }
    }

    fn plan(&self, request: &SandboxRequest) -> Result<LaunchPlan, SandboxError> {
        #[cfg(not(target_os = "linux"))]
        {
            let _ = (
                request,
                &self.rootfs,
                &self.runtime,
                &self.user,
                &self.seccomp,
            );
            Err(SandboxError::Unsupported(
                "OCI 后端只支持 Linux".to_string(),
            ))
        }
        #[cfg(target_os = "linux")]
        {
            if !self.rootfs.is_absolute() {
                return Err(SandboxError::InvalidRequest(format!(
                    "OCI rootfs 必须是绝对路径：{}",
                    self.rootfs.display()
                )));
            }
            let rootfs = std::fs::canonicalize(&self.rootfs).map_err(|err| {
                SandboxError::Unavailable(format!(
                    "OCI rootfs 不可用：{}（{err}）",
                    self.rootfs.display()
                ))
            })?;
            if !rootfs.is_dir() {
                return Err(SandboxError::Unavailable(format!(
                    "OCI rootfs 不是目录：{}",
                    rootfs.display()
                )));
            }
            let relay = match request.network.mode {
                NetworkMode::Allowlist => {
                    let socket = crate::backend::net::validate_proxy_socket(request)?;
                    let socat = socat_in_rootfs(&rootfs).ok_or_else(|| {
                        SandboxError::Unsupported(
                            "OCI 网络白名单需要 rootfs 内安装 socat（/usr/bin/socat、\
                             /usr/local/bin/socat 或 /bin/socat）"
                                .to_string(),
                        )
                    })?;
                    if !rootfs.join("bin/sh").is_file() {
                        return Err(SandboxError::Unsupported(
                            "OCI 网络白名单需要 rootfs 内的 /bin/sh".to_string(),
                        ));
                    }
                    Some(OciNetworkRelay { socket, socat })
                }
                NetworkMode::None => None,
            };

            let host_uid = unsafe { libc::geteuid() };
            let host_gid = unsafe { libc::getegid() };
            let rootless = host_uid != 0;
            let (uid, gid) = if rootless {
                (0, 0)
            } else {
                parse_user(self.user.as_deref().unwrap_or("65534:65534"))?
            };
            // In a rootless environment the runtime cannot create cgroups
            // unless the user has a delegated subtree. Put the whole runtime
            // inside a systemd user scope when limits are requested; the scope
            // enforces the aggregate limits, and the OCI spec must omit
            // linux.resources or runc will try to create its own cgroup.
            let use_systemd = rootless && systemd::limits_requested(&request.limits);
            let runner = if use_systemd {
                Some(systemd::runner().map_err(|reason| {
                    SandboxError::Unsupported(format!(
                        "OCI 后端在 rootless 下需要 systemd-run 才能强制资源上限：{reason}"
                    ))
                })?)
            } else {
                None
            };
            let apply_resources = !rootless;
            let seccomp = match &self.seccomp {
                Some(path) => Some(read_seccomp_profile(path)?),
                None => None,
            };
            let config = config_json(
                request,
                &rootfs,
                rootless,
                host_uid,
                host_gid,
                uid,
                gid,
                apply_resources,
                seccomp.as_ref(),
                relay.as_ref(),
            );
            let bundle = create_bundle(&config)?;
            let state = bundle.join("state");
            let id = container_id(request);
            let cleanup = crate::backend::CommandSpec {
                program: self.runtime.clone(),
                args: vec![
                    "--root".into(),
                    state.as_os_str().to_os_string(),
                    "delete".into(),
                    "--force".into(),
                    id.clone().into(),
                ],
            };
            let runtime_args = vec![
                "--root".into(),
                state.as_os_str().to_os_string(),
                "run".into(),
                "--bundle".into(),
                bundle.as_os_str().to_os_string(),
                id.into(),
            ];
            let (program, args) = match runner {
                Some(runner) => (
                    runner.program.clone(),
                    systemd::wrap(&runner, &request.limits, &self.runtime, runtime_args),
                ),
                None => (self.runtime.clone(), runtime_args),
            };
            Ok(LaunchPlan {
                program,
                args,
                env: Vec::new(),
                cwd: None,
                cleanup: vec![cleanup],
                cleanup_paths: vec![bundle],
            })
        }
    }
}

#[cfg(any(target_os = "linux", test))]
fn parse_user(value: &str) -> Result<(u32, u32), SandboxError> {
    let mut parts = value.split(':');
    let uid = parts.next().unwrap_or("0");
    let gid = parts.next().unwrap_or(uid);
    if parts.next().is_some() {
        return Err(SandboxError::InvalidRequest(format!(
            "OCI user 必须是 uid:gid：{value}"
        )));
    }
    let uid = uid
        .parse()
        .map_err(|_| SandboxError::InvalidRequest(format!("OCI user uid 不是数字：{value}")))?;
    let gid = gid
        .parse()
        .map_err(|_| SandboxError::InvalidRequest(format!("OCI user gid 不是数字：{value}")))?;
    Ok((uid, gid))
}

#[cfg(any(target_os = "linux", test))]
fn container_id(request: &SandboxRequest) -> String {
    let raw = request.id.as_deref().unwrap_or("job");
    let safe: String = raw
        .chars()
        .map(|ch| {
            if ch.is_ascii_alphanumeric() || matches!(ch, '-' | '_' | '.') {
                ch
            } else {
                '_'
            }
        })
        .take(64)
        .collect();
    if safe.is_empty() {
        "prism-sandbox".to_string()
    } else {
        format!("prism-{safe}")
    }
}

#[cfg(any(target_os = "linux", test))]
fn read_seccomp_profile(path: &Path) -> Result<Value, SandboxError> {
    let raw = std::fs::read_to_string(path).map_err(|err| {
        SandboxError::Unavailable(format!(
            "读取 OCI seccomp profile 失败：{}（{err}）",
            path.display()
        ))
    })?;
    let value: Value = serde_json::from_str(&raw).map_err(|err| {
        SandboxError::InvalidRequest(format!(
            "OCI seccomp profile 不是合法 JSON：{}（{err}）",
            path.display()
        ))
    })?;
    if !value.is_object() {
        return Err(SandboxError::InvalidRequest(format!(
            "OCI seccomp profile 必须是 JSON 对象：{}",
            path.display()
        )));
    }
    Ok(value)
}

fn limits_supported() -> bool {
    #[cfg(target_os = "linux")]
    {
        (unsafe { libc::geteuid() }) == 0 || systemd::runner().is_ok()
    }
    #[cfg(not(target_os = "linux"))]
    {
        false
    }
}

#[cfg(target_os = "linux")]
static BUNDLE_SEQ: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);

#[cfg(target_os = "linux")]
fn create_bundle(config: &Value) -> Result<PathBuf, SandboxError> {
    use std::os::unix::fs::PermissionsExt;

    let base = std::env::var_os("PRISM_SANDBOX_TMP")
        .map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir);
    std::fs::create_dir_all(&base)?;
    for _ in 0..32 {
        let seq = BUNDLE_SEQ.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        let dir = base.join(format!("prism-oci-{}-{seq}", std::process::id()));
        match std::fs::create_dir(&dir) {
            Ok(()) => {}
            Err(err) if err.kind() == std::io::ErrorKind::AlreadyExists => continue,
            Err(err) => return Err(err.into()),
        }
        let prepared = (|| -> Result<(), SandboxError> {
            std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700))?;
            std::fs::create_dir(dir.join("state"))?;
            let bytes = serde_json::to_vec_pretty(config).map_err(|err| {
                SandboxError::InvalidRequest(format!("无法序列化 OCI 配置：{err}"))
            })?;
            std::fs::write(dir.join("config.json"), bytes)?;
            Ok(())
        })();
        if let Err(err) = prepared {
            let _ = std::fs::remove_dir_all(&dir);
            return Err(err);
        }
        return Ok(dir);
    }
    Err(SandboxError::Unavailable(
        "无法创建唯一的 OCI bundle 目录".to_string(),
    ))
}

/// Build the OCI runtime spec for one request.
///
/// `rootless` means the caller is non-root and we add a user namespace mapping
/// container uid/gid 0 to the host uid/gid. When the caller is root we keep the
/// host user namespace and use `uid:gid` directly.
#[cfg(any(target_os = "linux", test))]
pub(crate) fn config_json(
    request: &SandboxRequest,
    rootfs: &Path,
    rootless: bool,
    host_uid: u32,
    host_gid: u32,
    uid: u32,
    gid: u32,
    apply_resources: bool,
    seccomp: Option<&Value>,
    relay: Option<&OciNetworkRelay>,
) -> Value {
    let mut mounts = vec![
        json!({
            "destination": "/proc",
            "type": "proc",
            "source": "proc",
            "options": ["nosuid", "noexec", "nodev"]
        }),
        json!({
            "destination": "/dev",
            "type": "tmpfs",
            "source": "tmpfs",
            "options": ["nosuid", "strictatime", "mode=755", "size=65536k"]
        }),
        json!({
            "destination": "/dev/shm",
            "type": "tmpfs",
            "source": "tmpfs",
            "options": ["nosuid", "noexec", "nodev", "mode=1777", "size=65536k"]
        }),
        json!({
            "destination": "/tmp",
            "type": "tmpfs",
            "source": "tmpfs",
            "options": ["rw", "nosuid", "nodev", "size=64m", "mode=1777"]
        }),
    ];
    for device in ["/dev/null", "/dev/zero", "/dev/random", "/dev/urandom"] {
        mounts.push(json!({
            "destination": device,
            "type": "bind",
            "source": device,
            "options": ["rbind", "rw", "rprivate"]
        }));
    }
    mounts.push(json!({
        "destination": "/workspace",
        "type": "bind",
        "source": request.workspace.to_string_lossy(),
        "options": ["rbind", "rw", "rprivate"]
    }));
    for input in &request.inputs {
        mounts.push(json!({
            "destination": format!("/workspace/{}", input.target),
            "type": "bind",
            "source": input.source.to_string_lossy(),
            "options": ["rbind", "ro", "rprivate"]
        }));
    }
    if let Some(relay) = relay {
        mounts.push(json!({
            "destination": "/run/prism",
            "type": "tmpfs",
            "source": "tmpfs",
            "options": ["nosuid", "noexec", "nodev", "mode=755"]
        }));
        mounts.push(json!({
            "destination": crate::backend::net::EGRESS_SOCKET_GUEST,
            "type": "bind",
            "source": relay.socket.to_string_lossy(),
            "options": ["rbind", "ro", "rprivate"]
        }));
    }

    let mut resources = serde_json::Map::new();
    if let Some(memory_mb) = request.limits.memory_mb {
        let bytes = u64::from(memory_mb) * 1024 * 1024;
        resources.insert("memory".to_string(), json!({"limit": bytes, "swap": bytes}));
    }
    if let Some(cpus) = request.limits.cpus {
        let quota = ((f64::from(cpus) * 100_000.0).round() as u64).max(1_000);
        resources.insert(
            "cpu".to_string(),
            json!({"quota": quota, "period": 100_000}),
        );
    }
    if let Some(pids) = request.limits.pids_limit {
        resources.insert("pids".to_string(), json!({"limit": pids}));
    }

    let mut namespaces = Vec::new();
    if rootless {
        namespaces.push(json!({"type": "user"}));
    }
    for kind in ["pid", "network", "ipc", "uts", "mount"] {
        namespaces.push(json!({"type": kind}));
    }

    let mut linux = serde_json::Map::new();
    if apply_resources {
        linux.insert("resources".to_string(), Value::Object(resources));
    }
    linux.insert("namespaces".to_string(), Value::Array(namespaces));
    if let Some(seccomp) = seccomp {
        linux.insert("seccomp".to_string(), seccomp.clone());
    }
    if rootless {
        linux.insert(
            "uidMappings".to_string(),
            json!([{"containerID": 0, "hostID": host_uid, "size": 1}]),
        );
        linux.insert(
            "gidMappings".to_string(),
            json!([{"containerID": 0, "hostID": host_gid, "size": 1}]),
        );
    }
    linux.insert(
        "maskedPaths".to_string(),
        json!([
            "/proc/acpi",
            "/proc/asound",
            "/proc/kcore",
            "/proc/keys",
            "/proc/latency_stats",
            "/proc/timer_list",
            "/proc/timer_stats",
            "/proc/sched_debug",
            "/sys/firmware",
            "/proc/scsi"
        ]),
    );
    linux.insert(
        "readonlyPaths".to_string(),
        json!([
            "/proc/bus",
            "/proc/fs",
            "/proc/irq",
            "/proc/sys",
            "/proc/sysrq-trigger"
        ]),
    );

    let process_args = match relay {
        Some(relay) => {
            let mut args = vec![
                "/bin/sh".to_string(),
                "-c".to_string(),
                crate::backend::net::relay_script(relay.socat),
                "prism-sandbox".to_string(),
            ];
            args.extend(request.argv.iter().cloned());
            args
        }
        None => request.argv.clone(),
    };
    let mut env = vec![
        "PATH=/usr/local/bin:/usr/bin:/bin".to_string(),
        "HOME=/tmp".to_string(),
        "PYTHONDONTWRITEBYTECODE=1".to_string(),
        "LANG=C.UTF-8".to_string(),
    ];
    if relay.is_some() {
        let http_proxy = crate::backend::net::http_proxy_url(request);
        let socks_proxy = crate::backend::net::socks_proxy_url(request);
        for key in ["HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"] {
            env.push(format!("{key}={http_proxy}"));
        }
        for key in ["ALL_PROXY", "all_proxy"] {
            env.push(format!("{key}={socks_proxy}"));
        }
    }
    json!({
        "ociVersion": "1.0.2",
        "process": {
            "terminal": false,
            "user": {"uid": uid, "gid": gid},
            "args": process_args,
            "env": env,
            "cwd": "/workspace",
            "capabilities": {
                "bounding": [],
                "effective": [],
                "inheritable": [],
                "permitted": [],
                "ambient": []
            },
            "rlimits": [
                {"type": "RLIMIT_NOFILE", "hard": 1024, "soft": 1024},
                {"type": "RLIMIT_CORE", "hard": 0, "soft": 0}
            ],
            "noNewPrivileges": true
        },
        "root": {"path": rootfs.to_string_lossy(), "readonly": true},
        "hostname": "prism-sandbox",
        "mounts": mounts,
        "linux": Value::Object(linux)
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::spec::{Limits, NetworkPolicy};

    fn request() -> SandboxRequest {
        SandboxRequest {
            id: Some("job-1".to_string()),
            argv: vec![
                "python".to_string(),
                "-c".to_string(),
                "print(1)".to_string(),
            ],
            workspace: std::env::temp_dir(),
            inputs: Vec::new(),
            limits: Limits {
                timeout_secs: 30,
                memory_mb: Some(512),
                cpus: Some(1.5),
                pids_limit: Some(128),
                max_output_bytes: 1024,
            },
            network: NetworkPolicy::none(),
        }
    }

    #[test]
    fn config_carries_isolation_and_resources() {
        let config = config_json(
            &request(),
            Path::new("/var/lib/prism/rootfs"),
            false,
            0,
            0,
            65534,
            65534,
            true,
            None,
            None,
        );
        assert_eq!(config["ociVersion"], "1.0.2");
        assert_eq!(config["process"]["cwd"], "/workspace");
        assert_eq!(config["process"]["user"]["uid"], 65534);
        assert_eq!(config["process"]["noNewPrivileges"], true);
        assert_eq!(config["root"]["readonly"], true);
        assert_eq!(config["linux"]["resources"]["memory"]["limit"], 536870912);
        assert_eq!(config["linux"]["resources"]["cpu"]["quota"], 150000);
        assert_eq!(config["linux"]["resources"]["pids"]["limit"], 128);
        let types: Vec<&str> = config["linux"]["namespaces"]
            .as_array()
            .unwrap()
            .iter()
            .map(|entry| entry["type"].as_str().unwrap())
            .collect();
        assert!(types.contains(&"network"));
        assert!(!types.contains(&"user"));
        let mounts = config["mounts"].as_array().unwrap();
        assert!(mounts
            .iter()
            .any(|mount| mount["destination"] == "/workspace" && mount["type"] == "bind"));
        assert!(mounts
            .iter()
            .any(|mount| { mount["destination"] == "/dev/null" && mount["type"] == "bind" }));
    }

    #[test]
    fn config_embeds_a_seccomp_profile() {
        let profile = json!({
            "defaultAction": "SCMP_ACT_ERRNO",
            "syscalls": [{"names": ["read"], "action": "SCMP_ACT_ALLOW"}]
        });
        let config = config_json(
            &request(),
            Path::new("/rootfs"),
            false,
            0,
            0,
            0,
            0,
            true,
            Some(&profile),
            None,
        );
        assert_eq!(
            config["linux"]["seccomp"]["defaultAction"],
            "SCMP_ACT_ERRNO"
        );
    }

    #[test]
    fn reads_and_validates_seccomp_profile() {
        let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("tmp")
            .join(format!("oci-seccomp-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("seccomp.json");
        std::fs::write(&path, r#"{"defaultAction":"SCMP_ACT_ERRNO"}"#).unwrap();
        let value = read_seccomp_profile(&path).unwrap();
        assert_eq!(value["defaultAction"], "SCMP_ACT_ERRNO");

        std::fs::write(&path, "not json").unwrap();
        assert!(read_seccomp_profile(&path).is_err());
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn rootless_config_adds_user_namespace_mapping() {
        let config = config_json(
            &request(),
            Path::new("/var/lib/prism/rootfs"),
            true,
            1000,
            1000,
            0,
            0,
            false,
            None,
            None,
        );
        assert!(config["linux"].get("resources").is_none());
        let types: Vec<&str> = config["linux"]["namespaces"]
            .as_array()
            .unwrap()
            .iter()
            .map(|entry| entry["type"].as_str().unwrap())
            .collect();
        assert!(types.contains(&"user"));
        assert_eq!(
            config["linux"]["uidMappings"][0],
            json!({"containerID": 0, "hostID": 1000, "size": 1})
        );
        assert_eq!(
            config["linux"]["gidMappings"][0],
            json!({"containerID": 0, "hostID": 1000, "size": 1})
        );
    }

    #[test]
    fn config_mounts_inputs_read_only() {
        let mut request = request();
        request.inputs.push(crate::spec::InputMount {
            source: PathBuf::from("/tmp/input.csv"),
            target: "input/input.csv".to_string(),
        });
        let config = config_json(
            &request,
            Path::new("/rootfs"),
            false,
            0,
            0,
            0,
            0,
            true,
            None,
            None,
        );
        let mounts = config["mounts"].as_array().unwrap();
        let input = mounts
            .iter()
            .find(|mount| mount["destination"] == "/workspace/input/input.csv")
            .expect("input mount");
        assert_eq!(input["source"], "/tmp/input.csv");
        assert_eq!(input["options"], json!(["rbind", "ro", "rprivate"]));
    }

    #[test]
    fn config_routes_allowlist_through_host_socket() {
        let mut request = request();
        request.network = NetworkPolicy {
            mode: NetworkMode::Allowlist,
            proxy_socket: Some(PathBuf::from("/run/prism/egress.sock")),
            proxy_auth: Some("secret".to_string()),
            ..NetworkPolicy::default()
        };
        let relay = OciNetworkRelay {
            socket: PathBuf::from("/run/prism/egress.sock"),
            socat: "/usr/bin/socat",
        };
        let config = config_json(
            &request,
            Path::new("/rootfs"),
            false,
            0,
            0,
            0,
            0,
            true,
            None,
            Some(&relay),
        );
        assert_eq!(config["process"]["args"][0], "/bin/sh");
        let script = config["process"]["args"][2].as_str().unwrap();
        assert!(script.contains("socat TCP4-LISTEN:3128"));
        assert!(script.contains("socat TCP4-LISTEN:1080"));
        let env = config["process"]["env"].as_array().unwrap();
        assert!(env
            .iter()
            .any(|value| value == "HTTP_PROXY=http://job-1:secret@127.0.0.1:3128"));
        assert!(env
            .iter()
            .any(|value| value == "ALL_PROXY=socks5h://job-1:secret@127.0.0.1:1080"));
        let mounts = config["mounts"].as_array().unwrap();
        assert!(mounts
            .iter()
            .any(|mount| mount["destination"] == "/run/prism" && mount["type"] == "tmpfs"));
        assert!(mounts.iter().any(|mount| {
            mount["destination"] == "/run/prism/egress.sock"
                && mount["type"] == "bind"
                && mount["source"] == "/run/prism/egress.sock"
        }));
    }

    #[test]
    fn parse_user_accepts_uid_and_uid_gid() {
        assert_eq!(parse_user("1000").unwrap(), (1000, 1000));
        assert_eq!(parse_user("65534:65534").unwrap(), (65534, 65534));
        assert!(parse_user("1000:2000:3000").is_err());
        assert!(parse_user("x:y").is_err());
    }

    #[test]
    fn container_id_is_sanitized() {
        let mut request = request();
        request.id = Some("a b/c".to_string());
        assert_eq!(container_id(&request), "prism-a_b_c");
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn plan_creates_a_bundle_and_cleans_it_up() {
        let rootfs = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("tmp")
            .join(format!("oci-rootfs-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&rootfs);
        std::fs::create_dir_all(&rootfs).unwrap();
        let backend = OciBackend::new(
            "runc",
            rootfs.clone(),
            Some("65534:65534".to_string()),
            None,
        );
        let mut request = request();
        // Keep this test independent of systemd-run: no cgroup limits requested.
        request.limits.memory_mb = None;
        request.limits.cpus = None;
        request.limits.pids_limit = None;
        let plan = backend.plan(&request).unwrap();
        let joined = plan
            .args
            .iter()
            .map(|arg| arg.to_string_lossy())
            .collect::<Vec<_>>()
            .join(" ");
        assert!(joined.contains("run --bundle"), "{joined}");
        assert_eq!(plan.cleanup_paths.len(), 1);
        let bundle = &plan.cleanup_paths[0];
        assert!(bundle.join("config.json").is_file());
        assert!(bundle.join("state").is_dir());
        let value: Value =
            serde_json::from_str(&std::fs::read_to_string(bundle.join("config.json")).unwrap())
                .unwrap();
        assert_eq!(value["process"]["cwd"], "/workspace");
        assert_eq!(plan.cleanup.len(), 1);
        std::fs::remove_dir_all(bundle).unwrap();
        assert!(!bundle.exists());
        let _ = std::fs::remove_dir_all(rootfs);
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn plan_routes_allowlist_through_rootfs_socat() {
        let base = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("tmp")
            .join(format!("oci-allow-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&base);
        let rootfs = base.join("rootfs");
        std::fs::create_dir_all(rootfs.join("usr/bin")).unwrap();
        std::fs::create_dir_all(rootfs.join("bin")).unwrap();
        std::fs::write(rootfs.join("usr/bin/socat"), b"").unwrap();
        std::fs::write(rootfs.join("bin/sh"), b"").unwrap();
        let socket_dir = base.join("socket");
        std::fs::create_dir_all(&socket_dir).unwrap();
        let socket = socket_dir.join("egress.sock");
        let _listener = std::os::unix::net::UnixListener::bind(&socket).unwrap();

        let backend = OciBackend::new("runc", rootfs.clone(), None, None);
        let mut request = request();
        request.limits.memory_mb = None;
        request.limits.cpus = None;
        request.limits.pids_limit = None;
        request.network = NetworkPolicy {
            mode: NetworkMode::Allowlist,
            proxy_socket: Some(socket),
            ..NetworkPolicy::default()
        };
        let plan = backend.plan(&request).unwrap();
        let bundle = &plan.cleanup_paths[0];
        let value: Value =
            serde_json::from_str(&std::fs::read_to_string(bundle.join("config.json")).unwrap())
                .unwrap();
        assert_eq!(value["process"]["args"][0], "/bin/sh");
        let env = value["process"]["env"].as_array().unwrap();
        assert!(env
            .iter()
            .any(|item| item == "HTTP_PROXY=http://127.0.0.1:3128"));
        assert!(env
            .iter()
            .any(|item| item == "ALL_PROXY=socks5h://127.0.0.1:1080"));
        let mounts = value["mounts"].as_array().unwrap();
        assert!(mounts
            .iter()
            .any(|mount| mount["destination"] == "/run/prism/egress.sock"));
        std::fs::remove_dir_all(bundle).unwrap();
        let _ = std::fs::remove_dir_all(base);
    }
}
