use super::*;
use crate::docker::emit_log_line;
use crate::protocol::{decode_output, BINARY_OUTPUT_NOTICE};
use std::io::{BufRead, Read, Write};
use std::process::{Child, Command, Stdio};
use std::time::Instant;

fn write_bytes_capped(file: &mut std::fs::File, bytes: &[u8], written: &mut usize, cap: usize) {
    if *written >= cap {
        return;
    }
    let take = bytes.len().min(cap - *written);
    let _ = file.write_all(&bytes[..take]);
    let _ = file.flush();
    *written += take;
}

fn write_line_capped(file: &mut std::fs::File, text: &str, written: &mut usize, cap: usize) {
    write_bytes_capped(file, text.as_bytes(), written, cap);
    if *written < cap {
        let _ = file.write_all(b"\n");
        let _ = file.flush();
        *written += 1;
    }
}

/// VM 进程守卫：任何提前返回都要把 firecracker 杀掉，否则会留下跑飞的 microVM。
struct VmProcess {
    child: Child,
}

impl Drop for VmProcess {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

pub fn run(
    config: &FirecrackerConfig,
    _name: &str,
    workspace: &Path,
    request: &GuestRequest,
    limits: VmLimits,
    stdout_path: &Path,
    stderr_path: &Path,
    sink: Option<LogSinkRef>,
) -> Outcome {
    let deadline = Instant::now() + limits.timeout;

    // UDS 路径有 ~108 字节上限，所以目录名要短：/tmp/fc-<12 hex>
    let run_dir = std::env::temp_dir().join(format!(
        "fc-{}",
        &uuid::Uuid::new_v4().simple().to_string()[..12]
    ));
    if let Err(err) = std::fs::create_dir_all(&run_dir) {
        return Outcome::Rejected("executor_error", format!("无法创建 VM 工作目录: {err}"));
    }
    let _cleanup = RunDir(run_dir.clone());

    let config_path = run_dir.join("vm.json");
    let payload = vm_config(config, limits.vcpus, limits.memory_mb, &run_dir);
    if let Err(err) = std::fs::write(
        &config_path,
        serde_json::to_vec_pretty(&payload).unwrap_or_default(),
    ) {
        return Outcome::Rejected("executor_error", format!("写入 VM 配置失败: {err}"));
    }

    let mut command = Command::new(&split_command(&config.binary)[0]);
    command.args(&split_command(&config.binary)[1..]);
    command
        .arg("--no-api")
        .arg("--config-file")
        .arg(&config_path)
        .current_dir(&run_dir)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    let mut child = match command.spawn() {
        Ok(child) => child,
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => {
            return Outcome::Rejected(
                "executor_unavailable",
                format!(
                    "找不到 firecracker 可执行文件（{ENV_BIN}={}）",
                    config.binary
                ),
            )
        }
        Err(err) => {
            return Outcome::Rejected("executor_error", format!("启动 firecracker 失败: {err}"))
        }
    };

    // 串口控制台：guest 的 boot 日志与 panic 都在这里，启动失败时要靠它解释原因。
    let console_path = run_dir.join("console.log");
    let console = spawn_console(child.stdout.take(), child.stderr.take(), &console_path);
    let mut vm = VmProcess { child };

    // 等 guest 的 agent 起来：vsock 能被 CONNECT 通就说明 init 跑到了 agent。
    let stream = match connect_guest(&run_dir, config, deadline) {
        Ok(stream) => stream,
        Err(reason) => {
            drop(vm);
            let _ = console.join();
            return Outcome::Rejected(
                "sandbox_unavailable",
                format!("{reason}；串口日志：{}", console_tail(&console_path)),
            );
        }
    };

    match converse(
        stream,
        request,
        workspace,
        deadline,
        limits.max_artifacts,
        limits.max_artifact_bytes,
        limits.max_total_artifact_bytes,
        limits.max_output_bytes,
        stdout_path,
        stderr_path,
        sink,
    ) {
        Ok(outcome) => {
            // 正常路径 guest 会自己 poweroff；等一小会儿，等不到就杀。
            let _ = wait_or_kill(&mut vm.child, SHUTDOWN_TIMEOUT);
            outcome
        }
        Err(reason) => Outcome::Rejected("executor_error", reason),
    }
}

fn spawn_console(
    stdout: Option<std::process::ChildStdout>,
    stderr: Option<std::process::ChildStderr>,
    path: &Path,
) -> std::thread::JoinHandle<()> {
    let path = path.to_path_buf();
    std::thread::spawn(move || {
        let mut file = match std::fs::File::create(&path) {
            Ok(file) => file,
            Err(_) => return,
        };
        if let Some(mut pipe) = stdout {
            let _ = std::io::copy(&mut pipe, &mut file);
        }
        if let Some(mut pipe) = stderr {
            let _ = std::io::copy(&mut pipe, &mut file);
        }
    })
}

fn console_tail(path: &Path) -> String {
    let mut bytes = Vec::new();
    if let Ok(mut file) = std::fs::File::open(path) {
        let _ = file.read_to_end(&mut bytes);
    }
    // 串口日志会进错误消息，所以按严格语义解码：含二进制时只给占位说明，
    // 绝不把原始字节带出去。
    let decoded = decode_output(&bytes);
    let text = if decoded.binary {
        BINARY_OUTPUT_NOTICE.to_string()
    } else {
        decoded.text
    };
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return "（无输出）".to_string();
    }
    let tail: String = trimmed
        .chars()
        .rev()
        .take(1200)
        .collect::<String>()
        .chars()
        .rev()
        .collect();
    tail
}

/// 轮询 UDS 直到能连上（或超时）。
fn connect_guest(
    run_dir: &Path,
    config: &FirecrackerConfig,
    deadline: Instant,
) -> Result<std::os::unix::net::UnixStream, String> {
    use std::os::unix::net::UnixStream;
    let socket = run_dir.join("vsock.sock");
    loop {
        let remaining = deadline
            .checked_duration_since(Instant::now())
            .unwrap_or_default();
        if remaining.is_zero() {
            return Err("等待 guest 启动超时（vsock 一直连不上）".to_string());
        }
        if socket.exists() {
            if let Ok(stream) = UnixStream::connect(&socket) {
                let handshake_timeout = BOOT_TIMEOUT.min(remaining);
                stream.set_read_timeout(Some(handshake_timeout)).ok();
                let mut writer = stream.try_clone().map_err(|err| err.to_string())?;
                let _ = writer.write_all(format!("CONNECT {}\n", config.vsock_port).as_bytes());
                let _ = writer.flush();
                let mut reader =
                    std::io::BufReader::new(stream.try_clone().map_err(|err| err.to_string())?);
                let mut line = String::new();
                match reader.read_line(&mut line) {
                    Ok(0) => return Err("vsock 代理在握手时关闭了连接".to_string()),
                    Ok(_) if line.starts_with("OK") => return Ok(stream),
                    Ok(_) => {
                        // guest 还没监听：等下一轮重试，不要立刻判死。
                        std::thread::sleep(Duration::from_millis(50));
                        continue;
                    }
                    Err(_) => {
                        std::thread::sleep(Duration::from_millis(50));
                        continue;
                    }
                }
            }
        }
        std::thread::sleep(Duration::from_millis(50));
    }
}

/// 发请求、收帧、落盘日志与产物。
#[allow(clippy::too_many_arguments)]
fn converse(
    stream: std::os::unix::net::UnixStream,
    request: &GuestRequest,
    workspace: &Path,
    deadline: Instant,
    max_artifacts: usize,
    max_artifact_bytes: u64,
    max_total_artifact_bytes: u64,
    max_output_bytes: usize,
    stdout_path: &Path,
    stderr_path: &Path,
    sink: Option<LogSinkRef>,
) -> Result<Outcome, String> {
    use std::io::BufRead;
    let mut writer = stream.try_clone().map_err(|err| err.to_string())?;
    // 读超时要在同一个 socket 上反复设置；BufReader 会拿走 stream，
    // 所以留一个 dup 出来的句柄专门改超时（dup 共享同一份 socket 选项）。
    let control = stream.try_clone().map_err(|err| err.to_string())?;
    let line = serde_json::to_string(request).map_err(|err| err.to_string())?;
    writer
        .write_all(line.as_bytes())
        .and_then(|_| writer.write_all(b"\n"))
        .and_then(|_| writer.flush())
        .map_err(|err| format!("向 guest 发送请求失败: {err}"))?;

    let mut reader = std::io::BufReader::new(stream);
    let mut stdout_file =
        std::fs::File::create(stdout_path).map_err(|err| format!("创建 stdout 快照失败: {err}"))?;
    let mut stderr_file =
        std::fs::File::create(stderr_path).map_err(|err| format!("创建 stderr 快照失败: {err}"))?;
    let mut artifact_entries: Vec<GuestFile> = Vec::new();
    let mut artifact_bytes: u64 = 0;
    let file_cap = max_output_bytes.saturating_add(1);
    let max_log_bytes = max_output_bytes.saturating_mul(2);
    let mut stdout_written = 0usize;
    let mut stderr_written = 0usize;
    let mut logged = 0usize;
    let mut announced = false;

    loop {
        let remaining = deadline.checked_duration_since(Instant::now());
        let Some(remaining) = remaining else {
            return Ok(Outcome::TimedOut);
        };
        let timeout = remaining.min(Duration::from_secs(5));
        // 每次读之前刷新超时：整体预算与「读不到就再等」是两件事。
        if control.set_read_timeout(Some(timeout)).is_err() {
            return Err("无法设置 vsock 读超时".to_string());
        }
        let mut line = String::new();
        match reader.read_line(&mut line) {
            Ok(0) => return Err("guest 在返回结果前关闭了 vsock 连接".to_string()),
            Ok(_) => {}
            Err(err)
                if matches!(
                    err.kind(),
                    std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut
                ) =>
            {
                if Instant::now() >= deadline {
                    return Ok(Outcome::TimedOut);
                }
                continue;
            }
            Err(err) => return Err(format!("读取 guest 帧失败: {err}")),
        }
        let frame: GuestFrame = serde_json::from_str(line.trim())
            .map_err(|err| format!("guest 帧不是合法 JSON: {err}"))?;
        match frame {
            GuestFrame::Log {
                stream: which,
                text,
            } => {
                let stream = if which == "stderr" {
                    "stderr"
                } else {
                    "stdout"
                };
                let (file, written) = if stream == "stderr" {
                    (&mut stderr_file, &mut stderr_written)
                } else {
                    (&mut stdout_file, &mut stdout_written)
                };
                write_line_capped(file, &text, written, file_cap);
                emit_log_line(
                    &sink,
                    stream,
                    &text,
                    &mut logged,
                    &mut announced,
                    max_log_bytes,
                );
            }
            GuestFrame::LogBytes {
                stream: which,
                data_hex,
            } => {
                let stream = if which == "stderr" {
                    "stderr"
                } else {
                    "stdout"
                };
                let (file, written) = if stream == "stderr" {
                    (&mut stderr_file, &mut stderr_written)
                } else {
                    (&mut stdout_file, &mut stdout_written)
                };
                // 原始字节原样落盘：是不是二进制由宿主侧的严格解码统一判定。
                // 十六进制坏了就当二进制处理——内容一样不能进协议。
                match hex::decode(&data_hex) {
                    Ok(bytes) => write_bytes_capped(file, &bytes, written, file_cap),
                    Err(_) => write_line_capped(file, BINARY_OUTPUT_NOTICE, written, file_cap),
                }
                // 流式日志里只放占位说明，绝不把字节带出去。
                emit_log_line(
                    &sink,
                    stream,
                    BINARY_OUTPUT_NOTICE,
                    &mut logged,
                    &mut announced,
                    max_log_bytes,
                );
            }
            GuestFrame::Result {
                exit_code,
                timed_out,
                artifacts,
                error,
            } => {
                if let Some(message) = error {
                    return Ok(Outcome::Rejected("executor_error", message));
                }
                for file in artifacts {
                    artifact_bytes += file.data_hex.len() as u64 / 2;
                    let total_limit = if max_total_artifact_bytes == 0 {
                        MAX_ARTIFACT_WIRE_BYTES
                    } else {
                        max_total_artifact_bytes.min(MAX_ARTIFACT_WIRE_BYTES)
                    };
                    if artifact_bytes > total_limit {
                        return Ok(Outcome::Rejected(
                            "executor_error",
                            format!("产物总量超过上限（{} MiB）", total_limit / 1024 / 1024),
                        ));
                    }
                    artifact_entries.push(file);
                }
                if artifact_entries.len() > max_artifacts {
                    artifact_entries.truncate(max_artifacts);
                }
                for file in &artifact_entries {
                    write_artifact(workspace, file, max_artifact_bytes)?;
                }
                if timed_out {
                    return Ok(Outcome::TimedOut);
                }
                return Ok(match exit_code {
                    Some(0) => Outcome::Succeeded(Some(0)),
                    Some(code) => Outcome::Failed(Some(code)),
                    None => Outcome::Rejected("executor_error", "guest 没有返回退出码".to_string()),
                });
            }
        }
    }
}

fn wait_or_kill(child: &mut Child, budget: Duration) -> Option<std::process::ExitStatus> {
    let deadline = Instant::now() + budget;
    loop {
        match child.try_wait() {
            Ok(Some(status)) => return Some(status),
            Ok(None) => {
                if Instant::now() >= deadline {
                    let _ = child.kill();
                    let _ = child.wait();
                    return None;
                }
                std::thread::sleep(Duration::from_millis(20));
            }
            Err(_) => return None,
        }
    }
}

/// 运行目录守卫：执行结束就删，避免 /tmp 里堆 VM 配置与串口日志。
struct RunDir(PathBuf);

impl Drop for RunDir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}
