import Foundation
import Darwin

/// Flask 本地后端进程管理器：独立进程组拉起、健康探测与退出零残留回收。
final class BackendProcess {
    let config: DesktopConfig
    private var process: Process?
    private var logHandle: FileHandle?
    private var pgid: pid_t = 0
    private let lock = NSLock()

    init(config: DesktopConfig) {
        self.config = config
    }

    func start(ready: @escaping (Result<Void, Error>) -> Void) {
        do {
            let proc = Process()
            proc.executableURL = config.pythonExecutable
            proc.arguments = [config.appEntryScript.path]
            proc.currentDirectoryURL = config.appResourcesRoot

            var env = ProcessInfo.processInfo.environment
            env["CASE_PORT"] = String(config.port)
            env["CASE_DATA"] = config.caseDataDir.path
            env["FOLIO_APP_ROOT"] = config.appResourcesRoot.path
            env["FOLIO_USER_DATA"] = config.userDataRoot.path
            env["PYTHONUNBUFFERED"] = "1"
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:" + (env["PATH"] ?? "")

            if let v = config.visionBinary {
                env["FOLIO_VISION_BIN"] = v.path
            }
            // 开发挂载模式下，自动复用工作区已下载的模型与可选 AI/OCR 环境（用户目录优先）
            if let dev = config.devWorkspaceRoot {
                let fm = FileManager.default
                let userModels = config.userDataRoot.appendingPathComponent("models")
                let devModels = dev.appendingPathComponent(".models")
                if env["FOLIO_MODELS_DIR"] == nil,
                   !hasSafetensors(under: userModels),
                   fm.fileExists(atPath: devModels.path) {
                    env["FOLIO_MODELS_DIR"] = devModels.path
                }
                let devAiPy = dev.appendingPathComponent(".venv-ai/bin/python")
                if env["FOLIO_AI_PYTHON"] == nil, fm.isExecutableFile(atPath: devAiPy.path) {
                    env["FOLIO_AI_PYTHON"] = devAiPy.path
                }
                let devOcrPy = dev.appendingPathComponent(".venv-ocr/bin/python")
                if env["FOLIO_OCR_PYTHON"] == nil, fm.isExecutableFile(atPath: devOcrPy.path) {
                    env["FOLIO_OCR_PYTHON"] = devOcrPy.path
                }
            }
            proc.environment = env

            // 日志落盘到 ~/Library/Logs/Folio/backend.log（不包含案卷正文）
            let fm = FileManager.default
            if !fm.fileExists(atPath: config.backendLogFile.path) {
                fm.createFile(atPath: config.backendLogFile.path, contents: nil)
            }
            if let fh = try? FileHandle(forWritingTo: config.backendLogFile) {
                fh.truncateFile(atOffset: 0)
                let banner = "=== Folio Desktop Backend Start [port=\(config.port)] ===\n"
                if let data = banner.data(using: .utf8) {
                    fh.write(data)
                }
                proc.standardOutput = fh
                proc.standardError = fh
                self.logHandle = fh
            }

            try proc.run()
            let pid = proc.processIdentifier
            // 将后端设为独立进程组首进程，退出时可回收全部子进程（Vision / MLX / PaddleOCR）
            _ = setpgid(pid, pid)

            lock.lock()
            self.process = proc
            self.pgid = pid
            lock.unlock()

            pollUntilReady(deadline: Date().addingTimeInterval(25.0), completion: ready)
        } catch {
            DispatchQueue.main.async {
                ready(.failure(error))
            }
        }
    }

    func stop() {
        lock.lock()
        let proc = self.process
        let group = self.pgid
        self.process = nil
        self.pgid = 0
        lock.unlock()

        guard let proc else { return }
        if proc.isRunning {
            if group > 0 {
                _ = kill(-group, SIGTERM)
            }
            proc.terminate()
            let limit = Date().addingTimeInterval(2.5)
            while proc.isRunning && Date() < limit {
                usleep(50_000)
            }
            if proc.isRunning {
                if group > 0 {
                    _ = kill(-group, SIGKILL)
                }
                _ = kill(proc.processIdentifier, SIGKILL)
            }
        }
        try? logHandle?.close()
        logHandle = nil
    }

    private func pollUntilReady(deadline: Date, completion: @escaping (Result<Void, Error>) -> Void) {
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            guard let self else { return }
            let cfg = URLSessionConfiguration.ephemeral
            cfg.timeoutIntervalForRequest = 1.0
            cfg.timeoutIntervalForResource = 1.5
            let session = URLSession(configuration: cfg)

            while Date() < deadline {
                if let p = self.process, !p.isRunning {
                    let tail = self.readLogTail()
                    let err = NSError(
                        domain: "FolioDesktop",
                        code: 2001,
                        userInfo: [NSLocalizedDescriptionKey: "本地服务异常退出（退出码 \(p.terminationStatus)）。\n\(tail)"]
                    )
                    DispatchQueue.main.async { completion(.failure(err)) }
                    return
                }

                let sem = DispatchSemaphore(value: 0)
                var ok = false
                let task = session.dataTask(with: self.config.healthURL) { _, resp, _ in
                    if let http = resp as? HTTPURLResponse, http.statusCode == 200 {
                        ok = true
                    }
                    sem.signal()
                }
                task.resume()
                _ = sem.wait(timeout: .now() + 1.2)
                if ok {
                    DispatchQueue.main.async { completion(.success(())) }
                    return
                }
                usleep(120_000)
            }

            let tail = self.readLogTail()
            let err = NSError(
                domain: "FolioDesktop",
                code: 2002,
                userInfo: [NSLocalizedDescriptionKey: "等待本地服务启动超时（端口 \(self.config.port)）。\n\(tail)"]
            )
            DispatchQueue.main.async { completion(.failure(err)) }
        }
    }

    private func hasSafetensors(under dir: URL) -> Bool {
        let fm = FileManager.default
        guard let it = fm.enumerator(at: dir, includingPropertiesForKeys: nil) else { return false }
        for case let url as URL in it {
            if url.pathExtension == "safetensors" { return true }
        }
        return false
    }

    private func readLogTail() -> String {
        guard let content = try? String(contentsOf: config.backendLogFile, encoding: .utf8) else {
            return ""
        }
        let lines = content.split(separator: "\n", omittingEmptySubsequences: false)
        return lines.suffix(12).joined(separator: "\n")
    }
}
