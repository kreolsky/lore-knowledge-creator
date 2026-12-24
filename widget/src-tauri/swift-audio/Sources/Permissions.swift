/// macOS privacy checks: the microphone and system audio recording.

import AVFoundation
import Foundation

/// Ask for the microphone when undetermined; false = refused.
func microphoneAllowed() -> Bool {
    switch AVCaptureDevice.authorizationStatus(for: .audio) {
    case .authorized: return true
    case .notDetermined: return waitForAnswer { AVCaptureDevice.requestAccess(for: .audio, completionHandler: $0) }
    default: return false
    }
}

enum SystemAudioPermission { case granted, refused, unknown }

/// WHY: a refused system-audio permission makes the tap deliver silence instead of an error, and
/// macOS has no public status call for it. These private TCC functions are the only way to tell;
/// acceptable because the app is not distributed through the App Store.
func systemAudioPermission() -> SystemAudioPermission {
    typealias Preflight = @convention(c) (CFString, CFDictionary?) -> Int32
    typealias Request = @convention(c) (CFString, CFDictionary?, @escaping @convention(block) (Bool) -> Void) -> Void

    let service = "kTCCServiceAudioCapture" as CFString
    guard let tcc = dlopen("/System/Library/PrivateFrameworks/TCC.framework/Versions/A/TCC", RTLD_NOW),
          let preflightSymbol = dlsym(tcc, "TCCAccessPreflight"),
          let requestSymbol = dlsym(tcc, "TCCAccessRequest")
    else { return .unknown }

    // 0 = granted, 1 = refused, anything else = not asked yet.
    switch unsafeBitCast(preflightSymbol, to: Preflight.self)(service, nil) {
    case 0: return .granted
    case 1: return .refused
    default:
        let request = unsafeBitCast(requestSymbol, to: Request.self)
        return waitForAnswer { request(service, nil, $0) } ? .granted : .refused
    }
}

private func waitForAnswer(_ ask: (@escaping (Bool) -> Void) -> Void) -> Bool {
    let done = DispatchSemaphore(value: 0)
    var granted = false
    ask { answer in
        granted = answer
        done.signal()
    }
    done.wait()
    return granted
}
