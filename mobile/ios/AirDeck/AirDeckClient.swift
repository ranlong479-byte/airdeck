import Foundation
import Observation
import UIKit

@MainActor
@Observable
final class AirDeckClient {
    var config: AirDeckConfig?
    var connected = false
    var statusLabel = "未连接"
    var mode: InputMode = .background
    var selectedModel: AntigravityModel = .hydrogen
    var screenImage: UIImage?
    var frameWidth: Int = 1280
    var frameHeight: Int = 800
    var tasks: [AirDeckTask] = []
    var toastMessage: String?

    private var wsTask: URLSessionWebSocketTask?
    private var receiveTask: Task<Void, Never>?
    private let session: URLSession = {
        let cfg = URLSessionConfiguration.default
        cfg.timeoutIntervalForRequest = 15
        return URLSession(configuration: cfg)
    }()

    init() {
        if let saved = KeychainStore.load() {
            self.config = saved
            connect()
        }
    }

    func pair(with cfg: AirDeckConfig) {
        KeychainStore.save(cfg)
        self.config = cfg
        connect()
    }

    func unpair() {
        disconnect()
        KeychainStore.clear()
        self.config = nil
        self.screenImage = nil
        self.tasks = []
        self.statusLabel = "未配对"
    }

    func connect() {
        disconnect()
        guard let cfg = config, let wsURL = cfg.webSocketURL else { return }
        statusLabel = "连接 Mac 中…"
        var req = URLRequest(url: wsURL)
        req.setValue("Bearer \(cfg.token)", forHTTPHeaderField: "Authorization")
        let task = session.webSocketTask(with: req)
        self.wsTask = task
        task.resume()
        receiveTask = Task { [weak self] in
            await self?.listenLoop(task: task)
        }
    }

    func disconnect() {
        receiveTask?.cancel()
        receiveTask = nil
        wsTask?.cancel(with: .goingAway, reason: nil)
        wsTask = nil
        connected = false
    }

    private func listenLoop(task: URLSessionWebSocketTask) async {
        while !Task.isCancelled {
            do {
                let message = try await task.receive()
                connected = true
                if case .string(let text) = message,
                   let data = text.data(using: .utf8),
                   let msg = try? JSONDecoder().decode(WSMessage.self, from: data)
                {
                    if msg.type == "observe", let payload = msg.data {
                        applyObservation(payload)
                    } else if msg.type == "error", let err = msg.message {
                        showToast(err)
                    }
                }
            } catch {
                connected = false
                statusLabel = "连接断开，重连中…"
                try? await Task.sleep(for: .seconds(1.8))
                if !Task.isCancelled, config != nil {
                    connect()
                }
                return
            }
        }
    }

    private func applyObservation(_ obs: ObservePayload) {
        if let label = obs.label, !label.isEmpty { statusLabel = label }
        if let m = obs.mode, let parsed = InputMode(rawValue: m) { mode = parsed }
        if let list = obs.tasks { tasks = list }
        if let b64 = obs.jpeg,
           let raw = Data(base64Encoded: b64),
           let img = UIImage(data: raw)
        {
            screenImage = img
            frameWidth = Int(img.size.width * img.scale)
            frameHeight = Int(img.size.height * img.scale)
        }
    }

    func showToast(_ msg: String) {
        toastMessage = msg
        Task { [weak self] in
            try? await Task.sleep(for: .seconds(2.2))
            if self?.toastMessage == msg { self?.toastMessage = nil }
        }
    }

    // MARK: - REST APIs

    private func postJSON(_ path: String, body: [String: Any]) async throws -> [String: Any] {
        guard let cfg = config, let url = URL(string: cfg.normalizedBaseURL + path) else {
            throw URLError(.badURL)
        }
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue("Bearer \(cfg.token)", forHTTPHeaderField: "Authorization")
        req.httpBody = try JSONSerialization.data(withJSONObject: body)
        let (data, resp) = try await session.data(for: req)
        let obj = (try? JSONSerialization.jsonObject(with: data) as? [String: Any]) ?? [:]
        if let http = resp as? HTTPURLResponse, http.statusCode >= 400 {
            let errText = obj["error"] as? String ?? "HTTP \(http.statusCode)"
            throw NSError(domain: "AirDeck", code: http.statusCode, userInfo: [NSLocalizedDescriptionKey: errText])
        }
        return obj
    }

    func refreshObserve() async {
        guard let cfg = config, let url = URL(string: cfg.normalizedBaseURL + "/api/observe") else { return }
        var req = URLRequest(url: url)
        req.setValue("Bearer \(cfg.token)", forHTTPHeaderField: "Authorization")
        do {
            let (data, _) = try await session.data(for: req)
            let payload = try JSONDecoder().decode(ObservePayload.self, from: data)
            applyObservation(payload)
        } catch {
            showToast(error.localizedDescription)
        }
    }

    func sendTask(_ text: String) async {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        var body: [String: Any] = ["text": trimmed, "mode": mode.rawValue]
        if !selectedModel.rawValue.isEmpty {
            body["provider"] = selectedModel.rawValue
        }
        do {
            _ = try await postJSON("/api/task", body: body)
            showToast("已发送给 Antigravity")
        } catch {
            showToast(error.localizedDescription)
        }
    }

    func sendAct(_ lines: [String], toast: String? = nil) async {
        do {
            _ = try await postJSON("/api/act", body: ["lines": lines])
            if let toast { showToast(toast) }
        } catch {
            showToast(error.localizedDescription)
        }
    }

    func setMode(_ newMode: InputMode) async {
        do {
            _ = try await postJSON("/api/mode", body: ["mode": newMode.rawValue])
            mode = newMode
            showToast("已切换至 \(newMode.title)")
        } catch {
            showToast(error.localizedDescription)
        }
    }

    func emergencyStop() async {
        do {
            _ = try await postJSON("/api/stop", body: [:])
            showToast("已发送紧急停止 (Esc×2)")
        } catch {
            showToast(error.localizedDescription)
        }
    }
}
