/// Mixes one IOProc cycle to mono and appends it to the M4A (AAC, 128 kbit/s, 44.1 kHz, mono).

import AVFoundation

/// One IOProc cycle as copied off the audio thread: interleaved samples per input stream.
struct Cycle {
    let streams: [(channels: Int, samples: [Float])]
    /// The last stream is the system-audio tap, the ones before it are the microphone.
    let hasTap: Bool
    let sampleRate: Double
}

final class TrackWriter {
    // WHY: nil after `close` — AVAudioFile finishes the M4A only when the object is released
    // (its `close()` needs macOS 15); a file still held at `exit` is unreadable.
    private var file: AVAudioFile?
    private var converter: AVAudioConverter?
    private let output: AVAudioFormat

    init(url: URL) throws {
        let file = try AVAudioFile(forWriting: url, settings: [
            AVFormatIDKey: Int(kAudioFormatMPEG4AAC),
            AVSampleRateKey: 44100.0,
            AVNumberOfChannelsKey: 1,
            AVEncoderBitRateKey: 128_000,
            AVEncoderAudioQualityKey: AVAudioQuality.high.rawValue,
        ])
        self.file = file
        output = file.processingFormat
    }

    func append(_ cycle: Cycle) throws {
        let mono = Self.mix(cycle)
        guard !mono.isEmpty else { return }
        if converter?.inputFormat.sampleRate != cycle.sampleRate {
            try flush()
            guard let input = AVAudioFormat(standardFormatWithSampleRate: cycle.sampleRate, channels: 1),
                  let fresh = AVAudioConverter(from: input, to: output)
            else { throw AudioError("Unsupported sample rate \(cycle.sampleRate)") }
            log("recording at \(cycle.sampleRate) Hz")
            converter = fresh
        }
        guard let converter,
              let buffer = AVAudioPCMBuffer(pcmFormat: converter.inputFormat, frameCapacity: AVAudioFrameCount(mono.count))
        else { throw AudioError("Out of audio buffers") }
        buffer.frameLength = AVAudioFrameCount(mono.count)
        mono.withUnsafeBufferPointer { buffer.floatChannelData![0].update(from: $0.baseAddress!, count: mono.count) }
        try convert(buffer, with: converter)
    }

    func close() throws {
        defer { file = nil }
        try flush()
    }

    /// Write out the samples the converter still holds.
    private func flush() throws {
        guard let converter else { return }
        try convert(nil, with: converter)
        self.converter = nil
    }

    /// Feed one buffer (nil = end of stream) and write everything it produces.
    private func convert(_ input: AVAudioPCMBuffer?, with converter: AVAudioConverter) throws {
        var pending = input
        while true {
            guard let out = AVAudioPCMBuffer(pcmFormat: output, frameCapacity: 8192) else {
                throw AudioError("Out of audio buffers")
            }
            var error: NSError?
            let status = converter.convert(to: out, error: &error) { _, inputStatus in
                guard let buffer = pending else {
                    inputStatus.pointee = input == nil ? .endOfStream : .noDataNow
                    return nil
                }
                pending = nil
                inputStatus.pointee = .haveData
                return buffer
            }
            if status == .error { throw error ?? AudioError("Audio conversion failed") }
            if out.frameLength > 0 { try file?.write(from: out) }
            if status != .haveData || out.frameLength == 0 { return }
        }
    }

    /// Microphone downmixed to mono plus the tap downmixed to mono, clamped to ±1.
    private static func mix(_ cycle: Cycle) -> [Float] {
        let mic = cycle.hasTap ? cycle.streams.dropLast() : cycle.streams[...]
        var mono = downmix(mic)
        if cycle.hasTap, let tap = cycle.streams.last {
            for (i, sample) in downmix([tap]).enumerated() where i < mono.count {
                mono[i] = min(1, max(-1, mono[i] + sample))
            }
        }
        return mono
    }

    private static func downmix(_ streams: ArraySlice<(channels: Int, samples: [Float])>) -> [Float] {
        let channels = streams.reduce(0) { $0 + $1.channels }
        guard let first = streams.first, channels > 0 else { return [] }
        var mono = [Float](repeating: 0, count: first.samples.count / max(1, first.channels))
        for stream in streams where stream.channels > 0 {
            for frame in 0..<min(mono.count, stream.samples.count / stream.channels) {
                for channel in 0..<stream.channels {
                    mono[frame] += stream.samples[frame * stream.channels + channel]
                }
            }
        }
        return mono.map { $0 / Float(channels) }
    }
}
