/// Lore Recorder — macOS menu bar / Windows tray widget for voice-to-text.
///
/// Left-click tray icon to toggle recording. Right-click for history menu.
/// Audio captured by a per-OS recorder (macOS: Swift Core Audio helper,
/// Windows: in-process WASAPI → Ogg/Opus), uploaded to Lore backend for transcription,
/// result copied to clipboard automatically.

#[macro_use]
mod journal;
mod api;
#[cfg(target_os = "macos")]
mod audio;
#[cfg(windows)]
#[path = "audio_wasapi.rs"]
mod audio;
#[cfg(windows)]
mod ogg_opus;
#[cfg(target_os = "macos")]
mod calls;
mod recording;
mod store;
mod upload;

use std::sync::{Arc, Mutex};
use tauri::{
    image::Image,
    menu::{MenuBuilder, MenuItemBuilder, PredefinedMenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Manager, RunEvent,
};

struct AppState {
    recorder: audio::AudioRecorder,
    flow: recording::Flow,
    upload_wake: tokio::sync::Notify,
    config: Mutex<store::Config>,
}

/// Tauri command: get stored API key.
#[tauri::command]
fn get_api_key(state: tauri::State<'_, Arc<AppState>>) -> String {
    state.config.lock().unwrap().api_key_encoded.clone()
}

/// Tauri command: save API key.
#[tauri::command]
fn set_api_key(state: tauri::State<'_, Arc<AppState>>, key: String) -> Result<(), String> {
    store::decode_api_key(&key).ok_or("Invalid key format")?;
    let mut config = state.config.lock().unwrap();
    config.api_key_encoded = key;
    store::save_config(&config);
    Ok(())
}

#[tauri::command]
fn get_retention_days(state: tauri::State<'_, Arc<AppState>>) -> u32 {
    state.config.lock().unwrap().retention_days
}

#[tauri::command]
fn set_retention_days(state: tauri::State<'_, Arc<AppState>>, days: u32) -> Result<(), String> {
    if days == 0 || days > 365 {
        return Err("Retention days must be 1-365".into());
    }
    let mut config = state.config.lock().unwrap();
    config.retention_days = days;
    store::save_config(&config);
    Ok(())
}

#[tauri::command]
fn get_record_system_audio(state: tauri::State<'_, Arc<AppState>>) -> bool {
    state.config.lock().unwrap().record_system_audio
}

#[tauri::command]
fn set_record_system_audio(state: tauri::State<'_, Arc<AppState>>, enabled: bool) {
    let mut config = state.config.lock().unwrap();
    config.record_system_audio = enabled;
    store::save_config(&config);
}

#[derive(serde::Serialize)]
struct AutoRecord {
    enabled: bool,
    min_seconds: u32,
}

/// `None` where calls cannot be detected yet (Windows); the settings rows stay hidden there.
#[tauri::command]
fn get_auto_record(state: tauri::State<'_, Arc<AppState>>) -> Option<AutoRecord> {
    let config = state.config.lock().unwrap();
    cfg!(target_os = "macos").then(|| AutoRecord { enabled: config.auto_record, min_seconds: config.auto_min_seconds })
}

#[tauri::command]
fn set_auto_record(
    app: AppHandle,
    state: tauri::State<'_, Arc<AppState>>,
    enabled: bool,
    min_seconds: u32,
) -> Result<(), String> {
    use tauri_plugin_autostart::ManagerExt;
    if min_seconds > 3600 {
        return Err("The shortest recording must be 0-3600 seconds".into());
    }
    // WHY: without start at login, calls would be missed after a reboot.
    let login = app.autolaunch();
    if login.is_enabled().map_err(|e| format!("Start at login: {e}"))? != enabled {
        let changed = if enabled { login.enable() } else { login.disable() };
        changed.map_err(|e| format!("Start at login: {e}"))?;
    }
    let mut config = state.config.lock().unwrap();
    config.auto_record = enabled;
    config.auto_min_seconds = min_seconds;
    store::save_config(&config);
    Ok(())
}

static MENU_GEN: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(0);
static EXPLICIT_EXIT: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// Build the right-click context menu with history entries.
fn build_tray_menu<M: tauri::Manager<tauri::Wry>>(manager: &M, config: &store::Config) -> tauri::menu::Menu<tauri::Wry> {
    let gen = MENU_GEN.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    let mut builder = MenuBuilder::new(manager);

    if config.history.is_empty() {
        builder = builder.item(
            &MenuItemBuilder::with_id(format!("no-history-{gen}"), "No transcriptions yet")
                .enabled(false)
                .build(manager)
                .unwrap(),
        );
    } else {
        for (i, entry) in config.history.iter().enumerate() {
            let truncated: String = entry.text.chars().take(60).collect();
            let label = if entry.text.chars().count() > 60 {
                format!("{truncated}…")
            } else {
                truncated
            };
            builder = builder.item(
                &MenuItemBuilder::with_id(format!("history-{i}-{gen}"), label)
                    .build(manager)
                    .unwrap(),
            );
        }
    }

    builder = builder.item(&PredefinedMenuItem::separator(manager).unwrap());
    let failed = store::list_uploads().iter().filter(|(_, u)| u.state == store::UploadState::Failed).count();
    if failed > 0 {
        builder = builder.item(
            &MenuItemBuilder::with_id(format!("retry-{gen}"), format!("Retry failed uploads ({failed})"))
                .build(manager)
                .unwrap(),
        );
    }
    builder = builder.item(
        &MenuItemBuilder::with_id(format!("settings-{gen}"), "Settings…")
            .build(manager)
            .unwrap(),
    );
    builder = builder.item(
        &MenuItemBuilder::with_id(format!("quit-{gen}"), "Quit")
            .build(manager)
            .unwrap(),
    );

    builder.build().unwrap()
}

/// Rebuild the tray menu after the history or the failed uploads changed.
pub(crate) fn rebuild_tray_menu(app: &AppHandle) {
    let config = app.state::<Arc<AppState>>().config.lock().unwrap().clone();
    if let Some(tray) = app.tray_by_id("main-tray") {
        if let Err(e) = tray.set_menu(Some(build_tray_menu(app, &config))) {
            log!("Tray menu rebuild failed: {e}");
        }
    }
}

/// Bring a window above all others.
// WHY: Windows' foreground lock refuses SetForegroundWindow to a tray-menu click,
// so a plain focus leaves the window under everything; a brief always-on-top
// raises it in z-order regardless, then releases it to a normal window.
// On macOS the menu-bar app is never the active app, so its windows open behind
// the frontmost app's; activating the app first is what brings them forward.
fn raise_to_front(win: &tauri::WebviewWindow) {
    #[cfg(target_os = "macos")]
    win.app_handle().show().ok();
    win.set_always_on_top(true).ok();
    win.set_focus().ok();
    win.set_always_on_top(false).ok();
}

/// Open settings window (or focus if already open).
pub(crate) fn open_settings(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("settings") {
        win.unminimize().ok();
        win.show().ok();
        raise_to_front(&win);
        return;
    }
    let url = tauri::WebviewUrl::App("index.html".into());
    log!("Opening settings window with url: {:?}", url);
    match tauri::WebviewWindowBuilder::new(app, "settings", url)
        .title("Lore Recorder Settings")
        .inner_size(360.0, 400.0)
        .resizable(false)
        .focused(true)
        .build()
    {
        Ok(win) => {
            raise_to_front(&win);
            log!("Settings window opened");
        }
        Err(e) => log!("Settings window error: {e}"),
    }
}

pub(crate) fn update_tray_icon(app: &AppHandle, recording: bool) {
    if let Some(tray) = app.tray_by_id("main-tray") {
        let icon = if recording {
            Image::from_bytes(include_bytes!("../icons/tray-recording.png"))
        } else {
            Image::from_bytes(IDLE_ICON)
        };
        if let Ok(icon) = icon {
            // ARCH: set icon first, then toggle template mode so macOS
            // re-renders with the correct mode applied to the new image.
            // template=true when idle (auto black/white for dark/light bar),
            // template=false when recording (preserves red color).
            tray.set_icon(Some(icon)).ok();
            tray.set_icon_as_template(!recording).ok();
        }
        let tooltip = if recording {
            "Lore Recorder — RECORDING (click to stop)"
        } else {
            "Lore Recorder — click to record"
        };
        tray.set_tooltip(Some(tooltip)).ok();
    }
}

/// Idle tray icon. WHY: macOS recolours the black template icon for the menu bar;
/// Windows draws it as-is, and black is invisible on the default dark taskbar.
#[cfg(target_os = "macos")]
const IDLE_ICON: &[u8] = include_bytes!("../icons/tray-idle.png");
#[cfg(windows)]
const IDLE_ICON: &[u8] = include_bytes!("../icons/tray-idle-light.png");

#[cfg(target_os = "macos")]
pub(crate) fn copy_to_clipboard(_app: &AppHandle, text: &str) {
    use std::io::Write;
    if let Ok(mut child) = std::process::Command::new("pbcopy")
        .env("LANG", "en_US.UTF-8")
        .env("__CF_USER_TEXT_ENCODING", "0x1F5:0x08000100:0x08000100")
        .stdin(std::process::Stdio::piped())
        .spawn()
    {
        if let Some(ref mut stdin) = child.stdin {
            stdin.write_all(text.as_bytes()).ok();
        }
        child.wait().ok();
    }
}

#[cfg(windows)]
pub(crate) fn copy_to_clipboard(app: &AppHandle, text: &str) {
    use tauri_plugin_clipboard_manager::ClipboardExt;
    if let Err(e) = app.clipboard().write_text(text) {
        log!("Clipboard write failed: {e}");
        show_notification(app, "Clipboard failed", &e.to_string());
    }
}

#[cfg(windows)]
pub(crate) fn show_notification(app: &AppHandle, title: &str, body: &str) {
    use tauri_plugin_notification::NotificationExt;
    if let Err(e) = app.notification().builder().title(title).body(body).show() {
        log!("Notification failed: {e}");
    }
}

#[cfg(target_os = "macos")]
pub(crate) fn show_notification(_app: &AppHandle, title: &str, body: &str) {
    std::process::Command::new("osascript")
        .arg("-e")
        .arg(format!(
            "display notification \"{}\" with title \"{}\"",
            applescript_escape(body),
            applescript_escape(title)
        ))
        .spawn()
        .ok();
}

#[cfg(target_os = "macos")]
fn applescript_escape(text: &str) -> String {
    text.replace('\\', "\\\\").replace('"', "\\\"")
}

pub(crate) fn truncate(s: &str, max: usize) -> String {
    if s.chars().count() <= max {
        s.to_string()
    } else {
        let t: String = s.chars().take(max).collect();
        format!("{t}…")
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    #[cfg(target_os = "macos")]
    journal::to_file();
    let config = store::load_config();

    let state = Arc::new(AppState {
        recorder: audio::AudioRecorder::new(),
        flow: Default::default(),
        upload_wake: Default::default(),
        config: Mutex::new(config),
    });

    let builder = tauri::Builder::default()
        // INVARIANT(corruption): one running copy; this plugin is registered first, and left-over
        // uploads are picked up only inside `setup`, which a second copy never reaches.
        // Why: a second copy would take the live recording of the first for a left-over and
        // upload it, and both would record the same call.
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| open_settings(app)))
        .plugin(tauri_plugin_autostart::init(tauri_plugin_autostart::MacosLauncher::LaunchAgent, None))
        .plugin(tauri_plugin_shell::init());
    #[cfg(windows)]
    let builder = builder
        .plugin(tauri_plugin_clipboard_manager::init())
        .plugin(tauri_plugin_notification::init());

    builder
        .manage(state.clone())
        .invoke_handler(tauri::generate_handler![
            get_api_key,
            set_api_key,
            get_retention_days,
            set_retention_days,
            get_record_system_audio,
            set_record_system_audio,
            get_auto_record,
            set_auto_record
        ])
        .setup(move |app| {
            upload::resume_left_over();
            let config = state.config.lock().unwrap().clone();
            let menu = build_tray_menu(app, &config);
            let idle_icon = Image::from_bytes(IDLE_ICON)?;

            let _tray = TrayIconBuilder::with_id("main-tray")
                .icon(idle_icon)
                .icon_as_template(true)
                .menu(&menu)
                .show_menu_on_left_click(false)
                .tooltip("Lore Recorder — click to record")
                .on_tray_icon_event({
                    let app = app.handle().clone();
                    move |_tray, event| {
                        if let TrayIconEvent::Click {
                            button: MouseButton::Left,
                            button_state: MouseButtonState::Up,
                            ..
                        } = event
                        {
                            let app = app.clone();
                            tauri::async_runtime::spawn(async move {
                                recording::toggle(app).await;
                            });
                        }
                    }
                })
                .on_menu_event({
                    let state = state.clone();
                    move |app, event| {
                        let id = event.id().as_ref();
                        if id.starts_with("quit") {
                            EXPLICIT_EXIT.store(true, std::sync::atomic::Ordering::Relaxed);
                            app.exit(0);
                        } else if id.starts_with("settings") {
                            open_settings(app);
                        } else if id.starts_with("retry") {
                            upload::retry_failed(app);
                        } else if id.starts_with("history-") {
                            // Format: "history-{idx}-{gen}"
                            let parts: Vec<&str> = id.splitn(3, '-').collect();
                            if let Some(idx_str) = parts.get(1) {
                                if let Ok(idx) = idx_str.parse::<usize>() {
                                    let config = state.config.lock().unwrap();
                                    if let Some(entry) = config.history.get(idx) {
                                        copy_to_clipboard(app, &entry.text);
                                        show_notification(
                                            app,
                                            "Copied",
                                            &truncate(&entry.text, 60),
                                        );
                                    }
                                }
                            }
                        }
                    }
                })
                .build(app)?;

            tauri::async_runtime::spawn(upload::run(app.handle().clone()));
            #[cfg(target_os = "macos")]
            {
                let app = app.handle().clone();
                std::thread::spawn(move || calls::run(app));
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        .run(|_app, event| {
            if let RunEvent::ExitRequested { api, .. } = event {
                if EXPLICIT_EXIT.load(std::sync::atomic::Ordering::Relaxed) {
                    return;
                }
                api.prevent_exit();
            }
        });
}
