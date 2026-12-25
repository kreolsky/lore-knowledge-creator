/// The `watch` command: which processes hold the microphone or play sound, as JSON lines.

import CoreAudio
import Foundation

/// One process with an open audio stream.
private struct Holder: Encodable, Equatable {
    let id: String
    let input: Bool
    let output: Bool
}

/// Print the holders once a second whenever they changed, until stdin closes.
///
/// WHY: while nobody holds the microphone the line is `[]`, whatever plays — sound alone is never
/// a call, and every video or notification would otherwise print a line.
func runWatch() -> Never {
    onStdinClosed { exit(0) }
    var last: [Holder]?
    var failing = false
    while true {
        do {
            let found = try audioHolders()
            let holders = found.contains(where: \.input) ? found : []
            if holders != last {
                last = holders
                emit(String(decoding: try JSONEncoder().encode(holders), as: UTF8.self))
            }
            failing = false
        } catch {
            if !failing { log("cannot list audio processes: \(error.localizedDescription)") }
            failing = true
        }
        sleep(1)
    }
}

private func audioHolders() throws -> [Holder] {
    try audioProcesses().compactMap { process, id in
        // A process that ends between the listing and the read simply holds nothing.
        let input = (try? readValue(process, kAudioProcessPropertyIsRunningInput, UInt32(0))) == 1
        let output = (try? readValue(process, kAudioProcessPropertyIsRunningOutput, UInt32(0))) == 1
        guard input || output else { return nil }
        return Holder(id: id.isEmpty ? "unknown" : id, input: input, output: output)
    }
    .sorted { ($0.id, $0.input ? 0 : 1, $0.output ? 0 : 1) < ($1.id, $1.input ? 0 : 1, $1.output ? 0 : 1) }
}

/// Every process known to Core Audio with its bundle ID, empty when it has none.
func audioProcesses() throws -> [(object: AudioObjectID, id: String)] {
    let system = AudioObjectID(kAudioObjectSystemObject)
    var addr = address(kAudioHardwarePropertyProcessObjectList)
    var size: UInt32 = 0
    try check(AudioObjectGetPropertyDataSize(system, &addr, 0, nil, &size), "Listing audio processes")
    var processes = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
    try check(AudioObjectGetPropertyData(system, &addr, 0, nil, &size, &processes), "Listing audio processes")
    processes.removeLast(processes.count - Int(size) / MemoryLayout<AudioObjectID>.size)

    return processes.map { ($0, (try? readString($0, kAudioProcessPropertyBundleID)) ?? "") }
}
