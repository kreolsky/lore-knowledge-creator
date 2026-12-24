/// The helper's side of the line protocol: messages to the app and the stop signal from it.

import Foundation

private let emitLock = NSLock()

/// Send one protocol line to the app.
func emit(_ line: String) {
    emitLock.withLock {
        print(line.replacingOccurrences(of: "\n", with: " "))
        fflush(stdout)
    }
}

func log(_ message: String) {
    FileHandle.standardError.write(Data("[lore-audio] \(message)\n".utf8))
}

/// Report a fatal problem and end the helper.
func fail(_ message: String) -> Never {
    log(message)
    emit("error: \(message)")
    exit(1)
}

/// Call `action` once stdin reaches its end: the app closed it, quit or crashed.
func onStdinClosed(_ action: @escaping () -> Void) {
    Thread.detachNewThread {
        while let data = try? FileHandle.standardInput.read(upToCount: 1024), !data.isEmpty {}
        action()
    }
}
