import Cocoa
@preconcurrency import WebKit
import UniformTypeIdentifiers

private final class WeakScriptHandler: NSObject, WKScriptMessageHandler {
    private weak var target: WebViewController?
    init(target: WebViewController) { self.target = target }
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        target?.handleWindowMessage(message.body)
    }
}

/// 原生 WKWebView 容器：实现 Quicksilver 启动遮罩与三大必做原生代理（JS 弹窗 / 文件选择器 / 导出下载保存）。
final class WebViewController: NSViewController, WKUIDelegate, WKNavigationDelegate, WKDownloadDelegate {
    private let config: DesktopConfig
    private var webView: WKWebView!
    private var splashView: NSView!
    private var splashStatusLabel: NSTextField!
    private var downloadDestinations: [ObjectIdentifier: URL] = [:]
    private var topBarHeight: CGFloat = 52
    private var topInteractiveRects: [CGRect] = []
    private var isModalOpen: Bool = false

    init(config: DesktopConfig) {
        self.config = config
        super.init(nibName: nil, bundle: nil)
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    override func loadView() {
        let root = NSView(frame: NSRect(x: 0, y: 0, width: 1440, height: 900))
        root.wantsLayer = true
        root.layer?.backgroundColor = NSColor(srgbRed: 0.937, green: 0.937, blue: 0.949, alpha: 1).cgColor

        let wkConfig = WKWebViewConfiguration()
        wkConfig.defaultWebpagePreferences.allowsContentJavaScript = true
        wkConfig.preferences.setValue(true, forKey: "developerExtrasEnabled")
        let desktopScript = WKUserScript(
            source: "document.documentElement.classList.add('folio-desktop-macos');",
            injectionTime: .atDocumentStart,
            forMainFrameOnly: true
        )
        wkConfig.userContentController.addUserScript(desktopScript)
        wkConfig.userContentController.add(WeakScriptHandler(target: self), name: "folioWindow")

        let wv = WKWebView(frame: root.bounds, configuration: wkConfig)
        wv.autoresizingMask = [.width, .height]
        wv.uiDelegate = self
        wv.navigationDelegate = self
        wv.allowsBackForwardNavigationGestures = true
        self.webView = wv
        root.addSubview(wv)

        // Quicksilver 黑曜石极简启动屏（后端就绪并首屏渲染完成后淡出）
        let splash = buildSplashView(frame: root.bounds)
        self.splashView = splash
        root.addSubview(splash)

        self.view = root
    }

    private func buildSplashView(frame: NSRect) -> NSView {
        let overlay = NSView(frame: frame)
        overlay.autoresizingMask = [.width, .height]
        overlay.wantsLayer = true
        overlay.layer?.backgroundColor = NSColor(srgbRed: 0.031, green: 0.031, blue: 0.039, alpha: 1).cgColor

        let stack = NSStackView()
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = 14
        stack.translatesAutoresizingMaskIntoConstraints = false

        let badge = NSTextField(labelWithString: "●  默认本机离线运行")
        badge.font = NSFont.monospacedSystemFont(ofSize: 12, weight: .medium)
        badge.textColor = NSColor(srgbRed: 0.722, green: 0.949, blue: 0.0, alpha: 1)

        let title = NSTextField(labelWithString: "理卷 · Folio")
        title.font = NSFont.systemFont(ofSize: 32, weight: .semibold)
        title.textColor = .white

        let sub = NSTextField(labelWithString: "正在启动本机阅卷引擎…")
        sub.font = NSFont.systemFont(ofSize: 14, weight: .regular)
        sub.textColor = NSColor(srgbRed: 0.639, green: 0.647, blue: 0.682, alpha: 1)
        self.splashStatusLabel = sub

        let spinner = NSProgressIndicator()
        spinner.style = .spinning
        spinner.controlSize = .regular
        spinner.appearance = NSAppearance(named: .darkAqua)
        spinner.startAnimation(nil)

        stack.addArrangedSubview(badge)
        stack.addArrangedSubview(title)
        stack.addArrangedSubview(sub)
        stack.addArrangedSubview(spinner)

        overlay.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.centerXAnchor.constraint(equalTo: overlay.centerXAnchor),
            stack.centerYAnchor.constraint(equalTo: overlay.centerYAnchor),
        ])
        return overlay
    }

    func loadWorkspace() {
        splashStatusLabel.stringValue = "正在加载工作台…"
        webView.load(URLRequest(url: config.baseURL))
    }

    func showStartupError(_ message: String) {
        splashStatusLabel.stringValue = "启动失败"
        let alert = NSAlert()
        alert.alertStyle = .critical
        alert.messageText = "理卷 · Folio 启动失败"
        alert.informativeText = message
        alert.addButton(withTitle: "打开日志目录")
        alert.addButton(withTitle: "退出")
        let resp = alert.runModal()
        if resp == .alertFirstButtonReturn {
            NSWorkspace.shared.open(config.logsDir)
        }
        NSApp.terminate(nil)
    }

    func navigateToHash(_ hash: String) {
        let js = "location.hash = \(quoteJS(hash));"
        webView.evaluateJavaScript(js, completionHandler: nil)
    }

    func reloadPage() {
        webView.reload()
    }

    deinit {
        webView?.configuration.userContentController.removeScriptMessageHandler(forName: "folioWindow")
    }

    func handleWindowMessage(_ body: Any) {
        if let dict = body as? [String: Any], (dict["type"] as? String) == "topRegion" {
            if let h = dict["height"] as? Double, h > 0 {
                topBarHeight = CGFloat(h)
            }
            isModalOpen = (dict["modalOpen"] as? Bool) ?? false
            var parsed: [CGRect] = []
            if let raw = dict["rects"] as? [[Any]] {
                for item in raw where item.count == 4 {
                    if let x = (item[0] as? NSNumber)?.doubleValue,
                       let y = (item[1] as? NSNumber)?.doubleValue,
                       let w = (item[2] as? NSNumber)?.doubleValue,
                       let h = (item[3] as? NSNumber)?.doubleValue {
                        parsed.append(CGRect(x: x, y: y, width: w, height: h))
                    }
                }
            }
            topInteractiveRects = parsed
            return
        }
        guard let action = body as? String, let win = view.window else { return }
        if action == "zoom" {
            win.performZoom(nil)
        }
    }

    /// 同步判断点击是否落在顶栏可拖拽区域（避开红黄绿窗口按钮、模态遮罩与网页交互按钮）。
    func shouldHandleTopBarDrag(for event: NSEvent, in win: NSWindow) -> Bool {
        guard let wv = webView else { return false }
        // 若点在红黄绿三枚原生窗口按钮上，交由系统处理
        for kind: NSWindow.ButtonType in [.closeButton, .miniaturizeButton, .zoomButton] {
            if let btn = win.standardWindowButton(kind) {
                let ptBtn = btn.convert(event.locationInWindow, from: nil)
                if btn.bounds.contains(ptBtn) {
                    return false
                }
            }
        }
        // 启动遮罩可见时，顶部 52pt 均可拖拽
        if !splashView.isHidden {
            let ptSplash = splashView.convert(event.locationInWindow, from: nil)
            let topDist = splashView.isFlipped ? ptSplash.y : (splashView.bounds.height - ptSplash.y)
            return topDist >= 0 && topDist <= 52
        }
        if isModalOpen { return false }
        let pt = wv.convert(event.locationInWindow, from: nil)
        guard wv.bounds.contains(pt) else { return false }
        let zoom = max(wv.pageZoom, 0.1)
        let cssX = pt.x / zoom
        let cssY = (wv.isFlipped ? pt.y : (wv.bounds.height - pt.y)) / zoom
        guard cssY >= 0 && cssY <= topBarHeight else { return false }
        let cssPt = CGPoint(x: cssX, y: cssY)
        for r in topInteractiveRects {
            if r.contains(cssPt) {
                return false
            }
        }
        return true
    }

    func setFullScreen(_ active: Bool) {
        let js = "document.documentElement.classList.toggle('folio-desktop-fullscreen', \(active ? "true" : "false"));"
        webView?.evaluateJavaScript(js, completionHandler: nil)
    }

    func adjustZoom(delta: CGFloat?) {
        if let d = delta {
            webView.pageZoom = max(0.7, min(1.8, webView.pageZoom + d))
        } else {
            webView.pageZoom = 1.0
        }
    }

    private func hideSplash() {
        guard !splashView.isHidden else { return }
        NSAnimationContext.runAnimationGroup({ ctx in
            ctx.duration = 0.22
            splashView.animator().alphaValue = 0
        }, completionHandler: {
            self.splashView.isHidden = true
        })
    }

    // MARK: - WKNavigationDelegate

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        hideSplash()
    }

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        preferences: WKWebpagePreferences,
        decisionHandler: @escaping (WKNavigationActionPolicy, WKWebpagePreferences) -> Void
    ) {
        guard let url = navigationAction.request.url else {
            decisionHandler(.cancel, preferences)
            return
        }
        let isLocalLoopback = (url.host == "127.0.0.1" || url.host == "localhost") && url.port == Int(config.port)
        if navigationAction.shouldPerformDownload {
            decisionHandler(.download, preferences)
            return
        }
        if isLocalLoopback || url.scheme == "about" || url.scheme == "blob" || url.scheme == "data" {
            decisionHandler(.allow, preferences)
            return
        }
        // 外部链接交由系统默认浏览器打开，不在工作台内跳转
        if url.scheme == "http" || url.scheme == "https" {
            NSWorkspace.shared.open(url)
        }
        decisionHandler(.cancel, preferences)
    }

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationResponse: WKNavigationResponse,
        decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void
    ) {
        if let http = navigationResponse.response as? HTTPURLResponse {
            let disp = (http.value(forHTTPHeaderField: "Content-Disposition") ?? "").lowercased()
            if disp.contains("attachment") {
                decisionHandler(.download)
                return
            }
        }
        if !navigationResponse.canShowMIMEType {
            decisionHandler(.download)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    // MARK: - WKDownloadDelegate（原生 NSSavePanel 导出 .docx / .html / .md / 原件）

    func download(
        _ download: WKDownload,
        decideDestinationUsing response: URLResponse,
        suggestedFilename: String,
        completionHandler: @escaping (URL?) -> Void
    ) {
        DispatchQueue.main.async {
            let panel = NSSavePanel()
            panel.canCreateDirectories = true
            panel.nameFieldStringValue = suggestedFilename.isEmpty ? "folio-export" : suggestedFilename
            panel.title = "保存理卷导出文件"
            panel.prompt = "保存"
            let parentWindow = self.view.window ?? NSApp.keyWindow
            let handle: (NSApplication.ModalResponse) -> Void = { result in
                guard result == .OK, let dest = panel.url else {
                    completionHandler(nil)
                    return
                }
                // 若覆盖已有同名文件，先清理目标避免 WKDownload 报已存在错误
                try? FileManager.default.removeItem(at: dest)
                self.downloadDestinations[ObjectIdentifier(download)] = dest
                completionHandler(dest)
            }
            if let win = parentWindow {
                panel.beginSheetModal(for: win, completionHandler: handle)
            } else {
                handle(panel.runModal())
            }
        }
    }

    func downloadDidFinish(_ download: WKDownload) {
        let key = ObjectIdentifier(download)
        if let dest = downloadDestinations.removeValue(forKey: key) {
            DispatchQueue.main.async {
                let alert = NSAlert()
                alert.alertStyle = .informational
                alert.messageText = "文件已保存"
                alert.informativeText = dest.lastPathComponent
                alert.addButton(withTitle: "在访达中显示")
                alert.addButton(withTitle: "好的")
                if let win = self.view.window {
                    alert.beginSheetModal(for: win) { resp in
                        if resp == .alertFirstButtonReturn {
                            NSWorkspace.shared.activateFileViewerSelecting([dest])
                        }
                    }
                }
            }
        }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        downloadDestinations.removeValue(forKey: ObjectIdentifier(download))
        let nsErr = error as NSError
        // 用户在 NSSavePanel 点击取消时不弹窗报错
        if nsErr.domain == NSURLErrorDomain && nsErr.code == NSURLErrorCancelled {
            return
        }
        DispatchQueue.main.async {
            let alert = NSAlert()
            alert.alertStyle = .warning
            alert.messageText = "导出保存失败"
            alert.informativeText = error.localizedDescription
            alert.runModal()
        }
    }

    // MARK: - WKUIDelegate（原生 alert / confirm / prompt / 文件选择器）

    func webView(
        _ webView: WKWebView,
        runJavaScriptAlertPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping () -> Void
    ) {
        let alert = NSAlert()
        alert.alertStyle = .informational
        alert.messageText = "理卷 · Folio"
        alert.informativeText = message
        alert.addButton(withTitle: "确定")
        if let win = view.window {
            alert.beginSheetModal(for: win) { _ in completionHandler() }
        } else {
            alert.runModal()
            completionHandler()
        }
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptConfirmPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping (Bool) -> Void
    ) {
        let alert = NSAlert()
        alert.alertStyle = .warning
        alert.messageText = "请确认操作"
        alert.informativeText = message
        alert.addButton(withTitle: "确定")
        alert.addButton(withTitle: "取消")
        if let win = view.window {
            alert.beginSheetModal(for: win) { resp in
                completionHandler(resp == .alertFirstButtonReturn)
            }
        } else {
            let resp = alert.runModal()
            completionHandler(resp == .alertFirstButtonReturn)
        }
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptTextInputPanelWithPrompt prompt: String,
        defaultText: String?,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping (String?) -> Void
    ) {
        let alert = NSAlert()
        alert.alertStyle = .informational
        alert.messageText = prompt
        let input = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 26))
        input.stringValue = defaultText ?? ""
        alert.accessoryView = input
        alert.addButton(withTitle: "确定")
        alert.addButton(withTitle: "取消")
        if let win = view.window {
            alert.beginSheetModal(for: win) { resp in
                completionHandler(resp == .alertFirstButtonReturn ? input.stringValue : nil)
            }
        } else {
            let resp = alert.runModal()
            completionHandler(resp == .alertFirstButtonReturn ? input.stringValue : nil)
        }
    }

    func webView(
        _ webView: WKWebView,
        runOpenPanelWith parameters: WKOpenPanelParameters,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping ([URL]?) -> Void
    ) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        var types: [UTType] = [.pdf, .png, .jpeg]
        if let docx = UTType(filenameExtension: "docx") {
            types.append(docx)
        }
        panel.allowedContentTypes = types
        panel.title = "选择案件材料（PDF / DOCX / JPG / PNG）"
        panel.prompt = "导入"
        if let win = view.window {
            panel.beginSheetModal(for: win) { resp in
                completionHandler(resp == .OK ? panel.urls : nil)
            }
        } else {
            let resp = panel.runModal()
            completionHandler(resp == .OK ? panel.urls : nil)
        }
    }

    private func quoteJS(_ str: String) -> String {
        if let data = try? JSONSerialization.data(withJSONObject: [str]),
           let s = String(data: data, encoding: .utf8),
           s.count >= 2 {
            return String(s.dropFirst().dropLast())
        }
        return "\"cases\""
    }
}
