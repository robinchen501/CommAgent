import AppKit
import AVFoundation
import CoreAudio
import Foundation

func check(_ status: OSStatus, _ action: String) throws {
    if status != noErr {
        throw NSError(domain: action, code: Int(status))
    }
}

final class Recording {
    let queue = DispatchQueue(label: "ptt.coreaudio")
    let file: AVAudioFile
    let format: AVAudioFormat
    var frames: AVAudioFramePosition = 0
    var callbacks = 0
    var inputBytes = 0
    var rejected = 0
    var error: Error?

    init(_ url: URL, asbd: inout AudioStreamBasicDescription) throws {
        guard let format = AVAudioFormat(streamDescription: &asbd) else {
            throw NSError(domain: "Invalid tap format", code: 1)
        }
        self.format = format
        file = try AVAudioFile(forWriting: url, settings: format.settings,
                               commonFormat: format.commonFormat, interleaved: format.isInterleaved)
    }

    func write(_ input: UnsafePointer<AudioBufferList>) {
        callbacks += 1
        let source = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: input))
        inputBytes += source.reduce(0) { $0 + Int($1.mDataByteSize) }
        guard error == nil, let first = source.first, first.mDataByteSize > 0,
              format.streamDescription.pointee.mBytesPerFrame > 0 else { return }
        let count = first.mDataByteSize / format.streamDescription.pointee.mBytesPerFrame
        guard let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: count) else {
            rejected += 1
            return
        }
        buffer.frameLength = count
        let destination = UnsafeMutableAudioBufferListPointer(buffer.mutableAudioBufferList)
        guard source.count == destination.count else { rejected += 1; return }
        for index in source.indices {
            guard let from = source[index].mData, let to = destination[index].mData,
                  source[index].mDataByteSize <= destination[index].mDataByteSize else {
                rejected += 1
                return
            }
            memcpy(to, from, Int(source[index].mDataByteSize))
        }
        do {
            try file.write(from: buffer)
            frames += AVAudioFramePosition(buffer.frameLength)
        } catch {
            self.error = error
        }
    }
}

func capture(_ url: URL, duration: TimeInterval) throws {
    let apps = NSRunningApplication.runningApplications(withBundleIdentifier: "com.now.gg.BlueStacks")
    guard apps.count == 1, var pid = apps.first?.processIdentifier else {
        throw NSError(domain: "BlueStacks app not uniquely running", code: 1)
    }
    var address = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyTranslatePIDToProcessObject,
        mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var process = AudioObjectID(kAudioObjectUnknown)
    var size = UInt32(MemoryLayout.size(ofValue: process))
    try check(AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &address,
        UInt32(MemoryLayout<pid_t>.size), &pid, &size, &process), "Translate BlueStacks PID")
    guard process != kAudioObjectUnknown else { throw NSError(domain: "No BlueStacks audio process", code: 1) }

    let description = CATapDescription(stereoMixdownOfProcesses: [process])
    description.name = "BlueStacks PTT playback"
    description.isPrivate = true
    description.muteBehavior = .unmuted
    var tap = AudioObjectID(kAudioObjectUnknown)
    try check(AudioHardwareCreateProcessTap(description, &tap), "Create private output tap")
    defer { AudioHardwareDestroyProcessTap(tap) }

    var formatAddress = AudioObjectPropertyAddress(mSelector: kAudioTapPropertyFormat,
        mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var asbd = AudioStreamBasicDescription()
    size = UInt32(MemoryLayout.size(ofValue: asbd))
    try check(AudioObjectGetPropertyData(tap, &formatAddress, 0, nil, &size, &asbd), "Get tap format")
    var uidAddress = AudioObjectPropertyAddress(mSelector: kAudioTapPropertyUID,
        mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var tapUID: CFString = "" as CFString
    size = UInt32(MemoryLayout<CFString>.size)
    try check(withUnsafeMutablePointer(to: &tapUID) {
        AudioObjectGetPropertyData(tap, &uidAddress, 0, nil, &size, $0)
    }, "Get registered tap UID")
    var outputAddress = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDefaultOutputDevice,
        mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var outputDevice = AudioObjectID(kAudioObjectUnknown)
    size = UInt32(MemoryLayout.size(ofValue: outputDevice))
    try check(AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &outputAddress,
        0, nil, &size, &outputDevice), "Get current playback device")
    var inputAddress = AudioObjectPropertyAddress(mSelector: kAudioDevicePropertyStreams,
        mScope: kAudioDevicePropertyScopeInput, mElement: kAudioObjectPropertyElementMain)
    var inputSize: UInt32 = 0
    if AudioObjectHasProperty(outputDevice, &inputAddress) {
        try check(AudioObjectGetPropertyDataSize(outputDevice, &inputAddress, 0, nil, &inputSize),
                  "Verify playback device has no input streams")
    }
    guard inputSize == 0 else { throw NSError(domain: "Playback device has input streams", code: 1) }
    var outputUIDAddress = AudioObjectPropertyAddress(mSelector: kAudioDevicePropertyDeviceUID,
        mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var outputUID: CFString = "" as CFString
    size = UInt32(MemoryLayout<CFString>.size)
    try check(withUnsafeMutablePointer(to: &outputUID) {
        AudioObjectGetPropertyData(outputDevice, &outputUIDAddress, 0, nil, &size, $0)
    }, "Read playback device UID")
    print("Playback clock verified: zero physical input streams")
    fflush(stdout)
    let config: [String: Any] = [
        kAudioAggregateDeviceNameKey: "BlueStacks PTT private output",
        kAudioAggregateDeviceUIDKey: UUID().uuidString,
        kAudioAggregateDeviceIsPrivateKey: true,
        kAudioAggregateDeviceTapAutoStartKey: true,
        kAudioAggregateDeviceMainSubDeviceKey: outputUID as String,
        kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: outputUID as String]],
        kAudioAggregateDeviceTapListKey: [[kAudioSubTapUIDKey: tapUID as String,
                                         kAudioSubTapDriftCompensationKey: true]],
    ]
    var device = AudioObjectID(kAudioObjectUnknown)
    try check(AudioHardwareCreateAggregateDevice(config as CFDictionary, &device), "Create tap device")
    defer { AudioHardwareDestroyAggregateDevice(device) }

    let recording = try Recording(url, asbd: &asbd)
    var callback: AudioDeviceIOProcID?
    try check(AudioDeviceCreateIOProcIDWithBlock(&callback, device, recording.queue) {
        _, input, _, _, _ in recording.write(input)
    }, "Create tap callback")
    defer { AudioDeviceDestroyIOProcID(device, callback!) }
    try check(AudioDeviceStart(device, callback), "Start BlueStacks tap")
    print("READY pid=\(pid), sampleRate=\(asbd.mSampleRate), channels=\(asbd.mChannelsPerFrame)")
    fflush(stdout)
    Thread.sleep(forTimeInterval: duration)
    try check(AudioDeviceStop(device, callback), "Stop BlueStacks tap")
    try recording.queue.sync {
        print("IO callbacks=\(recording.callbacks) inputBytes=\(recording.inputBytes) rejected=\(recording.rejected)")
        if let failure = recording.error { throw failure }
        guard recording.frames > 0 else { throw NSError(domain: "No output frames", code: 1) }
        print("DONE frames=\(recording.frames)")
    }
}

do {
    let arguments = CommandLine.arguments
    guard arguments.count == 3, let duration = Double(arguments[2]), duration > 0, duration <= 60
    else { throw NSError(domain: "Usage: capture_process_tap output.caf seconds(1–60)", code: 1) }
    let url = URL(fileURLWithPath: arguments[1])
    guard !FileManager.default.fileExists(atPath: url.path) else {
        throw NSError(domain: "Destination already exists", code: 1)
    }
    try capture(url, duration: duration)
} catch {
    let problem = error as NSError
    fputs("CAPTURE_ERROR \(problem.domain) \(problem.code): \(problem.localizedDescription)\n", stderr)
    exit(1)
}
