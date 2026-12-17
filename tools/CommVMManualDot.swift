import CryptoKit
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

    func approvalKey(for draft: String) -> String? {
        guard let value = ManualDotText.selected(draft) else { return nil }
        let hash = SHA256.hash(data: Data(value.utf8)).map { String(format: "%02x", $0) }.joined()
        return nonce + ":" + hash
    }

    func command(_ draft: String, confirmed: Bool, at: Date = Date()) -> String? {
        guard confirmed, at < until, let value = ManualDotText.selected(draft) else { return nil }
        return "DOT_SEND:\(nonce):final:\(Data(value.utf8).base64EncodedString())\n"
    }
}

/// One application-owned AXStringForRange read bracketed by coherent metadata.
/// AXValue is deliberately not accepted by this Dot-only adapter.
struct ManualDotEditorSnapshot {
    struct Geometry: Equatable {
        let characters: Int
        let caret: NSRange

        var isBounded: Bool {
            (0...16_384).contains(characters) && (0...characters).contains(caret.location)
                && (0...(characters - caret.location)).contains(caret.length)
        }
    }

    let text: String
    let caret: NSRange
    var projectedPrompt = false

    static func proven(_ value: String?, before: Geometry, after: Geometry, sameEditor: Bool) -> Self? {
        guard sameEditor, before == after, before.isBounded else { return nil }
        if before.characters == 0 {
            // The two observations prove an empty editor and caret(0,0).
            // A zero-length range query may have no answer. A contradictory nonempty
            // result, if one was supplied, must never be accepted.
            guard value == nil || value?.isEmpty == true else { return nil }
            return Self(text: "", caret: before.caret)
        }
        guard let value, value.utf16.count == before.characters,
              validUTF16(before.caret, in: value) else { return nil }
        return Self(text: value, caret: before.caret)
    }

    static func validUTF16(_ range: NSRange, in text: String) -> Bool {
        let units = text.utf16
        let length = units.count
        guard (0...length).contains(range.location), (0...(length - range.location)).contains(range.length)
        else { return false }
        for at in [range.location, range.location + range.length] where at < length {
            let unit = units[units.index(units.startIndex, offsetBy: at)]
            // A valid Swift string has supported Unicode scalars; an offset before a low
            // surrogate is inside one scalar even when Foundation bridges an empty range.
            if (0xDC00...0xDFFF).contains(unit) { return false }
        }
        return true
    }

    static func sameText(_ first: String, _ second: String) -> Bool {
        first.utf16.elementsEqual(second.utf16)
    }

    func equals(_ expected: String, caretAt: Int? = nil) -> Bool {
        Self.sameText(text, expected) && (caretAt == nil || (caret.length == 0 && caret.location == caretAt))
    }
}

/// Pin the start caret and all previous UTF-16 units. A shift, replacement,
/// reselected range or change to the editor cannot count as new dictated text.
struct ManualDotInsertionAnchor {
    let baseline: String
    let offset: Int

    init?(_ observation: ManualDotEditorSnapshot, acceptedDraft: String) {
        // Clearing is safe. Nonempty text must be exactly the last confirmed draft.
        guard observation.caret.length == 0, ManualDotEditorSnapshot.validUTF16(observation.caret, in: observation.text),
              observation.text.isEmpty || observation.equals(acceptedDraft) else { return nil }
        baseline = observation.text
        offset = observation.caret.location
    }

    func inserted(in text: String, caret: NSRange) -> NSRange? {
        let original = Array(baseline.utf16)
        let current = Array(text.utf16)
        guard current.count > original.count else { return nil }
        let end = offset + current.count - original.count
        let added = NSRange(location: offset, length: end - offset)
        guard caret.length == 0, caret.location == end,
              current.prefix(offset).elementsEqual(original.prefix(offset)),
              current.suffix(from: end).elementsEqual(original.suffix(from: offset)),
              ManualDotEditorSnapshot.validUTF16(added, in: text) else { return nil }
        return added
    }
}

/// Selection is deliberately separate from starting a listener. A repeat click
/// of the select button cannot start the test, even after a successful pin.
struct ManualDotPickerGate {
    enum Stage: Equatable { case choosing, locked, starting, finished }
    private(set) var stage: Stage = .choosing

    mutating func lock(_ valid: Bool) -> Bool {
        guard stage == .choosing, valid else { return false }
        stage = .locked
        return true
    }

    mutating func requestStart() -> Bool {
        guard stage == .locked else { return false }
        stage = .starting
        return true
    }

    mutating func retry() {
        if stage == .starting { stage = .choosing }
    }

    mutating func finish() { stage = .finished }
}

/// Only the measured non-editable prompt projection in the localized native Dot
/// editor. Matching the words is never enough; unavailable evidence stays false.
struct ManualDotPromptProjection {
    static let observed = "发送消息\n"

    static func prove(ranged: String, direct: String?, attributed: String?,
                      indexLengths: [Int], wholeWidth: Double?, trailingWidth: Double?,
                      attachmentsClear: Bool, before: ManualDotEditorSnapshot.Geometry,
                      after: ManualDotEditorSnapshot.Geometry, sameEditor: Bool) -> ManualDotEditorSnapshot? {
        let geometry = ManualDotEditorSnapshot.Geometry(characters: observed.utf16.count,
                                                         caret: NSRange(location: 0, length: 0))
        guard attachmentsClear, sameEditor, before == geometry, after == geometry,
              let direct, let attributed,
              ManualDotEditorSnapshot.sameText(ranged, observed),
              ManualDotEditorSnapshot.sameText(direct, observed),
              ManualDotEditorSnapshot.sameText(attributed, observed),
              indexLengths.count == geometry.characters, indexLengths.allSatisfy({ $0 == 0 }),
              wholeWidth == 0, trailingWidth == 0 else { return nil }
        return .init(text: "", caret: geometry.caret, projectedPrompt: true)
    }
}
