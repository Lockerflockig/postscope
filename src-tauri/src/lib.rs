//! Desktop shell: starts the Python core (proxy + API) as a sidecar and
//! tells the Vue UI where to find it. All capture logic lives in the core.

use std::collections::VecDeque;
use std::path::PathBuf;
use std::sync::Mutex;

use tauri::{Manager, RunEvent};
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

const DEFAULT_API_PORT: u16 = 8081;
const MAX_LOG_LINES: usize = 300;

struct CoreState {
    api_port: u16,
    child: Mutex<Option<CommandChild>>,
    log: Mutex<VecDeque<String>>,
}

fn read_api_port(data_dir: &PathBuf) -> u16 {
    std::fs::read_to_string(data_dir.join("config.json"))
        .ok()
        .and_then(|s| serde_json::from_str::<serde_json::Value>(&s).ok())
        .and_then(|v| v.get("api_port").and_then(|p| p.as_u64()))
        .and_then(|p| u16::try_from(p).ok())
        .unwrap_or(DEFAULT_API_PORT)
}

fn push_log(state: &CoreState, line: String) {
    eprintln!("[core] {}", line.trim_end());
    let mut log = state.log.lock().unwrap();
    if log.len() >= MAX_LOG_LINES {
        log.pop_front();
    }
    log.push_back(line.trim_end().to_string());
}

#[tauri::command]
fn api_base(state: tauri::State<CoreState>) -> String {
    format!("http://127.0.0.1:{}", state.api_port)
}

#[tauri::command]
fn core_log(state: tauri::State<CoreState>) -> Vec<String> {
    state.log.lock().unwrap().iter().cloned().collect()
}

/// Intercept editor in its own window (same UI, `?view=intercept`). Focuses it if already open.
#[tauri::command]
async fn open_intercept_window(app: tauri::AppHandle) -> Result<(), String> {
    if let Some(w) = app.get_webview_window("intercept") {
        let _ = w.unminimize();
        return w.set_focus().map_err(|e| e.to_string());
    }
    tauri::WebviewWindowBuilder::new(&app, "intercept", tauri::WebviewUrl::App("index.html?view=intercept".into()))
        .title("PostScope – Angehalten")
        .inner_size(1100.0, 800.0)
        .min_inner_size(600.0, 400.0)
        .build()
        .map(|_| ())
        .map_err(|e| e.to_string())
}

/// Save bytes from the UI via a native "save as" dialog (download links don't work in the WebView).
/// Body = raw bytes, header `x-filename` = suggested file name. Returns the path or None if cancelled.
#[tauri::command]
async fn save_file(app: tauri::AppHandle, request: tauri::ipc::Request<'_>) -> Result<Option<String>, String> {
    use tauri_plugin_dialog::DialogExt;
    let tauri::ipc::InvokeBody::Raw(data) = request.body() else {
        return Err("save_file erwartet Binärdaten".into());
    };
    let name = request
        .headers()
        .get("x-filename")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("postscope-body.bin")
        .to_string();
    let Some(path) = app.dialog().file().set_file_name(&name).blocking_save_file() else {
        return Ok(None);
    };
    let path = path.into_path().map_err(|e| e.to_string())?;
    std::fs::write(&path, data).map_err(|e| format!("{}: {e}", path.display()))?;
    Ok(Some(path.display().to_string()))
}

fn start_core(app: &tauri::AppHandle, data_dir: &PathBuf) -> Result<(), String> {
    // For development: run the core yourself (python core/run.py) and set this variable
    if std::env::var_os("POSTSCOPE_EXTERNAL_CORE").is_some() {
        push_log(&app.state::<CoreState>(), "POSTSCOPE_EXTERNAL_CORE gesetzt: Kern wird nicht gestartet".into());
        return Ok(());
    }
    let cmd = app
        .shell()
        .sidecar("postscope-core")
        .map_err(|e| e.to_string())?
        .args([
            "--data-dir".to_string(),
            data_dir.to_string_lossy().to_string(),
            "--watch-stdin".to_string(),
        ]);
    let (mut rx, child) = cmd.spawn().map_err(|e| e.to_string())?;
    *app.state::<CoreState>().child.lock().unwrap() = Some(child);

    let handle = app.clone();
    tauri::async_runtime::spawn(async move {
        while let Some(event) = rx.recv().await {
            let state = handle.state::<CoreState>();
            match event {
                CommandEvent::Stdout(b) | CommandEvent::Stderr(b) => {
                    push_log(&state, String::from_utf8_lossy(&b).to_string())
                }
                CommandEvent::Error(e) => push_log(&state, format!("Fehler: {e}")),
                CommandEvent::Terminated(t) => {
                    push_log(&state, format!("Kern beendet (code {:?}, signal {:?})", t.code, t.signal));
                    *state.child.lock().unwrap() = None;
                }
                _ => {}
            }
        }
    });
    Ok(())
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            let data_dir = app.path().app_data_dir()?;
            std::fs::create_dir_all(&data_dir)?;
            app.manage(CoreState {
                api_port: read_api_port(&data_dir),
                child: Mutex::new(None),
                log: Mutex::new(VecDeque::new()),
            });
            if let Err(e) = start_core(app.handle(), &data_dir) {
                push_log(&app.state::<CoreState>(), format!("Kern konnte nicht gestartet werden: {e}"));
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![api_base, core_log, save_file, open_intercept_window])
        .build(tauri::generate_context!())
        .expect("error while building tauri application");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            if let Some(state) = handle.try_state::<CoreState>() {
                if let Some(child) = state.child.lock().unwrap().take() {
                    let _ = child.kill();
                }
            }
        }
    });
}
