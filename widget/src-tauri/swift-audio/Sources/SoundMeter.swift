/// Tells a call from dictation: listens to one app and reports once it has really played sound.

import CoreAudio
import Foundation

final class SoundMeter {
    // WHY: in total, not in a row, because speech has gaps; three seconds, so a notification
    // chime does not count.
    private static let enoughSeconds = 3.0
    /// -60 dB. An app that only dictates plays exact zeros, a voice or a video peaks above -45 dB.
    private static let audible: Float = 0.001
    private static let maxFailures = 5

    private let prefixes: [String]
    private let onHeard: () -> Void
    private let control = DispatchQueue(label: "lore.audio.meter")

    // Confined to `control`.
    private var device: CaptureDevice?
    private var output = AudioObjectID(kAudioObjectUnknown)
    private var processes: [AudioObjectID] = []
    private var heardSeconds = 0.0
    private var stalledPolls = 0
    private var failures = 0

    // Written on the audio path, taken by `control`.
    private let lock = NSLock()
    private var loudFrames = 0
    private var cycles = 0

    /// `prefixes`: bundle-ID prefixes of the app; `onHeard` is called once at most.
    init(prefixes: [String], onHeard: @escaping () -> Void) {
        self.prefixes = prefixes.map { $0.lowercased() }
        self.onHeard = onHeard
    }

    func start() {
        control.async { [self] in poll() }
    }

    private func poll() {
        collect()
        if heardSeconds >= Self.enoughSeconds {
            return finish("the app plays sound")
        }
        do {
            try follow()
        } catch {
            failures += 1
            log("cannot listen to the app (\(failures)): \(error.localizedDescription)")
        }
        // WHY: a recording too many can be deleted, a lost call cannot be brought back.
        if failures >= Self.maxFailures {
            return finish("the app cannot be listened to")
        }
        control.asyncAfter(deadline: .now() + 1) { [self] in poll() }
    }

    private func collect() {
        guard let device else { return }
        let (frames, ran) = lock.withLock {
            defer { (loudFrames, cycles) = (0, 0) }
            return (loudFrames, cycles > 0)
        }
        if ran {
            (stalledPolls, failures) = (0, 0)
        } else {
            stalledPolls += 1
        }
        // INVARIANT: sound counts only while the app itself holds the microphone.
        // Why: a video or a playback started right after a voice message is not the other side.
        let holdsMicrophone = processes.contains {
            (try? readValue($0, kAudioProcessPropertyIsRunningInput, UInt32(0))) == 1
        }
        if frames > 0, holdsMicrophone, let rate = try? device.sampleRate(), rate > 0 {
            heardSeconds += Double(frames) / rate
        }
    }

    /// Keep the tap on the app's current processes and the current output device.
    private func follow() throws {
        let found = try audioProcesses()
            .filter { process in prefixes.contains { process.id.lowercased().hasPrefix($0) } }
            .map(\.object)
            .sorted()
        let current = try readValue(
            AudioObjectID(kAudioObjectSystemObject), kAudioHardwarePropertyDefaultOutputDevice,
            AudioObjectID(kAudioObjectUnknown))
        let stalled = stalledPolls >= 3
        if device != nil, found == processes, current == output, !stalled { return }

        device?.destroy()
        device = nil
        stalledPolls = 0
        (processes, output) = (found, current)
        if stalled { throw AudioError("no audio cycles") }
        guard !found.isEmpty else { return }

        let tap = CATapDescription(monoMixdownOfProcesses: found)
        // WHY: a headset is one device with its own microphone; the tap is the last stream only
        // after it has joined, and before that the person's own voice would be measured.
        let ownInputs = try inputLayout(current).filter { $0 > 0 }.count
        device = try CaptureDevice(clock: current, tap: tap, wantedStreams: ownInputs + 1) { [self] input, _ in
            measure(input)
        }
    }

    private func measure(_ input: UnsafePointer<AudioBufferList>) {
        let list = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: input))
        guard let buffer = list.last, let data = buffer.mData else { return }
        let count = Int(buffer.mDataByteSize) / MemoryLayout<Float>.size
        let samples = UnsafeBufferPointer(start: data.assumingMemoryBound(to: Float.self), count: count)
        let loud = samples.contains { abs($0) > Self.audible }
        lock.withLock {
            cycles += 1
            if loud { loudFrames += count / max(1, Int(buffer.mNumberChannels)) }
        }
    }

    private func finish(_ why: String) {
        device?.destroy()
        device = nil
        log("taken for a call: \(why)")
        onHeard()
    }
}
