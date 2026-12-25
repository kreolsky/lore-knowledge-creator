/// The `record` command: microphone and system audio into one M4A until stdin closes.

import CoreAudio
import Foundation

private let systemAudioHint = "Allow Lore Recorder in System Settings → Privacy & Security → Screen & System Audio Recording."

/// `listenFor`: bundle-ID prefixes of the app whose sound is reported as `heard`.
func runRecord(path: String, systemAudio: Bool, listenFor: [String]?) -> Never {
    let recording = Recording(url: URL(fileURLWithPath: path), wantsTap: systemAudio, listenFor: listenFor)
    recording.start()
    onStdinClosed { recording.stop() }
    // WHY: logout and shutdown send SIGTERM; the file must be finished then too.
    signal(SIGTERM, SIG_IGN)
    let terminate = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .global())
    terminate.setEventHandler { recording.stop() }
    terminate.resume()
    dispatchMain()
}

private final class Recording {
    private let url: URL
    private var wantsTap: Bool
    private let listenFor: [String]?
    private var meter: SoundMeter?
    /// Owns the device: start, rebuild and stop happen here, one at a time.
    private let control = DispatchQueue(label: "lore.audio.control")
    /// Owns the file and its converter.
    private let disk = DispatchQueue(label: "lore.audio.disk")
    private var device: CaptureDevice?
    private var writer: TrackWriter?
    /// Signalled by the first audio cycle of each device.
    private var firstCycle = DispatchSemaphore(value: 0)
    private var pendingRebuild: DispatchWorkItem?

    init(url: URL, wantsTap: Bool, listenFor: [String]?) {
        self.url = url
        self.wantsTap = wantsTap
        self.listenFor = listenFor
    }

    func start() {
        control.async { [self] in
            // INVARIANT: the microphone permission is settled before the file is created.
            // Why: with the permission refused macOS records silence without any error.
            guard microphoneAllowed() else {
                fail("Microphone access is off. Allow Lore Recorder in System Settings → Privacy & Security → Microphone.")
            }
            let measurable = wantsTap && checkSystemAudioPermission()
            do {
                writer = try TrackWriter(url: url)
                try open()
            } catch {
                abort("Recording could not start: \(error.localizedDescription)")
            }
            watchDefaultMicrophone()
            emit("ready")
            listen(measurable: measurable)
        }
    }

    func stop() {
        control.async { [self] in
            device?.destroy()
            device = nil
            do {
                try disk.sync { try writer?.close() }
            } catch {
                fail("The recording could not be finished: \(error.localizedDescription)")
            }
            exit(0)
        }
    }

    private func listen(measurable: Bool) {
        guard let listenFor else { return }
        // WHY: without a sure permission the tap may be silent, and a call would pass for dictation.
        guard measurable else {
            log("taken for a call: the app's sound cannot be measured")
            return emit("heard")
        }
        meter = SoundMeter(prefixes: listenFor) { emit("heard") }
        meter?.start()
    }

    /// True only when the permission is known to be granted.
    private func checkSystemAudioPermission() -> Bool {
        switch systemAudioPermission() {
        case .granted: return true
        case .unknown: log("the system audio permission could not be checked; recording both sides")
        case .refused:
            wantsTap = false
            emit("warning: System audio access is off, recording the microphone only. \(systemAudioHint)")
        }
        return false
    }

    /// Open the capture device; a failing tap falls back to the microphone alone.
    private func open() throws {
        if wantsTap {
            do {
                try openDevice(tap: true)
                return
            } catch {
                log("system audio failed: \(error.localizedDescription)")
                try openDevice(tap: false)
                emit("warning: System audio is unavailable, recording the microphone only (\(error.localizedDescription)). \(systemAudioHint)")
            }
        } else {
            try openDevice(tap: false)
        }
    }

    private func openDevice(tap: Bool) throws {
        let started = DispatchSemaphore(value: 0)
        firstCycle = started
        var announced = false
        let opened = try CaptureDevice(tapSystemAudio: tap) { [self] input, device in
            let list = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: input))
            let streams = list.map { buffer -> (channels: Int, samples: [Float]) in
                let count = Int(buffer.mDataByteSize) / MemoryLayout<Float>.size
                guard let data = buffer.mData else { return (Int(buffer.mNumberChannels), []) }
                return (Int(buffer.mNumberChannels), Array(UnsafeBufferPointer(start: data.assumingMemoryBound(to: Float.self), count: count)))
            }
            if !announced {
                announced = true
                started.signal()
            }
            disk.async { self.write(streams, hasTap: tap, device: device) }
        }
        guard started.wait(timeout: .now() + 5) == .success else {
            opened.destroy()
            throw AudioError("The microphone delivers no audio")
        }
        device = opened
        log("capturing the microphone\(tap ? " and system audio" : "")")
    }

    private var rate = 0.0
    private var rateDevice = AudioObjectID(kAudioObjectUnknown)
    private var rateReadAt = Date.distantPast

    /// WHY: a Bluetooth headset lowers its sample rate once its microphone opens, so the rate is
    /// read from the running device and re-read every second, never taken before the start.
    private func currentRate(of device: AudioObjectID) -> Double {
        if device != rateDevice || rateReadAt.timeIntervalSinceNow < -1 {
            if let fresh = try? readValue(device, kAudioDevicePropertyNominalSampleRate, Float64(0)), fresh > 0 {
                rate = fresh
            }
            rateDevice = device
            rateReadAt = Date()
        }
        return rate
    }

    private func write(_ streams: [(channels: Int, samples: [Float])], hasTap: Bool, device: AudioObjectID) {
        let rate = currentRate(of: device)
        guard rate > 0 else { return }
        do {
            try writer?.append(Cycle(streams: streams, hasTap: hasTap, sampleRate: rate))
        } catch {
            writer = nil
            fail("Writing the recording failed: \(error.localizedDescription). Audio up to that point: \(url.path)")
        }
    }

    /// Finish the file, then report: the audio up to the failure stays playable on disk.
    private func abort(_ message: String) -> Never {
        device?.destroy()
        disk.sync {
            try? writer?.close()
            writer = nil
        }
        fail(message)
    }

    private func watchDefaultMicrophone() {
        var addr = address(kAudioHardwarePropertyDefaultInputDevice)
        let status = AudioObjectAddPropertyListenerBlock(AudioObjectID(kAudioObjectSystemObject), &addr, control) { [self] _, _ in
            // WHY: plugging a headset in fires several changes in a row; rebuild once they settle.
            pendingRebuild?.cancel()
            let work = DispatchWorkItem { [self] in rebuild() }
            pendingRebuild = work
            control.asyncAfter(deadline: .now() + 0.3, execute: work)
        }
        if status != noErr {
            log("cannot watch the default microphone (\(status))")
            emit("warning: Lore Recorder will not follow a change of microphone during this recording.")
        }
    }

    /// The default microphone changed: reopen on the new one and keep writing the same file.
    private func rebuild() {
        log("the default microphone changed, reopening")
        device?.destroy()
        device = nil
        var lastError = ""
        for _ in 0..<10 {
            do {
                try open()
                return
            } catch {
                lastError = error.localizedDescription
                usleep(500_000)
            }
        }
        abort("Microphone lost during recording: \(lastError). Audio up to that point: \(url.path)")
    }
}
