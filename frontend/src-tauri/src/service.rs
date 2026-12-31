use std::{
    fs,
    io::{Read, Write},
    net::{TcpListener, TcpStream},
    path::Path,
    process::Child,
    sync::Mutex,
    thread,
    time::{Duration, Instant},
};
use tauri::Manager;
const ADDRESS: &str = "127.0.0.1:18765";
const LOG_LIMIT: u64 = 8 * 1024 * 1024;

pub fn rotate(path: &Path) -> std::io::Result<()> {
    if path.metadata().is_ok_and(|m| m.len() >= LOG_LIMIT) {
        fs::rename(path, path.with_extension("log.1"))?;
    }
    Ok(())
}

#[derive(Default)]
pub struct Supervisor(Mutex<Process>);
#[derive(Default)]
struct Process {
    child: Option<Child>,
    started: Option<Instant>,
    retries: u8,
    enabled: bool,
    closing: bool,
    status: &'static str,
}

impl Process {
    fn start(&mut self, app: &tauri::AppHandle) {
        if self.closing || self.child.is_some() {
            return;
        }
        self.enabled = true;
        self.status = if TcpListener::bind(ADDRESS).is_err() {
            "occupied"
        } else {
            match super::start_embedded_backend(app) {
                Ok(child) => {
                    self.child = Some(child);
                    self.started = Some(Instant::now());
                    "starting"
                }
                Err(error) => {
                    eprintln!("Prism backend: {error}");
                    "failed"
                }
            }
        };
    }
    fn stop(&mut self) -> Result<(), String> {
        self.enabled = false;
        if let Some(child) = self.child.as_mut() {
            if let Some(mut input) = child.stdin.take() {
                let _ = input.write_all(b"\n");
            }
            let until = Instant::now() + Duration::from_secs(7);
            while child.try_wait().map_err(|e| e.to_string())?.is_none() {
                if Instant::now() >= until {
                    child.kill().map_err(|e| e.to_string())?;
                    child.wait().map_err(|e| e.to_string())?;
                    break;
                }
                thread::sleep(Duration::from_millis(80));
            }
        }
        self.child = None;
        self.started = None;
        self.status = "stopped";
        Ok(())
    }
}
fn managed() -> bool {
    cfg!(feature = "standalone")
        && !cfg!(debug_assertions)
        && std::env::var("OAOS_DESKTOP_EMBEDDED_BACKEND").as_deref() != Ok("0")
}
fn healthy() -> bool {
    let timeout = Duration::from_millis(800);
    let Ok(mut stream) = TcpStream::connect_timeout(&ADDRESS.parse().unwrap(), timeout) else {
        return false;
    };
    let mut line = [0; 12];
    stream.set_read_timeout(Some(timeout)).is_ok()
        && stream.set_write_timeout(Some(timeout)).is_ok()
        && stream
            .write_all(b"GET /health HTTP/1.0\r\nHost: 127.0.0.1:18765\r\n\r\n")
            .is_ok()
        && stream.read_exact(&mut line).is_ok()
        && line.ends_with(b" 200")
}

pub fn watch(app: tauri::AppHandle) {
    if !managed() {
        return;
    }
    thread::spawn(move || {
        let state = app.state::<Supervisor>();
        if let Ok(mut p) = state.0.lock() {
            p.start(&app);
        }
        loop {
            thread::sleep(Duration::from_secs(3));
            let Ok(mut p) = state.0.lock() else { break };
            if p.closing {
                break;
            }
            if !p.enabled {
                continue;
            }
            if let Some(child) = p.child.as_mut() {
                match child.try_wait() {
                    Ok(None) => {
                        if healthy() {
                            p.status = "ready"
                        } else if p.started.is_some_and(|t| t.elapsed().as_secs() > 60) {
                            p.status = "unhealthy"
                        }
                        continue;
                    }
                    Err(_) => {
                        p.status = "unhealthy";
                        continue;
                    }
                    Ok(Some(_)) => {
                        p.child = None;
                        p.status = "failed";
                    }
                }
            }
            if p.retries < 3 && p.status == "failed" {
                p.retries += 1;
                p.start(&app);
            }
        }
    });
}

pub fn shutdown(app: &tauri::AppHandle) {
    let state = app.state::<Supervisor>();
    if let Ok(mut p) = state.0.lock() {
        p.closing = true;
        let _ = p.stop();
    };
}

#[derive(serde::Serialize)]
pub struct Report {
    status: &'static str,
    pid: Option<u32>,
    retries: u8,
    uptime: u64,
}
#[tauri::command]
pub async fn desktop_service(app: tauri::AppHandle, action: String) -> Result<Report, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let state = app.state::<Supervisor>();
        let mut p = state.0.lock().map_err(|_| "SERVICE_LOCK")?;
        if action != "status" {
            if !managed() || p.closing {
                return Err("UNMANAGED".into());
            }
            match action.as_str() {
                "stop" => p.stop()?,
                "start" | "restart" => {
                    if action == "restart" {
                        p.stop()?;
                    }
                    p.retries = 0;
                    p.start(&app);
                }
                _ => return Err("INVALID_ACTION".into()),
            }
        }
        Ok(Report {
            status: if !managed() {
                "external"
            } else if p.status.is_empty() {
                "starting"
            } else {
                p.status
            },
            pid: p.child.as_ref().map(Child::id),
            retries: p.retries,
            uptime: if p.child.is_some() {
                p.started.map_or(0, |t| t.elapsed().as_secs())
            } else {
                0
            },
        })
    })
    .await
    .map_err(|e| e.to_string())?
}
#[tauri::command]
pub fn open_log_folder(app: tauri::AppHandle) -> Result<(), String> {
    use tauri_plugin_opener::OpenerExt;
    let path = app.path().app_data_dir().map_err(|e| e.to_string())?;
    app.opener()
        .open_path(path.to_string_lossy(), None::<&str>)
        .map_err(|e| e.to_string())
}

#[test]
fn rotates_only_large_logs() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("backend.log");
    fs::write(&path, b"short").unwrap();
    rotate(&path).unwrap();
    assert!(path.exists());
    fs::File::create(&path).unwrap().set_len(LOG_LIMIT).unwrap();
    rotate(&path).unwrap();
    assert!(path.with_extension("log.1").exists());
}

#[cfg(windows)]
#[test]
fn shutdown_reaps_managed_child() {
    use std::os::windows::process::CommandExt;
    use std::process::{Command, Stdio};
    let child = Command::new("powershell.exe")
        .args([
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "[Console]::ReadLine()",
        ])
        .creation_flags(0x08000000)
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .spawn()
        .unwrap();
    let mut p = Process {
        enabled: true,
        child: Some(child),
        ..Process::default()
    };
    p.stop().unwrap();
    assert!(p.child.is_none() && !p.enabled);
    assert_eq!(p.status, "stopped");
    p.stop().unwrap();
}

#[test]
fn desktop_edition_matches_service_policy() {
    assert_eq!(
        super::client_info().standalone,
        cfg!(feature = "standalone")
    );
    if !cfg!(feature = "standalone") {
        assert!(!managed());
    }
}
