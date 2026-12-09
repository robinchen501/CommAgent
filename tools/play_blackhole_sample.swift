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
guard CommandLine.arguments.count == 2 else { exit(2) }
let pcm = try Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))
guard pcm.count > 0, pcm.count % 8 == 0 else { exit(2) }
var format = AudioStreamBasicDescription()
property(kAudioDevicePropertyStreamFormat, kAudioDevicePropertyScopeOutput, &format)
guard format.mSampleRate == 48000, format.mChannelsPerFrame == 2, format.mBytesPerFrame == 8
else { fatalError("Unexpected BlackHole output format") }
let queue = DispatchQueue(label: "blackhole.synthetic-only")
var io: AudioDeviceIOProcID?
var offset = 0
check(AudioDeviceCreateIOProcIDWithBlock(&io, device, queue) { _, _, _, output, _ in
    for buffer in UnsafeMutableAudioBufferListPointer(output) {
        guard buffer.mNumberChannels == 2, let data = buffer.mData else { continue }
        let capacity = Int(buffer.mDataByteSize)
        memset(data, 0, capacity)
        let bytes = min(capacity, pcm.count - offset)
        if bytes > 0 {
            _ = pcm.copyBytes(to: data.assumingMemoryBound(to: UInt8.self), from: offset..<(offset + bytes))
            offset += bytes
        }
    }
})
check(AudioDeviceStart(device, io))
Thread.sleep(forTimeInterval: Double(pcm.count) / 384000 + 0.4)
check(AudioDeviceStop(device, io))
check(AudioDeviceDestroyIOProcID(device, io!))
queue.sync { print("BlackHole-only playback bytes=\(offset)/\(pcm.count)") }
