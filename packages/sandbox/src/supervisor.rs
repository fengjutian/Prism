use std::io::Read;
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use crate::backend::{Availability, BackendSpec, LaunchPlan, SandboxBackend};
use crate::control::{CancelToken, ExecutionOptions};
use crate::error::SandboxError;
use crate::output::{OutputSink, Stream};
use crate::spec::{Limits, SandboxRequest};

/// Final status of a sandbox execution.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Status {
    Succeeded,
    Failed,
    TimedOut,
    /// The host asked the supervisor to stop (see [`CancelToken`]).
    Aborted,
}

/// Result returned to the host.
#[derive(Debug, Clone)]
pub struct Execution {
    pub status: Status,
    pub exit_code: Option<i32>,
    /// Captured stdout, capped at [`Limits::max_output_bytes`].
    pub stdout: Vec<u8>,
    /// Captured stderr, capped at [`Limits::max_output_bytes`].
    pub stderr: Vec<u8>,
    pub stdout_truncated: bool,
    pub stderr_truncated: bool,
    pub duration: Duration,
}

/// Execute a request with a selected backend.
///
/// The backend is probed before the launch plan is built. Requests that need
/// capabilities the backend does not support are rejected by `plan`.
pub fn execute(
    backend: &dyn SandboxBackend,
    request: &SandboxRequest,
    sink: Option<Arc<dyn OutputSink>>,
) -> Result<Execution, SandboxError> {
    execute_with(
        backend,
        request,
        ExecutionOptions::new().with_sink_opt(sink),
    )
}

/// Execute a request with optional streaming and cancellation hooks.
///
/// The backend is probed before the launch plan is built. Requests that need
/// capabilities the backend does not support are rejected by `plan`.
pub fn execute_with(
    backend: &dyn SandboxBackend,
    request: &SandboxRequest,
    options: ExecutionOptions,
) -> Result<Execution, SandboxError> {
    request.validate()?;
    match backend.probe() {
        Availability::Ready => {}
        Availability::Missing(reason) => return Err(SandboxError::Unavailable(reason)),
    }
    let plan = backend.plan(request)?;
    run_plan(plan, &request.limits, options.sink, options.cancel)
}

/// Select the driver described by `spec` and execute the request.
pub fn run(
    spec: &BackendSpec,
    request: &SandboxRequest,
    sink: Option<Arc<dyn OutputSink>>,
) -> Result<Execution, SandboxError> {
    run_with(spec, request, ExecutionOptions::new().with_sink_opt(sink))
}

/// Select the driver and execute with optional hooks.
pub fn run_with(
    spec: &BackendSpec,
    request: &SandboxRequest,
    options: ExecutionOptions,
) -> Result<Execution, SandboxError> {
    let backend = crate::backend::driver(spec);
    execute_with(backend.as_ref(), request, options)
}

#[derive(Default)]
struct Capture {
    stdout: Vec<u8>,
    stderr: Vec<u8>,
    stdout_truncated: bool,
    stderr_truncated: bool,
}

impl Capture {
    fn append(&mut self, stream: Stream, chunk: &[u8], max_bytes: usize) {
        match stream {
            Stream::Stdout => append_bounded(
                &mut self.stdout,
                &mut self.stdout_truncated,
                chunk,
                max_bytes,
            ),
            Stream::Stderr => append_bounded(
                &mut self.stderr,
                &mut self.stderr_truncated,
                chunk,
                max_bytes,
            ),
        }
    }
}

fn append_bounded(target: &mut Vec<u8>, truncated: &mut bool, chunk: &[u8], max_bytes: usize) {
    let remaining = max_bytes.saturating_sub(target.len());
    if remaining == 0 {
        *truncated = true;
    } else {
        let take = remaining.min(chunk.len());
        target.extend_from_slice(&chunk[..take]);
        if take < chunk.len() {
            *truncated = true;
        }
    }
}

pub(crate) fn run_plan(
    plan: LaunchPlan,
    limits: &Limits,
    sink: Option<Arc<dyn OutputSink>>,
    cancel: Option<CancelToken>,
) -> Result<Execution, SandboxError> {
    let mut command = Command::new(&plan.program);
    command
        .args(&plan.args)
        .envs(plan.env.iter().map(|(key, value)| (key, value)))
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    if let Some(cwd) = &plan.cwd {
        command.current_dir(cwd);
    }
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        // Make the child the leader of its own process group so a timeout can
        // kill the whole tree, not just the direct child.
        command.process_group(0);
    }

    let started = Instant::now();
    let mut child = match command.spawn() {
        Ok(child) => child,
        Err(source) => {
            remove_cleanup_paths(&plan);
            return Err(SandboxError::Spawn {
                program: plan.program.display().to_string(),
                source,
            });
        }
    };

    let stdout_pipe = match child.stdout.take() {
        Some(pipe) => pipe,
        None => {
            kill_process_tree(&mut child);
            run_cleanup(&plan);
            let _ = child.wait();
            return Err(SandboxError::Io(std::io::Error::other(
                "stdout pipe unavailable",
            )));
        }
    };
    let stderr_pipe = match child.stderr.take() {
        Some(pipe) => pipe,
        None => {
            kill_process_tree(&mut child);
            run_cleanup(&plan);
            let _ = child.wait();
            return Err(SandboxError::Io(std::io::Error::other(
                "stderr pipe unavailable",
            )));
        }
    };

    let capture = Arc::new(Mutex::new(Capture::default()));
    let stdout_handle = spawn_reader(
        stdout_pipe,
        Stream::Stdout,
        limits.max_output_bytes,
        Arc::clone(&capture),
        sink.clone(),
    );
    let stderr_handle = spawn_reader(
        stderr_pipe,
        Stream::Stderr,
        limits.max_output_bytes,
        Arc::clone(&capture),
        sink,
    );

    let deadline = started + Duration::from_secs(limits.timeout_secs);
    let mut timed_out = false;
    let mut aborted = false;
    let mut cleaned = false;
    let status = loop {
        match child.try_wait() {
            Ok(Some(status)) => break status,
            Ok(None) => {
                if cancel.as_ref().is_some_and(|token| token.is_cancelled()) {
                    aborted = true;
                    kill_process_tree(&mut child);
                    run_cleanup(&plan);
                    cleaned = true;
                    break child.wait()?;
                }
                if Instant::now() >= deadline {
                    timed_out = true;
                    kill_process_tree(&mut child);
                    run_cleanup(&plan);
                    cleaned = true;
                    break child.wait()?;
                }
                thread::sleep(Duration::from_millis(10));
            }
            Err(err) => {
                kill_process_tree(&mut child);
                run_cleanup(&plan);
                let _ = child.wait();
                return Err(err.into());
            }
        }
    };
    if !cleaned {
        run_cleanup(&plan);
    }
    let _ = stdout_handle.join();
    let _ = stderr_handle.join();

    let capture = capture
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    let (status, exit_code) = if timed_out {
        (Status::TimedOut, None)
    } else if aborted {
        (Status::Aborted, None)
    } else if status.success() {
        (Status::Succeeded, status.code())
    } else {
        (Status::Failed, status.code())
    };
    Ok(Execution {
        status,
        exit_code,
        stdout: capture.stdout.clone(),
        stderr: capture.stderr.clone(),
        stdout_truncated: capture.stdout_truncated,
        stderr_truncated: capture.stderr_truncated,
        duration: started.elapsed(),
    })
}

fn spawn_reader(
    mut pipe: impl Read + Send + 'static,
    stream: Stream,
    max_bytes: usize,
    capture: Arc<Mutex<Capture>>,
    sink: Option<Arc<dyn OutputSink>>,
) -> thread::JoinHandle<()> {
    thread::spawn(move || {
        let mut buffer = [0_u8; 8192];
        loop {
            match pipe.read(&mut buffer) {
                Ok(0) => break,
                Ok(read) => {
                    let chunk = &buffer[..read];
                    if let Some(sink) = &sink {
                        sink.push(stream, chunk);
                    }
                    let mut capture = capture
                        .lock()
                        .unwrap_or_else(|poisoned| poisoned.into_inner());
                    capture.append(stream, chunk, max_bytes);
                }
                Err(err) if err.kind() == std::io::ErrorKind::Interrupted => continue,
                Err(_) => break,
            }
        }
    })
}

fn kill_process_tree(child: &mut Child) {
    #[cfg(unix)]
    {
        // The child was placed in its own process group with PGID == PID.
        unsafe {
            libc::kill(-(child.id() as i32), libc::SIGKILL);
        }
    }
    #[cfg(windows)]
    {
        // Kill the whole tree; killing only the shell would leave grandchildren
        // holding the stdout/stderr pipes open.
        let pid = child.id().to_string();
        let _ = Command::new("taskkill")
            .args(["/T", "/F", "/PID", pid.as_str()])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
        let _ = child.kill();
    }
    #[cfg(not(any(unix, windows)))]
    {
        let _ = child.kill();
    }
}

fn run_cleanup(plan: &LaunchPlan) {
    for cleanup in &plan.cleanup {
        let _ = Command::new(&cleanup.program)
            .args(&cleanup.args)
            .envs(plan.env.iter().map(|(key, value)| (key, value)))
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
    remove_cleanup_paths(plan);
}

fn remove_cleanup_paths(plan: &LaunchPlan) {
    for path in &plan.cleanup_paths {
        match std::fs::symlink_metadata(path) {
            Ok(metadata) if metadata.is_dir() => {
                let _ = std::fs::remove_dir_all(path);
            }
            Ok(_) => {
                let _ = std::fs::remove_file(path);
            }
            Err(_) => {}
        }
    }
}

#[cfg(test)]
fn successful_plan() -> LaunchPlan {
    #[cfg(unix)]
    {
        let mut plan = LaunchPlan::new("/bin/sh");
        plan.args = vec!["-c".into(), "printf hello".into()];
        plan
    }
    #[cfg(windows)]
    {
        let mut plan = LaunchPlan::new("cmd.exe");
        plan.args = vec!["/C".into(), "echo hello".into()];
        plan
    }
}

#[cfg(test)]
fn long_running_plan() -> LaunchPlan {
    #[cfg(unix)]
    {
        let mut plan = LaunchPlan::new("/bin/sh");
        plan.args = vec!["-c".into(), "sleep 5".into()];
        plan
    }
    #[cfg(windows)]
    {
        let mut plan = LaunchPlan::new("cmd.exe");
        plan.args = vec!["/C".into(), "ping -n 10 127.0.0.1 > NUL".into()];
        plan
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn limits(timeout_secs: u64, max_output_bytes: usize) -> Limits {
        Limits {
            timeout_secs,
            memory_mb: None,
            cpus: None,
            pids_limit: None,
            max_output_bytes,
        }
    }

    #[test]
    fn captures_output_and_exit_code() {
        let execution = run_plan(successful_plan(), &limits(5, 1024), None, None).unwrap();
        assert_eq!(execution.status, Status::Succeeded);
        assert_eq!(execution.exit_code, Some(0));
        assert!(
            String::from_utf8_lossy(&execution.stdout).contains("hello"),
            "stdout: {:?}",
            execution.stdout
        );
        assert!(!execution.stdout_truncated);
    }

    #[test]
    fn truncates_large_output() {
        let plan = if cfg!(unix) {
            let mut plan = LaunchPlan::new("/bin/sh");
            plan.args = vec!["-c".into(), "printf 0123456789".into()];
            plan
        } else {
            let mut plan = LaunchPlan::new("cmd.exe");
            plan.args = vec!["/C".into(), "echo 0123456789".into()];
            plan
        };
        let execution = run_plan(plan, &limits(5, 4), None, None).unwrap();
        assert_eq!(execution.status, Status::Succeeded);
        assert!(execution.stdout_truncated);
        assert!(execution.stdout.len() <= 4);
    }

    #[test]
    fn times_out_and_kills_the_child() {
        let started = Instant::now();
        let execution = run_plan(long_running_plan(), &limits(1, 1024), None, None).unwrap();
        assert_eq!(execution.status, Status::TimedOut);
        assert!(started.elapsed() < Duration::from_secs(4));
    }

    #[test]
    fn streams_chunks_to_the_sink() {
        struct Recorder {
            bytes: Mutex<Vec<u8>>,
        }
        impl OutputSink for Recorder {
            fn push(&self, _stream: Stream, bytes: &[u8]) {
                self.bytes
                    .lock()
                    .unwrap_or_else(|poisoned| poisoned.into_inner())
                    .extend_from_slice(bytes);
            }
        }

        let recorder = Arc::new(Recorder {
            bytes: Mutex::new(Vec::new()),
        });
        let execution = run_plan(
            successful_plan(),
            &limits(5, 1024),
            Some(recorder.clone() as Arc<dyn OutputSink>),
            None,
        )
        .unwrap();
        assert_eq!(execution.status, Status::Succeeded);
        let bytes = recorder
            .bytes
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        assert!(String::from_utf8_lossy(&bytes).contains("hello"));
    }

    #[test]
    fn cancellation_aborts_the_child() {
        let token = CancelToken::new();
        let canceller = {
            let token = token.clone();
            thread::spawn(move || {
                thread::sleep(Duration::from_millis(100));
                token.cancel();
            })
        };
        let started = Instant::now();
        let execution =
            run_plan(long_running_plan(), &limits(10, 1024), None, Some(token)).unwrap();
        canceller.join().unwrap();
        assert_eq!(execution.status, Status::Aborted);
        assert!(started.elapsed() < Duration::from_secs(4));
    }

    #[test]
    fn removes_cleanup_paths_after_exit() {
        let dir = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("tmp")
            .join(format!("cleanup-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let mut plan = successful_plan();
        plan.cleanup_paths.push(dir.clone());
        let execution = run_plan(plan, &limits(5, 1024), None, None).unwrap();
        assert_eq!(execution.status, Status::Succeeded);
        assert!(
            !dir.exists(),
            "cleanup path was not removed: {}",
            dir.display()
        );
    }
}
