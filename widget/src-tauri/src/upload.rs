/// The upload queue: finished recordings go to Lore one at a time and are retried after a failure.
///
/// ARCH: the queue is the set of sidecar files next to the recordings (`store::Upload`), so it
/// survives a quit, a crash and a reboot. Audio without a sidecar is never sent.

use crate::api::{UploadError, WidgetApi};
use crate::store::{self, Upload, UploadState};
use crate::{copy_to_clipboard, open_settings, rebuild_tray_menu, show_notification, truncate, AppState};
use std::path::Path;
use std::sync::Arc;
use std::time::Duration;
use tauri::{AppHandle, Manager};

/// Pause in seconds after each failed attempt; one more failure than pauses ends the retries.
const RETRY_PAUSES: [u64; 9] = [30, 60, 120, 300, 600, 1800, 3600, 3600, 3600];
const CLEANUP_INTERVAL: u64 = 86_400;
/// WHY: timers stand still while the computer sleeps, so the wall clock is re-read this often.
const MAX_SLEEP: u64 = 60;

/// Tell the worker that the queue has changed.
pub fn wake(app: &AppHandle) {
    app.state::<Arc<AppState>>().upload_wake.notify_one();
}

/// Put every failed upload back in the queue with its attempts reset.
pub fn retry_failed(app: &AppHandle) {
    for (path, upload) in store::list_uploads() {
        if upload.state == UploadState::Failed {
            save(&path, &Upload { state: UploadState::Pending, attempts: 0, next_at: 0, ..upload });
        }
    }
    rebuild_tray_menu(app);
    wake(app);
}

/// Pick up what the previous run of the app left behind. Call once, in the only running copy.
pub fn resume_left_over() {
    for (path, mut upload) in store::list_uploads() {
        if !path.exists() {
            log!("The audio of a queued upload is gone: {path:?}");
            store::remove_upload(&path);
            continue;
        }
        if upload.state == UploadState::Recording {
            upload.state = UploadState::Pending;
            // WHY: after a quick restart the previous helper may still be finishing the file.
            upload.next_at = store::unix_now() + 5;
        }
        if upload.state == UploadState::Pending {
            // Marks the upload as late, which keeps its transcript out of the clipboard.
            upload.last_error.get_or_insert_with(|| "The app quit before the upload".into());
            log!("Resuming the upload of {path:?}");
            save(&path, &upload);
        }
    }
}

/// The worker: uploads due recordings one by one and runs retention once a day.
pub async fn run(app: AppHandle) {
    let state = app.state::<Arc<AppState>>();
    let mut next_cleanup = 0;
    loop {
        let now = store::unix_now();
        if now >= next_cleanup {
            let days = state.config.lock().unwrap().retention_days;
            store::cleanup_old_recordings(days);
            next_cleanup = now + CLEANUP_INTERVAL;
        }
        let mut pending = store::list_uploads();
        pending.retain(|(_, upload)| upload.state == UploadState::Pending);
        if let Some((path, upload)) = pending.iter().find(|(_, upload)| upload.next_at <= now) {
            attempt(&app, path, upload.clone()).await;
            // WHY: when the disk refuses the new state, the same upload stays due; without this
            // pause it would be sent again and again without a break.
            if store::list_uploads().iter().any(|(p, u)| p == path && u.state == UploadState::Pending && u.next_at <= now) {
                log!("The upload state of {path:?} could not be updated, pausing the queue");
                tokio::time::sleep(Duration::from_secs(3600)).await;
            }
            continue;
        }
        let due = pending.iter().map(|(_, upload)| upload.next_at - now).min();
        let sleep = Duration::from_secs(due.unwrap_or(MAX_SLEEP).min(MAX_SLEEP));
        tokio::time::timeout(sleep, state.upload_wake.notified()).await.ok();
    }
}

/// One upload attempt; leaves the sidecar removed, rescheduled or failed.
async fn attempt(app: &AppHandle, path: &Path, upload: Upload) {
    let state = app.state::<Arc<AppState>>();
    let key = store::decode_api_key(&state.config.lock().unwrap().api_key_encoded);
    let Some((base_url, token)) = key else {
        give_up(app, path, upload, "No API key. Add it in Settings, then choose Retry failed uploads in the tray menu.");
        open_settings(app);
        return;
    };
    let audio = match tokio::fs::read(path).await {
        Ok(audio) => audio,
        Err(e) => return give_up(app, path, upload, &format!("The audio file could not be read: {e}")),
    };
    let filename = path.file_name().unwrap_or_default().to_string_lossy();
    let api = WidgetApi::new(&base_url, &token);
    log!("Uploading {filename} ({} bytes), attempt {}", audio.len(), upload.attempts + 1);
    match api.upload_audio(audio, &filename).await {
        Ok(response) => {
            log!("Uploaded, ref_id={}", response.reference_id);
            store::remove_upload(path);
            // INVARIANT: the clipboard is written only for a manual recording uploaded on its first attempt.
            // Why: hours later, or during a call, it would replace what the person has just copied.
            let to_clipboard = !upload.auto && upload.last_error.is_none();
            tauri::async_runtime::spawn(await_transcript(app.clone(), api, response.reference_id, to_clipboard));
        }
        Err(UploadError::Final(e)) => give_up(app, path, upload, &e),
        Err(UploadError::Retry(e)) => reschedule(app, path, upload, e),
    }
}

fn reschedule(app: &AppHandle, path: &Path, mut upload: Upload, error: String) {
    let Some(pause) = RETRY_PAUSES.get(upload.attempts as usize) else {
        return give_up(app, path, upload, &error);
    };
    log!("{error}; next attempt in {pause} s");
    if upload.attempts == 0 {
        show_notification(app, "Upload failed, will retry", &truncate(&error, 200));
    }
    upload.attempts += 1;
    upload.next_at = store::unix_now() + pause;
    upload.last_error = Some(error);
    save(path, &upload);
}

/// Stop retrying: the audio is kept until the person retries it from the tray menu.
fn give_up(app: &AppHandle, path: &Path, mut upload: Upload, error: &str) {
    log!("Upload of {path:?} given up: {error}");
    upload.attempts += 1;
    upload.state = UploadState::Failed;
    upload.last_error = Some(error.to_string());
    save(path, &upload);
    rebuild_tray_menu(app);
    show_notification(app, "Upload failed, the recording is kept", &truncate(error, 200));
}

fn save(path: &Path, upload: &Upload) {
    if let Err(e) = store::write_upload(path, upload) {
        log!("{e}");
    }
}

/// Wait for the transcript, then put it in the history and tell the person.
async fn await_transcript(app: AppHandle, api: WidgetApi, reference_id: String, to_clipboard: bool) {
    for _ in 0..900 {
        tokio::time::sleep(Duration::from_secs(2)).await;
        let status = match api.poll_status(&reference_id).await {
            Ok(status) => status,
            Err(e) => {
                log!("Poll error: {e}");
                show_notification(&app, "Poll failed", &truncate(&e, 200));
                return;
            }
        };
        match status.status.as_deref() {
            Some("ready") => return deliver(&app, reference_id, status.content.unwrap_or_default(), to_clipboard),
            Some("error") => {
                show_notification(&app, "Transcription error", "Server failed to transcribe");
                return;
            }
            _ => {}
        }
    }
    show_notification(&app, "Timeout", "Transcription took too long");
}

fn deliver(app: &AppHandle, reference_id: String, text: String, to_clipboard: bool) {
    log!("Transcript of {reference_id}: {} characters", text.chars().count());
    if text.is_empty() {
        return;
    }
    if to_clipboard {
        copy_to_clipboard(app, &text);
        show_notification(app, "Copied to clipboard", &truncate(&text, 80));
    } else {
        show_notification(app, "Recording transcribed", &truncate(&text, 80));
    }
    let state = app.state::<Arc<AppState>>();
    {
        let mut config = state.config.lock().unwrap();
        let timestamp = store::history_timestamp();
        store::add_history_entry(&mut config, store::HistoryEntry { text, timestamp, reference_id });
        store::save_config(&config);
    }
    rebuild_tray_menu(app);
}
