//! 沙箱后端抽象。
//!
//! 隔离机制会变：今天是 Docker 容器，明天可能是 gVisor 或 Firecracker。
//! 业务侧不该关心这些——**执行器只负责「按后端的要求拼参数」，隔离本身由后端提供**。
//!
//! 这里区分两类后端，因为它们**根本不是一个执行模型**：
//!
//! | 类别 | 后端 | 执行模型 |
//! |---|---|---|
//! | 容器 | `docker` / `gvisor` | 拼一段 `docker run` 参数，交给 `docker.rs` 的执行流程 |
//! | 微虚拟机 | `firecracker` | 拉起 VMM、等 guest 起来、走 vsock 对话（`firecracker.rs`） |
//!
//! 容器后端由 [`SandboxBackend`] 这个**很窄的 trait** 描述：只拼参数，不执行。
//! 超时、杀容器、产物收集、日志流都在 `docker.rs` 里统一实现，
//! 所以加一个容器运行时（比如 runsc）不需要重测执行流程。
//!
//! **不要**把容器 trait 硬撑到微虚拟机上。Firecracker 没有 `docker run` 参数可拼：
//! 它要引导内核、管理 guest 生命周期、走 vsock 传命令与产物、以及「杀掉整个 VM」
//! 才算收尾。硬塞进同一个 trait 只会让每个容器后端都被迫实现一堆用不到的钩子，
//! 或者让 trait 退化成「能执行任意东西」。所以 [`Backend`] 用枚举分派，
//! 微虚拟机走自己的驱动，但**对 `main.rs` 暴露同一张脸**（名字、预检、可用性）。

use std::collections::HashMap;
use std::path::PathBuf;

use prism_sandbox::{Availability as LightAvailability, SandboxBackend as LightSandboxBackend};

use crate::protocol::{Job, SandboxSpec};

/// 一个**容器**沙箱后端。
pub trait SandboxBackend {
    /// 后端名，写进审计与错误信息里。
    fn name(&self) -> &'static str;

    /// 拼出这个后端需要的 docker run 参数（不含 image 与命令）。
    fn build_args(&self, job: &Job, name: &str) -> Vec<String>;

    /// 完整的 docker run 参数：隔离参数 + image + 命令。
    ///
    /// 默认实现对所有容器后端都适用；后端若要改写参数顺序，覆盖这个方法即可。
    fn build_run_args(&self, job: &Job, name: &str) -> Vec<String> {
        let mut args = self.build_args(job, name);
        args.push("-w".to_string());
        args.push("/workspace".to_string());
        args.push(job.image.clone());
        args.extend(job.argv.iter().cloned());
        args
    }

    /// 这个后端当前是否可用。不可用时 `run` 会返回 rejected 结果。
    fn available(&self) -> bool;

    /// 执行前的额外检查。返回 `Err(reason)` 表示这个后端在当前环境跑不了。
    ///
    /// 默认不检查——Docker 不可用时 `docker run` 自己会返回 125，
    /// 由 `classify` 映射成 `executor_unavailable`，那才是准确的错误语义。
    /// 只有「错误发生在 docker 之外」的后端才需要预检（比如 gVisor 的 runsc 没装）。
    fn preflight(&self) -> Result<(), String> {
        Ok(())
    }
}

/// Docker 后端：默认后端，隔离靠 Docker 本身。
pub struct DockerBackend;

/// gVisor 后端：runsc 是替代 runc 的运行时，参数上只多一个 `--runtime=runsc`。
pub struct GvisorBackend;

/// Firecracker 后端：microVM，执行模型与容器不同，见 `firecracker.rs`。
///
/// 它**不实现** [`SandboxBackend`]：那个 trait 的方法返回值是 docker 参数，
/// 而 microVM 一个参数都用不上。给它一个空实现只会误导后续维护者。
pub struct FirecrackerBackend;

/// 选中的后端。
pub enum Backend {
    /// 容器运行时（docker / gvisor），执行走 `docker.rs`。
    Container(Box<dyn SandboxBackend>),
    /// 微虚拟机，执行走 `firecracker.rs`。
    MicroVm(FirecrackerBackend),
    /// 独立沙箱包的轻量后端（当前为 bubblewrap），执行走 `light.rs`。
    Light(Box<dyn LightSandboxBackend>),
}

impl Backend {
    /// 后端名，写进审计与错误信息里。
    pub fn name(&self) -> &'static str {
        match self {
            Backend::Container(backend) => backend.name(),
            Backend::MicroVm(_) => FirecrackerBackend.name(),
            Backend::Light(backend) => backend.name(),
        }
    }

    /// 当前环境能不能跑这个后端（供 `--check` 用）。
    ///
    /// 容器后端查 `docker version`；微虚拟机查二进制 + `/dev/kvm` + guest 镜像，
    /// 因为 microVM 缺任何一样都起不来，而它没有「让 docker 自己报错」这条退路。
    pub fn ready(&self) -> bool {
        match self {
            Backend::Container(backend) => backend.available(),
            Backend::MicroVm(_) => crate::firecracker::preflight().is_ok(),
            Backend::Light(backend) => matches!(backend.probe(), LightAvailability::Ready),
        }
    }

    /// 执行前的额外检查；错误信息要能直接给运维看。
    pub fn preflight(&self) -> Result<(), String> {
        match self {
            Backend::Container(backend) => backend.preflight(),
            Backend::MicroVm(_) => crate::firecracker::preflight(),
            Backend::Light(backend) => match backend.probe() {
                LightAvailability::Ready => Ok(()),
                LightAvailability::Missing(reason) => Err(reason),
            },
        }
    }

    /// 容器后端才有的「拼 docker 参数」能力。
    ///
    /// 微虚拟机与轻量后端返回 `None`，
    /// 不要用 `Option` 兜底成「随手当 docker 跑」。
    pub fn container(&self) -> Option<&dyn SandboxBackend> {
        match self {
            Backend::Container(backend) => Some(backend.as_ref()),
            Backend::MicroVm(_) | Backend::Light(_) => None,
        }
    }

    /// 独立沙箱包的轻量后端。
    pub fn light(&self) -> Option<&dyn LightSandboxBackend> {
        match self {
            Backend::Light(backend) => Some(backend.as_ref()),
            Backend::Container(_) | Backend::MicroVm(_) => None,
        }
    }

    /// 这个后端是不是容器运行时。
    #[cfg(test)]
    pub fn is_container(&self) -> bool {
        matches!(self, Backend::Container(_))
    }
}

impl FirecrackerBackend {
    pub fn name(&self) -> &'static str {
        "firecracker"
    }
}

/// 按请求里的 `sandbox.backend` 选后端。
///
/// 未知后端返回 `None`——协议层已经拦掉了，这里是第二道防线，
/// 避免「拼参数时才发现后端不认识」。
pub fn backend_for(spec: &SandboxSpec) -> Option<Backend> {
    match spec.backend.as_str() {
        "docker" => Some(Backend::Container(Box::new(DockerBackend))),
        "gvisor" => Some(Backend::Container(Box::new(GvisorBackend))),
        "firecracker" => Some(Backend::MicroVm(FirecrackerBackend)),
        "bwrap" => Some(Backend::Light(Box::new(
            prism_sandbox::BubblewrapBackend::new(),
        ))),
        _ => None,
    }
}

impl SandboxBackend for DockerBackend {
    fn name(&self) -> &'static str {
        "docker"
    }

    fn build_args(&self, job: &Job, name: &str) -> Vec<String> {
        crate::docker::build_isolation_args(job, name)
    }

    fn available(&self) -> bool {
        crate::docker::docker_available()
    }
}

impl SandboxBackend for GvisorBackend {
    fn name(&self) -> &'static str {
        "gvisor"
    }

    fn build_args(&self, job: &Job, name: &str) -> Vec<String> {
        let mut args = crate::docker::build_isolation_args(job, name);
        // --runtime 必须在 image 之前，docker 才会把它当成运行时选择而不是镜像名。
        args.insert(1, "--runtime=runsc".to_string());
        args
    }

    fn available(&self) -> bool {
        crate::docker::docker_available()
    }

    fn preflight(&self) -> Result<(), String> {
        // runsc 没注册时，docker 会报「unknown runtime」——那是个不好懂的错。
        // 这里提前查一次 runsc 是否在 runtime 列表里，给出能看懂的提示。
        if crate::docker::runtime_available("runsc") {
            Ok(())
        } else {
            Err("gVisor 运行时 runsc 未注册（docker runtimes 里没有 runsc）".to_string())
        }
    }
}

/// 后端可用性检查的结果，用于 `--check` 健康检查输出。
pub fn check_backend(spec: &SandboxSpec) -> Option<(String, bool)> {
    let backend = backend_for(spec)?;
    Some((backend.name().to_string(), backend.ready()))
}

const OCI_RUNTIME_ENV: &str = "EXECUTOR_OCI_RUNTIME";
const OCI_MANIFEST_ENV: &str = "EXECUTOR_OCI_ROOTFS_MANIFEST";
const OCI_SECCOMP_ENV: &str = "EXECUTOR_OCI_SECCOMP";
pub(crate) const EGRESS_SOCKET_ENV: &str = "EXECUTOR_EGRESS_SOCKET";
pub(crate) const EGRESS_TOKEN_ENV: &str = "EXECUTOR_EGRESS_TOKEN";

/// Build the OCI backend for one job by resolving `job.image` against the
/// host-prepared rootfs manifest. The model cannot provide a rootfs path.
pub fn oci_backend_for_job(job: &Job) -> Result<Backend, String> {
    let runtime = oci_runtime();
    let rootfs = oci_rootfs_for_image(&job.image)?;
    let seccomp = oci_seccomp_profile();
    Ok(Backend::Light(Box::new(prism_sandbox::OciBackend::new(
        runtime,
        rootfs,
        Some(job.user.clone()),
        seccomp,
    ))))
}

/// Resolve the explicit `auto` policy for one job.
///
/// Order: OCI when the image has a host-prepared rootfs; then bwrap when the
/// job has no inputs and bwrap (plus allowlist prerequisites) is usable; then
/// Docker. Explicit backends never fall back through this function.
pub fn auto_backend_for_job(job: &Job) -> Result<Backend, String> {
    let manifest_configured = std::env::var(OCI_MANIFEST_ENV)
        .map(|value| !value.trim().is_empty())
        .unwrap_or(false);
    if manifest_configured {
        let manifest =
            oci_manifest().map_err(|reason| format!("auto 无法解析 OCI rootfs 清单：{reason}"))?;
        if manifest.contains_key(&job.image) {
            return oci_backend_for_job(job);
        }
    }
    let bwrap = prism_sandbox::BubblewrapBackend::new();
    let bwrap_ready = matches!(bwrap.probe(), LightAvailability::Ready);
    let network_ready = job.network.mode != "allowlist"
        || (std::env::var_os(EGRESS_SOCKET_ENV).is_some_and(|value| !value.is_empty())
            && bwrap.capabilities().network_allowlist);
    if bwrap_ready && network_ready {
        return Ok(Backend::Light(Box::new(bwrap)));
    }
    Ok(Backend::Container(Box::new(DockerBackend)))
}

/// Whether at least one configured OCI toolchain can be used on this host.
pub fn oci_available() -> bool {
    let Ok(manifest) = oci_manifest() else {
        return false;
    };
    let Some(rootfs) = manifest.values().next() else {
        return false;
    };
    matches!(
        prism_sandbox::OciBackend::new(oci_runtime(), rootfs.clone(), None, oci_seccomp_profile(),)
            .probe(),
        LightAvailability::Ready
    )
}

fn oci_runtime() -> String {
    std::env::var(OCI_RUNTIME_ENV)
        .ok()
        .filter(|value| !value.trim().is_empty())
        .unwrap_or_else(|| "crun".to_string())
}

fn oci_seccomp_profile() -> Option<PathBuf> {
    if let Some(raw) = std::env::var_os(OCI_SECCOMP_ENV) {
        return match raw.to_string_lossy().trim().to_ascii_lowercase().as_str() {
            "none" | "off" | "0" => None,
            "" => detect_oci_seccomp(),
            _ => Some(PathBuf::from(raw)),
        };
    }
    detect_oci_seccomp()
}

fn detect_oci_seccomp() -> Option<PathBuf> {
    [
        "/usr/share/containers/seccomp.json",
        "/usr/share/containers/common/seccomp.json",
    ]
    .into_iter()
    .map(PathBuf::from)
    .find(|path| path.is_file())
}

fn oci_rootfs_for_image(image: &str) -> Result<PathBuf, String> {
    let manifest = oci_manifest()?;
    manifest.get(image).cloned().ok_or_else(|| {
        format!("OCI 后端没有为镜像 {image} 准备 rootfs（请在 {OCI_MANIFEST_ENV} 中登记）")
    })
}

fn oci_manifest() -> Result<HashMap<String, PathBuf>, String> {
    let path = std::env::var(OCI_MANIFEST_ENV)
        .ok()
        .filter(|value| !value.trim().is_empty())
        .ok_or_else(|| format!("未配置 {OCI_MANIFEST_ENV}，OCI 后端不可用"))?;
    let raw = std::fs::read_to_string(&path)
        .map_err(|err| format!("读取 OCI rootfs 清单 {path} 失败：{err}"))?;
    parse_oci_manifest(&raw, &path)
}

fn parse_oci_manifest(raw: &str, source: &str) -> Result<HashMap<String, PathBuf>, String> {
    let value: serde_json::Value = serde_json::from_str(raw)
        .map_err(|err| format!("OCI rootfs 清单 {source} 不是合法 JSON：{err}"))?;
    let object = value
        .as_object()
        .ok_or_else(|| format!("OCI rootfs 清单 {source} 必须是 镜像 -> rootfs 的对象"))?;
    let mut manifest = HashMap::with_capacity(object.len());
    for (image, rootfs) in object {
        let rootfs = rootfs
            .as_str()
            .ok_or_else(|| format!("OCI rootfs 清单中 {image} 的路径不是字符串"))?;
        let rootfs = PathBuf::from(rootfs);
        if !rootfs.is_absolute() || !rootfs.is_dir() {
            return Err(format!(
                "OCI rootfs 清单中 {image} 的路径不是存在的绝对目录：{}",
                rootfs.display()
            ));
        }
        manifest.insert(image.clone(), rootfs);
    }
    if manifest.is_empty() {
        return Err("OCI rootfs 清单为空".to_string());
    }
    Ok(manifest)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::protocol::NetworkPolicy;
    use std::path::PathBuf;
    use std::sync::Mutex;
    use std::time::Duration;

    static OCI_ENV_LOCK: Mutex<()> = Mutex::new(());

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
            sandbox: SandboxSpec::default(),
        }
    }

    #[test]
    fn backend_selection_follows_request() {
        let docker = backend_for(&SandboxSpec {
            backend: "docker".to_string(),
        })
        .expect("docker backend");
        assert_eq!(docker.name(), "docker");
        assert!(docker.is_container());

        let gvisor = backend_for(&SandboxSpec {
            backend: "gvisor".to_string(),
        })
        .expect("gvisor backend");
        assert_eq!(gvisor.name(), "gvisor");
        assert!(gvisor.is_container());

        let firecracker = backend_for(&SandboxSpec {
            backend: "firecracker".to_string(),
        })
        .expect("firecracker backend");
        assert_eq!(firecracker.name(), "firecracker");
        // 微虚拟机不是容器后端：不能拿到 docker 参数
        assert!(!firecracker.is_container());
        assert!(firecracker.container().is_none());

        let bwrap = backend_for(&SandboxSpec {
            backend: "bwrap".to_string(),
        })
        .expect("bwrap backend");
        assert_eq!(bwrap.name(), "bwrap");
        assert!(!bwrap.is_container());
        assert!(bwrap.container().is_none());
        assert!(bwrap.light().is_some());

        assert!(backend_for(&SandboxSpec {
            backend: "podman".to_string()
        })
        .is_none());
    }

    #[test]
    fn gvisor_adds_runtime_flag_before_image() {
        let gvisor = GvisorBackend;
        let args = gvisor.build_run_args(&job(), "agent-exec-test");
        let joined = args.join(" ");
        assert!(
            joined.contains("--runtime=runsc"),
            "missing runtime: {joined}"
        );
        // 运行时参数必须排在 image 之前
        let runtime = args.iter().position(|a| a == "--runtime=runsc").unwrap();
        let image = args
            .iter()
            .position(|a| a == "python:3.12-slim")
            .expect("missing image");
        assert!(runtime < image, "runtime must precede image: {joined}");
    }

    #[test]
    fn gvisor_keeps_docker_isolation_flags() {
        let gvisor = GvisorBackend;
        let joined = gvisor.build_run_args(&job(), "agent-exec-test").join(" ");
        for flag in [
            "--network none",
            "--read-only",
            "--cap-drop ALL",
            "--security-opt no-new-privileges",
            "--pids-limit 128",
            "--memory 512m",
        ] {
            assert!(joined.contains(flag), "missing {flag}: {joined}");
        }
    }

    #[test]
    fn docker_backend_has_no_runtime_flag() {
        let docker = DockerBackend;
        let joined = docker.build_run_args(&job(), "agent-exec-test").join(" ");
        assert!(
            !joined.contains("--runtime"),
            "unexpected runtime: {joined}"
        );
    }

    #[test]
    fn container_backends_expose_docker_args_microvm_does_not() {
        let spec = SandboxSpec {
            backend: "firecracker".to_string(),
        };
        let backend = backend_for(&spec).unwrap();
        assert!(backend.container().is_none());

        let spec = SandboxSpec {
            backend: "docker".to_string(),
        };
        let backend = backend_for(&spec).unwrap();
        let args = backend
            .container()
            .expect("docker exposes container args")
            .build_run_args(&job(), "agent-exec-test");
        assert!(args.contains(&"python:3.12-slim".to_string()));
    }

    #[test]
    fn auto_picks_oci_when_image_rootfs_is_configured() {
        let _guard = OCI_ENV_LOCK.lock().unwrap();
        let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("tmp")
            .join(format!("auto-oci-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let rootfs = dir.join("rootfs");
        std::fs::create_dir_all(&rootfs).unwrap();
        let manifest = dir.join("manifest.json");
        std::fs::write(
            &manifest,
            serde_json::json!({"python:3.12-slim": rootfs.to_string_lossy()}).to_string(),
        )
        .unwrap();
        let previous = std::env::var_os(OCI_MANIFEST_ENV);
        std::env::set_var(OCI_MANIFEST_ENV, &manifest);
        let backend = auto_backend_for_job(&job()).unwrap();
        match previous {
            Some(value) => std::env::set_var(OCI_MANIFEST_ENV, value),
            None => std::env::remove_var(OCI_MANIFEST_ENV),
        }
        assert_eq!(backend.name(), "oci");
        let _ = std::fs::remove_dir_all(dir);
    }

    #[test]
    fn auto_falls_back_to_docker_when_allowlist_socket_is_missing() {
        let _guard = OCI_ENV_LOCK.lock().unwrap();
        let previous_manifest = std::env::var_os(OCI_MANIFEST_ENV);
        let previous_socket = std::env::var_os(EGRESS_SOCKET_ENV);
        std::env::remove_var(OCI_MANIFEST_ENV);
        std::env::remove_var(EGRESS_SOCKET_ENV);
        let mut job = job();
        job.network = NetworkPolicy {
            mode: "allowlist".to_string(),
            allowlist: Vec::new(),
            proxy: None,
        };
        let backend = auto_backend_for_job(&job).unwrap();
        match previous_manifest {
            Some(value) => std::env::set_var(OCI_MANIFEST_ENV, value),
            None => std::env::remove_var(OCI_MANIFEST_ENV),
        }
        match previous_socket {
            Some(value) => std::env::set_var(EGRESS_SOCKET_ENV, value),
            None => std::env::remove_var(EGRESS_SOCKET_ENV),
        }
        // allowlist 没有宿主 socket 时，bwrap 无法保证网络隔离，落回 Docker。
        assert_eq!(backend.name(), "docker");
    }

    #[test]
    fn auto_reports_an_invalid_oci_manifest() {
        let _guard = OCI_ENV_LOCK.lock().unwrap();
        let previous = std::env::var_os(OCI_MANIFEST_ENV);
        std::env::set_var(
            OCI_MANIFEST_ENV,
            PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .join("target")
                .join("tmp")
                .join("no-such-manifest.json"),
        );
        let result = auto_backend_for_job(&job());
        match previous {
            Some(value) => std::env::set_var(OCI_MANIFEST_ENV, value),
            None => std::env::remove_var(OCI_MANIFEST_ENV),
        }
        assert!(result.is_err());
    }

    #[test]
    fn parses_and_validates_oci_manifest() {
        let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("tmp")
            .join(format!("oci-manifest-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let rootfs = dir.join("rootfs");
        std::fs::create_dir_all(&rootfs).unwrap();
        let raw = serde_json::json!({"python:3.12-slim": rootfs.to_string_lossy()}).to_string();
        let manifest = parse_oci_manifest(&raw, "test").unwrap();
        assert_eq!(manifest.get("python:3.12-slim"), Some(&rootfs));

        assert!(parse_oci_manifest("{", "test").is_err());
        assert!(parse_oci_manifest("[]", "test").is_err());
        assert!(parse_oci_manifest(r#"{"x": "/no/such/rootfs"}"#, "test").is_err());
        assert!(parse_oci_manifest("{}", "test").is_err());
        let _ = std::fs::remove_dir_all(dir);
    }
}
