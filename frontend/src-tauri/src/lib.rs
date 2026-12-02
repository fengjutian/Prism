use serde::Serialize;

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
/// runtime information. Keeping it in Rust makes the desktop build verifiable
/// even when the web UI is served separately during development.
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

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![client_info])
        .run(tauri::generate_context!())
        .expect("error while running Agent Platform Desktop");
}
