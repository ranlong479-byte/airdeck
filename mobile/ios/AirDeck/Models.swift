import Foundation

struct AirDeckConfig: Equatable, Codable {
    var baseURL: String   // e.g. "https://airdeck-mac.tailnet.ts.net" or "http://192.168.1.10:8767"
    var token: String

    var normalizedBaseURL: String {
        baseURL.trimmingCharacters(in: .whitespacesAndNewlines)
            .trimmingCharacters(in: CharacterSet(charactersIn: "/"))
    }

    var webSocketURL: URL? {
        let base = normalizedBaseURL
        let wsBase: String
        if base.hasPrefix("https://") {
            wsBase = "wss://" + base.dropFirst("https://".count)
        } else if base.hasPrefix("http://") {
            wsBase = "ws://" + base.dropFirst("http://".count)
        } else {
            wsBase = "wss://" + base
        }
        guard var comps = URLComponents(string: wsBase + "/ws") else { return nil }
        comps.queryItems = [URLQueryItem(name: "token", value: token)]
        return comps.url
    }

    /// Parse a scanned or pasted `/pair?token=...` URL into an `AirDeckConfig`.
    static func parsePairURL(_ raw: String) -> AirDeckConfig? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let comps = URLComponents(string: trimmed),
              let scheme = comps.scheme?.lowercased(),
              (scheme == "http" || scheme == "https"),
              let host = comps.host, !host.isEmpty,
              let token = comps.queryItems?.first(where: { $0.name == "token" })?.value,
              !token.isEmpty
        else { return nil }

        let portPart = comps.port.map { ":\($0)" } ?? ""
        return AirDeckConfig(baseURL: "\(scheme)://\(host)\(portPart)", token: token)
    }
}

enum InputMode: String, CaseIterable, Identifiable {
    case background = "background"
    case dryRun = "dry-run"
    case drive = "drive"
    case guide = "guide"

    var id: String { rawValue }
    var title: String {
        switch self {
        case .background: return "Background"
        case .dryRun: return "Dry-run"
        case .drive: return "Drive"
        case .guide: return "Guide"
        }
    }
}

enum AntigravityModel: String, CaseIterable, Identifiable {
    case followMac = ""
    case hydrogen = "antigravity:gemini-4-hydrogen-medium"
    case helium = "antigravity:gemini-helium-medium"
    case neon = "antigravity:gemini-4-neon-medium"
    case carbon = "antigravity:gemini-4-carbon-medium"
    case agyDefault = "antigravity:default"

    var id: String { rawValue }
    var label: String {
        switch self {
        case .followMac: return "跟随 Mac"
        case .hydrogen: return "Hydrogen"
        case .helium: return "Helium"
        case .neon: return "Neon"
        case .carbon: return "Carbon"
        case .agyDefault: return "AGY 默认"
        }
    }
}

struct AirDeckTask: Identifiable, Decodable, Equatable {
    let id: Int
    let title: String
    let state: String?
    let outcome: String?
    let notes: [String]?

    var latestNote: String {
        if let last = notes?.last, !last.isEmpty { return last }
        return outcome ?? state ?? ""
    }
}

struct ObservePayload: Decodable {
    let jpeg: String?
    let seq: Int?
    let label: String?
    let mode: String?
    let tasks: [AirDeckTask]?
}

struct WSMessage: Decodable {
    let type: String
    let data: ObservePayload?
    let message: String?
}
