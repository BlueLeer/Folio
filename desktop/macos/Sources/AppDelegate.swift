import Cocoa

/// 支持在 52pt 融合顶栏空白区同步触发原生拖拽与双击缩放的窗口子类。
final class FolioWindow: NSWindow {
    weak var webController: WebViewController?

    override func sendEvent(_ event: NSEvent) {
        if event.type == .leftMouseDown,
           let wc = webController,
           wc.shouldHandleTopBarDrag(for: event, in: self) {
            if event.clickCount == 2 {
                performZoom(nil)
            } else {
                performDrag(with: event)
            }
            return
        }
        super.sendEvent(event)
    }
}

/// macOS 桌面应用主代理：窗口管理、完整原生菜单栏（含 ⌘C/⌘V 剪贴板）与后端生命周期联动。
final class AppDelegate: NSObject, NSApplicationDelegate, NSWindowDelegate {
    private var window: FolioWindow!
    private var webController: WebViewController!
    private var backend: BackendProcess!
    private var config: DesktopConfig!
    private var sigTermSource: DispatchSourceSignal?
    private var sigIntSource: DispatchSourceSignal?

    func applicationDidFinishLaunching(_ notification: Notification) {
        setupSignalHandlers()
        setupMainMenu()

        do {
            self.config = try DesktopConfig.resolve()
        } catch {
            let alert = NSAlert()
            alert.alertStyle = .critical
            alert.messageText = "无法初始化理卷桌面环境"
            alert.informativeText = error.localizedDescription
            alert.runModal()
            NSApp.terminate(nil)
            return
        }

        let controller = WebViewController(config: config)
        self.webController = controller

        let win = FolioWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1440, height: 900),
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        win.webController = controller
        win.title = "理卷 · Folio"
        win.titleVisibility = .hidden
        win.titlebarAppearsTransparent = true
        win.isMovableByWindowBackground = false
        let toolbar = NSToolbar(identifier: "FolioUnifiedTitlebar")
        toolbar.showsBaselineSeparator = false
        win.toolbar = toolbar
        win.toolbarStyle = .unified
        win.minSize = NSSize(width: 900, height: 640)
        win.center()
        win.setFrameAutosaveName("FolioMainWindow")
        win.isReleasedWhenClosed = false
        win.appearance = NSAppearance(named: .aqua)
        win.backgroundColor = NSColor(srgbRed: 0.937, green: 0.937, blue: 0.949, alpha: 1)
        win.contentViewController = controller
        win.delegate = self
        self.window = win

        win.layoutIfNeeded()
        hideEmptyToolbarView(in: win)
        win.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)

        let proc = BackendProcess(config: config)
        self.backend = proc
        proc.start { [weak self] result in
            guard let self else { return }
            switch result {
            case .success:
                self.webController.loadWorkspace()
            case .failure(let err):
                self.webController.showStartupError(err.localizedDescription)
            }
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag {
            window?.makeKeyAndOrderFront(nil)
        }
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        backend?.stop()
    }

    func windowWillEnterFullScreen(_ notification: Notification) {
        webController?.setFullScreen(true)
    }

    func windowDidExitFullScreen(_ notification: Notification) {
        webController?.setFullScreen(false)
        if let win = window {
            hideEmptyToolbarView(in: win)
        }
    }

    func windowDidBecomeKey(_ notification: Notification) {
        if let win = window {
            hideEmptyToolbarView(in: win)
        }
    }

    /// 保留 .unified 52pt 顶栏高度（使红黄绿按钮垂直居中于 y=26pt），同时隐藏空的 NSToolbarView 避免拦截顶部 Web 按钮点击。
    private func hideEmptyToolbarView(in win: NSWindow) {
        guard let titlebarView = win.standardWindowButton(.closeButton)?.superview else { return }
        for sv in titlebarView.subviews where String(describing: type(of: sv)).contains("Toolbar") {
            if !sv.isHidden { sv.isHidden = true }
        }
    }

    private func setupSignalHandlers() {
        signal(SIGTERM, SIG_IGN)
        signal(SIGINT, SIG_IGN)
        let term = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        term.setEventHandler { [weak self] in
            self?.backend?.stop()
            NSApp.terminate(nil)
        }
        term.resume()
        sigTermSource = term

        let intr = DispatchSource.makeSignalSource(signal: SIGINT, queue: .main)
        intr.setEventHandler { [weak self] in
            self?.backend?.stop()
            NSApp.terminate(nil)
        }
        intr.resume()
        sigIntSource = intr
    }

    // MARK: - 原生菜单栏（编辑菜单对 WKWebView 内 ⌘C/⌘V/⌘A/⌘Z 至关重要）

    private func setupMainMenu() {
        let mainMenu = NSMenu()

        // 1) 应用菜单
        let appItem = NSMenuItem()
        let appMenu = NSMenu(title: "理卷 · Folio")
        appMenu.addItem(withTitle: "关于理卷 · Folio", action: #selector(showAbout), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "打开当前案卷数据目录…", action: #selector(openDataDir), keyEquivalent: "")
        appMenu.addItem(withTitle: "切换案卷数据目录…", action: #selector(chooseDataDir), keyEquivalent: "")
        appMenu.addItem(withTitle: "恢复默认案卷数据目录", action: #selector(resetDataDir), keyEquivalent: "")
        appMenu.addItem(withTitle: "打开运行日志目录…", action: #selector(openLogsDir), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "隐藏理卷", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let hideOthers = appMenu.addItem(withTitle: "隐藏其他", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        hideOthers.keyEquivalentModifierMask = [.command, .option]
        appMenu.addItem(withTitle: "全部显示", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "退出理卷 · Folio", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        mainMenu.addItem(appItem)

        // 2) 文件菜单
        let fileItem = NSMenuItem()
        let fileMenu = NSMenu(title: "文件")
        fileMenu.addItem(withTitle: "新建案件", action: #selector(goNewCase), keyEquivalent: "n")
        fileMenu.addItem(withTitle: "全部案件", action: #selector(goCases), keyEquivalent: "1")
        fileMenu.addItem(.separator())
        fileMenu.addItem(withTitle: "重新加载页面", action: #selector(reloadView), keyEquivalent: "r")
        fileMenu.addItem(.separator())
        fileMenu.addItem(withTitle: "关闭窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        fileItem.submenu = fileMenu
        mainMenu.addItem(fileItem)

        // 3) 编辑菜单（标准第一响应者链，保障输入框剪贴板）
        let editItem = NSMenuItem()
        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "重做", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(.separator())
        editMenu.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = editMenu
        mainMenu.addItem(editItem)

        // 4) 视图菜单
        let viewItem = NSMenuItem()
        let viewMenu = NSMenu(title: "视图")
        viewMenu.addItem(withTitle: "放大界面", action: #selector(zoomIn), keyEquivalent: "+")
        viewMenu.addItem(withTitle: "缩小界面", action: #selector(zoomOut), keyEquivalent: "-")
        viewMenu.addItem(withTitle: "实际大小", action: #selector(zoomReset), keyEquivalent: "0")
        viewMenu.addItem(.separator())
        let fullScreen = viewMenu.addItem(withTitle: "切换全屏", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
        fullScreen.keyEquivalentModifierMask = [.command, .control]
        viewItem.submenu = viewMenu
        mainMenu.addItem(viewItem)

        // 5) 窗口菜单
        let winItem = NSMenuItem()
        let winMenu = NSMenu(title: "窗口")
        winMenu.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        winMenu.addItem(withTitle: "缩放", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        winItem.submenu = winMenu
        mainMenu.addItem(winItem)

        NSApp.mainMenu = mainMenu
        NSApp.windowsMenu = winMenu
    }

    @objc private func showAbout() {
        let alert = NSAlert()
        alert.alertStyle = .informational
        alert.messageText = "理卷 · Folio"
        alert.informativeText = """
        面向中国大陆诉讼律师的本地优先、可溯源阅卷与全案事实工作台。
        字字回图 · 忠实原文 · 默认本机处理 · 律师裁决。

        本机服务端口：127.0.0.1:\(config?.port ?? 0)
        本机数据目录：\(config?.caseDataDir.path ?? "")
        """
        alert.runModal()
    }

    @objc private func openDataDir() {
        guard let dir = config?.caseDataDir else { return }
        NSWorkspace.shared.open(dir)
    }

    @objc private func chooseDataDir() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        panel.canCreateDirectories = true
        panel.directoryURL = config?.caseDataDir
        panel.title = "选择案卷数据目录（包含各案卷 case.json 文件夹的 data 目录）"
        panel.prompt = "关联此目录"
        let finish: (NSApplication.ModalResponse) -> Void = { [weak self] resp in
            guard let self, resp == .OK, let selected = panel.url else { return }
            UserDefaults.standard.set(selected.standardizedFileURL.path, forKey: "FolioCaseDataPath")
            self.reloadBackendWithUpdatedConfig()
        }
        if let win = window {
            panel.beginSheetModal(for: win, completionHandler: finish)
        } else {
            finish(panel.runModal())
        }
    }

    @objc private func resetDataDir() {
        UserDefaults.standard.removeObject(forKey: "FolioCaseDataPath")
        reloadBackendWithUpdatedConfig()
    }

    private func reloadBackendWithUpdatedConfig() {
        backend?.stop()
        do {
            let newConfig = try DesktopConfig.resolve()
            self.config = newConfig
            let newController = WebViewController(config: newConfig)
            self.webController = newController
            self.window?.contentViewController = newController
            let proc = BackendProcess(config: newConfig)
            self.backend = proc
            proc.start { [weak self] result in
                guard let self else { return }
                switch result {
                case .success:
                    self.webController.loadWorkspace()
                case .failure(let err):
                    self.webController.showStartupError(err.localizedDescription)
                }
            }
        } catch {
            webController?.showStartupError(error.localizedDescription)
        }
    }

    @objc private func openLogsDir() {
        guard let dir = config?.logsDir else { return }
        NSWorkspace.shared.open(dir)
    }

    @objc private func goNewCase() {
        webController?.navigateToHash("new")
    }

    @objc private func goCases() {
        webController?.navigateToHash("cases")
    }

    @objc private func reloadView() {
        webController?.reloadPage()
    }

    @objc private func zoomIn() {
        webController?.adjustZoom(delta: 0.1)
    }

    @objc private func zoomOut() {
        webController?.adjustZoom(delta: -0.1)
    }

    @objc private func zoomReset() {
        webController?.adjustZoom(delta: nil)
    }
}
