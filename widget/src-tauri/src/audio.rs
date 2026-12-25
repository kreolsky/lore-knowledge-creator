/// macOS audio capture via the bundled Swift helper (lore-audio-capture).
///
/// The helper writes M4A (AAC) directly to ~/.lore-widget/recordings/ and finishes the file when
/// its stdin closes, so the audio survives a quit or a crash of the app.

use crate::recording::{RecorderEvent, Started};
use crate::store;
use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use std::sync::{mpsc, Arc, Mutex};
use std::time::Duration;

struct Session {
    /// Dropping it closes the helper's stdin, which tells it to finish the file and exit.
    stdin: ChildStdin,
    exited: mpsc::Receiver<Result<(), String>>,
    path: PathBuf,
}

#[derive(Clone)]
pub struct AudioRecorder {
    session: Arc<Mutex<Option<Session>>>,
}

/// WHY: finishing a file takes well under a second; the limit only keeps a hung helper from
/// blocking the app forever.
const STOP_TIMEOUT: Duration = Duration::from_secs(30);

impl AudioRecorder {
    pub fn new() -> Self {
        Self { session: Arc::new(Mutex::new(None)) }
    }

    /// Get a cloneable handle for spawn_blocking.
    pub fn clone_arc(&self) -> Self {
        self.clone()
    }

    /// Path to the bundled or development Swift audio helper.
    pub fn helper_path() -> PathBuf {
        if let Ok(exe) = std::env::current_exe() {
            // .app bundle: Contents/MacOS/binary → Contents/Resources/lore-audio-capture
            let resources = exe.parent().unwrap().parent().unwrap()
                .join("Resources").join("lore-audio-capture");
            if resources.exists() {
                return resources;
            }
        }
        // Dev: swift build output (try release first, then debug)
        let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
        for profile in ["debug", "release"] {
            let path = manifest.join(format!("swift-audio/.build/{profile}/lore-audio-capture"));
            if path.exists() {
                return path;
            }
        }
        PathBuf::from("lore-audio-capture")
    }

    /// Start recording the default microphone, mixed with everything the Mac plays when
    /// `record_system_audio`; `Heard` follows once an app with a bundle-ID prefix from
    /// `listen_for` plays sound. Returns once audio is flowing (a permission prompt is waited for).
    pub fn start(
        &self,
        record_system_audio: bool,
        listen_for: &[&str],
        on_event: impl Fn(RecorderEvent) + Send + 'static,
    ) -> Result<Started, String> {
        if self.session.lock().unwrap().is_some() {
            return Err("Already recording".into());
        }
        let path = store::new_recording_path("m4a");
        let helper = Self::helper_path();
        let mut command = Command::new(&helper);
        command.arg("record").arg(&path);
        if record_system_audio {
            command.arg("--system-audio");
        }
        if !listen_for.is_empty() {
            command.arg("--listen-for").arg(listen_for.join(","));
        }
        let mut child = command
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .map_err(|e| format!("Failed to start audio helper at {helper:?}: {e}"))?;
        // WHY: `Child::wait` closes a stdin it still owns, which would stop the recording.
        let stdin = child.stdin.take().ok_or("No stdin")?;
        let stdout = child.stdout.take().ok_or("No stdout")?;

        let (ready_tx, ready_rx) = mpsc::channel();
        let recorder = self.clone();
        std::thread::spawn(move || recorder.follow(child, stdin, stdout, path, ready_tx, on_event));
        ready_rx.recv().unwrap_or_else(|_| Err("Audio helper exited before recording started".into()))
    }

    /// Reader thread: relay the helper's lines until it exits.
    fn follow(
        &self,
        mut child: Child,
        stdin: ChildStdin,
        stdout: ChildStdout,
        path: PathBuf,
        ready_tx: mpsc::Sender<Result<Started, String>>,
        on_event: impl Fn(RecorderEvent),
    ) {
        let (exit_tx, exit_rx) = mpsc::channel();
        let mut starting = Some((stdin, exit_rx));
        let mut warning = None;
        let mut error = None;
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            if line == "ready" {
                if let Some((stdin, exited)) = starting.take() {
                    // WHY: the session is stored here, before `start` returns, so a helper that
                    // dies right after `ready` still finds a session to end.
                    *self.session.lock().unwrap() = Some(Session { stdin, exited, path: path.clone() });
                    ready_tx.send(Ok(Started { path: path.clone(), warning: warning.take() })).ok();
                }
            } else if line == "heard" {
                on_event(RecorderEvent::Heard { path: path.clone() });
            } else if let Some(text) = line.strip_prefix("warning: ") {
                log!("Audio helper warning: {text}");
                match starting {
                    Some(_) => warning = Some(text.to_string()),
                    None => on_event(RecorderEvent::Warning(text.to_string())),
                }
            } else if let Some(text) = line.strip_prefix("error: ") {
                error = Some(text.to_string());
            } else {
                log!("Audio helper said: {line}");
            }
        }

        let result = match (child.wait(), error) {
            (_, Some(e)) => Err(e),
            (Ok(status), None) if status.success() => Ok(()),
            (Ok(status), None) => Err(format!("Audio helper ended unexpectedly ({status})")),
            (Err(e), None) => Err(format!("Audio helper could not be waited for: {e}")),
        };
        if starting.is_some() {
            let message = result.err().unwrap_or_else(|| "Audio helper exited before recording started".into());
            ready_tx.send(Err(message)).ok();
            return;
        }
        let abandoned = {
            let mut session = self.session.lock().unwrap();
            // The session of a stopped recording is already taken, and a newer one is not ours.
            match session.as_ref().is_some_and(|s| s.path == path) {
                true => session.take(),
                false => None,
            }
        };
        match abandoned {
            Some(_) => on_event(RecorderEvent::Lost {
                path,
                reason: result.err().unwrap_or_else(|| "Audio helper stopped by itself".into()),
            }),
            None => {
                exit_tx.send(result).ok();
            }
        }
    }

    /// Stop recording and return the path of the finished file.
    /// File is NOT deleted — cleanup handled by retention policy.
    pub fn stop(&self) -> Result<PathBuf, String> {
        let Session { stdin, exited, path } = self.session.lock().unwrap().take().ok_or("Not recording")?;
        drop(stdin);
        exited
            .recv_timeout(STOP_TIMEOUT)
            .map_err(|_| "Audio helper did not finish the recording".to_string())??;

        let size = std::fs::metadata(&path).map_err(|e| format!("Failed to read audio file: {e}"))?.len();
        if size < 8 {
            return Err("Recording too short or empty".into());
        }
        Ok(path)
    }
}
