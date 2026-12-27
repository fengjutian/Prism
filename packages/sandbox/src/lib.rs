//! Host-agnostic sandbox runtime for Prism.
//!
//! The crate owns the execution contract below the host protocol:
//!
//! * validate a [`SandboxRequest`],
//! * ask a backend to build a [`LaunchPlan`],
//! * run the plan with timeout, bounded output and process cleanup,
//! * return an [`Execution`] that the host maps to its own result type.
//!
//! It deliberately does not implement isolation itself. Backends wrap
//! bubblewrap, OCI runtimes (crun / runc / runsc), Docker / Podman or the
//! platform-native mechanisms. Tenancy, approvals, audits, artifacts and
//! network policy stay in the host.

mod backend;
mod control;
mod error;
mod output;
#[cfg(all(
    target_os = "linux",
    any(target_arch = "x86_64", target_arch = "aarch64")
))]
mod seccomp;
mod spec;
mod supervisor;

pub use backend::bubblewrap::BubblewrapBackend;
pub use backend::docker::DockerBackend;
pub use backend::oci::OciBackend;
pub use backend::{
    driver, Availability, BackendSpec, Capabilities, CommandSpec, LaunchPlan, SandboxBackend,
};
pub use control::{CancelToken, ExecutionOptions};
pub use error::SandboxError;
pub use output::{OutputSink, Stream};
pub use spec::{InputMount, Limits, NetworkMode, NetworkPolicy, SandboxRequest};
pub use supervisor::{execute, execute_with, run, run_with, Execution, Status};
