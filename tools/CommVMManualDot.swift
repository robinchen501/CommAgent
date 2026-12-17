import Foundation

enum ManualDotText {
    static let limit = 160

    static func group(_ raw: String) -> String? {
        guard raw.unicodeScalars.allSatisfy({ allowed($0) && (!$0.properties.isWhitespace || $0 == " ") }) else { return nil }
        let name = raw.trimmingCharacters(in: .whitespaces)
        guard !name.isEmpty, name.utf8.count <= 192 else { return nil }
        return name
    }

    static func selected(_ raw: String) -> String? {
        guard raw.unicodeScalars.allSatisfy({ $0.value == 0x0A || allowed($0) }) else { return nil }
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard (1...limit).contains(text.unicodeScalars.count) else { return nil }
        return text
    }

    private static func allowed(_ ch: Unicode.Scalar) -> Bool {
        switch ch.properties.generalCategory {
        case .control, .format, .surrogate, .privateUse, .unassigned: return false
        default: return true
        }
    }
}

/// Local App state only. The live listener independently re-validates its token.
struct ManualDotTicket: Equatable {
    let nonce: String
    let group: String
    let until: Date

    var shortCode: String { String(nonce.prefix(8)).uppercased() }

    static func offered(_ payload: String, awaiting: String?, group: String, at: Date = Date()) -> Self? {
        let parts = payload.split(separator: ":", omittingEmptySubsequences: false)
        guard parts.count == 2, let awaiting, parts[0] == awaiting,
              CodexReplyWire.validNonce(awaiting),
              let bytes = Data(base64Encoded: String(parts[1])),
              let verifiedGroup = String(data: bytes, encoding: .utf8),
              verifiedGroup == group, ManualDotText.group(verifiedGroup) == group else { return nil }
        return Self(nonce: awaiting, group: verifiedGroup, until: at.addingTimeInterval(90))
    }

    func command(_ draft: String, confirmed: Bool, at: Date = Date()) -> String? {
        guard confirmed, at < until, let value = ManualDotText.selected(draft) else { return nil }
        return "DOT_SEND:\(nonce):final:\(Data(value.utf8).base64EncodedString())\n"
    }
}
