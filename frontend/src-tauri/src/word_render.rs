use std::sync::Mutex;
use std::{
    fs,
    process::{Command, Stdio},
    time::{Duration, Instant},
};

static OFFICE: Mutex<()> = Mutex::new(());

#[cfg(windows)]
fn office(engine: &str, root: &std::path::Path) -> Result<(), String> {
    use std::os::windows::process::CommandExt;
    let shell = std::path::PathBuf::from(std::env::var_os("SystemRoot").ok_or("NO_WINDOWS")?)
        .join(r"System32\WindowsPowerShell\v1.0\powershell.exe");
    let mut child = Command::new(shell)
        .args([
            "-NoProfile",
            "-NonInteractive",
            "-STA",
            "-Command",
            include_str!("word_render.ps1"),
        ])
        .env("PRISM_DOC_ENGINE", engine)
        .current_dir(root)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .creation_flags(0x08000000)
        .spawn()
        .map_err(|_| "NO_SHELL")?;
    let start = Instant::now();
    loop {
        if let Ok(Some(status)) = child.try_wait() {
            return if status.success() {
                Ok(())
            } else {
                Err("RENDER_FAILED".into())
            };
        }
        if start.elapsed() > Duration::from_secs(if engine == "detect" { 10 } else { 60 }) {
            let _ = child.kill();
            let _ = child.wait();
            return Err("RENDER_TIMEOUT".into());
        }
        std::thread::sleep(Duration::from_millis(80));
    }
}

#[cfg(not(windows))]
fn office(_: &str, _: &std::path::Path) -> Result<(), String> {
    Err("NO_WINDOWS".into())
}

#[tauri::command]
pub async fn word_renderers() -> Vec<String> {
    tauri::async_runtime::spawn_blocking(|| -> Option<Vec<String>> {
        let dir = tempfile::tempdir().ok()?;
        office("detect", dir.path()).ok()?;
        let engines = fs::read_to_string(dir.path().join("engines.txt")).ok()?;
        Some(engines.lines().map(str::to_owned).collect())
    })
    .await
    .ok()
    .flatten()
    .unwrap_or_default()
}

#[tauri::command]
pub async fn render_word_local(
    request: tauri::ipc::Request<'_>,
) -> Result<tauri::ipc::Response, String> {
    let engine = match request
        .headers()
        .get("x-prism-engine")
        .and_then(|v| v.to_str().ok())
    {
        Some("word") => "word",
        Some("wps") => "wps",
        Some("libre") => "libre",
        _ => return Err("INVALID_ENGINE".into()),
    };
    render(request, engine, "docx").await
}

#[tauri::command]
pub async fn export_office_pdf(
    request: tauri::ipc::Request<'_>,
) -> Result<tauri::ipc::Response, String> {
    let extension = match request
        .headers()
        .get("x-prism-format")
        .and_then(|v| v.to_str().ok())
    {
        Some("xlsx") => "xlsx",
        Some("pptx") => "pptx",
        Some("vsdx") => "vsdx",
        _ => return Err("INVALID_FORMAT".into()),
    };
    render(request, extension, extension).await
}

async fn render(
    request: tauri::ipc::Request<'_>,
    engine: &'static str,
    extension: &'static str,
) -> Result<tauri::ipc::Response, String> {
    let tauri::ipc::InvokeBody::Raw(data) = request.body() else {
        return Err("INVALID_BODY".into());
    };
    if data.len() > 16 * 1024 * 1024 || !data.starts_with(b"PK\x03\x04") {
        return Err("INVALID_BODY".into());
    }
    let bytes = data.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let _guard = OFFICE.try_lock().map_err(|_| "OFFICE_BUSY")?;
        let dir = tempfile::tempdir().map_err(|_| "NO_TEMP")?;
        fs::write(dir.path().join(format!("draft.{extension}")), bytes)
            .map_err(|_| "WRITE_FAILED")?;
        office(engine, dir.path())?;
        let (file, signature): (&str, &[u8]) = if engine == "word" {
            ("pages.bin", b"PWR1")
        } else {
            ("draft.pdf", b"%PDF-")
        };
        let path = dir.path().join(file);
        if fs::metadata(&path).map_err(|_| "NO_PDF")?.len() > 128 * 1024 * 1024 {
            return Err("PDF_SIZE".to_string());
        }
        let pdf = fs::read(path).map_err(|_| "NO_PDF")?;
        if !pdf.starts_with(signature) {
            return Err("INVALID_PDF".to_string());
        }
        Ok(tauri::ipc::Response::new(pdf))
    })
    .await
    .map_err(|_| "WORKER_FAILED")?
}
