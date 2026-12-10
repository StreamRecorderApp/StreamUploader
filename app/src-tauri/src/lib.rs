//! StreamUploader: app de escritorio (Tauri).
//!
//! La ventana muestra la interfaz (Svelte) y el motor (Python) vigila las grabaciones y las sube.
//! Esta app arranca el motor como proceso acompañante, lo cierra de forma ordenada al salir y se
//! comunica con él por HTTP en 127.0.0.1.

use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde::Serialize;
use tauri::{
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Emitter, Manager, WindowEvent,
};
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

const DEFAULT_ENGINE_PORT: u16 = 8091;
const ENGINE_SIDECAR: &str = "StreamUploaderEngine";

/// Puerto del motor (STREAMUPLOADER_PORT permite otro en desarrollo).
fn engine_port() -> u16 {
    std::env::var("STREAMUPLOADER_PORT")
        .ok()
        .and_then(|port| port.parse().ok())
        .unwrap_or(DEFAULT_ENGINE_PORT)
}

#[derive(Default)]
struct AppState {
    child: Mutex<Option<CommandChild>>,
    engine_running: AtomicBool,
    engine_error: Mutex<Option<String>>,
    data_dir: Mutex<PathBuf>,
    quitting: AtomicBool,
    restarting: AtomicBool,
}

#[derive(Serialize)]
struct EngineInfo {
    base_url: String,
    data_dir: String,
    token: String,
    error: Option<String>,
}

// ------------------------------------------------------------------ HTTP mínimo al motor

/// Petición HTTP muy simple a 127.0.0.1 (solo para ping/apagado; la interfaz usa fetch).
fn engine_http(method: &str, path: &str, token: Option<&str>, timeout: Duration) -> Option<String> {
    let addr = SocketAddr::from(([127, 0, 0, 1], engine_port()));
    let mut stream = TcpStream::connect_timeout(&addr, timeout).ok()?;
    stream.set_read_timeout(Some(timeout)).ok()?;
    stream.set_write_timeout(Some(timeout)).ok()?;
    let body = if method == "POST" { "{}" } else { "" };
    let auth = match token {
        Some(value) if !value.is_empty() => format!("X-SU-Token: {value}\r\n"),
        _ => String::new(),
    };
    let request = format!(
        "{method} {path} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nContent-Type: application/json\r\n{auth}Content-Length: {}\r\nConnection: close\r\n\r\n{body}",
        engine_port(),
        body.len()
    );
    stream.write_all(request.as_bytes()).ok()?;
    let mut response = String::new();
    stream.read_to_string(&mut response).ok()?;
    Some(response)
}

fn read_engine_token(data_dir: &str) -> String {
    std::fs::read_to_string(std::path::Path::new(data_dir).join(".engine_token"))
        .unwrap_or_default()
        .trim()
        .to_string()
}

fn engine_alive() -> bool {
    engine_http("GET", "/api/ping", None, Duration::from_millis(800))
        .map(|response| response.contains("\"StreamUploader\""))
        .unwrap_or(false)
}

fn port_in_use() -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], engine_port()));
    TcpStream::connect_timeout(&addr, Duration::from_millis(400)).is_ok()
}

// ------------------------------------------------------------------ datos y motor

/// Carpeta de datos (config.yaml, cola...):
/// 1) variable STREAMUPLOADER_DATA, 2) junto al .exe si ya hay config.yaml
/// (instalación portable), 3) %APPDATA%\StreamUploader.
fn resolve_data_dir(app: &AppHandle) -> PathBuf {
    if let Ok(dir) = std::env::var("STREAMUPLOADER_DATA") {
        return PathBuf::from(dir);
    }
    if let Some(exe_dir) = std::env::current_exe()
        .ok()
        .and_then(|path| path.parent().map(|parent| parent.to_path_buf()))
    {
        if exe_dir.join("config.yaml").exists() {
            return exe_dir;
        }
    }
    app.path()
        .data_dir()
        .map(|dir| dir.join("StreamUploader"))
        .unwrap_or_else(|_| PathBuf::from("."))
}

fn set_engine_error(app: &AppHandle, message: Option<String>) {
    let state = app.state::<AppState>();
    *state.engine_error.lock().unwrap() = message.clone();
    let _ = app.emit("engine-status", message);
}

/// En desarrollo el motor es el engine.py del repo; se busca hacia arriba desde
/// src-tauri. En la versión instalada se usa el sidecar empaquetado.
fn find_engine_script() -> Option<PathBuf> {
    if let Ok(script) = std::env::var("STREAMUPLOADER_ENGINE_PY") {
        return Some(PathBuf::from(script));
    }
    let mut dir = std::env::current_dir().ok()?;
    for _ in 0..5 {
        let candidate = dir.join("engine.py");
        if candidate.is_file() {
            return Some(candidate);
        }
        if !dir.pop() {
            break;
        }
    }
    None
}

fn start_engine(app: &AppHandle) {
    let state = app.state::<AppState>();
    let data_dir = resolve_data_dir(app);
    let _ = std::fs::create_dir_all(&data_dir);
    *state.data_dir.lock().unwrap() = data_dir.clone();

    if engine_alive() {
        // Ya hay un motor funcionando (p. ej. arrancado a mano): se reutiliza.
        state.engine_running.store(true, Ordering::SeqCst);
        set_engine_error(app, None);
        return;
    }
    if port_in_use() {
        set_engine_error(
            app,
            Some(format!(
                "El puerto {} está ocupado por otro programa. Ciérralo y pulsa Reintentar.",
                engine_port()
            )),
        );
        return;
    }

    let args = vec![
        "--data-dir".to_string(),
        data_dir.to_string_lossy().to_string(),
        "--port".to_string(),
        engine_port().to_string(),
    ];

    let command = if cfg!(debug_assertions) {
        match find_engine_script() {
            Some(script) => {
                let python = if cfg!(windows) { "python" } else { "python3" };
                let mut all = vec![script.to_string_lossy().to_string()];
                all.extend(args);
                Some(app.shell().command(python).args(all))
            }
            None => None,
        }
    } else {
        app.shell()
            .sidecar(ENGINE_SIDECAR)
            .ok()
            .map(|command| command.args(args))
    };

    let command = match command {
        Some(command) => command
            .env("PYTHONUNBUFFERED", "1")
            .env("PYTHONIOENCODING", "utf-8"),
        None => {
            set_engine_error(
                app,
                Some("No se encontró el motor (engine.py o el sidecar StreamUploaderEngine).".into()),
            );
            return;
        }
    };

    match command.spawn() {
        Ok((mut events, child)) => {
            *state.child.lock().unwrap() = Some(child);
            state.engine_running.store(true, Ordering::SeqCst);
            set_engine_error(app, None);
            let handle = app.clone();
            tauri::async_runtime::spawn(async move {
                while let Some(event) = events.recv().await {
                    if let CommandEvent::Terminated(payload) = event {
                        let state = handle.state::<AppState>();
                        state.engine_running.store(false, Ordering::SeqCst);
                        *state.child.lock().unwrap() = None;
                        // Al reiniciar o salir a propósito el cierre es normal: no es un fallo.
                        if !state.quitting.load(Ordering::SeqCst)
                            && !state.restarting.load(Ordering::SeqCst)
                        {
                            set_engine_error(
                                &handle,
                                Some(format!(
                                    "El motor se ha detenido inesperadamente (código {:?}). Revisa logs/engine.log y pulsa Reintentar.",
                                    payload.code
                                )),
                            );
                        }
                        break;
                    }
                }
            });
        }
        Err(error) => set_engine_error(app, Some(format!("No se pudo arrancar el motor: {error}"))),
    }
}

/// Cierre ordenado: el motor termina la subida en curso y sale.
fn shutdown_engine(app: &AppHandle) {
    let state = app.state::<AppState>();
    let owned = state.child.lock().unwrap().is_some();
    if !owned {
        return; // motor ajeno (reutilizado): no lo cerramos
    }
    let data_dir = state.data_dir.lock().unwrap().to_string_lossy().to_string();
    let _ = engine_http(
        "POST",
        "/api/shutdown",
        Some(&read_engine_token(&data_dir)),
        Duration::from_secs(3),
    );
    let deadline = Instant::now() + Duration::from_secs(25);
    while Instant::now() < deadline && state.engine_running.load(Ordering::SeqCst) {
        std::thread::sleep(Duration::from_millis(200));
    }
    if let Some(child) = state.child.lock().unwrap().take() {
        // El motor empaquetado son dos procesos (lanzador + motor): se cierra el árbol entero.
        kill_tree(child.pid());
        let _ = child.kill();
    }
}

#[cfg(windows)]
fn kill_tree(pid: u32) {
    use std::os::windows::process::CommandExt;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    let _ = std::process::Command::new("taskkill")
        .args(["/PID", &pid.to_string(), "/T", "/F"])
        .creation_flags(CREATE_NO_WINDOW)
        .status();
}

#[cfg(not(windows))]
fn kill_tree(_pid: u32) {}

fn quit_app(app: &AppHandle) {
    let state = app.state::<AppState>();
    if state.quitting.swap(true, Ordering::SeqCst) {
        return;
    }
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.hide();
    }
    let handle = app.clone();
    std::thread::spawn(move || {
        shutdown_engine(&handle);
        handle.exit(0);
    });
}

fn show_main(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

/// Icono en la bandeja: la ventana se puede cerrar y las subidas siguen.
fn setup_tray(app: &AppHandle) -> tauri::Result<()> {
    let open = MenuItem::with_id(app, "open", "Abrir StreamUploader", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "Salir", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&open, &quit])?;

    let mut builder = TrayIconBuilder::new()
        .tooltip("StreamUploader")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "open" => show_main(app),
            "quit" => quit_app(app),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                show_main(tray.app_handle());
            }
        });

    if let Some(icon) = app.default_window_icon() {
        builder = builder.icon(icon.clone());
    }
    builder.build(app)?;
    Ok(())
}

// ------------------------------------------------------------------ comandos para la interfaz

#[tauri::command]
fn engine_info(state: tauri::State<AppState>) -> EngineInfo {
    let data_dir = state.data_dir.lock().unwrap().to_string_lossy().to_string();
    EngineInfo {
        base_url: format!("http://127.0.0.1:{}", engine_port()),
        token: read_engine_token(&data_dir),
        data_dir,
        error: state.engine_error.lock().unwrap().clone(),
    }
}

#[tauri::command]
fn restart_engine(app: AppHandle) {
    // Pulsar Reintentar varias veces arrancaba varios motores: solo uno a la vez.
    if app.state::<AppState>().restarting.swap(true, Ordering::SeqCst) {
        return;
    }
    std::thread::spawn(move || {
        shutdown_engine(&app);
        start_engine(&app);
        app.state::<AppState>().restarting.store(false, Ordering::SeqCst);
    });
}

#[tauri::command]
fn quit(app: AppHandle) {
    quit_app(&app);
}

// ------------------------------------------------------------------ arranque

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .plugin(tauri_plugin_process::init())
        .manage(AppState::default())
        .setup(|app| {
            let handle = app.handle().clone();
            if let Some(window) = app.get_webview_window("main") {
                let _ = window.show();
            }
            setup_tray(app.handle())?;
            // El motor se arranca en segundo plano para no bloquear la ventana.
            std::thread::spawn(move || start_engine(&handle));
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                // Cerrar la ventana la oculta: las subidas siguen en la bandeja.
                api.prevent_close();
                if let Some(window) = window.app_handle().get_webview_window("main") {
                    let _ = window.hide();
                }
            }
        })
        .invoke_handler(tauri::generate_handler![engine_info, restart_engine, quit])
        .run(tauri::generate_context!())
        .expect("error al iniciar StreamUploader");
}
