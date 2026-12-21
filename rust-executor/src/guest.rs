//! Firecracker guest 侧的 agent（只在 Linux 上编译）。
//!
//! 这个模块会被编进同一个二进制里，用 `agent-executor --guest-agent` 启动，
//! 由 `scripts/build-firecracker-initramfs.sh` 打包进 initramfs，作为 guest 的
//! `/init` 之后要跑的东西。
//!
//! # 为什么是「监听 + 被连」
//!
//! Firecracker 的 vsock 只支持**宿主连 guest**：宿主写好 `CONNECT <port>` 之后，
//! VMM 才去 guest 里找监听者。guest 主动连宿主（CID 2）这条路径 Firecracker
//! 没有实现，所以这里必须 `bind` 一个 AF_VSOCK 端口然后 `accept`。
//!
//! # 这一层不做的事
//!
//! - **不做超时**。超时由宿主掌握（到点直接销毁 VM）——guest 里的计时器
//!   在进程被挂起/时钟漂移时并不可信，而且「杀掉自己」本来就不如「宿主杀 VM」彻底。
//! - **不做鉴权**。通道只有宿主能连（guest 里没有回连能力），
//!   隔离边界是 VM 本身，不是这个协议。
//! - **不挂载任何宿主目录**。输入靠请求内联传进来，产物靠结果内联传回去。

use std::fs::File;
use std::io::{BufRead, BufReader, Read, Write};
use std::os::raw::{c_int, c_void};
use std::os::unix::io::FromRawFd;
use std::path::{Component, Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{Arc, Mutex};

use crate::firecracker::{
    GuestFile, GuestFrame, GuestRequest, GUEST_SCHEMA_VERSION, MAX_ARTIFACT_WIRE_BYTES,
};
use crate::hex;
use crate::protocol::decode_output;

const AF_VSOCK: c_int = 40;
const SOCK_STREAM: c_int = 1;
/// 宿主 CID 是 2；guest 监听时用 ANY，由 VMM 分配具体 CID。
const VMADDR_CID_ANY: u32 = u32::MAX;
/// `reboot(2)` 的魔法值（Linux `include/uapi/linux/reboot.h`）。
const RB_POWER_OFF: c_int = 0x4321_fedc;
/// 与宿主侧的 `DEFAULT_VSOCK_PORT` 保持一致。
const VSOCK_PORT: u32 = 52;
/// guest 侧的产物硬上限：宿主还会再校验一次，这里只是避免把内存打爆。
const GUEST_MAX_ARTIFACTS: usize = 50;
const GUEST_MAX_TOTAL_BYTES: u64 = 32 * 1024 * 1024;

#[repr(C)]
struct SockaddrVm {
    family: u16,
    reserved: u16,
    port: u32,
    cid: u32,
    flags: u8,
    zero: [u8; 3],
}

extern "C" {
    fn socket(domain: c_int, ty: c_int, protocol: c_int) -> c_int;
    fn bind(fd: c_int, addr: *const c_void, len: u32) -> c_int;
    fn listen(fd: c_int, backlog: c_int) -> c_int;
    fn accept(fd: c_int, addr: *mut c_void, len: *mut u32) -> c_int;
    fn close(fd: c_int) -> c_int;
    fn reboot(cmd: c_int) -> c_int;
}

/// `--guest-agent` 的入口。永远不返回：结束时直接 poweroff。
pub fn run() -> ! {
    let fd = unsafe { socket(AF_VSOCK, SOCK_STREAM, 0) };
    if fd < 0 {
        die("创建 AF_VSOCK 套接字失败（内核没编 virtio-vsock？）");
    }
    let addr = SockaddrVm {
        family: AF_VSOCK as u16,
        reserved: 0,
        port: VSOCK_PORT,
        cid: VMADDR_CID_ANY,
        flags: 0,
        zero: [0; 3],
    };
    let bind_result = unsafe {
        bind(
            fd,
            &addr as *const SockaddrVm as *const c_void,
            std::mem::size_of::<SockaddrVm>() as u32,
        )
    };
    if bind_result < 0 {
        die("bind(AF_VSOCK) 失败：端口被占用？");
    }
    if unsafe { listen(fd, 4) } < 0 {
        die("listen(AF_VSOCK) 失败");
    }

    let client = unsafe { accept(fd, std::ptr::null_mut(), std::ptr::null_mut()) };
    if client < 0 {
        die("accept(AF_VSOCK) 失败");
    }
    let stream = unsafe { File::from_raw_fd(client) };
    unsafe {
        close(fd);
    }

    let error = handle(stream);
    if let Some(message) = error {
        // 走到这里说明连请求都没解析成功；宿主只会看到「没有结果」，
        // 所以把原因同时写到串口（console.log）方便排查。
        let _ = writeln!(
            std::fs::OpenOptions::new()
                .append(true)
                .create(true)
                .open("/dev/console")
                .unwrap_or_else(|_| File::create("/dev/null").expect("dev null")),
            "agent error: {message}"
        );
    }
    poweroff()
}

/// 处理一次执行；返回 `Some(错误)` 表示连请求都没能开始。
fn handle(stream: File) -> Option<String> {
    let writer = match stream.try_clone() {
        Ok(writer) => Arc::new(Mutex::new(writer)),
        Err(err) => return Some(format!("复制 vsock 句柄失败: {err}")),
    };
    let mut reader = BufReader::new(stream);
    let mut line = String::new();
    if let Err(err) = reader.read_line(&mut line) {
        return Some(format!("读取请求失败: {err}"));
    }
    let request: GuestRequest = match serde_json::from_str(line.trim()) {
        Ok(request) => request,
        Err(err) => return Some(format!("请求不是合法 JSON: {err}")),
    };
    if request.schema_version != GUEST_SCHEMA_VERSION {
        return Some(format!(
            "guest 协议版本不匹配：期望 {GUEST_SCHEMA_VERSION}，收到 {}",
            request.schema_version
        ));
    }

    let outcome = execute(&request, &writer);
    let frame = match outcome {
        Ok((exit_code, artifacts)) => GuestFrame::Result {
            exit_code,
            timed_out: false,
            artifacts,
            error: None,
        },
        Err(message) => GuestFrame::Result {
            exit_code: None,
            timed_out: false,
            artifacts: Vec::new(),
            error: Some(message),
        },
    };
    send(&writer, &frame);
    None
}

/// 执行命令、回传输出与产物。
fn execute(
    request: &GuestRequest,
    writer: &Arc<Mutex<File>>,
) -> Result<(Option<i32>, Vec<GuestFile>), String> {
    if request.argv.is_empty() {
        return Err("argv 为空".to_string());
    }
    std::fs::create_dir_all(&request.cwd)
        .map_err(|err| format!("创建 {0} 失败: {err}", request.cwd))?;

    // 输入文件：只允许 workspace 下的相对路径。
    for file in &request.inputs {
        let target = safe_join(Path::new(&request.cwd), &file.path)?;
        if let Some(parent) = target.parent() {
            std::fs::create_dir_all(parent)
                .map_err(|err| format!("创建输入目录失败（{}）：{err}", parent.display()))?;
        }
        let bytes = hex::decode(&file.data_hex)?;
        std::fs::write(&target, bytes)
            .map_err(|err| format!("写入输入文件失败（{}）：{err}", target.display()))?;
    }

    let mut child = Command::new(&request.argv[0])
        .args(&request.argv[1..])
        .current_dir(&request.cwd)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|err| format!("启动命令失败（{}）：{err}", request.argv[0]))?;

    let stdout_task = spawn_pipe_reader(child.stdout.take(), "stdout", writer.clone());
    let stderr_task = spawn_pipe_reader(child.stderr.take(), "stderr", writer.clone());
    let status = child
        .wait()
        .map_err(|err| format!("等待命令退出失败: {err}"))?;
    let _ = stdout_task.join();
    let _ = stderr_task.join();

    let exit_code = match status.code() {
        Some(code) => code,
        None => {
            use std::os::unix::process::ExitStatusExt;
            // 被信号杀掉：按 shell 惯例编码成 128 + signal。
            128 + status.signal().unwrap_or(0)
        }
    };

    let artifacts = collect_artifacts(Path::new(&request.cwd).join("output").as_path())?;
    Ok((Some(exit_code), artifacts))
}

fn spawn_pipe_reader<R>(
    pipe: Option<R>,
    stream: &'static str,
    writer: Arc<Mutex<File>>,
) -> std::thread::JoinHandle<()>
where
    R: Read + Send + 'static,
{
    std::thread::spawn(move || {
        let Some(pipe) = pipe else { return };
        let mut reader = BufReader::new(pipe);
        let mut buffer = Vec::new();
        loop {
            buffer.clear();
            match reader.read_until(b'\n', &mut buffer) {
                Ok(0) => break,
                Ok(_) => {}
                Err(_) => break,
            }
            // 严格解码，不做有损转换：有损解码会把二进制变成 U+FFFD 乱码，
            // 宿主再判也就判不出「这是二进制」了。
            let decoded = decode_output(&buffer);
            if decoded.binary {
                // 原始字节原样传回宿主（十六进制），由宿主统一判定并落盘。
                send(
                    &writer,
                    &GuestFrame::LogBytes {
                        stream: stream.to_string(),
                        data_hex: hex::encode(&buffer),
                    },
                );
                continue;
            }
            let text = decoded.text.trim_end_matches(['\n', '\r']);
            if text.is_empty() {
                continue;
            }
            send(
                &writer,
                &GuestFrame::Log {
                    stream: stream.to_string(),
                    text: text.to_string(),
                },
            );
        }
    })
}

/// 收集 `output/` 下的普通文件（不跟随软链、限制深度与总量）。
fn collect_artifacts(root: &Path) -> Result<Vec<GuestFile>, String> {
    let mut out = Vec::new();
    let mut total: u64 = 0;
    walk(root, root, 0, &mut out, &mut total)?;
    Ok(out)
}

fn walk(
    root: &Path,
    dir: &Path,
    depth: usize,
    out: &mut Vec<GuestFile>,
    total: &mut u64,
) -> Result<(), String> {
    if depth > 8 || out.len() >= GUEST_MAX_ARTIFACTS {
        return Ok(());
    }
    let entries = match std::fs::read_dir(dir) {
        Ok(entries) => entries,
        Err(_) => return Ok(()),
    };
    let mut entries: Vec<_> = entries.flatten().collect();
    entries.sort_by_key(|entry| entry.file_name());
    for entry in entries {
        if out.len() >= GUEST_MAX_ARTIFACTS {
            return Ok(());
        }
        let path = entry.path();
        let meta = match std::fs::symlink_metadata(&path) {
            Ok(meta) => meta,
            Err(_) => continue,
        };
        if meta.file_type().is_symlink() {
            continue;
        }
        if meta.is_dir() {
            walk(root, &path, depth + 1, out, total)?;
            continue;
        }
        if !meta.is_file() {
            continue;
        }
        *total += meta.len();
        if *total > GUEST_MAX_TOTAL_BYTES || *total > MAX_ARTIFACT_WIRE_BYTES {
            return Err(format!(
                "产物总量超过上限（{} MiB）",
                GUEST_MAX_TOTAL_BYTES / 1024 / 1024
            ));
        }
        let relative = match path.strip_prefix(root) {
            Ok(relative) => relative.to_string_lossy().replace('\\', "/"),
            Err(_) => continue,
        };
        let bytes = std::fs::read(&path)
            .map_err(|err| format!("读取产物失败（{}）：{err}", path.display()))?;
        out.push(GuestFile {
            path: format!("output/{relative}"),
            data_hex: hex::encode(&bytes),
        });
    }
    Ok(())
}

/// 把相对路径安全地拼到 workspace 下。拒绝绝对路径、`..`、盘符。
fn safe_join(base: &Path, relative: &str) -> Result<PathBuf, String> {
    if relative.is_empty()
        || relative.starts_with('/')
        || relative.contains('\\')
        || relative.contains(':')
    {
        return Err(format!("输入路径必须是相对 POSIX 路径：{relative}"));
    }
    let mut target = base.to_path_buf();
    for component in Path::new(relative).components() {
        match component {
            Component::Normal(part) => target.push(part),
            _ => return Err(format!("输入路径含有非法片段：{relative}")),
        }
    }
    Ok(target)
}

fn send(writer: &Arc<Mutex<File>>, frame: &GuestFrame) {
    let Ok(line) = serde_json::to_string(frame) else {
        return;
    };
    if let Ok(mut file) = writer.lock() {
        let _ = file.write_all(line.as_bytes());
        let _ = file.write_all(b"\n");
        let _ = file.flush();
    }
}

/// 把消息写到串口（宿主会把它收集进 console.log）并关机。
fn die(message: &str) -> ! {
    if let Ok(mut console) = std::fs::OpenOptions::new()
        .append(true)
        .create(true)
        .open("/dev/console")
    {
        let _ = writeln!(console, "agent fatal: {message}");
    }
    poweroff()
}

fn poweroff() -> ! {
    unsafe {
        reboot(RB_POWER_OFF);
    }
    // reboot 失败（极少见：没有 CAP_SYS_BOOT）就停住，让宿主在超时后销毁 VM。
    loop {
        std::thread::sleep(std::time::Duration::from_secs(1));
    }
}
