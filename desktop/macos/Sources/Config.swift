import Foundation
import Darwin

/// 桌面端运行路径、可写数据目录与本机空闲端口解析。
struct DesktopConfig {
    let appResourcesRoot: URL
    let userDataRoot: URL
    let caseDataDir: URL
    let logsDir: URL
    let backendLogFile: URL
    let visionBinary: URL?
    let pythonExecutable: URL
    let appEntryScript: URL
    let devWorkspaceRoot: URL?
    let port: UInt16

    static func resolve() throws -> DesktopConfig {
        let fm = FileManager.default
        let env = ProcessInfo.processInfo.environment

        // 1) 资源根：优先 Bundle Resources（Folio.app/Contents/Resources），其次 FOLIO_APP_ROOT
        let resourcesRoot: URL
        if let raw = env["FOLIO_APP_ROOT"], !raw.isEmpty {
            resourcesRoot = URL(fileURLWithPath: raw).standardizedFileURL
        } else if let res = Bundle.main.resourceURL,
                  fm.fileExists(atPath: res.appendingPathComponent("app.py").path) {
            resourcesRoot = res.standardizedFileURL
        } else {
            let cwd = URL(fileURLWithPath: fm.currentDirectoryPath).standardizedFileURL
            resourcesRoot = cwd
        }

        // 2) 开发工作区路径（dev 模式下挂载既有 .venv/.models/.venv-ocr）
        let devRoot: URL?
        if let raw = env["FOLIO_DEV_ROOT"], !raw.isEmpty {
            devRoot = URL(fileURLWithPath: raw).standardizedFileURL
        } else if let plistDev = Bundle.main.object(forInfoDictionaryKey: "FolioDevWorkspaceRoot") as? String,
                  !plistDev.isEmpty,
                  fm.fileExists(atPath: plistDev) {
            devRoot = URL(fileURLWithPath: plistDev).standardizedFileURL
        } else {
            devRoot = nil
        }

        // 3) 用户可写数据根目录：~/Library/Application Support/Folio
        let appSupportBase = fm.urls(for: .applicationSupportDirectory, in: .userDomainMask).first!
        let userDataRoot: URL
        if let raw = env["FOLIO_USER_DATA"], !raw.isEmpty {
            userDataRoot = URL(fileURLWithPath: raw).standardizedFileURL
        } else {
            userDataRoot = appSupportBase.appendingPathComponent("Folio", isDirectory: true)
        }

        let caseDataDir: URL
        if let raw = env["CASE_DATA"], !raw.isEmpty {
            caseDataDir = URL(fileURLWithPath: raw).standardizedFileURL
        } else if let saved = UserDefaults.standard.string(forKey: "FolioCaseDataPath"),
                  !saved.isEmpty,
                  fm.fileExists(atPath: saved) {
            caseDataDir = URL(fileURLWithPath: saved).standardizedFileURL
        } else if let d = devRoot,
                  fm.fileExists(atPath: d.appendingPathComponent("data", isDirectory: true).path) {
            // dev 模式下自动关联工作区既有 data/，零拷贝且与本地网页版保持同步
            caseDataDir = d.appendingPathComponent("data", isDirectory: true).standardizedFileURL
        } else {
            caseDataDir = userDataRoot.appendingPathComponent("data", isDirectory: true)
        }

        let logsBase = fm.urls(for: .libraryDirectory, in: .userDomainMask).first!
            .appendingPathComponent("Logs/Folio", isDirectory: true)
        let logsDir: URL
        if let raw = env["FOLIO_LOG_DIR"], !raw.isEmpty {
            logsDir = URL(fileURLWithPath: raw).standardizedFileURL
        } else {
            logsDir = logsBase
        }

        try fm.createDirectory(at: userDataRoot, withIntermediateDirectories: true)
        try fm.createDirectory(at: caseDataDir, withIntermediateDirectories: true)
        try fm.createDirectory(at: userDataRoot.appendingPathComponent("models", isDirectory: true), withIntermediateDirectories: true)
        try fm.createDirectory(at: userDataRoot.appendingPathComponent("extensions", isDirectory: true), withIntermediateDirectories: true)
        try fm.createDirectory(at: logsDir, withIntermediateDirectories: true)

        // 4) Python 运行时解析：内嵌便携 runtime -> FOLIO_PYTHON -> dev .venv -> resources .venv
        var pyCandidates: [URL] = []
        if let raw = env["FOLIO_PYTHON"], !raw.isEmpty {
            pyCandidates.append(URL(fileURLWithPath: raw))
        }
        pyCandidates.append(resourcesRoot.appendingPathComponent("runtime/bin/python3"))
        pyCandidates.append(resourcesRoot.appendingPathComponent("runtime/bin/python"))
        pyCandidates.append(resourcesRoot.appendingPathComponent(".venv/bin/python"))
        if let d = devRoot {
            pyCandidates.append(d.appendingPathComponent(".venv/bin/python"))
        }
        guard let pythonExe = pyCandidates.first(where: { fm.isExecutableFile(atPath: $0.path) }) else {
            throw NSError(
                domain: "FolioDesktop",
                code: 1001,
                userInfo: [NSLocalizedDescriptionKey: "未找到可用的 Python 运行时（已检查内嵌 runtime 与工作区 .venv）。"]
            )
        }

        // 5) Apple Vision 二进制解析：Folio.app/Contents/MacOS/vision -> resources/vision -> dev/vision
        var visionCandidates: [URL] = []
        if let macOSDir = Bundle.main.executableURL?.deletingLastPathComponent() {
            visionCandidates.append(macOSDir.appendingPathComponent("vision"))
        }
        visionCandidates.append(resourcesRoot.appendingPathComponent("vision"))
        if let d = devRoot {
            visionCandidates.append(d.appendingPathComponent("vision"))
        }
        let visionBin = visionCandidates.first(where: { fm.isExecutableFile(atPath: $0.path) })

        // 6) 动态空闲本机端口（若显式传入 CASE_PORT 则尊重）
        let port: UInt16
        if let raw = env["CASE_PORT"], let parsed = UInt16(raw), parsed >= 1024 {
            port = parsed
        } else {
            port = try findFreeLoopbackPort()
        }

        let appEntry = resourcesRoot.appendingPathComponent("app.py")
        guard fm.fileExists(atPath: appEntry.path) else {
            throw NSError(
                domain: "FolioDesktop",
                code: 1002,
                userInfo: [NSLocalizedDescriptionKey: "未在资源目录找到 app.py：\(appEntry.path)"]
            )
        }

        return DesktopConfig(
            appResourcesRoot: resourcesRoot,
            userDataRoot: userDataRoot,
            caseDataDir: caseDataDir,
            logsDir: logsDir,
            backendLogFile: logsDir.appendingPathComponent("backend.log"),
            visionBinary: visionBin,
            pythonExecutable: pythonExe,
            appEntryScript: appEntry,
            devWorkspaceRoot: devRoot,
            port: port
        )
    }

    var baseURL: URL {
        URL(string: "http://127.0.0.1:\(port)/")!
    }

    var healthURL: URL {
        URL(string: "http://127.0.0.1:\(port)/api/jobs")!
    }

    /// 绑定 127.0.0.1:0 获取系统分配的可用高端口并立即释放。
    private static func findFreeLoopbackPort() throws -> UInt16 {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else {
            throw NSError(domain: "FolioDesktop", code: 1003, userInfo: [NSLocalizedDescriptionKey: "无法创建本机监听套接字"])
        }
        defer { close(fd) }

        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = 0
        addr.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))

        let bindRes = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard bindRes == 0 else {
            throw NSError(domain: "FolioDesktop", code: 1004, userInfo: [NSLocalizedDescriptionKey: "无法分配本机空闲端口"])
        }

        var bound = sockaddr_in()
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        let nameRes = withUnsafeMutablePointer(to: &bound) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                getsockname(fd, $0, &len)
            }
        }
        guard nameRes == 0 else {
            throw NSError(domain: "FolioDesktop", code: 1005, userInfo: [NSLocalizedDescriptionKey: "无法读取分配的本机端口"])
        }
        return UInt16(bigEndian: bound.sin_port)
    }
}
