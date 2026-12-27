use std::collections::HashSet;
use std::path::PathBuf;

use serde::{Deserialize, Serialize};

use crate::error::SandboxError;

/// Maximum number of read-only input files a request may carry.
pub const MAX_INPUTS: usize = 16;
/// Maximum length of an input target path, in characters.
pub const MAX_INPUT_TARGET_CHARS: usize = 200;

/// One sandbox execution request.
///
/// The request contains only what is needed to start a process. Host paths,
/// images and root filesystems are resolved by the host before the request is
/// built; they are never accepted from model-facing arguments.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct SandboxRequest {
    /// Optional host-provided identifier, used for labels or naming.
    #[serde(default)]
    pub id: Option<String>,
    /// Program and arguments, passed verbatim without a shell.
    pub argv: Vec<String>,
    /// Host directory mounted read-write at `/workspace`.
    pub workspace: PathBuf,
    /// Read-only inputs mounted below `/workspace`.
    #[serde(default)]
    pub inputs: Vec<InputMount>,
    /// Resource and output limits requested by the host.
    #[serde(default)]
    pub limits: Limits,
    /// Network policy selected by the host.
    #[serde(default)]
    pub network: NetworkPolicy,
}

impl SandboxRequest {
    /// Validate the request without involving a backend.
    pub fn validate(&self) -> Result<(), SandboxError> {
        if self.argv.is_empty() {
            return Err(SandboxError::InvalidRequest("argv 不能为空".to_string()));
        }
        if self.argv[0].is_empty() {
            return Err(SandboxError::InvalidRequest("argv[0] 不能为空".to_string()));
        }
        if self.argv.iter().any(|arg| arg.contains('\0')) {
            return Err(SandboxError::InvalidRequest(
                "argv 不能包含 NUL 字节".to_string(),
            ));
        }
        if !self.workspace.is_absolute() {
            return Err(SandboxError::InvalidRequest(
                "workspace 必须是绝对路径".to_string(),
            ));
        }
        match std::fs::metadata(&self.workspace) {
            Ok(metadata) if metadata.is_dir() => {}
            Ok(_) => {
                return Err(SandboxError::InvalidRequest(
                    "workspace 不是目录".to_string(),
                ))
            }
            Err(err) => {
                return Err(SandboxError::InvalidRequest(format!(
                    "workspace 不存在或无法访问：{err}"
                )))
            }
        }
        self.limits.validate()?;
        self.network.validate()?;
        self.validate_inputs()?;
        Ok(())
    }

    fn validate_inputs(&self) -> Result<(), SandboxError> {
        if self.inputs.len() > MAX_INPUTS {
            return Err(SandboxError::InvalidRequest(format!(
                "输入文件最多 {MAX_INPUTS} 个"
            )));
        }
        let mut targets = HashSet::with_capacity(self.inputs.len());
        for input in &self.inputs {
            validate_input_target(&input.target)?;
            if !targets.insert(input.target.as_str()) {
                return Err(SandboxError::InvalidRequest(format!(
                    "输入目标重复：{}",
                    input.target
                )));
            }
            if !input.source.is_absolute() {
                return Err(SandboxError::InvalidRequest(format!(
                    "输入来源必须是绝对路径：{}",
                    input.source.display()
                )));
            }
            let metadata = std::fs::symlink_metadata(&input.source).map_err(|err| {
                SandboxError::InvalidRequest(format!(
                    "输入来源不存在或无法访问：{}（{err}）",
                    input.source.display()
                ))
            })?;
            if metadata.file_type().is_symlink() || !metadata.file_type().is_file() {
                return Err(SandboxError::InvalidRequest(format!(
                    "输入来源必须是普通文件（不能是符号链接）：{}",
                    input.source.display()
                )));
            }
        }
        Ok(())
    }
}

/// A read-only input file bound into the sandbox.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
pub struct InputMount {
    /// Host path. The host must have already resolved and authorized it.
    pub source: PathBuf,
    /// Path below `/workspace`, using `/` separators.
    pub target: String,
}

/// Validate an input target relative to `/workspace`.
pub fn validate_input_target(target: &str) -> Result<(), SandboxError> {
    if target.is_empty() {
        return Err(SandboxError::InvalidRequest("输入目标不能为空".to_string()));
    }
    if target.chars().count() > MAX_INPUT_TARGET_CHARS {
        return Err(SandboxError::InvalidRequest("输入目标路径过长".to_string()));
    }
    if target.contains('\0') {
        return Err(SandboxError::InvalidRequest(
            "输入目标不能包含 NUL 字节".to_string(),
        ));
    }
    if target.starts_with('/') || target.contains('\\') || target.contains(':') {
        return Err(SandboxError::InvalidRequest(format!(
            "输入目标必须是 /workspace 下的相对路径：{target}"
        )));
    }
    for (index, part) in target.split('/').enumerate() {
        if part.is_empty() || part == "." || part == ".." {
            return Err(SandboxError::InvalidRequest(format!(
                "输入目标包含非法路径片段：{target}"
            )));
        }
        if index == 0 && part == "output" {
            return Err(SandboxError::InvalidRequest(
                "输入目标不能位于 output/ 下".to_string(),
            ));
        }
    }
    Ok(())
}

/// Resource and output limits.
///
/// `None` means the host did not request that limit. Backends that cannot
/// enforce a requested limit must reject the request instead of ignoring it.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct Limits {
    /// Wall-clock budget for starting and running the sandbox.
    pub timeout_secs: u64,
    /// Memory ceiling in MiB.
    pub memory_mb: Option<u32>,
    /// CPU ceiling in cores (fractional values allowed by container backends).
    pub cpus: Option<f32>,
    /// Maximum number of processes / threads.
    pub pids_limit: Option<u32>,
    /// Maximum bytes retained for each of stdout and stderr.
    pub max_output_bytes: usize,
}

impl Default for Limits {
    fn default() -> Self {
        Self {
            timeout_secs: 60,
            memory_mb: None,
            cpus: None,
            pids_limit: None,
            max_output_bytes: 64 * 1024,
        }
    }
}

impl Limits {
    fn validate(&self) -> Result<(), SandboxError> {
        if self.timeout_secs == 0 {
            return Err(SandboxError::InvalidRequest(
                "timeout_secs 必须大于 0".to_string(),
            ));
        }
        if self.max_output_bytes == 0 {
            return Err(SandboxError::InvalidRequest(
                "max_output_bytes 必须大于 0".to_string(),
            ));
        }
        if self.memory_mb == Some(0) {
            return Err(SandboxError::InvalidRequest(
                "memory_mb 必须大于 0".to_string(),
            ));
        }
        if let Some(cpus) = self.cpus {
            if !cpus.is_finite() || cpus <= 0.0 {
                return Err(SandboxError::InvalidRequest("cpus 必须是正数".to_string()));
            }
        }
        if self.pids_limit == Some(0) {
            return Err(SandboxError::InvalidRequest(
                "pids_limit 必须大于 0".to_string(),
            ));
        }
        Ok(())
    }
}

/// Network isolation modes supported by the request model.
#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Default)]
#[serde(rename_all = "snake_case")]
pub enum NetworkMode {
    /// No network access.
    #[default]
    None,
    /// Route traffic through the host's egress proxy.
    Allowlist,
}

/// Network policy selected by the host.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq, Default)]
pub struct NetworkPolicy {
    #[serde(default)]
    pub mode: NetworkMode,
    /// Pre-created isolated container network, used by container backends.
    #[serde(default)]
    pub egress_network: String,
    /// Host egress proxy URL.
    #[serde(default)]
    pub proxy: String,
    /// Host-side Unix socket for the egress proxy. Backends without a shared
    /// container network (bwrap) use this instead of Docker's isolated bridge.
    #[serde(default)]
    pub proxy_socket: Option<PathBuf>,
    /// Optional shared proxy token. When set, bwrap/OCI build local proxy URLs
    /// with `request.id` as username and this token as password.
    #[serde(default)]
    pub proxy_auth: Option<String>,
}

impl NetworkPolicy {
    pub fn none() -> Self {
        Self::default()
    }

    pub fn allowlist(egress_network: impl Into<String>, proxy: impl Into<String>) -> Self {
        Self {
            mode: NetworkMode::Allowlist,
            egress_network: egress_network.into(),
            proxy: proxy.into(),
            proxy_socket: None,
            proxy_auth: None,
        }
    }

    fn validate(&self) -> Result<(), SandboxError> {
        match self.mode {
            NetworkMode::None => {
                if !self.egress_network.is_empty()
                    || !self.proxy.is_empty()
                    || self.proxy_socket.is_some()
                    || self.proxy_auth.is_some()
                {
                    return Err(SandboxError::InvalidRequest(
                        "network.mode=none 时不能同时提供 egress_network、proxy、proxy_socket 或 proxy_auth"
                            .to_string(),
                    ));
                }
                Ok(())
            }
            NetworkMode::Allowlist => {
                let has_container_network =
                    !self.egress_network.trim().is_empty() && !self.proxy.trim().is_empty();
                if !has_container_network && self.proxy_socket.is_none() {
                    return Err(SandboxError::InvalidRequest(
                        "network.mode=allowlist 时必须提供 proxy_socket，或同时提供 egress_network 与 proxy"
                            .to_string(),
                    ));
                }
                for (name, value) in [
                    ("egress_network", &self.egress_network),
                    ("proxy", &self.proxy),
                ] {
                    if value
                        .chars()
                        .any(|ch| ch.is_whitespace() || ch.is_control())
                    {
                        return Err(SandboxError::InvalidRequest(format!(
                            "{name} 不能包含空白或控制字符"
                        )));
                    }
                }
                Ok(())
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::fs;

    fn workspace(name: &str) -> PathBuf {
        let base = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("tmp");
        let dir = base.join(format!("spec-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&base).unwrap();
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn request(workspace: PathBuf) -> SandboxRequest {
        SandboxRequest {
            id: None,
            argv: vec!["sh".to_string(), "-c".to_string(), "echo hi".to_string()],
            workspace,
            inputs: Vec::new(),
            limits: Limits::default(),
            network: NetworkPolicy::none(),
        }
    }

    #[test]
    fn accepts_a_minimal_request() {
        let dir = workspace("minimal");
        request(dir.clone()).validate().unwrap();
        let _ = fs::remove_dir_all(dir);
    }

    #[test]
    fn rejects_empty_argv_and_relative_workspace() {
        let dir = workspace("invalid");
        let mut empty = request(dir.clone());
        empty.argv.clear();
        assert!(matches!(
            empty.validate(),
            Err(SandboxError::InvalidRequest(_))
        ));

        let mut relative = request(dir.clone());
        relative.workspace = PathBuf::from("relative/workspace");
        assert!(matches!(
            relative.validate(),
            Err(SandboxError::InvalidRequest(_))
        ));
        let _ = fs::remove_dir_all(dir);
    }

    #[test]
    fn rejects_unsafe_input_targets() {
        for target in [
            "",
            "/etc/passwd",
            "../secret",
            "input/../secret",
            "input//x",
            "input\\x",
            "C:secret",
            "output/file.csv",
            "./file",
        ] {
            assert!(
                validate_input_target(target).is_err(),
                "target should be rejected: {target:?}"
            );
        }
        for target in ["input/data.csv", "a/b/c.txt", "report.json"] {
            validate_input_target(target).unwrap();
        }
    }

    #[test]
    fn rejects_missing_or_symlinked_input_source() {
        let dir = workspace("inputs");
        let missing = SandboxRequest {
            inputs: vec![InputMount {
                source: dir.join("missing.txt"),
                target: "input/missing.txt".to_string(),
            }],
            ..request(dir.clone())
        };
        assert!(matches!(
            missing.validate(),
            Err(SandboxError::InvalidRequest(_))
        ));

        let source = dir.join("source.txt");
        fs::write(&source, "x").unwrap();
        let linked = dir.join("link.txt");
        #[cfg(unix)]
        let created = std::os::unix::fs::symlink(&source, &linked).is_ok();
        #[cfg(windows)]
        let created = std::os::windows::fs::symlink_file(&source, &linked).is_ok();
        if created {
            let request = SandboxRequest {
                inputs: vec![InputMount {
                    source: linked,
                    target: "input/link.txt".to_string(),
                }],
                ..request(dir.clone())
            };
            assert!(matches!(
                request.validate(),
                Err(SandboxError::InvalidRequest(_))
            ));
        }
        let _ = fs::remove_dir_all(dir);
    }

    #[test]
    fn rejects_duplicate_targets_and_allowlist_without_proxy() {
        let dir = workspace("duplicates");
        let source = dir.join("source.txt");
        fs::write(&source, "x").unwrap();
        let duplicate = SandboxRequest {
            inputs: vec![
                InputMount {
                    source: source.clone(),
                    target: "input/a.txt".to_string(),
                },
                InputMount {
                    source,
                    target: "input/a.txt".to_string(),
                },
            ],
            ..request(dir.clone())
        };
        assert!(matches!(
            duplicate.validate(),
            Err(SandboxError::InvalidRequest(_))
        ));

        let missing_proxy = SandboxRequest {
            network: NetworkPolicy {
                mode: NetworkMode::Allowlist,
                egress_network: "egress".to_string(),
                proxy: String::new(),
                proxy_socket: None,
                proxy_auth: None,
            },
            ..request(dir.clone())
        };
        assert!(matches!(
            missing_proxy.validate(),
            Err(SandboxError::InvalidRequest(_))
        ));
        let socket_in_none = SandboxRequest {
            network: NetworkPolicy {
                proxy_socket: Some(PathBuf::from("/run/prism/egress.sock")),
                ..NetworkPolicy::none()
            },
            ..request(dir.clone())
        };
        assert!(matches!(
            socket_in_none.validate(),
            Err(SandboxError::InvalidRequest(_))
        ));
        let auth_in_none = SandboxRequest {
            network: NetworkPolicy {
                proxy_auth: Some("secret".to_string()),
                ..NetworkPolicy::none()
            },
            ..request(dir.clone())
        };
        assert!(matches!(
            auth_in_none.validate(),
            Err(SandboxError::InvalidRequest(_))
        ));
        let socket_only = SandboxRequest {
            network: NetworkPolicy {
                mode: NetworkMode::Allowlist,
                proxy_socket: Some(PathBuf::from("/run/prism/egress.sock")),
                ..NetworkPolicy::default()
            },
            ..request(dir.clone())
        };
        assert!(socket_only.validate().is_ok());
        let _ = fs::remove_dir_all(dir);
    }
}
