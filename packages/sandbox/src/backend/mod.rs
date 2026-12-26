use std::ffi::OsString;
use std::path::PathBuf;

use serde::{Deserialize, Serialize};

use crate::error::SandboxError;
use crate::spec::SandboxRequest;

pub mod bubblewrap;
pub mod docker;
mod net;
pub mod oci;
mod systemd;

/// Result of probing whether a backend can run on this host.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Availability {
    Ready,
    Missing(String),
}

/// Isolation features a backend can actually enforce.
///
/// The host is expected to check requested limits and network modes against
/// this list. Backends must also reject unsupported requirements in `plan`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Capabilities {
    pub memory_limit: bool,
    pub cpu_limit: bool,
    pub pids_limit: bool,
    pub network_none: bool,
    pub network_allowlist: bool,
    pub inputs: bool,
}

/// A command the supervisor runs after the sandbox process ends.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CommandSpec {
    pub program: PathBuf,
    pub args: Vec<OsString>,
}

/// Everything needed to start one sandboxed process.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LaunchPlan {
    pub program: PathBuf,
    pub args: Vec<OsString>,
    /// Environment overrides applied on top of the host process environment.
    pub env: Vec<(OsString, OsString)>,
    pub cwd: Option<PathBuf>,
    /// Best-effort cleanup commands, run after the child exits or is killed.
    pub cleanup: Vec<CommandSpec>,
    /// Temporary host paths removed after cleanup commands.
    pub cleanup_paths: Vec<PathBuf>,
}

impl LaunchPlan {
    pub fn new(program: impl Into<PathBuf>) -> Self {
        Self {
            program: program.into(),
            args: Vec::new(),
            env: Vec::new(),
            cwd: None,
            cleanup: Vec::new(),
            cleanup_paths: Vec::new(),
        }
    }
}

/// Configuration for choosing a sandbox backend.
///
/// This is host-level configuration. It must never be populated directly from
/// model-facing tool arguments.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum BackendSpec {
    /// Bubblewrap on Linux: no daemon, host toolchain.
    Bubblewrap,
    /// Docker / Podman container backend.
    Docker {
        image: String,
        #[serde(default)]
        user: Option<String>,
        /// Optional container runtime (for example `runsc` for gVisor).
        #[serde(default)]
        runtime: Option<String>,
    },
    /// OCI runtime (crun / runc / runsc) run directly against a prepared rootfs.
    Oci {
        runtime: String,
        rootfs: PathBuf,
        #[serde(default)]
        user: Option<String>,
        #[serde(default)]
        seccomp: Option<PathBuf>,
    },
}

/// Build the driver described by `spec`.
pub fn driver(spec: &BackendSpec) -> Box<dyn SandboxBackend> {
    match spec {
        BackendSpec::Bubblewrap => Box::new(bubblewrap::BubblewrapBackend::new()),
        BackendSpec::Docker {
            image,
            user,
            runtime,
        } => Box::new(
            docker::DockerBackend::new(image.clone())
                .with_user(user.clone())
                .with_runtime(runtime.clone()),
        ),
        BackendSpec::Oci {
            runtime,
            rootfs,
            user,
            seccomp,
        } => Box::new(oci::OciBackend::new(
            runtime.clone(),
            rootfs.clone(),
            user.clone(),
            seccomp.clone(),
        )),
    }
}

/// A sandbox engine.
pub trait SandboxBackend: Send + Sync {
    /// Stable backend name used in reports and errors.
    fn name(&self) -> &'static str;

    /// Features this backend can enforce.
    fn capabilities(&self) -> Capabilities;

    /// Check whether the backend is usable and return a readable reason if not.
    fn probe(&self) -> Availability;

    /// Translate a request into a launch plan.
    ///
    /// Implementations must reject requests that ask for capabilities they do
    /// not support; silently ignoring a limit or a network policy is a bug.
    fn plan(&self, request: &SandboxRequest) -> Result<LaunchPlan, SandboxError>;
}
