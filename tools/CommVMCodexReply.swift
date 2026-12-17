import AppKit
import CryptoKit
import Foundation

/// Accept only the desktop app's canonical *local* Codex link. Never a title,
/// recent file, "new", shared thread, remote host, or hosted ChatGPT/Dot URL.
enum CodexReplyWire {
    static func localThread(from link: String) -> String? {
        let prefix = "codex://threads/"
        guard link.hasPrefix(prefix) else { return nil }
        let raw = String(link.dropFirst(prefix.count))
        guard let id = UUID(uuidString: raw), raw.count == 36,
              raw.lowercased() == id.uuidString.lowercased() else { return nil }
        return id.uuidString.lowercased()
    }

    static func validNonce(_ nonce: String) -> Bool {
        nonce.utf8.count == 32 && nonce.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
    }

    static func answerTag(nonce: String, at: Date, message: String) -> String {
        let hash = SHA256.hash(data: Data(message.utf8)).map { String(format: "%02x", $0) }.joined()
        let millis = Int64(at.timeIntervalSince1970 * 1000)
        return "codex:\(nonce):\(millis):\(hash)"
    }

    // Recognize only clipboard writes of the documented link action. Hosted,
    // shared and remote links may be restored but cannot authorize a reply.
    static func isCopiedLink(_ value: String) -> Bool {
        guard value.utf8.count < 512, let url = URLComponents(string: value),
              url.user == nil, url.password == nil, url.port == nil, url.fragment == nil else { return false }
        if url.scheme == "codex", url.host == "threads" {
            return localThread(from: "codex://threads" + url.path) != nil || url.path == "/new"
        }
        return url.scheme == "https" && url.host == "chatgpt.com" &&
            (url.path.hasPrefix("/c/") || url.path.hasPrefix("/dots/"))
    }
}

@MainActor
enum CodexReplyClipboard {
    enum Identity: Equatable {
        case local(String)
        case newLocal
        case notLocal
    }

    static func classify(_ link: String) -> Identity? {
        guard CodexReplyWire.isCopiedLink(link) else { return nil }
        if let id = CodexReplyWire.localThread(from: link) { return .local(id) }
        return link == "codex://threads/new" ? .newLocal : .notLocal
    }

    @MainActor
    private struct Snapshot {
        let count: Int
        let items: [NSPasteboardItem]

        /// Eagerly clone only simple, non-private transfer flavors. Refuse
        /// promised files, file URLs, sensitive/unknown types, or rich blobs.
        /// Nothing is logged, persisted, uploaded or interpreted.
        static func capture(_ pasteboard: NSPasteboard) -> Snapshot? {
            let count = pasteboard.changeCount
            let old: [NSPasteboardItem]
            if let current = pasteboard.pasteboardItems {
                old = current
            } else {
                // When access is restricted, missing items don't certify
                // that the pasteboard is empty and safe to replace.
                guard pasteboard.types?.isEmpty == true else { return nil }
                old = []
            }
            var items: [NSPasteboardItem] = []
            var remaining = 128 * 1024
            guard old.count <= 4 else { return nil }
            for item in old {
                let flavors = item.types
                guard !flavors.isEmpty, flavors.count <= 4,
                      flavors.allSatisfy({ isTextFlavor($0) }) else { return nil }
                let copy = NSPasteboardItem()
                for flavor in flavors {
                    guard let bytes = item.data(forType: flavor), bytes.count <= remaining,
                          copy.setData(bytes, forType: flavor) else { return nil }
                    remaining -= bytes.count
                }
                items.append(copy)
            }
            guard count == pasteboard.changeCount else { return nil }
            return Snapshot(count: count, items: items)
        }
    }

    private static func isTextFlavor(_ type: NSPasteboard.PasteboardType) -> Bool {
        [NSPasteboard.PasteboardType.string.rawValue, "public.utf16-plain-text",
         "public.utf16-external-plain-text", "com.apple.traditional-mac-plain-text"].contains(type.rawValue)
    }

    /// Run only while the same native Codex composer is focused. Take a single
    /// fresh clipboard change; never consume existing pasteboard data as a link.
    static func current(in pasteboard: NSPasteboard = .general,
                        stillInTarget: () -> Bool, copyLink: () -> Bool) async -> Identity? {
        guard !Task.isCancelled, stillInTarget(), let snapshot = Snapshot.capture(pasteboard),
              stillInTarget(), snapshot.count == pasteboard.changeCount, copyLink() else { return nil }
        let deadline = ProcessInfo.processInfo.systemUptime + 0.75
        while ProcessInfo.processInfo.systemUptime < deadline {
            // The copy might complete after the user changes focus. Avoid
            // restoring in that case rather than overwriting the user's copy.
            guard !Task.isCancelled, stillInTarget() else { return nil }
            let changed = pasteboard.changeCount
            if changed != snapshot.count {
                guard changed == snapshot.count + 1,
                      let current = pasteboard.pasteboardItems, current.count == 1,
                      !current[0].types.isEmpty, current[0].types.allSatisfy({ isTextFlavor($0) }),
                      let link = current[0].string(forType: .string), let identity = classify(link),
                      changed == pasteboard.changeCount, stillInTarget(),
                      pasteboard.string(forType: .string) == link,
                      changed == pasteboard.changeCount else { return nil }
                pasteboard.clearContents()
                if !snapshot.items.isEmpty, !pasteboard.writeObjects(snapshot.items) { return nil }
                return identity
            }
            try? await Task.sleep(for: .milliseconds(25))
        }
        return nil
    }
}
