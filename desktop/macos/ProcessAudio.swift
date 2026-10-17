import AVFoundation
import AppKit
import CoreAudio
import Foundation

func audioCheck(_ status: OSStatus, _ operation: String) {
    guard status == noErr else { fail("\(operation)失败：\(status)") }
}

@available(macOS 14.2, *)
func applicationAudioProcesses(_ bundleID: String) -> [AudioObjectID] {
    var address = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyProcessObjectList,
        mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var size: UInt32 = 0
    audioCheck(AudioObjectGetPropertyDataSize(AudioObjectID(kAudioObjectSystemObject), &address, 0, nil, &size), "读取声音进程")
    var processes = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.stride)
    audioCheck(AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &address, 0, nil, &size, &processes), "读取声音进程")
    var selected: [AudioObjectID] = []
    for process in processes {
        var bundleAddress = AudioObjectPropertyAddress(mSelector: kAudioProcessPropertyBundleID,
            mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
        var identifier: Unmanaged<CFString>?
        var length = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
        audioCheck(AudioObjectGetPropertyData(process, &bundleAddress, 0, nil, &length, &identifier), "读取软件标识")
        guard let identifier else { fail("声音进程缺少软件标识") }
        let value = identifier.takeRetainedValue() as String
        if value == bundleID || value.hasPrefix(bundleID + ".") { selected.append(process) }
    }
    return selected
}

func systemOutputUID() -> String {
    var device = AudioDeviceID(0)
    var property = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDefaultOutputDevice,
        mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var size = UInt32(MemoryLayout<AudioDeviceID>.size)
    audioCheck(AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &property, 0, nil, &size, &device), "读取声音输出设备")
    guard device != 0 else { fail("当前没有可用的声音输出设备") }
    property.mSelector = kAudioDevicePropertyDeviceUID
    var identifier: Unmanaged<CFString>?
    size = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
    audioCheck(AudioObjectGetPropertyData(device, &property, 0, nil, &size, &identifier), "读取输出设备标识")
    guard let identifier else { fail("输出设备缺少标识") }
    return identifier.takeRetainedValue() as String
}

func applicationBundleIDs(_ application: NSRunningApplication) -> [String] {
    guard let root = application.bundleURL, let identifier = application.bundleIdentifier,
          let files = FileManager.default.enumerator(at: root, includingPropertiesForKeys: nil,
              options: [.skipsHiddenFiles]) else { fail("无法读取所选软件的声音组件") }
    var identifiers: Set<String> = [identifier]
    for case let url as URL in files where ["app", "xpc"].contains(url.pathExtension) {
        if let value = Bundle(url: url)?.bundleIdentifier { identifiers.insert(value) }
    }
    return identifiers.sorted()
}

@available(macOS 14.2, *)
func captureApplication(_ pid: Int32) async throws {
    guard pid > 0, let application = NSRunningApplication(processIdentifier: pid),
          let bundleID = application.bundleIdentifier else {
        fail("请选择一个正在运行的软件", code: 4)
    }
    let stop = StopSignal()
    var selected = applicationAudioProcesses(bundleID)
    diagnostic("CAPTURE_STAGE selected=\(selected.count)")
    if #unavailable(macOS 26.0) {
        diagnostic("CAPTURE_STARTED")
        while selected.isEmpty && !stop.isStopped {
            try await Task.sleep(for: .milliseconds(250))
            selected = applicationAudioProcesses(bundleID)
        }
    }
    if stop.isStopped { return }
    let description = CATapDescription(stereoMixdownOfProcesses: selected)
    description.name = "声页 · \(application.localizedName ?? bundleID)"
    description.isPrivate = true
    description.isExclusive = false
    description.muteBehavior = .unmuted
    if #available(macOS 26.0, *) {
        description.bundleIDs = applicationBundleIDs(application)
        description.isProcessRestoreEnabled = true
    }
    var tap: AudioObjectID = 0
    audioCheck(AudioHardwareCreateProcessTap(description, &tap), "创建所选软件的音频采集")
    diagnostic("CAPTURE_STAGE tap-created")
    defer { audioCheck(AudioHardwareDestroyProcessTap(tap), "释放音频采集") }
    var formatAddress = AudioObjectPropertyAddress(mSelector: kAudioTapPropertyFormat,
        mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var streamFormat = AudioStreamBasicDescription()
    var formatSize = UInt32(MemoryLayout<AudioStreamBasicDescription>.size)
    audioCheck(AudioObjectGetPropertyData(tap, &formatAddress, 0, nil, &formatSize, &streamFormat), "读取音频格式")
    let outputUID = systemOutputUID()
    let configuration: [String: Any] = [
        kAudioAggregateDeviceNameKey: description.name,
        kAudioAggregateDeviceUIDKey: UUID().uuidString,
        kAudioAggregateDeviceIsPrivateKey: true,
        kAudioAggregateDeviceMainSubDeviceKey: outputUID,
        kAudioAggregateDeviceIsStackedKey: false,
        kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: outputUID]],
        kAudioAggregateDeviceTapAutoStartKey: true,
        kAudioAggregateDeviceTapListKey: [[kAudioSubTapUIDKey: description.uuid.uuidString,
                                        kAudioSubTapDriftCompensationKey: true]],
    ]
    var device: AudioObjectID = 0
    audioCheck(AudioHardwareCreateAggregateDevice(configuration as CFDictionary, &device), "创建软件音频输入")
    diagnostic("CAPTURE_STAGE device-created")
    defer { audioCheck(AudioHardwareDestroyAggregateDevice(device), "释放软件音频输入") }
    var alive: UInt32 = 0
    var aliveProperty = AudioObjectPropertyAddress(mSelector: kAudioDevicePropertyDeviceIsAlive,
        mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    for _ in 0..<30 {
        if stop.isStopped { return }
        var size = UInt32(MemoryLayout<UInt32>.size)
        audioCheck(AudioObjectGetPropertyData(device, &aliveProperty, 0, nil, &size, &alive), "检查音频输入是否就绪")
        if alive != 0 { break }
        try await Task.sleep(for: .milliseconds(100))
    }
    guard alive != 0 else { fail("软件音频输入未能在三秒内准备完成") }
    diagnostic("CAPTURE_STAGE device-alive")
    var rateProperty = AudioObjectPropertyAddress(mSelector: kAudioDevicePropertyNominalSampleRate,
        mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
    var deviceRate = Float64(0)
    var rateSize = UInt32(MemoryLayout<Float64>.size)
    audioCheck(AudioObjectGetPropertyData(device, &rateProperty, 0, nil, &rateSize, &deviceRate), "读取音频输入采样率")
    guard deviceRate > 0 else { fail("软件音频输入采样率不可用") }
    diagnostic("CAPTURE_CLOCK tap_rate=\(streamFormat.mSampleRate) input_rate=\(deviceRate)")
    streamFormat.mSampleRate = deviceRate
    guard let format = AVAudioFormat(streamDescription: &streamFormat) else { fail("所选软件音频格式不可用") }
    let output = AudioOutput()
    let queue = DispatchQueue(label: "stream-filter.application-audio")
    var callback: AudioDeviceIOProcID?
    audioCheck(AudioDeviceCreateIOProcIDWithBlock(&callback, device, queue) { _, input, _, _, _ in
        let buffers = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: input))
        guard buffers.reduce(0, { $0 + $1.mNumberChannels }) == format.channelCount else {
            fail("输出设备带有额外输入通道，已停止采集以保持所选软件范围")
        }
        guard let buffer = AVAudioPCMBuffer(pcmFormat: format, bufferListNoCopy: input, deallocator: nil) else {
            fail("读取所选软件音频缓冲区失败")
        }
        if buffer.frameLength > 0 { output.consume(buffer) }
    }, "建立软件音频回调")
    diagnostic("CAPTURE_STAGE io-created")
    guard let callback else { fail("软件音频回调未创建") }
    defer { audioCheck(AudioDeviceDestroyIOProcID(device, callback), "释放软件音频回调") }
    diagnostic("CAPTURE_STAGE io-starting")
    audioCheck(AudioDeviceStart(device, callback), "开始录制所选软件")
    diagnostic("CAPTURE_STAGE io-running")
    if #available(macOS 26.0, *) { diagnostic("CAPTURE_STARTED") }
    let watcher = Task {
        var current = Set(selected)
        while !Task.isCancelled {
            try await Task.sleep(for: .milliseconds(500))
            let updated = applicationAudioProcesses(bundleID)
            if Set(updated) == current { continue }
            description.processes = updated
            var object: UnsafeMutableRawPointer? = Unmanaged.passUnretained(description).toOpaque()
            var property = AudioObjectPropertyAddress(mSelector: kAudioTapPropertyDescription,
                mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
            audioCheck(AudioObjectSetPropertyData(tap, &property, 0, nil,
                UInt32(MemoryLayout<UnsafeMutableRawPointer?>.size), &object), "更新所选软件的声音进程")
            current = Set(updated)
            diagnostic("CAPTURE_PROCESSES count=\(current.count)")
        }
    }
    for await _ in stop.events { break }
    watcher.cancel()
    _ = await watcher.result
    audioCheck(AudioDeviceStop(device, callback), "停止录制所选软件")
    queue.sync { output.finish() }
    diagnostic("CAPTURE_STOPPED bytes=\(output.bytesWritten)")
}
