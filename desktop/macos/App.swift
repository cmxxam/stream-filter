import AppKit
import Foundation
import UniformTypeIdentifiers
import WebKit

@MainActor
final class Desktop: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1220, height: 820),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
    let web = WKWebView()
    let status = NSTextField(labelWithString: "正在准备转写模型…")
    let mode = NSPopUpButton()
    let address = NSTextField(string: "http://127.0.0.1:11434")
    let model = NSTextField(string: "qwen2.5:7b")
    let key = NSSecureTextField(string: "")
    let start = NSButton(title: "启动", target: nil, action: nil)
    let file = NSButton(title: "打开录音", target: nil, action: nil)
    let stopAudio = NSButton(title: "停止文件转写", target: nil, action: nil)
    var process: Process?
    var url: URL?
    var buffer = Data()
    var stopping = false
    var quitting = false
    var startedTest = false
    var prepared = false
    var testFailed = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        prepare()
    }

    func prepare() {
        guard !prepared else { return }
        prepared = true
        window.title = "声页 · 录音阅读"
        let menu = NSMenu()
        let application = NSMenuItem()
        let actions = NSMenu()
        actions.addItem(withTitle: "退出 Stream Filter", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        application.submenu = actions
        menu.addItem(application)
        NSApp.mainMenu = menu
        window.center()
        window.minSize = NSSize(width: 850, height: 620)
        let column = NSStackView()
        column.orientation = .vertical
        column.alignment = .leading
        column.spacing = 10
        column.edgeInsets = NSEdgeInsets(top: 12, left: 12, bottom: 12, right: 12)
        mode.addItems(withTitles: ["关闭摘要", "Ollama 摘要", "API 摘要"])
        mode.target = self
        mode.action = #selector(changeMode)
        address.placeholderString = "摘要服务地址"
        model.placeholderString = "摘要模型"
        key.placeholderString = "API 密钥，仅用于本次启动"
        for input in [address, model, key] { input.widthAnchor.constraint(equalToConstant: 220).isActive = true }
        start.target = self
        start.action = #selector(toggleService)
        file.target = self
        file.action = #selector(openAudio)
        stopAudio.target = self
        stopAudio.action = #selector(stopFile)
        file.isEnabled = false
        stopAudio.isEnabled = false
        let settings = NSStackView(views: [mode, address, model, key, start])
        settings.orientation = .horizontal
        settings.spacing = 8
        let controls = NSStackView(views: [file, stopAudio, status])
        controls.spacing = 12
        column.addArrangedSubview(settings)
        column.addArrangedSubview(controls)
        column.addArrangedSubview(web)
        web.widthAnchor.constraint(equalTo: column.widthAnchor, constant: -24).isActive = true
        web.heightAnchor.constraint(greaterThanOrEqualToConstant: 500).isActive = true
        web.navigationDelegate = self
        web.uiDelegate = self
        web.configuration.userContentController.add(self, name: "openAudio")
        web.configuration.userContentController.add(self, name: "exportNotes")
        window.contentView = column
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        changeMode()
        launch()
    }

    @objc func changeMode() {
        address.isHidden = mode.indexOfSelectedItem == 0
        model.isHidden = mode.indexOfSelectedItem == 0
        key.isHidden = mode.indexOfSelectedItem != 2
        address.stringValue = mode.indexOfSelectedItem == 2 ? "https://api.openai.com/v1" : "http://127.0.0.1:11434"
        model.stringValue = mode.indexOfSelectedItem == 2 ? "gpt-4o-mini" : "qwen2.5:7b"
    }

    @objc func toggleService() {
        if let child = process, child.isRunning {
            stopping = true
            status.stringValue = "正在停止…"
            start.isEnabled = false
            web.loadHTMLString("", baseURL: nil)
            child.terminate()
        } else { launch() }
    }

    func launch() {
        if mode.indexOfSelectedItem == 2 && key.stringValue.isEmpty {
            status.stringValue = "请输入 API 密钥。"
            return
        }
        let resource = Bundle.main.resourceURL!
        let child = Process()
        child.executableURL = resource.appendingPathComponent("Runtime/StreamFilterRuntime")
        let provider = ["off", "ollama", "api"][mode.indexOfSelectedItem]
        child.arguments = ["--mode", provider]
        if provider != "off" {
            child.arguments! += ["--model", model.stringValue]
            guard let endpoint = URL(string: address.stringValue), endpoint.host != nil,
                  endpoint.user == nil, endpoint.password == nil, endpoint.query == nil else {
                status.stringValue = "摘要服务地址格式无效。"
                return
            }
            if provider == "ollama" { child.arguments! += ["--ollama-url", address.stringValue] }
        }
        var environment = ProcessInfo.processInfo.environment
        environment.removeValue(forKey: "OPENAI_API_KEY")
        if provider == "api" {
            environment["OPENAI_API_KEY"] = key.stringValue
            environment["OPENAI_BASE_URL"] = address.stringValue
        }
        child.environment = environment
        let output = Pipe()
        child.standardOutput = output
        let logs = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("Stream Filter", isDirectory: true)
        try! FileManager.default.createDirectory(at: logs, withIntermediateDirectories: true)
        let log = logs.appendingPathComponent("application.log")
        FileManager.default.createFile(atPath: log.path, contents: Data())
        child.standardError = try! FileHandle(forWritingTo: log)
        output.fileHandleForReading.readabilityHandler = { handle in
            let data = handle.availableData
            Task { @MainActor in self.consume(data) }
        }
        child.terminationHandler = { ended in
            Task { @MainActor in
                output.fileHandleForReading.readabilityHandler = nil
                self.process = nil
                self.url = nil
                self.file.isEnabled = false
                self.stopAudio.isEnabled = false
                self.start.isEnabled = true
                self.start.title = "启动"
                for input in [self.mode, self.address, self.model, self.key] { input.isEnabled = true }
                self.status.stringValue = self.stopping ? "已停止。可调整摘要设置后启动。" : "启动或运行失败，请查看应用日志。"
                if CommandLine.arguments.contains("--audio-test") && ended.terminationStatus != 0 && !self.stopping {
                    fatalError("服务启动或运行失败，退出状态 \(ended.terminationStatus)")
                }
                if self.quitting { NSApp.reply(toApplicationShouldTerminate: true) }
            }
        }
        process = child
        stopping = false
        buffer = Data()
        for input in [mode, address, model, key] { input.isEnabled = false }
        start.title = "停止服务"
        status.stringValue = "正在准备转写模型…"
        try! child.run()
    }

    func consume(_ data: Data) {
        buffer.append(data)
        while let end = buffer.firstIndex(of: 10) {
            let line = String(decoding: buffer[..<end], as: UTF8.self)
            buffer.removeSubrange(...end)
            let prefix = "STREAM_FILTER_READY "
            if line.hasPrefix(prefix) {
                let record = try! JSONSerialization.jsonObject(with: Data(line.dropFirst(prefix.count).utf8)) as! [String: String]
                let endpoint = URL(string: record["url"]!)!
                precondition(endpoint.host == "127.0.0.1")
                url = endpoint
                status.stringValue = "已就绪"
                file.isEnabled = true
                stopAudio.isEnabled = true
                web.load(URLRequest(url: endpoint))
                print("STREAM_FILTER_APP_READY " + endpoint.absoluteString)
                fflush(stdout)
            }
        }
    }

    @objc func openAudio() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = ["wav", "aiff", "aif", "flac", "mp3", "ogg"].map { UTType(filenameExtension: $0)! }
        panel.allowsMultipleSelection = false
        panel.beginSheetModal(for: window) { result in
            if result == .OK { self.post("/api/file", body: ["path": panel.url!.path, "realtime": false]) }
        }
    }

    @objc func stopFile() { post("/api/audio/stop", body: [:]) }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, message.frameInfo.request.url?.host == "127.0.0.1" else { return }
        if message.name == "openAudio" { openAudio() }
        if message.name == "exportNotes" { exportNotes() }
    }

    func exportNotes() {
        guard let endpoint = url else { return }
        let chooser = NSSavePanel()
        chooser.nameFieldStringValue = "声页转写记录.md"
        chooser.allowedContentTypes = [UTType(filenameExtension: "md")!]
        guard chooser.runModal() == .OK, let target = chooser.url else { return }
        URLSession.shared.dataTask(with: endpoint.appendingPathComponent("api/export")) { data, response, error in
            if let error { fatalError(error.localizedDescription) }
            precondition((response as! HTTPURLResponse).statusCode == 200)
            try! data!.write(to: target, options: .atomic)
            Task { @MainActor in self.status.stringValue = "转写记录已保存" }
        }.resume()
    }

    func post(_ path: String, body: [String: Any]) {
        var request = URLRequest(url: url!.appendingPathComponent(path))
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try! JSONSerialization.data(withJSONObject: body)
        URLSession.shared.dataTask(with: request) { data, response, error in
            Task { @MainActor in
                if let error { self.status.stringValue = error.localizedDescription; return }
                let http = response as! HTTPURLResponse
                if http.statusCode >= 400 {
                    self.status.stringValue = String(decoding: data!, as: UTF8.self)
                } else { self.status.stringValue = path.contains("stop") ? "文件转写已停止" : "正在处理录音…" }
            }
        }.resume()
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard CommandLine.arguments.contains("--audio-test"), !startedTest else { return }
        startedTest = true
        let position = CommandLine.arguments.firstIndex(of: "--audio-test")!
        let path = CommandLine.arguments[position + 1]
        web.callAsyncJavaScript(#"""
            const state = await (await fetch('/api/state')).json();
            if (state.summary_ready) throw Error('摘要关闭模式没有生效');
            const stream = new EventSource('/events');
            await new Promise((resolve, reject) => {
                stream.onopen = resolve;
                stream.onerror = () => reject(Error('实际事件连接失败'));
            });
            const requestFile = realtime => fetch('/api/file', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({path, realtime})});
            const started = await requestFile(true);
            if (!started.ok) throw Error(await started.text());
            const busy = await requestFile(true);
            if (busy.status !== 409) throw Error('重复输入未被阻止');
            const stopped = await fetch('/api/audio/stop', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
            if (!stopped.ok) throw Error(await stopped.text());
            const done = new Promise((resolve, reject) => {
                stream.onmessage = message => {
                    const event = JSON.parse(message.data);
                    if (event.type === 'file_done') resolve();
                    if (event.type === 'audio_error') reject(Error(event.error));
                };
            });
            const response = await requestFile(false);
            if (!response.ok) throw Error(await response.text());
            await done;
            await new Promise(resolve => setTimeout(resolve, 100));
            const lines = [...document.querySelectorAll('#transcript .line')];
            if (!lines.length) throw Error('没有实际转写');
            const again = new Promise((resolve, reject) => {
                stream.onmessage = message => {
                    const event = JSON.parse(message.data);
                    if (event.type === 'file_done') resolve();
                    if (event.type === 'audio_error') reject(Error(event.error));
                };
            });
            const repeated = await requestFile(false);
            if (!repeated.ok) throw Error(await repeated.text());
            await again;
            await new Promise(resolve => setTimeout(resolve, 100));
            const repeatedCount = document.querySelectorAll('#transcript .line').length;
            if (repeatedCount <= lines.length) throw Error('第二次录音没有产生新转写');
            stream.close();
            const finalState = await (await fetch('/api/state')).json();
            if (finalState.stats.action_items < 1) throw Error('真实课堂任务没有标记');
            const kept = [...document.querySelectorAll('#kept .kept-entry p')];
            if (!kept.length) throw Error('没有保留原文');
            const exported = await (await fetch('/api/export')).text();
            if (!exported.includes(kept[0].textContent)) throw Error('导出缺少实际原文');
            if (!exported.includes(' · 任务')) throw Error('导出缺少任务标记');
            const raw = await (await fetch('/api/transcript')).json();
            const displayed = [...document.querySelectorAll('#transcript .sentence-text')].map(line => line.textContent);
            if (JSON.stringify(displayed) !== JSON.stringify(raw.sentences.map(line => line.text))) throw Error('页面全文与原始转写不一致');
            if (!raw.sentences.every(line => line.decisions.length > 0)) throw Error('原句缺少 Laya 对应判断');
            document.querySelector('#transcript .line').click();
            if (document.querySelector('#current-sentence').textContent !== raw.sentences[0].text) throw Error('当前句与全文未关联');
            return JSON.stringify({title: document.title, count: lines.length, repeated_count: repeatedCount, text: lines.map(line => line.textContent).join('\n'), summary_ready: state.summary_ready, busy_status: busy.status, stopped: await stopped.json(), stats: finalState.stats, kept: kept.length, export_chars: exported.length});
            """#, arguments: ["path": path], in: nil, in: .page, completionHandler: { result in
                switch result {
                case .success(let value):
                    print("STREAM_FILTER_APP_TEST " + (value as! String))
                    fflush(stdout)
                    NSApp.terminate(nil)
                case .failure(let error):
                    self.testFailed = true
                    print("STREAM_FILTER_APP_TEST_ERROR \((error as NSError).userInfo)")
                    fflush(stdout)
                    NSApp.terminate(nil)
                }
            })
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let child = process, child.isRunning else { return .terminateNow }
        quitting = true
        stopping = true
        web.loadHTMLString("", baseURL: nil)
        child.terminate()
        return .terminateLater
    }
}

@main
struct Main {
    static func main() {
        let app = NSApplication.shared
        let desktop = Desktop()
        app.delegate = desktop
        app.setActivationPolicy(.regular)
        desktop.prepare()
        app.run()
        if desktop.testFailed { exit(1) }
        withExtendedLifetime(desktop) {}
    }
}
