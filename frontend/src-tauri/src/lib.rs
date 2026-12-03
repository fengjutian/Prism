use std::sync::Mutex;

use serde::Serialize;
use tauri::Manager;

#[cfg(not(debug_assertions))]
use tauri_plugin_shell::{process::CommandChild, ShellExt};

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct ClientInfo {
    name: &'static str,
    version: &'static str,
    tauri_version: &'static str,
    platform: &'static str,
    arch: &'static str,
}

/// Small, dependency-free command used by the settings page to show native
/// runtime information.
#[tauri::command]
fn client_info() -> ClientInfo {
    ClientInfo {
        name: "Agent Platform Desktop",
        version: env!("CARGO_PKG_VERSION"),
        tauri_version: tauri::VERSION,
        platform: std::env::consts::OS,
        arch: std::env::consts::ARCH,
    }
}

#[cfg(not(debug_assertions))]
struct BackendProcess(Mutex<Option<CommandChild>>);

#[cfg(not(debug_assertions))]
fn start_embedded_backend(app: &tauri::AppHandle) -> Result<(), Box<dyn std::error::Error>> {
    if std::env::var("OAOS_DESKTOP_EMBEDDED_BACKEND").ok().as_deref() == Some("0") {
        return Ok(());
    }

    let data_dir = app.path().app_data_dir()?;
    let artifacts = data_dir.join("artifacts");
    let model_catalog = data_dir.join("model-catalog");
    std::fs::create_dir_all(&artifacts)?;
    std::fs::create_dir_all(&model_catalog)?;

    let db_path = data_dir.join("agent_platform.db");
    let database_url = format!(
        "sqlite:///{}",
        db_path.to_string_lossy().replace('\\', "/")
    );

    let command = app
        .shell()
        .sidecar("agent-platform-backend")?
        .env("OAOS_DESKTOP_DATA_DIR", data_dir.to_string_lossy().to_string())
        .env("OAOS_DESKTOP_PORT", "18765")
        .env("DATABASE_URL", database_url)
        .env("ARTIFACT_DIR", artifacts.to_string_lossy().to_string())
        .env(
            "LOCAL_MODEL_CATALOG_PATH",
            model_catalog.join("catalog.sqlite3").to_string_lossy().to_string(),
        )
        .env("AUTH_ENABLED", "true")
        .env("BOOTSTRAP_ADMIN_USERNAME", "admin")
        .env("BOOTSTRAP_ADMIN_PASSWORD", "admin");

    let (mut rx, child) = command.spawn()?;
    app.manage(BackendProcess(Mutex::new(Some(child))));

    tauri::async_runtime::spawn(async move {
        while let Some(event) = rx.recv().await {
            println!("[backend] {event:?}");
        }
    });

    Ok(())
}

#[cfg(not(debug_assertions))]
fn stop_embedded_backend(app: &tauri::AppHandle) {
    if let Some(state) = app.try_state::<BackendProcess>() {
        if let Ok(mut child) = state.0.lock() {
            if let Some(child) = child.take() {
                let _ = child.kill();
            }
        }
    }
}

#[tauri::command]
fn get_local_directory(app: tauri::AppHandle) -> Result<Option<String>, String> {
    let file = app.path().app_config_dir().map_err(|error| error.to_string())?
        .join("local-directory.txt");
    match std::fs::read_to_string(file) {
        Ok(path) if !path.is_empty() => Ok(Some(path)),
        Ok(_) => Ok(None),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(error) => Err(error.to_string()),
    }
}

#[tauri::command]
async fn choose_local_directory(app: tauri::AppHandle) -> Result<Option<String>, String> {
    use tauri_plugin_dialog::DialogExt;

    let dialog_app = app.clone();
    let folder = tauri::async_runtime::spawn_blocking(move || dialog_app.dialog().file().blocking_pick_folder())
        .await.map_err(|error| error.to_string())?;
    let Some(folder) = folder else { return Ok(None) };
    let path = folder.into_path().map_err(|error| error.to_string())?;
    if !path.is_absolute() || !path.is_dir() {
        return Err("Directory does not exist".into());
    }
    let path = path.into_os_string().into_string().map_err(|_| "Invalid folder path")?;
    let config = app.path().app_config_dir().map_err(|error| error.to_string())?;
    std::fs::create_dir_all(&config).map_err(|error| error.to_string())?;
    std::fs::write(config.join("local-directory.txt"), &path).map_err(|error| error.to_string())?;
    Ok(Some(path))
}

#[tauri::command]
fn open_local_directory(app: tauri::AppHandle) -> Result<(), String> {
    use tauri_plugin_opener::OpenerExt;

    let path = get_local_directory(app.clone())?.ok_or("No directory selected")?;
    let directory = std::path::Path::new(&path);
    if !directory.is_absolute() || !directory.is_dir() {
        return Err("Directory does not exist".into());
    }
    app.opener().open_path(path, None::<&str>).map_err(|error| error.to_string())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .setup(|app| {
            #[cfg(not(debug_assertions))]
            if let Err(error) = start_embedded_backend(app.handle()) {
                eprintln!("failed to start embedded Agent Core: {error}");
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![client_info, get_local_directory, choose_local_directory, open_local_directory])
        .build(tauri::generate_context!())
        .expect("error while building Agent Platform Desktop");

    app.run(|app_handle, event| {
        #[cfg(not(debug_assertions))]
        if let tauri::RunEvent::Exit = event {
            stop_embedded_backend(app_handle);
        }
        #[cfg(debug_assertions)]
        let _ = (app_handle, event);
    });
}
