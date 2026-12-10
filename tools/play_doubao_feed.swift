import CoreAudio
import Foundation

private let deviceName = "BlackHole 16ch"
private let globalScope = kAudioObjectPropertyScopeGlobal
private let mainElement = kAudioObjectPropertyElementMain
private let stereoFrameBytes = 2 * MemoryLayout<Float32>.size

private func fail(_ message: String) -> Never {
    fputs(message + "\n", stderr)
    exit(1)
}

private func check(_ status: OSStatus, _ operation: String) {
    if status != noErr { fail("\(operation): Core Audio error \(status)") }
}

private func readProperty<T>(_ device: AudioObjectID, _ selector: AudioObjectPropertySelector,
                             _ scope: AudioObjectPropertyScope, into result: inout T) -> OSStatus {
    var address = AudioObjectPropertyAddress(mSelector: selector, mScope: scope, mElement: mainElement)
    var size = UInt32(MemoryLayout<T>.size)
    return withUnsafeMutablePointer(to: &result) {
        AudioObjectGetPropertyData(device, &address, 0, nil, &size, $0)
    }
}

private final class StereoFeed {
    private let condition = NSCondition()
    private var chunks: [Data] = []
    private var offset = 0

    func append(_ bytes: Data) {
        condition.lock()
        defer { condition.unlock() }
        while chunks.count >= 8 { condition.wait() }
        chunks.append(bytes)
    }

    func render(_ destination: UnsafeMutablePointer<Float32>, frames: Int, channels: Int) {
        condition.lock()
        defer { condition.unlock() }
        var written = 0
        while written < frames, let chunk = chunks.first {
            let count = min(frames - written, (chunk.count - offset) / stereoFrameBytes)
            chunk.withUnsafeBytes { buffer in
                for frame in 0..<count {
                    let sample = offset + frame * stereoFrameBytes
                    let channel = (written + frame) * channels
                    destination[channel] = buffer.loadUnaligned(fromByteOffset: sample, as: Float32.self)
                    destination[channel + 1] = buffer.loadUnaligned(
                        fromByteOffset: sample + MemoryLayout<Float32>.size, as: Float32.self)
                }
            }
            written += count
            offset += count * stereoFrameBytes
            if offset == chunk.count {
                chunks.removeFirst()
                offset = 0
                condition.signal()
            }
        }
    }

    func drain() {
        condition.lock()
        defer { condition.unlock() }
        while !chunks.isEmpty { condition.wait() }
    }
}

private func virtualDevice(named name: String) -> AudioDeviceID {
    let system = AudioObjectID(kAudioObjectSystemObject)
    var address = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDevices,
                                             mScope: globalScope, mElement: mainElement)
    var size: UInt32 = 0
    check(AudioObjectGetPropertyDataSize(system, &address, 0, nil, &size), "查找豆包音频设备")
    var devices = [AudioDeviceID](repeating: 0, count: Int(size) / MemoryLayout<AudioDeviceID>.size)
    check(devices.withUnsafeMutableBufferPointer {
        AudioObjectGetPropertyData(system, &address, 0, nil, &size, $0.baseAddress!)
    }, "读取音频设备")
    let matches = devices.filter { device in
        var candidate = "" as CFString
        return readProperty(device, kAudioObjectPropertyName, globalScope, into: &candidate) == noErr
            && candidate as String == name
    }
    guard matches.count == 1, let device = matches.first else { fail("未找到唯一的 \(name) 设备") }
    var transport: UInt32 = 0
    check(readProperty(device, kAudioDevicePropertyTransportType, globalScope, into: &transport), "检查设备类型")
    guard transport == kAudioDeviceTransportTypeVirtual else { fail("豆包设备必须是虚拟回环") }
    return device
}

private func play() throws {
    if CommandLine.arguments.dropFirst().elementsEqual(["--probe-telemic"]) {
        let device = virtualDevice(named: "Telemic")
        var input = AudioStreamBasicDescription()
        check(readProperty(device, kAudioDevicePropertyStreamFormat, kAudioDevicePropertyScopeInput,
                           into: &input), "读取 Telemic 输入格式")
        var output = AudioStreamBasicDescription()
        guard input.mSampleRate == 48_000, input.mChannelsPerFrame == 1,
              input.mFormatID == kAudioFormatLinearPCM,
              input.mBitsPerChannel == 32, input.mFormatFlags & kAudioFormatFlagIsFloat != 0,
              readProperty(device, kAudioDevicePropertyStreamFormat,
                           kAudioDevicePropertyScopeOutput, into: &output) != noErr
        else { fail("Telemic 需使用 48 kHz 单声道纯输入格式") }
        return
    }
    let device = virtualDevice(named: deviceName)
    var format = AudioStreamBasicDescription()
    check(readProperty(device, kAudioDevicePropertyStreamFormat, kAudioDevicePropertyScopeOutput, into: &format),
          "检查豆包回环格式")
    let channels = Int(format.mChannelsPerFrame)
    guard format.mSampleRate == 48_000, channels == 16, format.mBitsPerChannel == 32,
          format.mFormatID == kAudioFormatLinearPCM,
          format.mFormatFlags & kAudioFormatFlagIsFloat != 0,
          format.mFormatFlags & kAudioFormatFlagIsNonInterleaved == 0,
          format.mBytesPerFrame == channels * MemoryLayout<Float32>.size else {
        fail("BlackHole 16ch 需设为 48 kHz 交错 Float32")
    }
    if CommandLine.arguments.dropFirst().elementsEqual(["--probe"]) {
        var defaultInput: AudioDeviceID = 0
        check(readProperty(AudioObjectID(kAudioObjectSystemObject), kAudioHardwarePropertyDefaultInputDevice,
                           globalScope, into: &defaultInput), "检查默认输入")
        guard defaultInput == device else { fail("专用模式要求系统默认输入为 BlackHole 16ch") }
        return
    }
    let feed = StereoFeed()
    var io: AudioDeviceIOProcID?
    check(AudioDeviceCreateIOProcIDWithBlock(&io, device, DispatchQueue(label: "ptt.doubao-feed")) {
        _, _, _, output, _ in
        for buffer in UnsafeMutableAudioBufferListPointer(output) {
            guard let data = buffer.mData else { continue }
            memset(data, 0, Int(buffer.mDataByteSize))
            if Int(buffer.mNumberChannels) == channels {
                let frames = Int(buffer.mDataByteSize) / (channels * MemoryLayout<Float32>.size)
                feed.render(data.assumingMemoryBound(to: Float32.self), frames: frames, channels: channels)
            }
        }
    }, "创建豆包音频输出")
    check(AudioDeviceStart(device, io), "启动豆包音频输出")
    defer {
        _ = AudioDeviceStop(device, io)
        _ = AudioDeviceDestroyIOProcID(device, io!)
    }

    let input = FileHandle.standardInput
    var pending = Data()
    var written = 0
    while let chunk = try input.read(upToCount: 7_680), !chunk.isEmpty {
        pending.append(chunk)
        let whole = pending.count / stereoFrameBytes * stereoFrameBytes
        if whole == 0 { continue }
        feed.append(Data(pending.prefix(whole)))
        pending.removeFirst(whole)
        written += whole
    }
    guard pending.isEmpty else { fail("豆包音频流未对齐") }
    feed.drain()
    Thread.sleep(forTimeInterval: 0.12)
    print("Doubao feed bytes=\(written)")
}

do { try play() } catch { fail(error.localizedDescription) }
