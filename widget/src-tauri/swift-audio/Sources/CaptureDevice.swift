/// One private aggregate device: the default microphone plus a tap on everything the Mac plays.

import CoreAudio
import Foundation

final class CaptureDevice {
    let hasTap: Bool
    private var aggregate = AudioObjectID(kAudioObjectUnknown)
    private var tap = AudioObjectID(kAudioObjectUnknown)
    private var proc: AudioDeviceIOProcID?
    private let ioQueue = DispatchQueue(label: "lore.audio.io", qos: .userInteractive)

    /// Build the aggregate and start it; `onCycle` runs on the audio path and must only copy.
    init(tapSystemAudio: Bool, onCycle: @escaping (UnsafePointer<AudioBufferList>, AudioObjectID) -> Void) throws {
        hasTap = tapSystemAudio
        do {
            let mic = try Self.defaultMicrophone()
            let micUID = try readString(mic, kAudioDevicePropertyDeviceUID)
            var description: [String: Any] = [
                kAudioAggregateDeviceNameKey: "Lore Recorder",
                kAudioAggregateDeviceUIDKey: UUID().uuidString,
                kAudioAggregateDeviceIsPrivateKey: true,
                // The microphone is the clock of the aggregate.
                kAudioAggregateDeviceMainSubDeviceKey: micUID,
                kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: micUID]],
                // WHY: with auto-start on, the device may not run while nothing plays, and the
                // microphone would be lost with it.
                kAudioAggregateDeviceTapAutoStartKey: false,
            ]
            if tapSystemAudio {
                // WHY: drift compensation keeps the tap in step with the microphone clock, so one
                // IOProc delivers both sides already in sync and no mixing buffer is needed.
                description[kAudioAggregateDeviceTapListKey] = [
                    [kAudioSubTapUIDKey: try createTap(), kAudioSubTapDriftCompensationKey: true],
                ]
            }
            try check(AudioHardwareCreateAggregateDevice(description as CFDictionary, &aggregate), "Creating the capture device")
            try waitForStreams()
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

    private func createTap() throws -> String {
        let description = CATapDescription(monoGlobalTapButExcludeProcesses: [])
        description.name = "Lore Recorder"
        description.isPrivate = true
        description.muteBehavior = .unmuted
        try check(AudioHardwareCreateProcessTap(description, &tap), "Tapping system audio")
        return description.uuid.uuidString
    }

    /// WHY: the streams of a fresh aggregate show up a moment after it is created.
    private func waitForStreams() throws {
        let wanted = hasTap ? 2 : 1
        for _ in 0..<40 {
            if try inputLayout(aggregate).filter({ $0 > 0 }).count >= wanted { return }
            usleep(50_000)
        }
        throw AudioError(hasTap ? "System audio did not join the capture device" : "The microphone has no input")
    }
}
