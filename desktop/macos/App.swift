import AppKit
import Foundation
import UniformTypeIdentifiers
import WebKit

@MainActor
final class DropWebView: WKWebView {
    var onAudioFile: ((String) -> Void)?

    private func draggedPaths(_ sender: NSDraggingInfo) -> [String] {
        let options: [NSPasteboard.ReadingOptionKey: Any] = [.urlReadingFileURLsOnly: true]
        guard let urls = sender.draggingPasteboard.readObjects(forClasses: [NSURL.self], options: options) as? [URL]
        else { return [] }
        let extensions: Set<String> = ["wav", "aiff", "aif", "flac", "mp3", "ogg", "m4a"]
        return urls.filter { extensions.contains($0.pathExtension.lowercased()) }.map(\.path)
    }

    override func draggingEntered(_ sender: NSDraggingInfo) -> NSDragOperation {
        draggedPaths(sender).isEmpty ? [] : .copy
    }

    override func performDragOperation(_ sender: NSDraggingInfo) -> Bool {
        guard let path = draggedPaths(sender).first else { return false }
        onAudioFile?(path)
        return true
    }
}

@MainActor
final class Desktop: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1220, height: 820),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
    let web = DropWebView()
    let status = NSTextField(labelWithString: "正在准备转写模型…")
    let mode = NSPopUpButton()
    let key = NSSecureTextField(string: "")
    let start = NSButton(title: "启动", target: nil, action: nil)
    let file = NSButton(title: "打开录音", target: nil, action: nil)
    let stopAudio = NSButton(title: "停止文件转写", target: nil, action: nil)
    let retryStartup = NSButton(title: "重新启动", target: nil, action: nil)
    var process: Process?
    var url: URL?
    var buffer = Data()
    var stopping = false
    var quitting = false
    var startedTest = false
    var prepared = false
    var testFailed = false
    var normalFrame: NSRect?
    var webMinimumHeight: NSLayoutConstraint?
    var compactWindow = false
    var danmakuWindow = false
    var compactDragOrigin: NSPoint?

    func applicationDidFinishLaunching(_ notification: Notification) {
        prepare()
    }

    func prepare() {
        guard !prepared else { return }
        prepared = true
        window.title = "声页 · 实时会议空间"
        let menu = NSMenu()
        let application = NSMenuItem()
        let actions = NSMenu()
        actions.addItem(withTitle: "退出 Stream Filter", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        application.submenu = actions
        menu.addItem(application)
        // 编辑菜单缺位时 WKWebView 的 Cmd+C/V/A 没有可触发的菜单项，输入框无法复制粘贴
        let editItem = NSMenuItem()
        let editMenu = NSMenu(title: "编辑")
        for (title, action, key) in [("剪切", "cut:", "x"), ("拷贝", "copy:", "c"), ("粘贴", "paste:", "v"), ("全选", "selectAll:", "a")] {
            let item = NSMenuItem(title: title, action: Selector(action), keyEquivalent: key)
            editMenu.addItem(item)
        }
        editItem.submenu = editMenu
        menu.addItem(editItem)
        NSApp.mainMenu = menu
        window.center()
        window.minSize = NSSize(width: 850, height: 620)
        let column = NSStackView()
        column.orientation = .vertical
        column.alignment = .leading
        column.spacing = 10
        column.edgeInsets = NSEdgeInsets(top: 0, left: 0, bottom: 0, right: 0)
        mode.addItems(withTitles: ["DeepSeek 摘要", "关闭摘要"])
        mode.target = self
        mode.action = #selector(changeMode)
        key.placeholderString = "DeepSeek 密钥（留空则用已保存的）"
        key.widthAnchor.constraint(equalToConstant: 260).isActive = true
        start.target = self
        start.action = #selector(toggleService)
        file.target = self
        file.action = #selector(openAudio)
        stopAudio.target = self
        stopAudio.action = #selector(stopFile)
        retryStartup.target = self
        retryStartup.action = #selector(restartAfterFailure)
        retryStartup.isHidden = true
        file.isEnabled = false
        stopAudio.isEnabled = false
        web.onAudioFile = { path in self.importAudio(path) }
        column.addArrangedSubview(status)
        column.addArrangedSubview(retryStartup)
        column.addArrangedSubview(web)
        web.widthAnchor.constraint(equalTo: column.widthAnchor).isActive = true
        webMinimumHeight = web.heightAnchor.constraint(greaterThanOrEqualToConstant: 500)
        webMinimumHeight?.isActive = true
        web.navigationDelegate = self
        web.uiDelegate = self
        web.configuration.userContentController.add(self, name: "openAudio")
        web.configuration.userContentController.add(self, name: "exportNotes")
        web.configuration.userContentController.add(self, name: "exportStructure")
        web.configuration.userContentController.add(self, name: "openFolder")
        web.configuration.userContentController.add(self, name: "meetingWindow")
        if CommandLine.arguments.contains("--help-test") {
            web.configuration.userContentController.addUserScript(WKUserScript(
                source: "window.workspaceErrors = []; addEventListener('error', event => workspaceErrors.push(event.message)); addEventListener('unhandledrejection', event => workspaceErrors.push(String(event.reason)));",
                injectionTime: .atDocumentStart, forMainFrameOnly: true))
        }
        window.contentView = column
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        // 自动化验收需要确定性的摘要关闭模式；界面密钥配置另行验证
        if CommandLine.arguments.contains("--audio-test") || CommandLine.arguments.contains("--live-test") || CommandLine.arguments.contains("--content-test") {
            mode.selectItem(at: 1)
        }
        changeMode()
        launch()
    }

    @objc func changeMode() {
        key.isHidden = mode.indexOfSelectedItem == 1
    }

    @objc func restartAfterFailure() {
        guard process == nil else { return }
        launch()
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
        let resource = Bundle.main.resourceURL!
        let child = Process()
        child.executableURL = resource.appendingPathComponent("Runtime/StreamFilterRuntime")
        let provider = mode.indexOfSelectedItem == 1 ? "off" : "api"
        child.arguments = ["--mode", provider]
        if CommandLine.arguments.contains("--lan") { child.arguments! += ["--lan"] }
        if let position = CommandLine.arguments.firstIndex(of: "--port") {
            precondition(position + 1 < CommandLine.arguments.count, "端口参数缺少数值")
            child.arguments! += ["--port", CommandLine.arguments[position + 1]]
        }
        if let position = CommandLine.arguments.firstIndex(of: "--data-dir") ?? CommandLine.arguments.firstIndex(of: "--content-test") {
            precondition(position + 1 < CommandLine.arguments.count, "内容检查需要独立的数据目录")
            child.arguments! += ["--data-dir", CommandLine.arguments[position + 1]]
        }
        var environment = ProcessInfo.processInfo.environment
        environment.removeValue(forKey: "DEEPSEEK_API_KEY")
        if provider == "api", !key.stringValue.isEmpty {
            environment["DEEPSEEK_API_KEY"] = key.stringValue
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
                for input in [self.mode, self.key] { input.isEnabled = true }
                self.status.isHidden = false
                self.status.stringValue = self.stopping ? "已停止。" : "无法打开会议记录或启动服务。请先处理系统的文件夹访问提示，再重新启动。"
                self.retryStartup.isHidden = self.quitting
                if (CommandLine.arguments.contains("--audio-test") || CommandLine.arguments.contains("--live-test")) && ended.terminationStatus != 0 && !self.stopping {
                    fatalError("服务启动或运行失败，退出状态 \(ended.terminationStatus)")
                }
                if self.quitting { NSApp.reply(toApplicationShouldTerminate: true) }
            }
        }
        process = child
        stopping = false
        buffer = Data()
        for input in [mode, key] { input.isEnabled = false }
        start.title = "停止服务"
        status.isHidden = false
        retryStartup.isHidden = true
        status.stringValue = "正在打开会议记录并准备转写模型…"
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
                status.isHidden = true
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
        panel.allowedContentTypes = ["wav", "aiff", "aif", "flac", "mp3", "ogg", "m4a"].map { UTType(filenameExtension: $0)! }
        panel.allowsMultipleSelection = false
        panel.beginSheetModal(for: window) { result in
            if result == .OK { self.importAudio(panel.url!.path) }
        }
    }

    func importAudio(_ path: String) {
        guard url != nil else { status.stringValue = "模型仍在准备，请稍后导入"; return }
        web.callAsyncJavaScript("await window.importAudioPath(path)", arguments: ["path": path], in: nil, in: .page) { result in
            if case .failure(let error) = result {
                self.status.isHidden = false
                self.status.stringValue = error.localizedDescription
            }
        }
    }

    @objc func stopFile() { post("/api/audio/stop", body: [:]) }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let panel = NSAlert()
        panel.messageText = message
        panel.addButton(withTitle: "确定")
        panel.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let panel = NSAlert()
        panel.messageText = message
        panel.addButton(withTitle: "确定")
        panel.addButton(withTitle: "取消")
        panel.beginSheetModal(for: window) { response in completionHandler(response == .alertFirstButtonReturn) }
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let panel = NSAlert()
        panel.messageText = prompt
        panel.addButton(withTitle: "确定")
        panel.addButton(withTitle: "取消")
        let input: NSTextField = prompt.contains("密码")
            ? NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 28))
            : NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 28))
        input.stringValue = defaultText ?? ""
        panel.accessoryView = input
        panel.window.initialFirstResponder = input
        panel.beginSheetModal(for: window) { response in
            completionHandler(response == .alertFirstButtonReturn ? input.stringValue : nil)
        }
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, message.frameInfo.request.url?.host == "127.0.0.1" else { return }
        if message.name == "openAudio" { openAudio() }
        if message.name == "meetingWindow", let body = message.body as? [String: Any],
           let compact = body["compact"] as? Bool {
            let danmaku = body["danmaku"] as? Bool ?? false
            let clickThrough = body["clickThrough"] as? Bool ?? false
            let pinned = body["pinned"] as? Bool ?? true
            if compact != compactWindow || danmaku != danmakuWindow {
                compactDragOrigin = nil
                if compact && !compactWindow { normalFrame = window.frame }
                compactWindow = compact
                danmakuWindow = compact && danmaku
                if compact {
                    window.styleMask.insert(.fullSizeContentView)
                    window.titleVisibility = .hidden
                    for button in [NSWindow.ButtonType.closeButton, .miniaturizeButton, .zoomButton] {
                        window.standardWindowButton(button)?.isHidden = true
                    }
                    window.isOpaque = false
                    window.backgroundColor = .clear
                    window.titlebarAppearsTransparent = true
                    window.hasShadow = false
                    web.setValue(false, forKey: "drawsBackground")
                    window.isMovableByWindowBackground = danmakuWindow
                    if danmakuWindow {
                        webMinimumHeight?.constant = 110
                        window.minSize = NSSize(width: 360, height: 120)
                        let visible = window.screen?.visibleFrame ?? NSScreen.main!.visibleFrame
                        window.setFrame(NSRect(x: visible.midX - 300, y: visible.minY + 24,
                                               width: 600, height: 190), display: true)
                        window.title = "声页 · 弹幕条"
                    } else {
                        webMinimumHeight?.constant = 360
                        window.minSize = NSSize(width: 380, height: 380)
                        let visible = window.screen?.visibleFrame ?? NSScreen.main!.visibleFrame
                        window.setFrame(NSRect(x: visible.maxX - 580, y: visible.minY + 32, width: 560, height: 540), display: true)
                        window.title = "声页 · 会议小窗"
                    }
                } else {
                    window.styleMask = [.titled, .closable, .miniaturizable, .resizable]
                    window.titleVisibility = .visible
                    for button in [NSWindow.ButtonType.closeButton, .miniaturizeButton, .zoomButton] {
                        window.standardWindowButton(button)?.isHidden = false
                    }
                    webMinimumHeight?.constant = 500
                    window.minSize = NSSize(width: 850, height: 620)
                    web.setValue(true, forKey: "drawsBackground")
                    window.isOpaque = true
                    window.backgroundColor = .windowBackgroundColor
                    window.titlebarAppearsTransparent = false
                    window.hasShadow = true
                    window.isMovableByWindowBackground = false
                    if let frame = normalFrame { window.setFrame(frame, display: true) }
                    window.title = "声页 · 实时会议空间"
                    danmakuWindow = false
                }
            }
            window.ignoresMouseEvents = compactWindow && clickThrough
            window.level = compact && pinned ? .floating : .normal
            window.collectionBehavior = compact ? [.canJoinAllSpaces, .fullScreenAuxiliary] : []
            if compactWindow && !danmakuWindow, let move = body["move"] as? [String: Any],
               let phase = move["phase"] as? String {
                if phase == "start" { compactDragOrigin = window.frame.origin }
                if phase == "end" { compactDragOrigin = nil }
                if phase == "update", let origin = compactDragOrigin,
                   let x = move["x"] as? Double, let y = move["y"] as? Double,
                   x.isFinite && y.isFinite {
                    let visible = window.screen?.visibleFrame ?? NSScreen.main!.visibleFrame
                    let frame = window.frame
                    window.setFrameOrigin(NSPoint(
                        x: min(max(origin.x + x, visible.minX), visible.maxX - frame.width),
                        y: min(max(origin.y - y, visible.minY), visible.maxY - frame.height)))
                }
            }
            if compactWindow && !danmakuWindow,
               let size = body["size"] as? [String: Double],
               let width = size["width"], let height = size["height"],
               width.isFinite && height.isFinite {
                let visible = window.screen?.visibleFrame ?? NSScreen.main!.visibleFrame
                let boundedWidth = min(max(width, window.minSize.width), visible.width)
                let boundedHeight = min(max(height, window.minSize.height), visible.height)
                let corner = body["corner"] as? String ?? "se"
                var frame = window.frame
                let x = corner.hasSuffix("w") ? frame.maxX - boundedWidth : frame.minX
                let y = corner.hasPrefix("n") ? frame.minY : frame.maxY - boundedHeight
                frame.origin.x = min(max(x, visible.minX), visible.maxX - boundedWidth)
                frame.origin.y = min(max(y, visible.minY), visible.maxY - boundedHeight)
                frame.size = NSSize(width: boundedWidth, height: boundedHeight)
                window.setFrame(frame, display: true)
            }
        }
        if message.name == "exportNotes", let body = message.body as? [String: String],
           let markdown = body["markdown"], markdown.utf8.count <= 8_000_000 {
            let name = body["filename"] ?? "声页会议记录.md"
            exportNotes(markdown, name: name.replacingOccurrences(of: "/", with: " ").replacingOccurrences(of: "\\", with: " "))
        }
        if message.name == "exportStructure", let body = message.body as? [String: String],
           let svg = body["svg"], svg.hasPrefix("<svg"), svg.utf8.count <= 8_000_000 {
            let chooser = NSSavePanel()
            chooser.nameFieldStringValue = "会议内容结构图.svg"
            chooser.allowedContentTypes = [UTType(filenameExtension: "svg")!]
            if chooser.runModal() == .OK, let target = chooser.url {
                try! Data(svg.utf8).write(to: target, options: .atomic)
                status.stringValue = "内容结构图已保存"
            }
        }
        if message.name == "openFolder", let body = message.body as? [String: String], let path = body["path"] {
            let folder = URL(fileURLWithPath: path).standardizedFileURL
            // 会议根目录以本地服务为唯一数据源：服务可配置自定义会议目录，
            // 壳不自行拼接路径；取不到时按安全默认拒绝打开
            guard let root = self.dataRoot("meetings") else { return }
            guard folder.path == root.path || folder.path.hasPrefix(root.path + "/") else { return }
            NSWorkspace.shared.open(folder)
        }
    }

    func dataRoot(_ name: String) -> URL? {
        guard let endpoint = url else { return nil }
        guard let requestUrl = URL(string: endpoint.absoluteString + "/api/data-roots") else { return nil }
        var result: URL?
        let semaphore = DispatchSemaphore(value: 0)
        var request = URLRequest(url: requestUrl)
        request.timeoutInterval = 3
        URLSession.shared.dataTask(with: request) { data, response, error in
            defer { semaphore.signal() }
            guard error == nil, let data = data,
                  let record = try? JSONSerialization.jsonObject(with: data) as? [String: String],
                  let path = record[name] else { return }
            result = URL(fileURLWithPath: path).standardizedFileURL
        }.resume()
        _ = semaphore.wait(timeout: .now() + 4)
        return result
    }

    func exportNotes(_ markdown: String, name: String) {
        let chooser = NSSavePanel()
        chooser.nameFieldStringValue = String(name.prefix(160))
        chooser.allowedContentTypes = [UTType(filenameExtension: "md")!]
        guard chooser.runModal() == .OK, let target = chooser.url else { return }
        try! Data(markdown.utf8).write(to: target, options: .atomic)
        status.stringValue = "会议记录已保存"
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
        if CommandLine.arguments.contains("--content-test") {
            guard !startedTest else { return }
            startedTest = true
            web.callAsyncJavaScript(#"""
                const wait = async check => {
                    const deadline = Date.now() + 60000;
                    while (!check()) {
                        if (Date.now() > deadline) throw Error('原生编辑等待超时');
                        await new Promise(resolve => setTimeout(resolve, 100));
                    }
                };
                const button = (root, name) => [...root.querySelectorAll('button')].find(node => node.textContent === name);
                const fill = (field, value) => { field.value = value; field.dispatchEvent(new Event('input', {bubbles: true})); };
                await wait(() => document.querySelector('.tree-meeting'));
                document.querySelector('.tree-meeting').click();
                await wait(() => document.body.dataset.page === 'meeting');
                document.querySelector('#edit-meeting-content').click();
                const workspace = document.querySelector('#content-page');
                await wait(() => workspace.querySelector('textarea'));
                if (workspace.hidden || workspace.getBoundingClientRect().width < 300) throw Error('原生编辑页面不可见');
                const library = await (await fetch('/api/meetings')).json();
                const id = library.topics.flatMap(topic => topic.meetings)[0].id;
                const before = await (await fetch('/api/meetings/' + encodeURIComponent(id))).json();
                const save = async () => {
                    button(workspace, '保存修改').click();
                    await wait(() => workspace.querySelector('.content-save-status').textContent === '已保存');
                };
                const original = workspace.querySelector('textarea').value + ' 本机窗口人工说明。';
                fill(workspace.querySelector('textarea'), original);
                const unloading = new Event('beforeunload', {cancelable: true}); window.dispatchEvent(unloading);
                if (!unloading.defaultPrevented) throw Error('未保存草稿缺少关闭保护');
                await save();
                button(workspace, '译文').click();
                const language = workspace.querySelector('[aria-label="译文语言"]');
                language.value = '中文'; language.dispatchEvent(new Event('change'));
                fill(workspace.querySelector('textarea'), '本机窗口保存的中文译文。'); await save();
                button(workspace, '总结').click();
                fill(workspace.querySelector('textarea'), '本机窗口保存的会议要点。'); await save();
                button(workspace, '结构图').click();
                fill(workspace.querySelector('[aria-label="结构图标题"]'), '本机窗口整理的会议结构');
                button(workspace, '保存结构图').click();
                await wait(() => workspace.querySelector('.structure-editor [role="status"]').textContent === '结构图已保存');
                const after = await (await fetch('/api/meetings/' + encodeURIComponent(id))).json();
                if (JSON.stringify(after.sentences.map(row => row.text)) !== JSON.stringify(before.sentences.map(row => row.text))) throw Error('原始ASR发生变化');
                if (!after.sentences.some(row => row.revised === original)) throw Error('原生原文修改未保存');
                if (!after.translations.some(row => row.language === '中文' && row.text === '本机窗口保存的中文译文。')) throw Error('原生译文修改未保存');
                if (after.summary !== '本机窗口保存的会议要点。' || !after.meta.summary_manual) throw Error('原生总结修改未保存');
                if (after.structure.title !== '本机窗口整理的会议结构' || !after.structure.manual) throw Error('原生结构图修改未保存');
                const quality = await (await fetch('/api/quality')).json();
                if (quality.calls) throw Error('人工编辑产生了在线调用');
                if (draftTest) {
                    button(workspace, '原文').click();
                    fill(workspace.querySelector('textarea'), original + ' 尚未保存的内容。');
                }
                return JSON.stringify({native_renderer: true, original_edit: true, translation_edit: true, summary_edit: true, structure_edit: true, raw_preserved: true, online_calls: 0, meeting_id: id});
                """#, arguments: ["draftTest": CommandLine.arguments.contains("--draft-test")], in: nil, in: .page, completionHandler: { result in
                    switch result {
                    case .success(let value): print("STREAM_FILTER_CONTENT_TEST " + (value as! String))
                    case .failure(let error):
                        self.testFailed = true
                        print("STREAM_FILTER_CONTENT_TEST_ERROR \((error as NSError).userInfo)")
                    }
                    fflush(stdout)
                    NSApp.terminate(nil)
                })
            return
        }
        if CommandLine.arguments.contains("--help-test") {
            guard !startedTest else { return }
            startedTest = true
            web.callAsyncJavaScript(#"""
                const deadline = Date.now() + 30000;
                while (!document.body.dataset.page && Date.now() < deadline) await new Promise(resolve => setTimeout(resolve, 100));
                if (!document.body.dataset.page) throw Error('工作区脚本未加载：' + JSON.stringify(window.workspaceErrors));
                await new Promise(resolve => setTimeout(resolve, 600));
                document.querySelector('.tour-layer:not([hidden]) .tour-quiet')?.click();
                document.querySelector('[data-page="help"]').click();
                while (!document.querySelector('#help-article h1') && Date.now() < deadline) await new Promise(resolve => setTimeout(resolve, 100));
                if (!document.querySelector('#help-article h1')?.textContent.includes('声页使用帮助')) throw Error('用户教程未显示：' + JSON.stringify({status: document.querySelector('#help-status').textContent, marked: typeof window.marked, page: document.body.dataset.page, errors: window.workspaceErrors}));
                const search = document.querySelector('#help-search');
                search.value = '结构图'; search.dispatchEvent(new Event('input'));
                if (!document.querySelector('#help-status').textContent.includes('找到')) throw Error('教程搜索未生效');
                document.querySelector('[data-page="structure"]').click();
                if (document.querySelector('#structure-page').hidden || !document.querySelector('.map-toolbar')) throw Error('结构图页面未显示：' + JSON.stringify({page: document.body.dataset.page, hidden: document.querySelector('#structure-page').hidden, toolbars: document.querySelectorAll('.map-toolbar').length, errors: window.workspaceErrors}));
                if (!window.webkit.messageHandlers.exportStructure) throw Error('原生结构图导出未注册');
                document.querySelector('[data-page="live"]').click();
                if (!document.querySelector('#review-now') || !document.querySelector('#live-quality-status')) throw Error('实时语段复核控件缺失');
                return JSON.stringify({embedded_help: true, search: true, structure_page: true, export_bridge: true, review_controls: true});
                """#, arguments: [:], in: nil, in: .page, completionHandler: { result in
                    if case .failure = result { self.testFailed = true }
                    print("STREAM_FILTER_HELP_TEST \(result)")
                    fflush(stdout)
                    NSApp.terminate(nil)
                })
            return
        }
        if CommandLine.arguments.contains("--meeting-window-test") {
            guard !startedTest else { return }
            startedTest = true
            let original = window.frame
            web.callAsyncJavaScript(#"""
                const deadline = Date.now() + 30000;
                while (!document.body.dataset.page && Date.now() < deadline) await new Promise(resolve => setTimeout(resolve, 100));
                document.getElementById('compact-window').click();
                while (!document.body.classList.contains('compact-mode') && Date.now() < deadline) await new Promise(resolve => setTimeout(resolve, 100));
                await new Promise(resolve => setTimeout(resolve, 300));
                const reader = document.getElementById('compact-reader');
                if (reader.hidden) throw Error('会议小窗没有显示');
                const slider = document.getElementById('compact-transparency');
                const originalTransparency = slider.value;
                slider.value = '100';
                slider.dispatchEvent(new Event('input'));
                for (const element of [document.documentElement, document.body, reader, ...reader.querySelectorAll('*')]) {
                    if (element.classList.contains('compact-overlay-controls')) continue;
                    const style = getComputedStyle(element);
                    if (style.backgroundColor !== 'rgba(0, 0, 0, 0)' || style.backgroundImage !== 'none') throw Error('会议小窗存在背景填充');
                }
                if (getComputedStyle(document.body, '::after').display !== 'none') throw Error('会议小窗存在背景装饰');
                slider.value = '0';
                slider.dispatchEvent(new Event('input'));
                if (getComputedStyle(reader).backgroundColor !== 'rgb(0, 0, 0)') throw Error('会议小窗黑色背景不可调节');
                slider.value = originalTransparency;
                slider.dispatchEvent(new Event('input'));
                return true;
                """#, arguments: [:], in: nil, in: .page, completionHandler: { result in
                    guard case .success = result, self.compactWindow, self.window.level == .floating,
                          !self.window.isOpaque, self.window.backgroundColor == .clear,
                          self.web.value(forKey: "drawsBackground") as? Bool == false,
                          self.window.titleVisibility == .hidden,
                          self.window.styleMask.contains(.fullSizeContentView),
                          self.window.frame.width <= 561, self.window.minSize.width == 380 else {
                        self.testFailed = true
                        print("STREAM_FILTER_WINDOW_TEST_ERROR compact \(result) \(self.window.frame)")
                        fflush(stdout); NSApp.terminate(nil); return
                    }
                    let compactFrame = self.window.frame
                    self.web.callAsyncJavaScript(#"""
                        document.getElementById('compact-pin').click();
                        await new Promise(resolve => setTimeout(resolve, 100));
                        document.getElementById('compact-return').click();
                        await new Promise(resolve => setTimeout(resolve, 300));
                        if (document.body.classList.contains('compact-mode')) throw Error('完整工作区没有恢复');
                        return true;
                        """#, arguments: [:], in: nil, in: .page, completionHandler: { restored in
                            let frame = self.window.frame
                            if case .failure = restored { self.testFailed = true }
                            if self.compactWindow || self.window.level != .normal || abs(frame.width - original.width) > 1 || abs(frame.height - original.height) > 1 { self.testFailed = true }
                            print("STREAM_FILTER_WINDOW_TEST compact=\(compactFrame.width)x\(compactFrame.height) restored=\(frame.width)x\(frame.height) passed=\(!self.testFailed)")
                            fflush(stdout); NSApp.terminate(nil)
                        })
                })
            return
        }
        if CommandLine.arguments.contains("--workspace-test") {
            guard !startedTest else { return }
            startedTest = true
            web.callAsyncJavaScript(#"""
                const deadline = Date.now() + 30000;
                while (!document.querySelector('#library-location').textContent && Date.now() < deadline) {
                    await new Promise(resolve => setTimeout(resolve, 200));
                }
                const pages = [];
                for (const page of ['library', 'settings', 'live']) {
                    document.querySelector('.workspace-nav [data-page="' + page + '"]').click();
                    await new Promise(resolve => setTimeout(resolve, 100));
                    const element = document.querySelector(page === 'live' ? '.live-workspace' : '#' + page + '-page');
                    const rect = element.getBoundingClientRect();
                    if (element.hidden || rect.height < 100 || rect.width < 300 || !element.innerText.trim()) throw Error(page + ' 页面不可见');
                    pages.push({page, visible: true, width: rect.width, height: rect.height});
                    const sidebar = document.querySelector('.sidebar-library').getBoundingClientRect();
                    if (sidebar.width < 200 || sidebar.height < 100) throw Error('左侧文件夹工作区不可见');
                }
                document.querySelector('.workspace-nav [data-page="library"]').click();
                const topics = await (await fetch('/api/meetings')).json();
                if (!topics.topics.some(topic => topic.name === '烹饪教学')) {
                    document.querySelector('#new-topic-name').value = '烹饪教学';
                    document.querySelector('#topic-create-form').requestSubmit();
                    while (![...document.querySelector('#recording-topic').options].some(option => option.value === '烹饪教学') && Date.now() < deadline) {
                        await new Promise(resolve => setTimeout(resolve, 200));
                    }
                }
                if (![...document.querySelector('#recording-topic').options].some(option => option.value === '烹饪教学')) throw Error('新建真实文件夹未完成');
                if (![...document.querySelectorAll('#folder-tree .folder-name')].some(node => node.textContent.includes('烹饪教学'))) throw Error('左侧没有显示真实文件夹');
                const row = document.querySelector('#folder-tree .tree-meeting');
                let meetingOpened = false;
                if (row) {
                    row.click();
                    while (document.body.dataset.page !== 'meeting' && Date.now() < deadline) await new Promise(resolve => setTimeout(resolve, 100));
                    const detail = document.querySelector('#meeting-detail');
                    if (detail.hidden || !detail.querySelector('.meeting-summary') || !detail.textContent.includes('文件夹：')) throw Error('左侧会议没有打开完整详情');
                    meetingOpened = true;
                }
                const models = await (await fetch('/api/models')).json();
                for (const id of ['sensevoice', 'laya-fp16']) {
                    if (!models.models.some(model => model.id === id && model.installed)) throw Error(id + ' 包内模型未识别');
                }
                return JSON.stringify({pages, folder_created: true, sidebar_visible: true, meeting_opened: meetingOpened, models});
                """#, arguments: [:], in: nil, in: .page, completionHandler: { result in
                    if case .failure = result { self.testFailed = true }
                    print("STREAM_FILTER_WORKSPACE_TEST \(result)")
                    fflush(stdout)
                    NSApp.terminate(nil)
                })
            return
        }
        if CommandLine.arguments.contains("--live-test") {
            runLiveTest()
            return
        }
        guard CommandLine.arguments.contains("--audio-test"), !startedTest else { return }
        startedTest = true
        let position = CommandLine.arguments.firstIndex(of: "--audio-test")!
        let path = CommandLine.arguments[position + 1]
        web.callAsyncJavaScript(#"""
            const state = await (await fetch('/api/state')).json();
            if (state.summary_ready) throw Error('摘要关闭模式没有生效');
            for (const endpoint of ['/api/quality', '/api/structure/settings', '/api/audio-recheck/queue']) {
                const disabled = await fetch(endpoint, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({enabled: false})});
                if (!disabled.ok) throw Error(await disabled.text());
            }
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
            const quality = await (await fetch('/api/quality')).json();
            if (quality.calls !== 0) throw Error('本地音频验收调用了在线校对');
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

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if navigationAction.navigationType == .linkActivated,
           let destination = navigationAction.request.url,
           ["http", "https"].contains(destination.scheme ?? ""),
           destination.host != url?.host {
            NSWorkspace.shared.open(destination)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let destination = navigationAction.request.url,
           ["http", "https"].contains(destination.scheme ?? ""),
           destination.host != url?.host {
            NSWorkspace.shared.open(destination)
        }
        return nil
    }

    func runLiveTest() {
        guard !startedTest else { return }
        startedTest = true
        let position = CommandLine.arguments.firstIndex(of: "--live-test")!
        let pid = Int(CommandLine.arguments[position + 1])!
        web.callAsyncJavaScript(#"""
            const request = async (path, body) => {
                const response = await fetch(path, body === undefined ? {} : {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
                if (!response.ok) throw Error(await response.text());
                return response.json();
            };
            const readyDeadline = Date.now() + 30000;
            while (!document.body.dataset.page && Date.now() < readyDeadline) await new Promise(resolve => setTimeout(resolve, 100));
            if (!document.body.dataset.page) throw Error('工作区未完成初始化');
            await new Promise(resolve => setTimeout(resolve, 600));
            document.querySelector('.tour-layer:not([hidden]) .tour-quiet')?.click();
            for (const path of ['/api/quality', '/api/structure/settings', '/api/audio-recheck/queue']) await request(path, {enabled: false});
            const sources = await request('/api/audio/sources');
            if (pid > 0 && !sources.applications.some(app => app.pid === pid)) throw Error('音频来源不存在');
            document.querySelector('[data-page="library"]').click();
            if (document.querySelector('#library-page').hidden) throw Error('文件夹页面未打开');
            if (document.querySelector('#library-location').textContent.indexOf('Meetings') < 0) throw Error('真实保存目录未显示');
            document.querySelector('[data-page="settings"]').click();
            if (document.querySelector('#settings-page').hidden) throw Error('服务设置页面未打开');
            document.querySelector('[data-page="live"]').click();
            const selection = document.querySelector('#audio-source');
            const sourceDeadline = Date.now() + 30000;
            const sourceValue = pid < 0 ? 'microphone' : String(pid);
            while (![...selection.options].some(option => option.value === sourceValue) && Date.now() < sourceDeadline) await new Promise(resolve => setTimeout(resolve, 100));
            if (![...selection.options].some(option => option.value === sourceValue)) throw Error('来源列表初始化未完成');
            selection.value = pid < 0 ? 'microphone' : String(pid);
            selection.dispatchEvent(new Event('change'));
            const startButton = document.querySelector('#start-listening');
            if (startButton.disabled) throw Error('实时录制按钮不可用');
            document.querySelector('#meeting-name').value = pauseTest ? '麦克风暂停续录验收' : pid < 0 ? '麦克风录制验收' : '实时录制验收';
            startButton.click();
            const deadline = Date.now() + 120000;
            let live;
            while (Date.now() < deadline) {
                await new Promise(resolve => setTimeout(resolve, 1000));
                live = await request('/api/audio/live');
                if (live.state === 'error') throw Error(live.error);
                if (live.seconds >= (pid < 0 ? 15 : 40)) break;
            }
            if (live.seconds < (pid < 0 ? 15 : 40)) throw Error('连续音频采集未完成');
            if (pauseTest) {
                document.querySelector('#context-focus').value = '数据库原理：函数依赖、关系模式';
                document.querySelector('#context-terms').value = '部分函数依赖，X→Y，主属性';
                for (const id of ['context-focus', 'context-terms']) document.getElementById(id).dispatchEvent(new Event('input', {bubbles: true}));
                document.querySelector('#context-form button').click();
                const guidanceDeadline = Date.now() + 30000;
                let guidance;
                do {
                    await new Promise(resolve => setTimeout(resolve, 100));
                    guidance = await request('/api/state');
                } while (!Object.values(guidance.topics).some(description => description.includes('部分函数依赖')) && Date.now() < guidanceDeadline);
                if (!Object.values(guidance.topics).some(description => description.includes('部分函数依赖'))) throw Error('录制中的术语未进入话题');
                document.querySelector('#pause-listening').click();
                const pauseDeadline = Date.now() + 90000;
                do {
                    await new Promise(resolve => setTimeout(resolve, 500));
                    live = await request('/api/audio/live');
                    if (live.state === 'error') throw Error(live.error);
                } while (live.state !== 'stopped' && Date.now() < pauseDeadline);
                if (live.state !== 'stopped') throw Error('暂停未完成');
                const resume = document.querySelector('#start-listening');
                const readyDeadline = Date.now() + 30000;
                while ((resume.disabled || !resume.textContent.includes('继续')) && Date.now() < readyDeadline) await new Promise(resolve => setTimeout(resolve, 100));
                if (resume.disabled || !resume.textContent.includes('继续')) throw Error('暂停后没有继续入口');
                resume.click();
                const resumeDeadline = Date.now() + 120000;
                do {
                    await new Promise(resolve => setTimeout(resolve, 500));
                    live = await request('/api/audio/live');
                    if (live.state === 'error') throw Error(live.error);
                } while (live.seconds < 5 && Date.now() < resumeDeadline);
                if (live.seconds < 5) throw Error('继续录制未采集到音频');
                document.querySelector('#pause-listening').click();
                do {
                    await new Promise(resolve => setTimeout(resolve, 500));
                    live = await request('/api/audio/live');
                } while (live.state !== 'stopped' && Date.now() < resumeDeadline);
                const stopButton = document.querySelector('#stop-listening');
                const finishDeadline = Date.now() + 30000;
                while (stopButton.disabled && Date.now() < finishDeadline) await new Promise(resolve => setTimeout(resolve, 100));
                if (stopButton.disabled) throw Error('暂停后不能结束保存');
            }
            document.querySelector('#stop-listening').click();
            const stopDeadline = Date.now() + 90000;
            do {
                await new Promise(resolve => setTimeout(resolve, 500));
                live = await request('/api/audio/live');
                if (live.state === 'error') throw Error(live.error);
            } while (live.state !== 'stopped' && Date.now() < stopDeadline);
            if (live.state !== 'stopped') throw Error('监听停止未完成');
            const raw = await request('/api/transcript');
            if (pid < 0) {
                const library = await request('/api/meetings');
                const meeting = library.topics.flatMap(topic => topic.meetings).find(meeting => meeting.name === (pauseTest ? '麦克风暂停续录验收' : '麦克风录制验收'));
                if (!meeting) throw Error('麦克风录制未归档');
                const detail = await request('/api/meetings/' + meeting.id);
                if (!detail.meta.audio.length) throw Error('麦克风录音文件缺失');
                if (pauseTest && (detail.meta.audio.length < 2 || detail.meta.duration_s < 20)) throw Error('续录没有合并完整音频与累计时长');
                return JSON.stringify({state: live, microphone: true, pause_resume: pauseTest, meeting_id: meeting.id, duration_s: detail.meta.duration_s, audio: detail.meta.audio, sentence_count: raw.sentences.length});
            }
            if (raw.sentences.length < 3) throw Error('真实转写不足');
            if (!raw.sentences.every(line => line.decisions.length > 0)) throw Error('原句缺少对应分析');
            await new Promise(resolve => setTimeout(resolve, 500));
            const displayed = [...document.querySelectorAll('#transcript .sentence-text')].map(line => line.textContent);
            if (JSON.stringify(displayed) !== JSON.stringify(raw.sentences.map(line => line.text))) throw Error('全文界面与转写内容不一致');
            document.querySelector('#transcript .line').click();
            if (document.querySelector('#current-sentence').textContent !== raw.sentences[0].text) throw Error('当前句子关联错误');
            return JSON.stringify({state: live, transcript: raw, matching_fulltext: true, sentence_inspector: true});
            """#, arguments: ["pid": pid, "pauseTest": CommandLine.arguments.contains("--pause-test")], in: nil, in: .page, completionHandler: { result in
                switch result {
                case .success(let value):
                    print("STREAM_FILTER_LIVE_TEST " + (value as! String))
                case .failure(let error):
                    self.testFailed = true
                    print("STREAM_FILTER_LIVE_TEST_ERROR \((error as NSError).userInfo)")
                }
                fflush(stdout)
                NSApp.terminate(nil)
            })
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let child = process, child.isRunning else { return .terminateNow }
        if quitting { return .terminateLater }
        quitting = true
        if url == nil {
            stopping = true
            child.terminate()
            return .terminateLater
        }
        web.evaluateJavaScript("(() => { const event = new Event('beforeunload', {cancelable: true}); window.dispatchEvent(event); return event.defaultPrevented; })()") { value, error in
            Task { @MainActor in
                if let error {
                    self.quitting = false
                    self.status.stringValue = "无法检查未保存内容：" + error.localizedDescription
                    NSApp.reply(toApplicationShouldTerminate: false)
                    return
                }
                if value as? Bool == true {
                    let alert = NSAlert()
                    alert.messageText = "有尚未保存的修改"
                    alert.informativeText = "可以继续编辑并保存。放弃草稿后退出，已保存的会议记录仍然保留。"
                    alert.addButton(withTitle: "继续编辑")
                    alert.addButton(withTitle: "放弃草稿并退出")
                    if alert.runModal() == .alertFirstButtonReturn {
                        self.quitting = false
                        NSApp.reply(toApplicationShouldTerminate: false)
                        return
                    }
                }
                self.stopping = true
                self.web.loadHTMLString("", baseURL: nil)
                child.terminate()
            }
        }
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
