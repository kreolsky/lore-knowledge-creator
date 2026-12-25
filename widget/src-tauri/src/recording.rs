/// The recording flow: start and stop, shared by both per-OS recorders.
///
/// A finished recording is handed to the upload queue (`upload.rs`) through its sidecar file.

use crate::store::{self, Upload, UploadState};
use crate::{show_notification, update_tray_icon, upload, AppState};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tauri::{AppHandle, Manager};

/// Something a recorder reports after the recording has started.
pub enum RecorderEvent {
    // WHY: only the macOS helper warns mid-recording; the Windows recorder just logs and retries.
    #[cfg_attr(windows, allow(dead_code))]
    Warning(String),
    /// The recording ended by itself; the recorder has already left the recording state.
    Lost { path: PathBuf, reason: String },
    /// The app that may be in a call plays sound, or its sound cannot be measured.
    // WHY: calls are detected only on the Mac.
    #[cfg_attr(windows, allow(dead_code))]
    Heard { path: PathBuf },
}

/// A recording that has just started.
pub struct Started {
    pub path: PathBuf,
    /// Set when only the microphone is being recorded.
    pub warning: Option<String>,
}

/// The recording in progress.
pub struct Active {
    path: PathBuf,
    /// Started by the call detector, not by a click.
    auto: bool,
    /// Set until the call is confirmed.
    draft: Option<Draft>,
    started: Instant,
}

/// An automatic recording that may turn out to be dictation: the person is not told about it.
///
/// INVARIANT: a draft has no sidecar, and it becomes a recording only when its app is heard or
/// the person clicks.
/// Why: a voice message must not be recorded a second time, and a sidecar left by a crash would
/// upload it.
struct Draft {
    call_app: &'static str,
    /// Shown once the call is confirmed.
    warning: Option<String>,
}

/// The one lock every start and stop goes through; `None` = not recording.
pub type Flow = tokio::sync::Mutex<Option<Active>>;

/// Tray click: start a recording, or stop the running one and queue its upload.
/// WHY: a draft shows the idle icon, so a click on it means "record" and keeps it as the
/// person's own recording.
pub async fn toggle(app: AppHandle) {
    let state = app.state::<Arc<AppState>>();
    let mut flow = state.flow.lock().await;
    match flow.take() {
        Some(mut active) if active.draft.is_some() => {
            active.auto = false;
            confirm(&app, &mut active);
            *flow = Some(active);
        }
        Some(active) => stop(&app, active, true).await,
        None => *flow = start(&app, None, Vec::new()).await,
    }
}

/// The detector saw what may be a call: record a draft. A recording that already runs is left alone.
/// `listen_for` = the bundle-ID prefixes of `call_app`.
pub async fn call_started(app: &AppHandle, call_app: &'static str, listen_for: Vec<&'static str>) {
    let state = app.state::<Arc<AppState>>();
    let mut flow = state.flow.lock().await;
    if flow.is_none() {
        *flow = start(app, Some(call_app), listen_for).await;
    }
}

/// The detector saw the call end.
pub async fn call_ended(app: &AppHandle) {
    let state = app.state::<Arc<AppState>>();
    let mut flow = state.flow.lock().await;
    // INVARIANT: the end of a call stops only an automatic recording.
    // Why: a recording started by a click belongs to the person and ends only with their click.
    if let Some(active) = flow.take_if(|active| active.auto) {
        match &active.draft {
            Some(draft) => drop_draft(app, &active.path, draft).await,
            None => stop(app, active, false).await,
        }
    }
}

/// The app was never heard: dictation, so nothing of it is kept.
async fn drop_draft(app: &AppHandle, path: &Path, draft: &Draft) {
    let recorder = app.state::<Arc<AppState>>().recorder.clone_arc();
    let stopped = tokio::task::spawn_blocking(move || recorder.stop()).await;
    if let Ok(Err(e)) = stopped {
        log!("The draft ended with an error: {e}");
    }
    match std::fs::remove_file(path) {
        Ok(()) => log!("Not a call: {} played no sound, {path:?} is deleted", draft.call_app),
        Err(e) => log!("Not a call: {} played no sound, but {path:?} could not be deleted: {e}", draft.call_app),
    }
}

/// The draft is a real recording: from here on the person sees it and it will be uploaded.
fn confirm(app: &AppHandle, active: &mut Active) {
    let Some(draft) = active.draft.take() else { return };
    update_tray_icon(app, true);
    if let Some(warning) = draft.warning {
        show_notification(app, "Lore Recorder", &warning);
    }
    if active.auto {
        log!("Call confirmed: {}", draft.call_app);
        show_notification(app, "Lore Recorder", &format!("Recording a call: {}. Click the tray icon to stop.", draft.call_app));
    } else {
        log!("The draft is kept by a click");
    }
    mark_recording(&active.path, active.auto);
}

fn mark_recording(path: &Path, auto: bool) {
    if let Err(e) = store::write_upload(path, &Upload::new(UploadState::Recording, auto)) {
        // The write is repeated at stop, where a failure is reported to the person.
        log!("{e}");
    }
}

/// `call_app` = the app whose possible call starts a draft; `None` = a click.
async fn start(app: &AppHandle, call_app: Option<&'static str>, listen_for: Vec<&'static str>) -> Option<Active> {
    let state = app.state::<Arc<AppState>>();
    if call_app.is_none() {
        update_tray_icon(app, true);
    }
    let recorder = state.recorder.clone_arc();
    let record_system_audio = state.config.lock().unwrap().record_system_audio;
    let event_app = app.clone();
    let result = tokio::task::spawn_blocking(move || {
        recorder.start(record_system_audio, &listen_for, move |event| on_event(&event_app, event))
    })
    .await
    .unwrap_or_else(|e| Err(format!("spawn_blocking failed: {e}")));

    let Started { path, warning } = match result {
        Ok(started) => started,
        Err(e) => {
            log!("Failed to start recording: {e}");
            update_tray_icon(app, false);
            show_notification(app, "Recording failed", &e);
            return None;
        }
    };
    log!("Recording to {path:?}");
    if let Some(warning) = &warning {
        log!("{warning}");
    }
    let started = Instant::now();
    if let Some(call_app) = call_app {
        return Some(Active { path, auto: true, draft: Some(Draft { call_app, warning }), started });
    }
    if let Some(warning) = warning {
        show_notification(app, "Lore Recorder", &warning);
    }
    mark_recording(&path, false);
    Some(Active { path, auto: false, draft: None, started })
}

async fn stop(app: &AppHandle, active: Active, clicked: bool) {
    let state = app.state::<Arc<AppState>>();
    let length = active.started.elapsed();
    let shortest = state.config.lock().unwrap().auto_min_seconds;
    update_tray_icon(app, false);
    let recorder = state.recorder.clone_arc();
    let result = tokio::task::spawn_blocking(move || recorder.stop())
        .await
        .unwrap_or_else(|e| Err(format!("spawn_blocking failed: {e}")));
    match result {
        Ok(path) if active.auto && length < Duration::from_secs(shortest.into()) => {
            log!("Not uploading {path:?}: {} s is under the limit of {shortest} s", length.as_secs());
            store::remove_upload(&path);
            if clicked {
                show_notification(app, "Recording not uploaded", &format!("It is shorter than {shortest} seconds."));
            }
        }
        Ok(path) => {
            log!("Recording stopped, saved to {path:?}");
            queue_upload(app, &path, active.auto);
        }
        Err(e) => discard(app, &active.path, &e),
    }
}

fn queue_upload(app: &AppHandle, path: &Path, auto: bool) {
    if let Err(e) = store::write_upload(path, &Upload::new(UploadState::Pending, auto)) {
        log!("{e}");
        show_notification(app, "Recording not uploaded", &format!("{e}. The audio is kept at {}", path.display()));
        return;
    }
    upload::wake(app);
}

/// INVARIANT: a recording that ended with an error is never uploaded.
/// Why: it is incomplete — the person is told, and the audio stays on disk under normal retention.
fn discard(app: &AppHandle, path: &Path, reason: &str) {
    log!("Recording failed: {reason}");
    store::remove_upload(path);
    show_notification(app, "Recording failed", reason);
}

/// A report from the recorder while it runs; called on the recorder's own thread.
fn on_event(app: &AppHandle, event: RecorderEvent) {
    match event {
        RecorderEvent::Warning(text) => show_notification(app, "Lore Recorder", &text),
        RecorderEvent::Lost { path, reason } => {
            let app = app.clone();
            tauri::async_runtime::spawn(async move {
                let state = app.state::<Arc<AppState>>();
                // WHY: under the lock, so a recording lost right after its start is discarded
                // only once `start` has written the sidecar.
                let mut flow = state.flow.lock().await;
                if let Some(active) = flow.take_if(|active| active.path == path) {
                    if active.draft.is_some() {
                        log!("The draft was lost: {reason}");
                        return;
                    }
                    update_tray_icon(&app, false);
                    discard(&app, &path, &reason);
                }
            });
        }
        RecorderEvent::Heard { path } => {
            let app = app.clone();
            tauri::async_runtime::spawn(async move {
                let state = app.state::<Arc<AppState>>();
                let mut flow = state.flow.lock().await;
                if let Some(active) = flow.as_mut().filter(|active| active.path == path) {
                    confirm(&app, active);
                }
            });
        }
    }
}
