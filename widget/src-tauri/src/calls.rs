/// Call detection: records a call by itself from its start to its end.
///
/// The rule is a pure state machine (`Detector`); the macOS signal comes from the helper's `watch`.

use crate::{audio, recording, show_notification, AppState};
use serde::Deserialize;
use std::collections::{HashMap, HashSet};
use std::io::{BufRead, BufReader};
use std::process::{ChildStdin, Command, Stdio};
use std::sync::{mpsc, Arc};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Manager};

/// Apps whose calls are recorded: bundle-ID prefix → name shown to the person.
/// WHY: prefixes, because browsers play and record in helper processes (`com.google.Chrome.helper`).
/// Safari does it in `com.apple.WebKit.GPU`, which other apps with a web view share, so the name
/// may be wrong for those.
const APPS: [(&str, &str); 18] = [
    ("us.zoom.", "Zoom"),
    ("com.microsoft.teams", "Teams"),
    ("com.tinyspeck.slackmacgap", "Slack"),
    ("com.hnc.Discord", "Discord"),
    ("ru.keepcoder.Telegram", "Telegram"),
    ("org.telegram.desktop", "Telegram"),
    ("com.tdesktop.Telegram", "Telegram"),
    ("net.whatsapp.WhatsApp", "WhatsApp"),
    ("com.apple.avconferenced", "FaceTime"),
    ("com.apple.FaceTime", "FaceTime"),
    ("com.google.Chrome", "Chrome"),
    ("com.apple.Safari", "Safari"),
    ("com.apple.WebKit.GPU", "Safari"),
    ("org.mozilla.firefox", "Firefox"),
    ("com.microsoft.edgemac", "Edge"),
    ("company.thebrowser.", "Arc"),
    ("ru.yandex.desktop.yandex-browser", "Yandex Browser"),
    ("ru.yandex.yandex-browser", "Yandex Browser"),
];

const START_AFTER: Duration = Duration::from_secs(5);
const END_AFTER_SILENT: Duration = Duration::from_secs(3);
const END_AFTER_MUTED: Duration = Duration::from_secs(20);

/// A process that holds the microphone and/or plays sound.
#[derive(Debug, Clone, Deserialize)]
pub struct Holder {
    id: String,
    input: bool,
    output: bool,
}

#[derive(Debug, PartialEq)]
enum CallEvent {
    Started(&'static str),
    Ended,
}

struct Call {
    app: &'static str,
    /// Since when its app has not held the microphone.
    released: Option<Instant>,
    /// Since when its app has held neither the microphone nor the sound.
    silent: Option<Instant>,
}

#[derive(Default)]
struct Detector {
    /// Apps holding both the microphone and the sound, and since when.
    candidates: HashMap<&'static str, Instant>,
    call: Option<Call>,
}

impl Detector {
    /// INVARIANT: a call = a listed app holds the microphone AND plays sound for 5 s; it ends when
    /// that app has held neither for 3 s, or has released the microphone for 20 s.
    /// Why: dictation on a site mostly takes only the microphone, and one rule then covers native
    /// apps and browsers alike. Firefox opens a silent output stream with every microphone, so what
    /// starts here is only a draft until the app is heard (`Draft` in `recording.rs`). A closed tab
    /// drops both at once; an app that lets go of the microphone on mute keeps playing the others.
    fn step(&mut self, holders: &[Holder], now: Instant) -> Option<CallEvent> {
        // All processes of one app are taken together.
        let mut apps: HashMap<&'static str, (bool, bool)> = HashMap::new();
        for holder in holders {
            if let Some(app) = app_name(&holder.id) {
                let entry = apps.entry(app).or_default();
                *entry = (entry.0 || holder.input, entry.1 || holder.output);
            }
        }
        if let Some(call) = &mut self.call {
            let (input, output) = apps.get(call.app).copied().unwrap_or_default();
            if input {
                (call.released, call.silent) = (None, None);
                return None;
            }
            let released = *call.released.get_or_insert(now);
            if output {
                call.silent = None;
            } else {
                call.silent.get_or_insert(now);
            }
            let hung_up = call.silent.is_some_and(|since| now - since >= END_AFTER_SILENT);
            if !hung_up && now - released < END_AFTER_MUTED {
                return None;
            }
            self.call = None;
            self.candidates.clear();
            return Some(CallEvent::Ended);
        }
        self.candidates.retain(|app, _| apps.get(app) == Some(&(true, true)));
        for (app, _) in apps.iter().filter(|(_, held)| **held == (true, true)) {
            self.candidates.entry(app).or_insert(now);
        }
        let (app, _) = self.candidates.iter().find(|(_, since)| now - **since >= START_AFTER)?;
        self.call = Some(Call { app, released: None, silent: None });
        Some(CallEvent::Started(app))
    }
}

fn app_name(id: &str) -> Option<&'static str> {
    let matches = |prefix: &str| id.get(..prefix.len()).is_some_and(|head| head.eq_ignore_ascii_case(prefix));
    APPS.iter().find(|(prefix, _)| matches(prefix)).map(|(_, name)| *name)
}

/// The bundle-ID prefixes of an app from the list.
fn prefixes(app: &str) -> Vec<&'static str> {
    APPS.iter().filter(|(_, name)| *name == app).map(|(prefix, _)| *prefix).collect()
}

/// The helper's `watch`; dropping it closes the helper's stdin, which ends it.
struct Watch {
    _stdin: ChildStdin,
    changes: mpsc::Receiver<Vec<Holder>>,
}

impl Watch {
    fn start() -> Result<Self, String> {
        let mut child = Command::new(audio::AudioRecorder::helper_path())
            .arg("watch")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .map_err(|e| format!("Failed to start the call watcher: {e}"))?;
        let stdin = child.stdin.take().ok_or("No stdin")?;
        let stdout = child.stdout.take().ok_or("No stdout")?;
        let (tx, changes) = mpsc::channel();
        std::thread::spawn(move || {
            for line in BufReader::new(stdout).lines().map_while(Result::ok) {
                match serde_json::from_str(&line) {
                    Ok(holders) => {
                        tx.send(holders).ok();
                    }
                    Err(e) => log!("Call watcher said {line:?}: {e}"),
                }
            }
            log!("Call watcher ended: {:?}", child.wait());
        });
        Ok(Self { _stdin: stdin, changes })
    }
}

/// Detector thread: watches for calls while the setting is on.
pub fn run(app: AppHandle) {
    let state = app.state::<Arc<AppState>>();
    let mut detector = Detector::default();
    let mut watch: Option<Watch> = None;
    let mut holders = Vec::new();
    let mut unlisted = HashSet::new();
    let mut failures = 0;
    loop {
        if !state.config.lock().unwrap().auto_record {
            watch = None;
            holders.clear();
            if std::mem::take(&mut detector).call.is_some() {
                tauri::async_runtime::block_on(recording::call_ended(&app));
            }
            std::thread::sleep(Duration::from_secs(1));
            continue;
        }
        let received = match &watch {
            Some(watch) => watch.changes.recv_timeout(Duration::from_secs(1)),
            None => match Watch::start() {
                Ok(started) => {
                    watch = Some(started);
                    continue;
                }
                Err(e) => {
                    log!("{e}");
                    Err(mpsc::RecvTimeoutError::Disconnected)
                }
            },
        };
        match received {
            Ok(changed) => {
                log!("Microphone and sound: {}", describe(&changed));
                holders = changed;
                failures = 0;
                log_unlisted(&holders, &mut unlisted);
            }
            Err(mpsc::RecvTimeoutError::Timeout) => {}
            Err(mpsc::RecvTimeoutError::Disconnected) => {
                watch = None;
                holders.clear();
                failures += 1;
                if failures == 3 {
                    show_notification(&app, "Calls are not being recorded", "The call watcher does not run. Restart Lore Recorder.");
                }
                std::thread::sleep(Duration::from_secs(5));
            }
        }
        match detector.step(&holders, Instant::now()) {
            Some(CallEvent::Started(name)) => {
                log!("Possible call: {name}");
                tauri::async_runtime::block_on(recording::call_started(&app, name, prefixes(name)));
            }
            Some(CallEvent::Ended) => {
                log!("Call ended");
                tauri::async_runtime::block_on(recording::call_ended(&app));
            }
            None => {}
        }
    }
}

fn describe(holders: &[Holder]) -> String {
    let held = |h: &Holder| match (h.input, h.output) {
        (true, true) => "microphone+sound",
        (true, false) => "microphone",
        _ => "sound",
    };
    let parts: Vec<_> = holders.iter().map(|h| format!("{} {}", h.id, held(h))).collect();
    if parts.is_empty() { "nobody holds the microphone".into() } else { parts.join(", ") }
}

/// Log once every app outside the list that looks like a call, so the list can be extended.
fn log_unlisted(holders: &[Holder], seen: &mut HashSet<String>) {
    for holder in holders.iter().filter(|h| h.input && h.output && app_name(&h.id).is_none()) {
        if seen.insert(holder.id.clone()) {
            log!("An app outside the call list holds the microphone and plays sound: {}", holder.id);
        }
    }
}
