import AVFoundation
import CoreMedia
import Foundation
import ScreenCaptureKit

final class AudioOutput: NSObject, SCStreamOutput {
    private let queue = DispatchQueue(label: "ptt.audio")
    private let destination: URL?
    private var file: AVAudioFile?
    private var failure: Error?
    private var frames: AVAudioFramePosition = 0

    init(destination: URL?) {
        self.destination = destination
    }

    func attach(to stream: SCStream) throws {
        if destination != nil {
            try stream.addStreamOutput(self, type: .audio, sampleHandlerQueue: queue)
        }
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer,
                of type: SCStreamOutputType) {
        guard type == .audio, let destination, failure == nil,
              let desc = sample.formatDescription,
              let asbd = CMAudioFormatDescriptionGetStreamBasicDescription(desc),
              let format = AVAudioFormat(streamDescription: asbd) else { return }
        let count = AVAudioFrameCount(sample.numSamples)
        guard count > 0, let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: count)
        else { return }
        buffer.frameLength = count
        let status = CMSampleBufferCopyPCMDataIntoAudioBufferList(
            sample, at: 0, frameCount: Int32(count), into: buffer.mutableAudioBufferList)
        guard status == noErr else {
            failure = NSError(domain: NSOSStatusErrorDomain, code: Int(status))
            return
        }
        do {
            if file == nil {
                file = try AVAudioFile(forWriting: destination, settings: format.settings,
                                      commonFormat: format.commonFormat,
                                      interleaved: format.isInterleaved)
            }
            try file?.write(from: buffer)
            frames += AVAudioFramePosition(count)
        } catch {
            failure = error
        }
    }

    func finish() throws -> AVAudioFramePosition {
        try queue.sync {
            file = nil
            if let failure { throw failure }
            return frames
        }
    }
}

@main
struct Capture {
    static func main() async {
        do {
            let arguments = CommandLine.arguments
            let probing = arguments == [arguments[0], "--probe"]
            guard probing || (arguments.count == 3 &&
                Double(arguments[2]).map({ $0 > 0 && $0 <= 60 }) == true) else {
                throw NSError(domain: "Usage: capture --probe | capture output.caf seconds(1–60)", code: 1)
            }
            let destination = probing ? nil : URL(fileURLWithPath: arguments[1])
            if let destination, FileManager.default.fileExists(atPath: destination.path) {
                throw NSError(domain: "Destination already exists", code: 1)
            }
            let content = try await SCShareableContent.excludingDesktopWindows(
                true, onScreenWindowsOnly: false)
            let matches = content.applications.filter { $0.bundleIdentifier == "com.now.gg.BlueStacks" }
            guard matches.count == 1, let display = content.displays.first else {
                throw NSError(domain: "BlueStacks or display unavailable", code: 1)
            }
            let filter = SCContentFilter(display: display, including: matches, exceptingWindows: [])
            if probing {
                print("PERMISSION_OK BlueStacks app filter available")
                return
            }
            let configuration = SCStreamConfiguration()
            configuration.capturesAudio = true
            configuration.captureMicrophone = false
            configuration.excludesCurrentProcessAudio = true
            configuration.sampleRate = 48000
            configuration.channelCount = 2
            let stream = SCStream(filter: filter, configuration: configuration, delegate: nil)
            let output = AudioOutput(destination: destination)
            try output.attach(to: stream)
            try await stream.startCapture()
            print("READY BlueStacks playback output only")
            fflush(stdout)
            try await Task.sleep(for: .seconds(Double(arguments[2])!))
            try await stream.stopCapture()
            let frames = try output.finish()
            guard frames > 0 else { throw NSError(domain: "No app audio frames received", code: 1) }
            print("DONE frames=\(frames)")
        } catch {
            let problem = error as NSError
            fputs("CAPTURE_ERROR \(problem.domain) \(problem.code): \(problem.localizedDescription)\n", stderr)
            exit(1)
        }
    }
}
