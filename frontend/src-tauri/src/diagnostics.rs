use serde_json::{json, Value};
use std::{path::Path, time::SystemTime};
use tauri::Manager;

// Only include explicitly allowed fields. Never serialize local paths, environment or log text.
fn file_stats(path: &Path) -> Value {
    match path.symlink_metadata() {
        Ok(info) if info.is_file() => {
            json!({"state":"present","bytes":info.len(),"modified_unix":info.modified().ok().and_then(|t|t.duration_since(SystemTime::UNIX_EPOCH).ok()).map(|t|t.as_secs())})
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => json!({"state":"absent"}),
        _ => json!({"state":"unavailable"}),
    }
}

#[tauri::command]
pub async fn desktop_diagnostics(app: tauri::AppHandle) -> Result<Value, String> {
    let service = crate::service::desktop_service(app.clone(), "status".to_owned()).await?;
    let engines = crate::word_render::word_renderers().await;
    let root = app.path().app_data_dir().map_err(|_| "NO_DATA_DIR")?;
    let sidecar = std::env::current_exe()
        .map_err(|_| "NO_EXECUTABLE")?
        .with_file_name(format!(
            "agent-platform-backend{}",
            std::env::consts::EXE_SUFFIX
        ));
    Ok(json!({
    "schema":1,
    "created_unix":SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).map_err(|_|"CLOCK")?.as_secs(),
    "client":crate::client_info(),
    "debug":cfg!(debug_assertions),
    "service":service,
    "office_engines":engines,
    "backend_binary":file_stats(&sidecar),
    "database":file_stats(&root.join("agent_platform.db")),
    "model_catalog":file_stats(&root.join("model-catalog/catalog.sqlite3")),
    "logs":{"current":file_stats(&root.join("backend.log")),"previous":file_stats(&root.join("backend.log.1"))}
    }))
}

#[test]
fn report_excludes_paths_and_contents() {
    let temp = tempfile::tempdir().unwrap();
    let path = temp.path().join("private-user.log");
    assert_eq!(file_stats(&path)["state"], "absent");
    std::fs::write(&path, "secret-token").unwrap();
    let stats = file_stats(&path);
    assert_eq!(stats["bytes"], 12);
    assert!(!stats.to_string().contains("private-user"));
    assert!(!stats.to_string().contains("secret-token"));
}
