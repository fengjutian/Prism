//! 沙箱后端抽象。
//!
//! 隔离机制会变：今天是 Docker 容器，明天可能是 gVisor 或 Firecracker。
//! 业务侧不该关心这些——**执行器只负责「按后端的要求拼参数」，隔离本身由后端提供**。
//!
//! 所以这里定义一个很窄的 trait：
//!
//! - `build_args`：这个后端需要哪些 Docker 参数（隔离参数、网络、运行时）；
//! - `runtime_arg`：需要切换容器运行时时的额外参数（如 gVisor 的 `--runtime=runsc`）。
//!
//! **不要**把 trait 扩大成「能执行任意命令」——那样每个后端都要自己实现
//! 超时、杀进程、产物收集，代码会立刻失控。后端只负责**参数**，
//! 执行流程（超时、清理、产物）由 `docker.rs` 统一负责。
//!
//! 这一点对 gVisor 尤其重要：runsc 是**替代 runc 的容器运行时**，
//! 用法是 `docker run --runtime=runsc ...`，所以它天然能复用现有的执行流程。

use crate::protocol::{Job, SandboxSpec};

/// 一个沙箱后端。
pub trait SandboxBackend {
    /// 后端名，写进审计与错误信息里。
    fn name(&self) -> &'static str;

    /// 拼出这个后端需要的 docker run 参数（不含 image 与命令）。
    fn build_args(&self, job: &Job, name: &str) -> Vec<String>;

    /// 完整的 docker run 参数：隔离参数 + image + 命令。
    ///
    /// 默认实现对所有后端都适用；后端若要改写参数顺序，覆盖这个方法即可。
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

/// 按请求里的 `sandbox.backend` 选后端。
///
/// 未知后端返回 `None`——协议层已经拦掉了，这里是第二道防线，
/// 避免「拼参数时才发现后端不认识」。
pub fn backend_for(spec: &SandboxSpec) -> Option<Box<dyn SandboxBackend>> {
    match spec.backend.as_str() {
        "docker" => Some(Box::new(DockerBackend)),
        "gvisor" => Some(Box::new(GvisorBackend)),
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
    Some((backend.name().to_string(), backend.available()))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::protocol::{InputMount, NetworkPolicy};
    use std::path::PathBuf;
    use std::time::Duration;

    fn job() -> Job {
        Job {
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
            max_artifacts: 20,
            user: "65534:65534".to_string(),
            inputs: Vec::new(),
            network: NetworkPolicy::default(),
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

        let gvisor = backend_for(&SandboxSpec {
            backend: "gvisor".to_string(),
        })
        .expect("gvisor backend");
        assert_eq!(gvisor.name(), "gvisor");

        assert!(backend_for(&SandboxSpec {
            backend: "firecracker".to_string()
        })
        .is_none());
    }

    #[test]
    fn gvisor_adds_runtime_flag_before_image() {
        let gvisor = GvisorBackend;
        let args = gvisor.build_run_args(&job(), "agent-exec-test");
        let joined = args.join(" ");
        assert!(joined.contains("--runtime=runsc"), "missing runtime: {joined}");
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
        assert!(!joined.contains("--runtime"), "unexpected runtime: {joined}");
    }
}
