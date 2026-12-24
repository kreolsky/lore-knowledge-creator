/// The recorder's log. On the Mac it is written to `~/.lore-widget/lore.log`.
///
/// WHY: an app started from Finder keeps no stderr, so a call that was not recorded could not be
/// explained afterwards.

/// One line with the local time.
macro_rules! log {
    ($($arg:tt)*) => {
        eprintln!("{} [lore] {}", chrono::Local::now().format("%F %T"), format_args!($($arg)*))
    };
}

/// Point stderr at the log file, the helper's stderr with it. A terminal keeps its own output.
#[cfg(target_os = "macos")]
pub fn to_file() {
    use std::io::IsTerminal;
    use std::os::fd::AsRawFd;

    if std::io::stderr().is_terminal() {
        return;
    }
    let path = crate::store::data_dir().join("lore.log");
    // One previous log is kept, so the two never grow past a few megabytes.
    if std::fs::metadata(&path).is_ok_and(|meta| meta.len() > 2_000_000) {
        if let Err(e) = std::fs::rename(&path, path.with_extension("log.old")) {
            log!("Failed to rotate the log: {e}");
        }
    }
    match std::fs::OpenOptions::new().create(true).append(true).open(&path) {
        // SAFETY: both descriptors are open; dup2 leaves stderr valid after `file` is closed.
        Ok(file) => {
            if unsafe { libc::dup2(file.as_raw_fd(), libc::STDERR_FILENO) } < 0 {
                log!("Failed to redirect the log to {path:?}");
            }
        }
        Err(e) => log!("Failed to open {path:?}: {e}"),
    }
}
