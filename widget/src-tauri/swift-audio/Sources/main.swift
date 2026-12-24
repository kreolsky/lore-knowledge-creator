/// Lore Audio Capture — the macOS audio helper of Lore Recorder.
///
/// Usage:
///   lore-audio-capture record <output.m4a> [--system-audio]
///   lore-audio-capture watch    — prints who uses the microphone, one JSON line per change
///
/// ARCH: line protocol with the Rust app. stdout: `ready`, `warning: <text>`, `error: <text>`.
/// The helper stops when its stdin closes, so a quit or a crash of the app finishes the file
/// instead of leaving a helper recording forever. Diagnostics go to the inherited stderr.

import Foundation

// WHY: once the app is gone its end of stdout is closed, and the default SIGPIPE would kill the
// helper before it finishes the file.
signal(SIGPIPE, SIG_IGN)

let args = Array(CommandLine.arguments.dropFirst())

switch args.first {
case "record" where args.count >= 2:
    runRecord(path: args[1], systemAudio: args.contains("--system-audio"))
case "watch":
    runWatch()
default:
    log("Usage: lore-audio-capture record <output.m4a> [--system-audio] | watch")
    exit(1)
}
