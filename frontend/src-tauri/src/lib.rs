use serde::{Deserialize, Serialize};
use tauri::Manager;
mod diagnostics;
mod service;
mod storage;
mod word_render;
use std::sync::Mutex;

#[derive(Default)]
struct KnowledgeGrant(Mutex<std::collections::HashSet<std::path::PathBuf>>);

use std::process::{Child, Command, Stdio};

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct ClientInfo {
    standalone: bool,
    name: &'static str,
    version: &'static str,
    tauri_version: &'static str,
    platform: &'static str,
    arch: &'static str,
}

const KNOWLEDGE_DIRECTORY_MAX_FILES: usize = 500;
const KNOWLEDGE_FILE_MAX_BYTES: u64 = 5 * 1024 * 1024;

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct LocalKnowledgeFile {
    relative_path: String,
    size: u64,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct SkippedKnowledgeFile {
    relative_path: String,
    reason: &'static str,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct LocalKnowledgeDirectory {
    path: String,
    files: Vec<LocalKnowledgeFile>,
    skipped_files: usize,
    skipped_entries: Vec<SkippedKnowledgeFile>,
    truncated: bool,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct ReadLocalKnowledgeFileRequest {
    root: String,
    relative_path: String,
}

fn supported_knowledge_file(path: &std::path::Path) -> bool {
    let extension = path
        .extension()
        .and_then(|value| value.to_str())
        .unwrap_or_default()
        .to_ascii_lowercase();
    matches!(
        extension.as_str(),
        "txt"
            | "md"
            | "csv"
            | "log"
            | "html"
            | "htm"
            | "pdf"
            | "docx"
            | "xlsx"
            | "ppt"
            | "pptx"
            | "png"
            | "jpg"
            | "jpeg"
            | "tif"
            | "tiff"
            | "bmp"
    )
}

fn collect_knowledge_files(
    root: &std::path::Path,
    directory: &std::path::Path,
    files: &mut Vec<LocalKnowledgeFile>,
    skipped: &mut usize,
    skipped_entries: &mut Vec<SkippedKnowledgeFile>,
    truncated: &mut bool,
) -> Result<(), String> {
    let entries = std::fs::read_dir(directory).map_err(|error| error.to_string())?;
    for entry in entries {
        let entry = entry.map_err(|error| error.to_string())?;
        let file_type = entry.file_type().map_err(|error| error.to_string())?;
        let path = entry.path();
        if file_type.is_dir() {
            collect_knowledge_files(root, &path, files, skipped, skipped_entries, truncated)?;
            continue;
        }
        let relative_path = path
            .strip_prefix(root)
            .map_err(|error| error.to_string())?
            .to_string_lossy()
            .replace('\\', "/");
        let reason = if file_type.is_symlink() {
            "symlink"
        } else if !file_type.is_file() || !supported_knowledge_file(&path) {
            "unsupported"
        } else {
            let size = entry.metadata().map_err(|error| error.to_string())?.len();
            if size > KNOWLEDGE_FILE_MAX_BYTES {
                "too_large"
            } else if files.len() >= KNOWLEDGE_DIRECTORY_MAX_FILES {
                *truncated = true;
                "file_limit"
            } else {
                files.push(LocalKnowledgeFile {
                    relative_path,
                    size,
                });
                continue;
            }
        };
        *skipped += 1;
        if skipped_entries.len() < KNOWLEDGE_DIRECTORY_MAX_FILES {
            skipped_entries.push(SkippedKnowledgeFile {
                relative_path,
                reason,
            });
        }
    }
    Ok(())
}

#[tauri::command]
async fn choose_knowledge_directory(
    app: tauri::AppHandle,
) -> Result<Option<LocalKnowledgeDirectory>, String> {
    use tauri_plugin_dialog::DialogExt;

    let dialog_app = app.clone();
    let folder = tauri::async_runtime::spawn_blocking(move || {
        dialog_app.dialog().file().blocking_pick_folder()
    })
    .await
    .map_err(|error| error.to_string())?;
    let Some(folder) = folder else {
        return Ok(None);
    };
    let path = folder
        .into_path()
        .map_err(|error| error.to_string())?
        .canonicalize()
        .map_err(|error| error.to_string())?;
    if !path.is_dir() {
        return Err("Directory does not exist".into());
    }
    let mut files = Vec::new();
    let mut skipped_files = 0;
    let mut skipped_entries = Vec::new();
    let mut truncated = false;
    collect_knowledge_files(
        &path,
        &path,
        &mut files,
        &mut skipped_files,
        &mut skipped_entries,
        &mut truncated,
    )?;
    files.sort_by(|left, right| left.relative_path.cmp(&right.relative_path));
    let mut grants = app
        .state::<KnowledgeGrant>()
        .inner()
        .0
        .lock()
        .map_err(|_| "GRANT_LOCK")?;
    *grants = files
        .iter()
        .map(|item| path.join(&item.relative_path))
        .collect();
    Ok(Some(LocalKnowledgeDirectory {
        path: path.to_string_lossy().to_string(),
        files,
        skipped_files,
        skipped_entries,
        truncated,
    }))
}

#[tauri::command]
fn read_local_knowledge_file(
    grant: tauri::State<'_, KnowledgeGrant>,
    request: ReadLocalKnowledgeFileRequest,
) -> Result<Vec<u8>, String> {
    read_granted_file(&grant, request)
}

fn read_granted_file(
    grant: &KnowledgeGrant,
    request: ReadLocalKnowledgeFileRequest,
) -> Result<Vec<u8>, String> {
    let root = std::path::PathBuf::from(request.root)
        .canonicalize()
        .map_err(|error| error.to_string())?;
    if !root.is_dir() {
        return Err("Directory does not exist".into());
    }
    let relative = std::path::Path::new(&request.relative_path);
    if relative.is_absolute() {
        return Err("File must be relative to the selected directory".into());
    }
    let file = root
        .join(relative)
        .canonicalize()
        .map_err(|error| error.to_string())?;
    if !file.starts_with(&root) || !file.is_file() || !supported_knowledge_file(&file) {
        return Err("File is outside the selected directory or unsupported".into());
    }
    if !grant.0.lock().map_err(|_| "GRANT_LOCK")?.contains(&file) {
        return Err("FILE_NOT_SELECTED".into());
    }
    let size = file.metadata().map_err(|error| error.to_string())?.len();
    if size > KNOWLEDGE_FILE_MAX_BYTES {
        return Err("File exceeds the 5 MB limit".into());
    }
    use std::io::Read;
    let mut bytes = Vec::new();
    std::fs::File::open(file)
        .and_then(|f| f.take(KNOWLEDGE_FILE_MAX_BYTES + 1).read_to_end(&mut bytes))
        .map_err(|error| error.to_string())?;
    if bytes.len() as u64 > KNOWLEDGE_FILE_MAX_BYTES {
        return Err("File exceeds the 5 MB limit".into());
    }
    Ok(bytes)
}

/// Small, dependency-free command used by the settings page to show native
/// runtime information.
#[tauri::command]
fn client_info() -> ClientInfo {
    ClientInfo {
        standalone: cfg!(feature = "standalone"),
        name: "Prism Desktop",
        version: env!("CARGO_PKG_VERSION"),
        tauri_version: tauri::VERSION,
        platform: std::env::consts::OS,
        arch: std::env::consts::ARCH,
    }
}

fn start_embedded_backend(app: &tauri::AppHandle) -> Result<Child, Box<dyn std::error::Error>> {
    let data_dir = app.path().app_data_dir()?;
    let artifacts = data_dir.join("artifacts");
    let model_catalog = data_dir.join("model-catalog");
    std::fs::create_dir_all(&artifacts)?;
    std::fs::create_dir_all(&model_catalog)?;

    let db_path = data_dir.join("agent_platform.db");
    let database_url = format!("sqlite:///{}", db_path.to_string_lossy().replace('\\', "/"));

    let executable = std::env::current_exe()?.with_file_name(format!(
        "agent-platform-backend{}",
        std::env::consts::EXE_SUFFIX
    ));
    service::rotate(&data_dir.join("backend.log"))?;
    let log = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(data_dir.join("backend.log"))?;
    let mut command = Command::new(executable);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000);
    }
    command
        .stdin(Stdio::piped())
        .stdout(log.try_clone()?)
        .stderr(log)
        .env(
            "LOCAL_DIRECTORY_CONFIG_FILE",
            app.path()
                .app_config_dir()?
                .join("local-directory.txt")
                .to_string_lossy()
                .into_owned(),
        )
        .env(
            "OAOS_DESKTOP_DATA_DIR",
            data_dir.to_string_lossy().to_string(),
        )
        .env("OAOS_DESKTOP_PORT", "18765")
        .env("OAOS_DESKTOP_HOST", "127.0.0.1")
        .env("OAOS_DESKTOP_MANAGED", "1")
        .env("DATABASE_URL", database_url)
        .env("ARTIFACT_DIR", artifact_directory(app)?)
        .env(
            "LOCAL_MODEL_CATALOG_PATH",
            model_catalog
                .join("catalog.sqlite3")
                .to_string_lossy()
                .to_string(),
        )
        .env("AUTH_ENABLED", "true")
        .env("BOOTSTRAP_ADMIN_USERNAME", "admin")
        .env_remove("BOOTSTRAP_ADMIN_PASSWORD")
        .env_remove("BOOTSTRAP_ADMIN_PASSWORD_FILE");

    Ok(command.spawn()?)
}

fn prepare_default_directory(path: &std::path::Path) -> std::io::Result<()> {
    std::fs::create_dir_all(path)?;
    let metadata = std::fs::symlink_metadata(path)?;
    if !metadata.file_type().is_dir() {
        return Err(std::io::Error::other(
            "Default local path is not a regular directory",
        ));
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        if metadata.file_attributes() & 0x400 != 0 {
            return Err(std::io::Error::other(
                "Default local directory is redirected",
            ));
        }
    }
    let timestamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let probe = path.join(format!(
        ".prism-write-check-{}-{timestamp}",
        std::process::id()
    ));
    let file = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&probe)?;
    drop(file);
    std::fs::remove_file(probe)
}

fn artifact_directory(app: &tauri::AppHandle) -> Result<String, String> {
    let file = app
        .path()
        .app_config_dir()
        .map_err(|error| error.to_string())?
        .join("artifact-directory.txt");
    match std::fs::read_to_string(&file) {
        Ok(path) if !path.is_empty() => return Ok(path),
        Ok(_) => {}
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
        Err(error) => return Err(error.to_string()),
    }
    let path = default_prism_directory(app)?;
    if let Some(config) = file.parent() {
        std::fs::create_dir_all(config).map_err(|error| error.to_string())?;
    }
    storage::atomic_write(&file, path.as_bytes()).map_err(|error| error.to_string())?;
    Ok(path)
}

fn default_prism_directory(app: &tauri::AppHandle) -> Result<String, String> {
    let home = || {
        app.path()
            .home_dir()
            .map(|path| path.join(".prism"))
            .map_err(|error| error.to_string())
    };
    #[cfg(windows)]
    let default = {
        let preferred = std::path::PathBuf::from(r"C:\.prism");
        if prepare_default_directory(&preferred).is_ok() {
            preferred
        } else {
            let fallback = home()?;
            prepare_default_directory(&fallback).map_err(|error| error.to_string())?;
            fallback
        }
    };
    #[cfg(not(windows))]
    let default = {
        let path = home()?;
        prepare_default_directory(&path).map_err(|error| error.to_string())?;
        path
    };
    default
        .into_os_string()
        .into_string()
        .map_err(|_| "Invalid folder path".to_string())
}

#[tauri::command]
fn get_artifact_directory(app: tauri::AppHandle) -> Result<Option<String>, String> {
    artifact_directory(&app).map(Some)
}

#[tauri::command]
async fn choose_artifact_directory(app: tauri::AppHandle) -> Result<Option<String>, String> {
    use tauri_plugin_dialog::DialogExt;

    let dialog_app = app.clone();
    let folder = tauri::async_runtime::spawn_blocking(move || {
        dialog_app.dialog().file().blocking_pick_folder()
    })
    .await
    .map_err(|error| error.to_string())?;
    let Some(folder) = folder else {
        return Ok(None);
    };
    let path = folder.into_path().map_err(|error| error.to_string())?;
    if !path.is_absolute() || !path.is_dir() {
        return Err("Directory does not exist".into());
    }
    let path = path
        .into_os_string()
        .into_string()
        .map_err(|_| "Invalid folder path")?;
    let config = app
        .path()
        .app_config_dir()
        .map_err(|error| error.to_string())?;
    std::fs::create_dir_all(&config).map_err(|error| error.to_string())?;
    storage::atomic_write(&config.join("artifact-directory.txt"), path.as_bytes())
        .map_err(|error| error.to_string())?;
    Ok(Some(path))
}

#[tauri::command]
fn open_artifact_directory(app: tauri::AppHandle) -> Result<(), String> {
    use tauri_plugin_opener::OpenerExt;

    let path = get_artifact_directory(app.clone())?.ok_or("No directory selected")?;
    let directory = std::path::Path::new(&path);
    if !directory.is_absolute() || !directory.is_dir() {
        return Err("Directory does not exist".into());
    }
    app.opener()
        .open_path(path, None::<&str>)
        .map_err(|error| error.to_string())
}

#[tauri::command]
fn reveal_result_file(
    app: tauri::AppHandle,
    agent_id: Option<String>,
    path: String,
) -> Result<(), String> {
    use std::path::{Component, Path};
    use tauri_plugin_opener::OpenerExt;

    let root = match agent_id {
        Some(id) => agent_directories(&app)?
            .paths
            .remove(&id)
            .ok_or("Missing workspace")?,
        None => artifact_directory(&app)?,
    };
    let relative = Path::new(&path);
    if !Path::new(&root).is_absolute()
        || !relative
            .components()
            .all(|c| matches!(c, Component::Normal(_)))
    {
        return Err("Invalid result path".into());
    }
    let root = std::fs::canonicalize(root).map_err(|e| e.to_string())?;
    let file = root
        .join(relative)
        .canonicalize()
        .map_err(|e| e.to_string())?;
    if !file.starts_with(&root) || !file.is_file() {
        return Err("Invalid result file".into());
    }
    app.opener()
        .reveal_item_in_dir(file)
        .map_err(|e| e.to_string())
}

// The backend reads only string entries. Keep selection metadata separate from grants.
#[derive(Default, Deserialize, Serialize)]
struct AgentDirectories {
    #[serde(default, rename = "__user_selected__")]
    selected: std::collections::BTreeMap<String, bool>,
    #[serde(flatten)]
    paths: std::collections::HashMap<String, String>,
}

impl AgentDirectories {
    fn chat_path(&self, id: &str, home: Option<std::path::PathBuf>) -> Option<String> {
        let path = self.paths.get(id)?;
        let selected = self.selected.get(id).copied().unwrap_or_else(|| {
            // Older versions recorded the path without its source.
            let dir = std::path::Path::new(path);
            dir != std::path::Path::new(r"C:\.prism")
                && !home.is_some_and(|root| root.join(".prism") == dir)
        });
        selected.then(|| path.clone())
    }
}

#[test]
fn studio_defaults_are_not_chat_selections() {
    let mut dirs: AgentDirectories =
        serde_json::from_str(r#"{"a":"C:\\.prism","b":"D:/work"}"#).unwrap();
    assert_eq!(dirs.chat_path("a", None), None);
    assert_eq!(dirs.chat_path("b", None).as_deref(), Some("D:/work"));
    dirs.selected.insert("a".into(), true);
    dirs.selected.insert("b".into(), false);
    let saved = serde_json::to_value(dirs).unwrap();
    assert_eq!(saved["b"], "D:/work");
    let restored: AgentDirectories = serde_json::from_value(saved).unwrap();
    assert_eq!(restored.chat_path("a", None).as_deref(), Some(r"C:\.prism"));
    assert_eq!(restored.chat_path("b", None), None);
}

fn agent_directories(app: &tauri::AppHandle) -> Result<AgentDirectories, String> {
    let file = app
        .path()
        .app_config_dir()
        .map_err(|error| error.to_string())?
        .join("local-directory.txt");
    let text = match std::fs::read_to_string(file) {
        Ok(text) => text,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(Default::default()),
        Err(error) => return Err(error.to_string()),
    };
    serde_json::from_str(&text).or_else(|_| Ok(Default::default()))
}

fn save_agent_directories(
    app: &tauri::AppHandle,
    directories: &AgentDirectories,
) -> Result<(), String> {
    let config = app
        .path()
        .app_config_dir()
        .map_err(|error| error.to_string())?;
    std::fs::create_dir_all(&config).map_err(|error| error.to_string())?;
    let text = serde_json::to_string_pretty(directories).map_err(|error| error.to_string())?;
    storage::atomic_write(&config.join("local-directory.txt"), text.as_bytes())
        .map_err(|error| error.to_string())
}

#[tauri::command]
fn get_agent_work_directory(
    app: tauri::AppHandle,
    agent_id: String,
) -> Result<Option<String>, String> {
    Ok(agent_directories(&app)?.chat_path(&agent_id, app.path().home_dir().ok()))
}

#[tauri::command]
fn ensure_agent_work_directory(app: tauri::AppHandle, agent_id: String) -> Result<String, String> {
    let mut directories = agent_directories(&app)?;
    if let Some(path) = directories.paths.get(&agent_id) {
        let directory = std::path::Path::new(path);
        #[cfg(windows)]
        let is_default = directory == std::path::Path::new(r"C:\.prism");
        #[cfg(not(windows))]
        let is_default = app
            .path()
            .home_dir()
            .is_ok_and(|home| home.join(".prism") == directory);
        if is_default {
            prepare_default_directory(directory).map_err(|error| error.to_string())?;
        }
        return Ok(path.clone());
    }
    let path = default_prism_directory(&app)?;
    directories.selected.insert(agent_id.clone(), false);
    directories.paths.insert(agent_id, path.clone());
    save_agent_directories(&app, &directories)?;
    Ok(path)
}

#[tauri::command]
async fn choose_agent_work_directory(
    app: tauri::AppHandle,
    agent_id: String,
) -> Result<Option<String>, String> {
    use tauri_plugin_dialog::DialogExt;
    let dialog_app = app.clone();
    let folder = tauri::async_runtime::spawn_blocking(move || {
        dialog_app.dialog().file().blocking_pick_folder()
    })
    .await
    .map_err(|error| error.to_string())?;
    let Some(folder) = folder else {
        return Ok(None);
    };
    let path = folder.into_path().map_err(|error| error.to_string())?;
    if !path.is_absolute() || !path.is_dir() {
        return Err("Directory does not exist".into());
    }
    let path = path
        .into_os_string()
        .into_string()
        .map_err(|_| "Invalid folder path")?;
    let mut directories = agent_directories(&app)?;
    directories.selected.insert(agent_id.clone(), true);
    directories.paths.insert(agent_id, path.clone());
    save_agent_directories(&app, &directories)?;
    Ok(Some(path))
}

#[tauri::command]
fn remove_agent_work_directory(app: tauri::AppHandle, agent_id: String) -> Result<(), String> {
    let mut directories = agent_directories(&app)?;
    directories.selected.remove(&agent_id);
    directories.paths.remove(&agent_id);
    save_agent_directories(&app, &directories)
}

#[cfg(not(target_os = "windows"))]
fn deliver_approval_notification(
    app: &tauri::AppHandle,
    title: &str,
    body: &str,
) -> Result<(), String> {
    use tauri_plugin_notification::NotificationExt;

    app.notification()
        .builder()
        .title(title)
        .body(body)
        .show()
        .map_err(|error| error.to_string())
}

#[cfg(target_os = "windows")]
fn deliver_approval_notification(
    app: &tauri::AppHandle,
    title: &str,
    body: &str,
) -> Result<(), String> {
    let mut notification = notify_rust::Notification::new();
    notification.summary(title).body(body);
    // An unpackaged development build uses the Windows sender provided by notify-rust.
    if !tauri::is_dev() {
        notification.app_id(&app.config().identifier);
    }
    notification
        .show()
        .map(|_| ())
        .map_err(|error| error.to_string())
}

#[tauri::command]
async fn show_approval_notification(
    app: tauri::AppHandle,
    title: String,
    body: String,
) -> Result<(), String> {
    static LAST: Mutex<Option<(String, String, std::time::Instant)>> = Mutex::new(None);
    {
        let mut last = LAST.lock().map_err(|_| "NOTIFICATION_LOCK")?;
        if last
            .as_ref()
            .is_some_and(|(t, b, at)| t == &title && b == &body && at.elapsed().as_secs() < 5)
        {
            return Ok(());
        }
        *last = Some((title.clone(), body.clone(), std::time::Instant::now()));
    }
    if let Some(window) = app.get_webview_window("main") {
        if !window.is_focused().unwrap_or(false) {
            let _ = window.request_user_attention(Some(tauri::UserAttentionType::Informational));
        }
    }
    tauri::async_runtime::spawn_blocking(move || {
        if let Err(error) = deliver_approval_notification(&app, &title, &body) {
            eprintln!("Prism approval notification failed: {error}");
            use tauri_plugin_dialog::DialogExt;
            app.dialog().message(body).title(title).show(|_| {});
        }
    })
    .await
    .map_err(|error| error.to_string())
}

#[cfg(target_os = "windows")]
fn install_background_menu(app: &tauri::AppHandle) -> tauri::Result<()> {
    use tauri::menu::{CheckMenuItem, Menu, MenuItem};
    use tauri::tray::TrayIconBuilder;

    let Some(icon) = app.default_window_icon() else {
        return Ok(());
    };
    let show = MenuItem::with_id(app, "prism-show", "打开 Prism", true, None::<&str>)?;
    let keep = CheckMenuItem::with_id(
        app,
        "prism-keep",
        "关闭窗口时在后台运行",
        true,
        false,
        None::<&str>,
    )?;
    let exit = MenuItem::with_id(
        app,
        "prism-exit",
        "退出 Prism（停止本地服务）",
        true,
        None::<&str>,
    )?;
    let menu = Menu::with_items(app, &[&show, &keep, &exit])?;
    TrayIconBuilder::with_id("prism-jobs")
        .icon(icon.clone())
        .tooltip("Prism")
        .menu(&menu)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "prism-show" => {
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.show();
                    let _ = window.unminimize();
                    let _ = window.set_focus();
                }
            }
            "prism-exit" => app.exit(0),
            _ => {}
        })
        .build(app)?;
    if let Some(window) = app.get_webview_window("main") {
        let target = window.clone();
        window.on_window_event(move |event| {
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                if keep.is_checked().unwrap_or(false) && target.hide().is_ok() {
                    api.prevent_close();
                }
            }
        });
    }
    Ok(())
}

#[tauri::command]
async fn save_result_file(
    app: tauri::AppHandle,
    request: tauri::ipc::Request<'_>,
) -> Result<Option<String>, String> {
    use tauri_plugin_dialog::DialogExt;

    let tauri::ipc::InvokeBody::Raw(payload) = request.body() else {
        return Err("Expected binary download".into());
    };
    let end = payload
        .iter()
        .position(|&b| b == 0)
        .ok_or("Missing filename")?;
    let name = std::str::from_utf8(&payload[..end]).map_err(|e| e.to_string())?;
    if name.is_empty() || matches!(name, "." | "..") || name.contains(['/', '\\', ':']) {
        return Err("Invalid filename".into());
    }
    let name = name.to_owned();
    let bytes = payload[end + 1..].to_vec();
    tauri::async_runtime::spawn_blocking(move || {
        let Some(file) = app.dialog().file().set_file_name(name).blocking_save_file() else {
            return Ok(None);
        };
        let path = file.into_path().map_err(|e| e.to_string())?;
        storage::atomic_write(&path, &bytes).map_err(|e| e.to_string())?;
        Ok(Some(path.to_string_lossy().into_owned()))
    })
    .await
    .map_err(|e| e.to_string())?
}

#[tauri::command]
async fn save_word_document(
    app: tauri::AppHandle,
    bytes: Vec<u8>,
) -> Result<Option<String>, String> {
    use tauri_plugin_dialog::DialogExt;

    tauri::async_runtime::spawn_blocking(move || {
        let Some(file) = app
            .dialog()
            .file()
            .add_filter("Word", &["docx"])
            .set_file_name("reply.docx")
            .blocking_save_file()
        else {
            return Ok(None);
        };
        let path = file.into_path().map_err(|error| error.to_string())?;
        if !path
            .extension()
            .is_some_and(|ext| ext.eq_ignore_ascii_case("docx"))
        {
            return Err("Expected a .docx file".to_string());
        }
        storage::atomic_write(&path, &bytes).map_err(|error| error.to_string())?;
        Ok(Some(path.to_string_lossy().into_owned()))
    })
    .await
    .map_err(|error| error.to_string())?
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    use tauri_plugin_window_state::StateFlags;
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.show();
                let _ = window.unminimize();
                let _ = window.set_focus();
            }
        }))
        .plugin(
            tauri_plugin_window_state::Builder::default()
                .with_state_flags(StateFlags::SIZE | StateFlags::POSITION | StateFlags::MAXIMIZED)
                .build(),
        )
        .manage(KnowledgeGrant::default())
        .manage(service::Supervisor::default())
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_notification::init())
        .setup(|_app| {
            #[cfg(target_os = "windows")]
            if let Err(error) = install_background_menu(_app.handle()) {
                eprintln!("Prism tray unavailable: {error}");
            }
            if let Err(error) = artifact_directory(_app.handle()) {
                eprintln!("failed to initialize the Prism artifact folder: {error}");
            }
            service::watch(_app.handle().clone());
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            client_info,
            service::desktop_service,
            diagnostics::desktop_diagnostics,
            service::open_log_folder,
            save_word_document,
            word_render::word_renderers,
            word_render::export_office_pdf,
            word_render::render_word_local,
            save_result_file,
            show_approval_notification,
            get_artifact_directory,
            choose_artifact_directory,
            open_artifact_directory,
            reveal_result_file,
            get_agent_work_directory,
            ensure_agent_work_directory,
            choose_agent_work_directory,
            remove_agent_work_directory,
            choose_knowledge_directory,
            read_local_knowledge_file
        ])
        .build(tauri::generate_context!())
        .expect("error while building Prism Desktop");

    app.run(|app_handle, event| {
        if cfg!(feature = "standalone") && matches!(event, tauri::RunEvent::Exit) {
            service::shutdown(app_handle);
        }
    });
}

#[test]
fn knowledge_requires_a_granted_file() {
    let dir = tempfile::tempdir().unwrap();
    let root = dir.path().canonicalize().unwrap();
    let path = root.join("notes.txt");
    std::fs::write(&path, b"ok").unwrap();
    let request = || ReadLocalKnowledgeFileRequest {
        root: root.to_string_lossy().into_owned(),
        relative_path: "notes.txt".into(),
    };
    let grant = KnowledgeGrant::default();
    assert!(read_granted_file(&grant, request()).is_err());
    grant.0.lock().unwrap().insert(path.clone());
    assert_eq!(read_granted_file(&grant, request()).unwrap(), b"ok");
    std::fs::File::create(path)
        .unwrap()
        .set_len(KNOWLEDGE_FILE_MAX_BYTES + 1)
        .unwrap();
    assert!(read_granted_file(&grant, request()).is_err());
}
