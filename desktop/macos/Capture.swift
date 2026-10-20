import AVFoundation
import AppKit
import Darwin
import Foundation

func diagnostic(_ message: String) {
    FileHandle.standardError.write(Data((message + "\n").utf8))
}

func fail(_ message: String, code: Int32 = 1) -> Never {
    diagnostic(message)
    exit(code)
}

final class StopSignal {
    let events: AsyncStream<Void>
    private var signals: [DispatchSourceSignal] = []
    private let lock = NSLock()
    private var stopped = false

    var isStopped: Bool {
        lock.lock()
        defer { lock.unlock() }
        return stopped
    }

    private func recordStop() {
        lock.lock()
        stopped = true
        lock.unlock()
    }

    init() {
        let pair = AsyncStream<Void>.makeStream(bufferingPolicy: .bufferingNewest(1))
        events = pair.stream
        for number in [SIGINT, SIGTERM] {
            signal(number, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: number, queue: .global())
            source.setEventHandler { [weak self] in
                self?.recordStop()
                pair.continuation.yield(())
            }
            source.resume()
            signals.append(source)
        }
    }
}

final class AudioOutput: NSObject {
    private let target = AVAudioFormat(
        commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: true
    )!
    private var converter: AVAudioConverter?
    private var inputFormat: AVAudioFormat?
    private let writer = DispatchQueue(label: "stream-filter.pcm-output")
    private let pendingLock = NSLock()
    private var pendingBytes = 0
    private(set) var bytesWritten = 0

    override init() {
        super.init()
        signal(SIGPIPE, SIG_IGN)
        let flags = fcntl(STDOUT_FILENO, F_GETFL)
        guard flags >= 0, fcntl(STDOUT_FILENO, F_SETFL, flags | O_NONBLOCK) == 0 else {
            fail("无法设置音频输出管道")
        }
    }

    func consume(_ input: AVAudioPCMBuffer) {
        let format = input.format
        if inputFormat != format {
            diagnostic("CAPTURE_FORMAT rate=\(format.sampleRate) channels=\(format.channelCount) frames=\(input.frameLength)")
            finish()
            guard let next = AVAudioConverter(from: format, to: target) else {
                fail("不支持系统音频格式转换")
            }
            next.downmix = true
            next.primeMethod = .none
            converter = next
            inputFormat = format
        }
        convert(input)
    }

    private func convert(_ input: AVAudioPCMBuffer?) {
        guard let converter else { return }
        let frames = input.map { Int(ceil(Double($0.frameLength) * 16000 / $0.format.sampleRate)) }
        let capacity = AVAudioFrameCount((frames ?? 4096) + 512)
        var supplied = false
        while true {
            guard let output = AVAudioPCMBuffer(pcmFormat: target, frameCapacity: capacity) else {
                fail("无法分配音频输出缓冲区")
            }
            var error: NSError?
            let status = converter.convert(to: output, error: &error) { _, state in
                if let input, !supplied {
                    supplied = true
                    state.pointee = .haveData
                    return input
                }
                state.pointee = input == nil ? .endOfStream : .noDataNow
                return nil
            }
            if let error { fail("音频转换失败：\(error.localizedDescription)") }
            if status == .error { fail("音频转换失败") }
            if output.frameLength > 0 {
                guard let samples = output.int16ChannelData?[0] else {
                    fail("转换结果不符合 PCM16 格式")
                }
                writePCM(UnsafeRawPointer(samples), count: Int(output.frameLength) * 2)
            }
            if status == .inputRanDry || status == .endOfStream { return }
            guard status == .haveData else { fail("未知音频转换状态") }
        }
    }

    private func writePCM(_ samples: UnsafeRawPointer, count: Int) {
        let data = Data(bytes: samples, count: count)
        pendingLock.lock()
        pendingBytes += count
        let buffered = pendingBytes
        pendingLock.unlock()
        guard buffered <= 960000 else { fail("音频输出持续积压超过30秒，采集已停止") }
        writer.async {
            data.withUnsafeBytes { bytes in
                var offset = 0
                var lastWrite = ProcessInfo.processInfo.systemUptime
                while offset < count {
                    let written = Darwin.write(STDOUT_FILENO, bytes.baseAddress!.advanced(by: offset), count - offset)
                    if written < 0 && errno == EINTR { continue }
                    if written < 0 && (errno == EAGAIN || errno == EWOULDBLOCK) {
                        guard ProcessInfo.processInfo.systemUptime - lastWrite < 30 else {
                            fail("音频消费者连续30秒未读取，采集已停止")
                        }
                        var descriptor = pollfd(fd: STDOUT_FILENO, events: Int16(POLLOUT), revents: 0)
                        let ready = Darwin.poll(&descriptor, 1, 1000)
                        guard ready >= 0 || errno == EINTR else { fail("音频输出等待失败：\(errno)") }
                        continue
                    }
                    guard written > 0 else { fail("音频消费者已关闭：\(errno)") }
                    offset += written
                    lastWrite = ProcessInfo.processInfo.systemUptime
                }
            }
            self.pendingLock.lock()
            self.pendingBytes -= count
            self.bytesWritten += count
            self.pendingLock.unlock()
        }
    }

    func finish() {
        convert(nil)
        writer.sync {}
    }
}

struct ApplicationInfo: Codable {
    let pid: Int32
    let name: String
    let bundle_id: String
}

@main
struct Capture {
    static func main() async throws {
        let args = Array(CommandLine.arguments.dropFirst())
        if args == ["--microphone-permission"] {
            let permission = AVCaptureDevice.authorizationStatus(for: .audio)
            print(permission == .authorized ? "granted" : permission == .notDetermined ? "required" : "denied")
            return
        }
        if args == ["--microphone"] {
            let allowed = await AVCaptureDevice.requestAccess(for: .audio)
            guard allowed else { fail("麦克风权限未授予，请在系统设置的麦克风权限中允许声页访问", code: 3) }
            let engine = AVAudioEngine()
            let input = engine.inputNode
            let format = input.outputFormat(forBus: 0)
            guard format.sampleRate > 0, format.channelCount > 0 else { fail("没有可用的麦克风输入设备") }
            let output = AudioOutput()
            input.installTap(onBus: 0, bufferSize: 4096, format: format) { buffer, _ in
                output.consume(buffer)
            }
            let stop = StopSignal()
            try engine.start()
            diagnostic("CAPTURE_STARTED")
            for await _ in stop.events { break }
            input.removeTap(onBus: 0)
            engine.stop()
            output.finish()
            diagnostic("CAPTURE_STOPPED bytes=\(output.bytesWritten)")
            return
        }
        if args == ["--permission"] {
            print("on-start")
            return
        }
        if args == ["--request-permission"] {
            print("on-start")
            return
        }
        if args == ["--applications"] {
            let applications: [ApplicationInfo] = NSWorkspace.shared.runningApplications.filter {
                $0.activationPolicy == .regular && $0.processIdentifier > 0 && !$0.isTerminated
                    && !($0.bundleIdentifier ?? "").isEmpty
            }.map { (application: NSRunningApplication) -> ApplicationInfo in
                let name = application.localizedName?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                return ApplicationInfo(pid: application.processIdentifier, name: name.isEmpty ? "未命名软件" : name,
                                       bundle_id: application.bundleIdentifier!)
            }
                .sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
            FileHandle.standardOutput.write(try JSONEncoder().encode(applications))
            return
        }
        guard args.count == 2, args[0] == "--pid", let pid = Int32(args[1]), pid > 0 else {
            fail("请选择一个正在运行的软件", code: 2)
        }
        guard #available(macOS 14.2, *) else { fail("按软件录制声音需要 macOS 14.2 或以上版本") }
        try await captureApplication(pid)
    }
}
