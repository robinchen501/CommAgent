import CoreAudio
import Foundation
let system = AudioObjectID(kAudioObjectSystemObject)
let global = kAudioObjectPropertyScopeGlobal
let main = kAudioObjectPropertyElementMain
func check(_ status: OSStatus) {
    guard status == 0 else { fatalError("Core Audio error: \(status)") }
}
func deviceName(_ id: AudioObjectID) -> String {
    var addr = AudioObjectPropertyAddress(mSelector: kAudioObjectPropertyName, mScope: global, mElement: main)
    var value = "" as CFString
    var size = UInt32(MemoryLayout<CFString>.size)
    let result = withUnsafeMutablePointer(to: &value) { AudioObjectGetPropertyData(id, &addr, 0, nil, &size, $0) }
    return result == 0 ? value as String : ""
}
var addr = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDevices, mScope: global, mElement: main)
var size: UInt32 = 0
check(AudioObjectGetPropertyDataSize(system, &addr, 0, nil, &size))
var ids = [AudioObjectID](repeating: 0, count: Int(size)/4)
check(ids.withUnsafeMutableBufferPointer { AudioObjectGetPropertyData(system, &addr, 0, nil, &size, $0.baseAddress!) })
let matches = ids.filter { deviceName($0) == "BlackHole 2ch" }
guard matches.count == 1, let device = matches.first else { fatalError("BlackHole 2ch not uniquely present") }
func property<T>(_ selector: AudioObjectPropertySelector, _ scope: AudioObjectPropertyScope, _ value: inout T) {
    var address = AudioObjectPropertyAddress(mSelector: selector, mScope: scope, mElement: main)
    var bytes = UInt32(MemoryLayout<T>.size)
    check(withUnsafeMutablePointer(to: &value) { AudioObjectGetPropertyData(device, &address, 0, nil, &bytes, $0) })
}
var transport: UInt32 = 0
property(kAudioDevicePropertyTransportType, global, &transport)
guard transport == kAudioDeviceTransportTypeVirtual else { fatalError("Device must be virtual") }
for scope in [kAudioDevicePropertyScopeInput, kAudioDevicePropertyScopeOutput] {
    var format = AudioStreamBasicDescription()
    property(kAudioDevicePropertyStreamFormat, scope, &format)
    guard format.mFormatID == kAudioFormatLinearPCM, format.mFormatFlags & kAudioFormatFlagIsFloat != 0,
          format.mBitsPerChannel == 32 else { fatalError("Unexpected PCM format") }
}
let args = CommandLine.arguments
guard (2...3).contains(args.count),
      let seconds = args.count == 3 ? Double(args[2]) : 9,
      (1...120).contains(seconds) else { exit(2) }
let isolated = args[1] == "--isolated-stream"
for selector in [kAudioHardwarePropertyDefaultOutputDevice, kAudioHardwarePropertyDefaultSystemOutputDevice] {
    var route = AudioObjectID(0)
    var routeSize = UInt32(MemoryLayout<AudioObjectID>.size)
    var routeAddress = AudioObjectPropertyAddress(mSelector: selector, mScope: global, mElement: main)
    check(AudioObjectGetPropertyData(system, &routeAddress, 0, nil, &routeSize, &route))
    if isolated {
        guard !deviceName(route).hasPrefix("BlackHole") else {
            fatalError("Dedicated mode requires system and media output outside BlackHole")
        }
    } else {
        guard route == device else { fatalError("Default audio route is not BlackHole") }
    }
}
var format = AudioStreamBasicDescription()
property(kAudioDevicePropertyStreamFormat, kAudioDevicePropertyScopeInput, &format)
guard format.mChannelsPerFrame == 2, format.mBytesPerFrame == 8, format.mSampleRate == 48000
else { fatalError("Expected interleaved 48 kHz stereo float") }
let q = DispatchQueue(label: "blackhole-record")
var io: AudioDeviceIOProcID?
let streaming = args[1] == "--stream" || isolated
var audio = Data()
if !streaming { audio.reserveCapacity(Int(seconds * 384_000) + 384_000) }
let downstream = FileHandle.standardOutput
check(AudioDeviceCreateIOProcIDWithBlock(&io, device, q) { _, input, _, output, _ in
    for buffer in UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: input)) {
        if buffer.mNumberChannels == 2, let data = buffer.mData, buffer.mDataByteSize > 0 {
            if streaming {
                downstream.write(Data(bytes: data, count: Int(buffer.mDataByteSize)))
            } else {
                audio.append(data.assumingMemoryBound(to: UInt8.self), count: Int(buffer.mDataByteSize))
            }
        }
    }
    for buffer in UnsafeMutableAudioBufferListPointer(output) {
        if let data = buffer.mData { memset(data, 0, Int(buffer.mDataByteSize)) }
    }
})
check(AudioDeviceStart(device, io))
if streaming {
    fputs("READY\n", stderr)
    signal(SIGTERM, SIG_IGN)
    signal(SIGINT, SIG_IGN)
    let stopped = DispatchSemaphore(value: 0)
    let stop = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .global())
    let interrupt = DispatchSource.makeSignalSource(signal: SIGINT, queue: .global())
    stop.setEventHandler { stopped.signal() }
    interrupt.setEventHandler { stopped.signal() }
    stop.resume()
    interrupt.resume()
    stopped.wait()
} else {
    print("READY")
    fflush(stdout)
    Thread.sleep(forTimeInterval: seconds)
}
check(AudioDeviceStop(device, io))
check(AudioDeviceDestroyIOProcID(device, io!))
if !streaming { try q.sync {
    try audio.write(to: URL(fileURLWithPath: args[1]), options: .withoutOverwriting)
    print("Recorded bytes=\(audio.count)")
} }
