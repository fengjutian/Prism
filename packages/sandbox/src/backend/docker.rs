use std::ffi::OsString;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

use crate::backend::{Availability, Capabilities, CommandSpec, LaunchPlan, SandboxBackend};
use crate::error::SandboxError;
use crate::spec::{NetworkMode, SandboxRequest};

/// Environment variable that overrides the Docker executable.
pub const DOCKER_ENV: &str = "PRISM_SANDBOX_DOCKER";
static NAME_SEQ: AtomicU64 = AtomicU64::new(0);

/// Docker / Podman container backend.
#[derive(Debug, Clone)]
pub struct DockerBackend {
    program: PathBuf,
    image: String,
    user: Option<String>,
    runtime: Option<String>,
}

impl DockerBackend {
    pub fn new(image: impl Into<String>) -> Self {
        Self {
            program: program_from_env(DOCKER_ENV, "docker"),
            image: image.into(),
            user: None,
            runtime: None,
        }
    }

    pub fn with_program(mut self, program: impl Into<PathBuf>) -> Self {
        self.program = program.into();
        self
    }

    pub fn with_user(mut self, user: Option<String>) -> Self {
        self.user = user;
        self
    }

    pub fn with_runtime(mut self, runtime: Option<String>) -> Self {
        self.runtime = runtime;
        self
    }
}

impl SandboxBackend for DockerBackend {
    fn name(&self) -> &'static str {
        "docker"
    }

    fn capabilities(&self) -> Capabilities {
        Capabilities {
            memory_limit: true,
            cpu_limit: true,
            pids_limit: true,
            network_none: true,
            network_allowlist: true,
            inputs: true,
        }
    }

    fn probe(&self) -> Availability {
        match Command::new(&self.program)
            .args(["version", "--format", "{{.Server.Version}}"])
            .output()
        {
            Ok(output) if output.status.success() => Availability::Ready,
            Ok(output) => Availability::Missing(format!(
                "docker daemon 不可用：{}",
                String::from_utf8_lossy(&output.stderr).trim()
            )),
            Err(err) => Availability::Missing(format!("找不到 docker：{err}")),
        }
    }

    fn plan(&self, request: &SandboxRequest) -> Result<LaunchPlan, SandboxError> {
        validate_image(&self.image)?;
        if let Some(user) = &self.user {
            if user.is_empty() || has_control_or_space(user) {
                return Err(SandboxError::InvalidRequest(
                    "docker user 不能为空或包含空白/控制字符".to_string(),
                ));
            }
        }
        if let Some(runtime) = &self.runtime {
            if runtime.is_empty() || has_control_or_space(runtime) {
                return Err(SandboxError::InvalidRequest(
                    "docker runtime 不能为空或包含空白/控制字符".to_string(),
                ));
            }
        }
        if request.network.mode == NetworkMode::Allowlist
            && (request.network.egress_network.trim().is_empty()
                || request.network.proxy.trim().is_empty())
        {
            return Err(SandboxError::InvalidRequest(
                "network.mode=allowlist 时必须提供 egress_network 与 proxy".to_string(),
            ));
        }

        let name = container_name(request);
        let args = build_args(self, request, &name);
        let cleanup = CommandSpec {
            program: self.program.clone(),
            args: vec![
                OsString::from("rm"),
                OsString::from("-f"),
                OsString::from(&name),
            ],
        };
        Ok(LaunchPlan {
            program: self.program.clone(),
            args,
            env: Vec::new(),
            cwd: None,
            cleanup: vec![cleanup],
            cleanup_paths: Vec::new(),
        })
    }
}

/// The default container user, matching the executor's platform defaults.
pub fn default_user() -> &'static str {
    if cfg!(windows) {
        "0:0"
    } else {
        "65534:65534"
    }
}

fn program_from_env(key: &str, default: &str) -> PathBuf {
    std::env::var_os(key)
        .filter(|value| !value.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(default))
}

fn validate_image(image: &str) -> Result<(), SandboxError> {
    if image.trim().is_empty() || has_control_or_space(image) {
        return Err(SandboxError::InvalidRequest(
            "docker image 不能为空或包含空白/控制字符".to_string(),
        ));
    }
    Ok(())
}

fn has_control_or_space(value: &str) -> bool {
    value
        .chars()
        .any(|ch| ch.is_whitespace() || ch.is_control())
}

fn is_podman(program: &Path) -> bool {
    program
        .file_stem()
        .and_then(|stem| stem.to_str())
        .is_some_and(|stem| stem.eq_ignore_ascii_case("podman"))
}

/// Translate a host path into a Docker mount source.
fn mount_path(path: &Path) -> String {
    let raw = path.to_string_lossy();
    let raw = raw.strip_prefix(r"\\?\").unwrap_or(&raw);
    raw.replace('\\', "/")
}

fn sanitize_id(raw: &str) -> String {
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
        "job".to_string()
    } else {
        safe
    }
}

fn container_name(request: &SandboxRequest) -> String {
    let id = sanitize_id(request.id.as_deref().unwrap_or("job"));
    let seq = NAME_SEQ.fetch_add(1, Ordering::Relaxed);
    format!("prism-sandbox-{id}-{seq}")
}

fn deadline_unix(request: &SandboxRequest) -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
        .saturating_add(request.limits.timeout_secs)
        // Leave a little room for the supervisor to kill and clean up.
        .saturating_add(10)
}

fn push(args: &mut Vec<OsString>, value: impl Into<OsString>) {
    args.push(value.into());
}

fn build_args(backend: &DockerBackend, request: &SandboxRequest, name: &str) -> Vec<OsString> {
    let podman = is_podman(&backend.program);
    let mut args: Vec<OsString> = Vec::new();
    for arg in [
        "run",
        "--rm",
        "--init",
        "--name",
        name,
        "--network",
        if request.network.mode == NetworkMode::Allowlist {
            request.network.egress_network.as_str()
        } else {
            "none"
        },
    ] {
        push(&mut args, arg);
    }
    if !podman {
        push(&mut args, "--shm-size");
        push(&mut args, "16m");
    }
    for arg in [
        "--read-only",
        "--ipc",
        "none",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,size=64m,mode=1777",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges=true",
        "--security-opt",
        if podman {
            "seccomp=/usr/share/containers/seccomp.json"
        } else {
            "seccomp=builtin"
        },
        "--ulimit",
        "core=0:0",
        "--ulimit",
        "nofile=1024:1024",
    ] {
        push(&mut args, arg);
    }
    if let Some(pids) = request.limits.pids_limit {
        push(&mut args, "--pids-limit");
        push(&mut args, pids.to_string());
    }
    if let Some(memory) = request.limits.memory_mb {
        let value = format!("{memory}m");
        push(&mut args, "--memory");
        push(&mut args, value.clone());
        push(&mut args, "--memory-swap");
        push(&mut args, value);
    }
    if let Some(cpus) = request.limits.cpus {
        push(&mut args, "--cpus");
        push(&mut args, cpus.to_string());
    }
    let user = backend
        .user
        .clone()
        .filter(|value| !value.is_empty())
        .unwrap_or_else(|| default_user().to_string());
    push(&mut args, "--user");
    push(&mut args, user);
    for env in ["HOME=/tmp", "PYTHONDONTWRITEBYTECODE=1"] {
        push(&mut args, "-e");
        push(&mut args, env);
    }
    if request.network.mode == NetworkMode::Allowlist {
        for key in ["HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"] {
            push(&mut args, "-e");
            push(&mut args, format!("{key}={}", request.network.proxy));
        }
    }
    push(&mut args, "--label");
    push(&mut args, "prism-sandbox=1");
    if let Some(id) = &request.id {
        push(&mut args, "--label");
        push(
            &mut args,
            format!("prism-sandbox.job-id={}", sanitize_id(id)),
        );
    }
    push(&mut args, "--label");
    push(
        &mut args,
        format!("prism-sandbox.deadline-unix={}", deadline_unix(request)),
    );
    push(&mut args, "-v");
    push(
        &mut args,
        format!("{}:/workspace:rw,rprivate", mount_path(&request.workspace)),
    );
    for input in &request.inputs {
        push(&mut args, "-v");
        push(
            &mut args,
            format!(
                "{}:/workspace/{}:ro,rprivate",
                mount_path(&input.source),
                input.target
            ),
        );
    }
    push(&mut args, "-w");
    push(&mut args, "/workspace");
    if let Some(runtime) = &backend.runtime {
        push(&mut args, format!("--runtime={runtime}"));
    }
    push(&mut args, backend.image.clone());
    args.extend(request.argv.iter().map(OsString::from));
    args
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::spec::{InputMount, Limits, NetworkPolicy};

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

    fn joined(plan: &LaunchPlan) -> String {
        plan.args
            .iter()
            .map(|arg| arg.to_string_lossy())
            .collect::<Vec<_>>()
            .join(" ")
    }

    #[test]
    fn plan_contains_the_isolation_baseline() {
        let backend = DockerBackend::new("python:3.12-slim").with_program("docker");
        let plan = backend.plan(&request()).unwrap();
        let text = joined(&plan);
        for flag in [
            "--network none",
            "--read-only",
            "--cap-drop ALL",
            "--security-opt no-new-privileges=true",
            "--security-opt seccomp=builtin",
            "--pids-limit 128",
            "--memory 512m",
            "--memory-swap 512m",
            "--cpus 1.5",
            ":/workspace:rw,rprivate",
            "-w /workspace",
            "python:3.12-slim",
            "python -c print(1)",
            "--label prism-sandbox=1",
        ] {
            assert!(text.contains(flag), "missing {flag}: {text}");
        }
        assert!(
            text.contains(&format!("--user {}", default_user())),
            "missing default user: {text}"
        );
        assert!(!text.contains("--runtime"));
        assert_eq!(plan.cleanup.len(), 1);
        assert_eq!(plan.cleanup[0].args[0], OsString::from("rm"));
        assert_eq!(plan.cleanup[0].args[1], OsString::from("-f"));
    }

    #[test]
    fn allowlist_uses_the_isolated_network_and_proxy_env() {
        let backend = DockerBackend::new("python:3.12-slim").with_program("docker");
        let mut request = request();
        request.network = NetworkPolicy::allowlist("agent-executor-egress", "http://egress:3128");
        let text = joined(&backend.plan(&request).unwrap());
        assert!(text.contains("--network agent-executor-egress"));
        assert!(text.contains("HTTP_PROXY=http://egress:3128"));
        assert!(text.contains("https_proxy=http://egress:3128"));
    }

    #[test]
    fn runtime_flag_precedes_the_image() {
        let backend = DockerBackend::new("python:3.12-slim")
            .with_program("docker")
            .with_runtime(Some("runsc".to_string()));
        let plan = backend.plan(&request()).unwrap();
        let runtime = plan
            .args
            .iter()
            .position(|arg| arg == "--runtime=runsc")
            .expect("runtime flag");
        let image = plan
            .args
            .iter()
            .position(|arg| arg == "python:3.12-slim")
            .expect("image");
        assert!(runtime < image);
    }

    #[test]
    fn inputs_are_mounted_read_only_after_workspace() {
        let source = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("Cargo.toml");
        let mut request = request();
        request.inputs.push(InputMount {
            source,
            target: "input/Cargo.toml".to_string(),
        });
        let backend = DockerBackend::new("python:3.12-slim").with_program("docker");
        let text = joined(&backend.plan(&request).unwrap());
        let workspace = text.find(":/workspace:rw,rprivate").unwrap();
        let input = text
            .find(":/workspace/input/Cargo.toml:ro,rprivate")
            .unwrap();
        assert!(workspace < input);
        assert!(text.contains("--label prism-sandbox.job-id=job-1"));
    }

    #[test]
    fn omits_optional_limits_when_not_requested() {
        let backend = DockerBackend::new("python:3.12-slim").with_program("docker");
        let mut request = request();
        request.limits.memory_mb = None;
        request.limits.cpus = None;
        request.limits.pids_limit = None;
        let text = joined(&backend.plan(&request).unwrap());
        assert!(!text.contains("--memory"));
        assert!(!text.contains("--cpus"));
        assert!(!text.contains("--pids-limit"));
    }

    #[test]
    fn rejects_empty_image_and_bad_runtime() {
        let backend = DockerBackend::new(" ").with_program("docker");
        assert!(matches!(
            backend.plan(&request()),
            Err(SandboxError::InvalidRequest(_))
        ));

        let backend = DockerBackend::new("python:3.12-slim")
            .with_program("docker")
            .with_runtime(Some("run sc".to_string()));
        assert!(matches!(
            backend.plan(&request()),
            Err(SandboxError::InvalidRequest(_))
        ));
    }
}
