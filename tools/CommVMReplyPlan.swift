import Foundation

/// Shared by the settings UI and its stand-alone persistence test. No disk writes on load.
struct ReplyPlan: Codable, Equatable {
    struct Client: Codable, Equatable {
        var enabled = false
        var chat = ""
        // Missing in old setups. Keep the explicitly bound chat until the
        // user selects current-chat mode; never widen a previous permission.
        var followActive: Bool?
        var dotMode: Bool?
        var dotProactive: Bool?
    }

    static let supported = ["codex", "antigravity"]
    var enabled = false
    var voice = "Tingting"
    var rate = 180
    var limit = 300
    var live: Bool?
    var persistentReplies: Bool?
    private var chat: String?  // Legacy Codex binding only.
    var soften: Bool?
    var groups: [String: String] = [:]
    private var clients: [String: Client]?

    subscript(client: String) -> Client {
        get { clients?[client] ?? Client() }
        set {
            if clients == nil { clients = [:] }
            clients?[client] = newValue
        }
    }

    static func load(_ data: Data) throws -> ReplyPlan {
        var p = try JSONDecoder().decode(Self.self, from: data)
        if p.clients == nil {
            // Never turn a legacy one-shot permission into persistent consent.
            p["codex"] = Client(enabled: p.enabled && p.live == true && p.persistentReplies == true,
                                chat: p.chat ?? "")
        }
        p.chat = nil
        return p
    }

    private var active: [String] { Self.supported.filter { self[$0].enabled } }

    var armed: Bool {
        enabled && live == true && persistentReplies == true && !active.isEmpty && error == nil
    }

    // Selecting the page never enables transmission.
    var dotGroup: String? {
        guard self["codex"].dotMode == true else { return nil }
        return groups["codex"]
    }

    var dotReplies: Bool { dotGroup != nil && armed && self["codex"].enabled }
    var dotProactive: Bool { dotReplies && self["codex"].dotProactive == true }

    var error: String? {
        if self["codex"].dotMode == true && (groups["codex"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return "请填写 Dot 使用的 Codex 完整群名。"
        }
        let names = groups.values.map { $0.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() }
            .filter { !$0.isEmpty }
        if Set(names).count != names.count { return "一个群只能绑定一个客户端，请检查重复群名。" }
        for id in active {
            if (groups[id] ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ||
                (id != "codex" || (self[id].followActive != true && self[id].dotMode != true)) &&
                    UUID(uuidString: self[id].chat.trimmingCharacters(in: .whitespacesAndNewlines)) == nil {
                return "请给 \(id) 填写完整群名，并选择当前聊天或填写有效聊天 UUID。"
            }
        }
        return nil
    }

    func forSaving(targets: Set<String>) -> ReplyPlan {
        var saved = self
        saved.groups = groups.filter { targets.contains($0.key) }
            .mapValues { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.value.isEmpty }
        for id in Self.supported {
            saved[id].chat = self[id].chat.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        }
        saved.persistentReplies = true
        saved.live = saved.enabled && !saved.active.isEmpty
        saved.chat = nil
        return saved
    }
}
