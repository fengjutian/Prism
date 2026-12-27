//! 独立沙箱包（prism-sandbox）接入。
//!
//! 这里只做宿主适配：把 Job 翻译成 SandboxRequest，把包的输出流接回既有的
//! 日志/快照，把包的状态映射成 Outcome。隔离本身由包和后端组件提供。

use std::fs::File;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use prism_sandbox::{
    CancelToken, ExecutionOptions, InputMount as SandboxInputMount, Limits, NetworkMode,
    NetworkPolicy, OutputSink, SandboxError, SandboxRequest, Status, Stream,
};

use crate::docker::{emit_log_line, env_u64, workspace_usage, LogSinkRef, Outcome, StreamDecoder};
use crate::protocol::Job;
use crate::sandbox::{EGRESS_SOCKET_ENV, EGRESS_TOKEN_ENV};

const WORKSPACE_CHECK_INTERVAL: Duration = Duration::from_millis(250);

pub(crate) fn execute(
    job: &Job,
    _name: &str,
    stdout_path: &Path,
    stderr_path: &Path,
    backend: &dyn prism_sandbox::SandboxBackend,
    sink: Option<LogSinkRef>,
) -> Outcome {
    let request = request_for(job);
    let bridge = Arc::new(BridgeSink::new(
        stdout_path,
        stderr_path,
        sink,
        job.max_output_bytes,
    ));
    let cancel = CancelToken::new();
    let stop = Arc::new(AtomicBool::new(false));
    let abort_reason = Arc::new(Mutex::new(None::<String>));

    let monitor = spawn_workspace_monitor(
        job.workspace.clone(),
        Arc::clone(&stop),
        cancel.clone(),
        Arc::clone(&abort_reason),
    );

    let options = ExecutionOptions::new()
        .with_sink(bridge.clone() as Arc<dyn OutputSink>)
        .with_cancel(cancel);
    let result = prism_sandbox::execute_with(backend, &request, options);

    // Stop the monitor before joining; a fast failure must not leave it polling.
    stop.store(true, Ordering::Relaxed);
    let _ = monitor.join();
    bridge.finish();

    match result {
        Ok(execution) => match execution.status {
            Status::Succeeded => Outcome::Succeeded(execution.exit_code),
            Status::Failed => Outcome::Failed(execution.exit_code),
            Status::TimedOut => Outcome::TimedOut,
            Status::Aborted => {
                let reason = abort_reason
                    .lock()
                    .ok()
                    .and_then(|slot| slot.clone())
                    .unwrap_or_else(|| "沙箱执行已被宿主中止".to_string());
                Outcome::Rejected("resource_limit", reason)
            }
        },
        Err(SandboxError::Unavailable(message)) => {
            Outcome::Rejected("sandbox_unavailable", message)
        }
        Err(SandboxError::Unsupported(message)) => {
            Outcome::Rejected("sandbox_unavailable", message)
        }
        Err(SandboxError::InvalidRequest(message)) => Outcome::Rejected("invalid_request", message),
        Err(SandboxError::Spawn { program, source })
            if source.kind() == std::io::ErrorKind::NotFound =>
        {
            Outcome::Rejected(
                "executor_unavailable",
                format!("找不到沙箱程序 {program}：{source}"),
            )
        }
        Err(SandboxError::Spawn { program, source }) => Outcome::Rejected(
            "executor_error",
            format!("启动沙箱程序 {program} 失败：{source}"),
        ),
        Err(SandboxError::Io(err)) => {
            Outcome::Rejected("executor_error", format!("沙箱 I/O 错误：{err}"))
        }
    }
}

fn request_for(job: &Job) -> SandboxRequest {
    let network = match job.network.mode.as_str() {
        "allowlist" => NetworkPolicy {
            mode: NetworkMode::Allowlist,
            egress_network: job.egress_network.clone().unwrap_or_default(),
            proxy: job.network.proxy.clone().unwrap_or_default(),
            proxy_socket: std::env::var_os(EGRESS_SOCKET_ENV)
                .filter(|value| !value.is_empty())
                .map(PathBuf::from),
            proxy_auth: std::env::var(EGRESS_TOKEN_ENV)
                .ok()
                .filter(|value| !value.is_empty()),
        },
        _ => NetworkPolicy::none(),
    };
    SandboxRequest {
        id: Some(job.job_id.clone()),
        argv: job.argv.clone(),
        workspace: job.workspace.clone(),
        inputs: job
            .inputs
            .iter()
            .map(|input| SandboxInputMount {
                source: PathBuf::from(&input.source),
                target: input.target.clone(),
            })
            .collect(),
        limits: Limits {
            timeout_secs: job.timeout.as_secs_f64().ceil().max(1.0) as u64,
            memory_mb: Some(job.memory_mb),
            cpus: Some(job.cpus as f32),
            pids_limit: Some(job.pids_limit),
            max_output_bytes: job.max_output_bytes,
        },
        network,
    }
}

fn spawn_workspace_monitor(
    workspace: PathBuf,
    stop: Arc<AtomicBool>,
    cancel: CancelToken,
    reason: Arc<Mutex<Option<String>>>,
) -> thread::JoinHandle<()> {
    thread::spawn(move || {
        let max_bytes = env_u64("AGENT_EXECUTOR_MAX_WORKSPACE_BYTES", 512 * 1024 * 1024);
        let max_files = env_u64("AGENT_EXECUTOR_MAX_WORKSPACE_FILES", 10_000);
        while !stop.load(Ordering::Relaxed) {
            let (bytes, files) = workspace_usage(&workspace);
            if (max_bytes > 0 && bytes > max_bytes) || (max_files > 0 && files > max_files) {
                if let Ok(mut slot) = reason.lock() {
                    *slot = Some(format!(
                        "workspace 配额超限: {bytes} bytes/{files} files（上限 {max_bytes}/{max_files}）"
                    ));
                }
                cancel.cancel();
                break;
            }
            let mut slept = Duration::ZERO;
            while !stop.load(Ordering::Relaxed) && slept < WORKSPACE_CHECK_INTERVAL {
                let step = Duration::from_millis(25);
                thread::sleep(step);
                slept += step;
            }
        }
    })
}

struct BridgeSink {
    state: Mutex<BridgeState>,
    sink: Option<LogSinkRef>,
    max_bytes: usize,
}

struct BridgeState {
    stdout: StreamWriter,
    stderr: StreamWriter,
}

struct StreamWriter {
    file: Option<File>,
    written: usize,
    decoder: StreamDecoder,
    logged: usize,
    announced: bool,
}

impl StreamWriter {
    fn new(file: Option<File>, max_bytes: usize) -> Self {
        Self {
            file,
            written: 0,
            decoder: StreamDecoder::with_limit(max_bytes),
            logged: 0,
            announced: false,
        }
    }

    fn push(&mut self, chunk: &[u8], sink: &Option<LogSinkRef>, stream: &'static str, max: usize) {
        if let Some(file) = self.file.as_mut() {
            let cap = max.saturating_add(1);
            if self.written < cap {
                let take = chunk.len().min(cap - self.written);
                let _ = file.write_all(&chunk[..take]);
                self.written += take;
            }
        }
        for line in self.decoder.push(chunk) {
            emit_log_line(
                sink,
                stream,
                &line,
                &mut self.logged,
                &mut self.announced,
                max,
            );
        }
    }

    fn finish(&mut self, sink: &Option<LogSinkRef>, stream: &'static str, max: usize) {
        for line in self.decoder.finish() {
            emit_log_line(
                sink,
                stream,
                &line,
                &mut self.logged,
                &mut self.announced,
                max,
            );
        }
        if let Some(file) = self.file.as_mut() {
            let _ = file.flush();
        }
    }
}

impl BridgeSink {
    fn new(
        stdout_path: &Path,
        stderr_path: &Path,
        sink: Option<LogSinkRef>,
        max_bytes: usize,
    ) -> Self {
        Self {
            state: Mutex::new(BridgeState {
                stdout: StreamWriter::new(File::create(stdout_path).ok(), max_bytes),
                stderr: StreamWriter::new(File::create(stderr_path).ok(), max_bytes),
            }),
            sink,
            max_bytes,
        }
    }

    fn finish(&self) {
        let mut state = self
            .state
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        state.stdout.finish(&self.sink, "stdout", self.max_bytes);
        state.stderr.finish(&self.sink, "stderr", self.max_bytes);
    }
}

impl OutputSink for BridgeSink {
    fn push(&self, stream: Stream, bytes: &[u8]) {
        let mut state = self
            .state
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        match stream {
            Stream::Stdout => state
                .stdout
                .push(bytes, &self.sink, "stdout", self.max_bytes),
            Stream::Stderr => state
                .stderr
                .push(bytes, &self.sink, "stderr", self.max_bytes),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::docker::shared_sink;
    use crate::protocol::SandboxSpec;
    use prism_sandbox::{Availability, Capabilities, LaunchPlan};
    use std::sync::Mutex as StdMutex;

    struct EchoBackend;

    impl prism_sandbox::SandboxBackend for EchoBackend {
        fn name(&self) -> &'static str {
            "echo"
        }

        fn capabilities(&self) -> Capabilities {
            Capabilities::default()
        }

        fn probe(&self) -> Availability {
            Availability::Ready
        }

        fn plan(&self, _request: &SandboxRequest) -> Result<LaunchPlan, SandboxError> {
            #[cfg(unix)]
            {
                let mut plan = LaunchPlan::new("/bin/sh");
                plan.args = vec!["-c".into(), "printf hello".into()];
                Ok(plan)
            }
            #[cfg(windows)]
            {
                let mut plan = LaunchPlan::new("cmd.exe");
                plan.args = vec!["/C".into(), "echo hello".into()];
                Ok(plan)
            }
        }
    }

    #[derive(Default)]
    struct Recorder {
        lines: StdMutex<Vec<String>>,
    }

    struct SinkAdapter(Arc<Recorder>);

    impl crate::docker::LogSink for SinkAdapter {
        fn push(&mut self, stream: &str, text: &str) {
            self.0
                .lines
                .lock()
                .unwrap_or_else(|poisoned| poisoned.into_inner())
                .push(format!("{stream}:{text}"));
        }
    }

    fn job(workspace: PathBuf) -> Job {
        Job {
            job_id: "light-test".to_string(),
            tool: "shell".to_string(),
            image: "python:3.12-slim".to_string(),
            argv: vec!["sh".into(), "-c".into(), "echo hello".into()],
            workspace,
            timeout: Duration::from_secs(5),
            memory_mb: 512,
            cpus: 1.0,
            pids_limit: 128,
            max_output_bytes: 1024,
            max_artifact_bytes: 1024,
            max_total_artifact_bytes: 1024,
            max_artifacts: 1,
            user: "65534:65534".to_string(),
            inputs: Vec::new(),
            network: crate::protocol::NetworkPolicy::default(),
            egress_network: None,
            sandbox: SandboxSpec::default(),
        }
    }

    #[test]
    fn bridges_output_to_logs_and_the_result_files() {
        let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("tmp")
            .join(format!("light-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let stdout_path = dir.join("stdout.log");
        let stderr_path = dir.join("stderr.log");
        let recorder = Arc::new(Recorder::default());
        let sink = shared_sink(Box::new(SinkAdapter(Arc::clone(&recorder))));
        let outcome = execute(
            &job(dir.clone()),
            "light-test",
            &stdout_path,
            &stderr_path,
            &EchoBackend,
            Some(sink),
        );
        assert!(
            matches!(outcome, Outcome::Succeeded(Some(0))),
            "{outcome:?}"
        );
        let stdout = std::fs::read_to_string(&stdout_path).unwrap();
        assert!(stdout.contains("hello"), "{stdout}");
        let lines = recorder
            .lines
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        assert!(lines.iter().any(|line| line.contains("hello")));
        drop(lines);
        let _ = std::fs::remove_dir_all(dir);
    }
}
