/// One private aggregate device: a real device as the clock, plus a tap on what the Mac plays.

import CoreAudio
import Foundation

final class CaptureDevice {
    private var aggregate = AudioObjectID(kAudioObjectUnknown)
    private var tap = AudioObjectID(kAudioObjectUnknown)
    private var proc: AudioDeviceIOProcID?
    private let ioQueue = DispatchQueue(label: "lore.audio.io", qos: .userInteractive)

    /// The default microphone, plus everything the Mac plays when `tapSystemAudio`.
    convenience init(
        tapSystemAudio: Bool, onCycle: @escaping (UnsafePointer<AudioBufferList>, AudioObjectID) -> Void
    ) throws {
        try self.init(
            clock: Self.defaultMicrophone(),
            tap: tapSystemAudio ? CATapDescription(monoGlobalTapButExcludeProcesses: []) : nil,
            wantedStreams: tapSystemAudio ? 2 : 1,
            onCycle: onCycle)
    }

    /// Build the aggregate and start it; `onCycle` runs on the audio path and must only copy.
    /// The input streams of `clock` come first, the tap last.
    init(
        clock: AudioObjectID, tap tapDescription: CATapDescription?, wantedStreams: Int,
        onCycle: @escaping (UnsafePointer<AudioBufferList>, AudioObjectID) -> Void
    ) throws {
        do {
            let clockUID = try readString(clock, kAudioDevicePropertyDeviceUID)
            var description: [String: Any] = [
                kAudioAggregateDeviceNameKey: "Lore Recorder",
                kAudioAggregateDeviceUIDKey: UUID().uuidString,
                kAudioAggregateDeviceIsPrivateKey: true,
                kAudioAggregateDeviceMainSubDeviceKey: clockUID,
                kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: clockUID]],
                // WHY: with auto-start on, the device may not run while nothing plays, and the
                // microphone would be lost with it.
                kAudioAggregateDeviceTapAutoStartKey: false,
            ]
            if let tapDescription {
                // WHY: drift compensation keeps the tap in step with the microphone clock, so one
                // IOProc delivers both sides already in sync and no mixing buffer is needed.
                description[kAudioAggregateDeviceTapListKey] = [
                    [kAudioSubTapUIDKey: try createTap(tapDescription), kAudioSubTapDriftCompensationKey: true],
                ]
            }
            try check(AudioHardwareCreateAggregateDevice(description as CFDictionary, &aggregate), "Creating the capture device")
            try waitForStreams(wantedStreams, tapped: tapDescription != nil)
            let device = aggregate
            try check(AudioDeviceCreateIOProcIDWithBlock(&proc, device, ioQueue) { _, input, _, output, _ in
                for buffer in UnsafeMutableAudioBufferListPointer(output) {
                    if let data = buffer.mData { memset(data, 0, Int(buffer.mDataByteSize)) }
                }
                onCycle(input, device)
            }, "Opening the capture device")
            try check(AudioDeviceStart(device, proc), "Starting the capture device")
        } catch {
            destroy()
            throw error
        }
    }

    /// Order matters: stop, the IOProc, the aggregate, then the tap it refers to.
    func destroy() {
        if let proc {
            AudioDeviceStop(aggregate, proc)
            AudioDeviceDestroyIOProcID(aggregate, proc)
            self.proc = nil
        }
        if aggregate != kAudioObjectUnknown {
            AudioHardwareDestroyAggregateDevice(aggregate)
            aggregate = AudioObjectID(kAudioObjectUnknown)
        }
        if tap != kAudioObjectUnknown {
            AudioHardwareDestroyProcessTap(tap)
            tap = AudioObjectID(kAudioObjectUnknown)
        }
    }

    static func defaultMicrophone() throws -> AudioObjectID {
        let mic = try readValue(
            AudioObjectID(kAudioObjectSystemObject), kAudioHardwarePropertyDefaultInputDevice,
            AudioObjectID(kAudioObjectUnknown))
        guard mic != kAudioObjectUnknown else { throw AudioError("No microphone found") }
        return mic
    }

    func sampleRate() throws -> Double {
        try readValue(aggregate, kAudioDevicePropertyNominalSampleRate, Float64(0))
    }

    private func createTap(_ description: CATapDescription) throws -> String {
        description.name = "Lore Recorder"
        description.isPrivate = true
        description.muteBehavior = .unmuted
        try check(AudioHardwareCreateProcessTap(description, &tap), "Tapping system audio")
        return description.uuid.uuidString
    }

    /// WHY: the streams of a fresh aggregate show up a moment after it is created.
    private func waitForStreams(_ wanted: Int, tapped: Bool) throws {
        for _ in 0..<40 {
            if try inputLayout(aggregate).filter({ $0 > 0 }).count >= wanted { return }
            usleep(50_000)
        }
        throw AudioError(tapped ? "System audio did not join the capture device" : "The microphone has no input")
    }
}
