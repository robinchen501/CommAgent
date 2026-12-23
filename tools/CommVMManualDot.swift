import CryptoKit
import Foundation

enum ManualDotText {
    static let limit = 1000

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

    /// Cleanly fits a longer plain-text Dot reply within maxChars (capped at limit) at a sentence boundary.
    static func voiceSummary(_ raw: String, maxChars: Int = limit) -> String? {
        let cap = min(limit, max(20, maxChars))
        let cleaned = String(raw.unicodeScalars.filter { $0.value == 0x0A || allowed($0) })
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleaned.isEmpty else { return nil }
        let scalars = Array(cleaned.unicodeScalars)
        if scalars.count <= cap { return cleaned }
        let slice = String(String.UnicodeScalarView(scalars.prefix(cap)))
        let breaks: Set<Character> = ["。", "！", "？", "；", "\n"]
        if let idx = slice.lastIndex(where: { breaks.contains($0) }) {
            let candidate = String(slice[...idx]).trimmingCharacters(in: .whitespacesAndNewlines)
            if candidate.unicodeScalars.count >= max(12, cap / 3) {
                return candidate
            }
        }
        return slice.trimmingCharacters(in: .whitespacesAndNewlines)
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

    func followUpCommand(_ draft: String, confirmed: Bool, at: Date = Date()) -> String? {
        guard confirmed, at < until, let value = ManualDotText.selected(draft) else { return nil }
        return "DOT_SEND:\(nonce):followup:\(Data(value.utf8).base64EncodedString())\n"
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

import AppKit

/// Only plain, completed turns in the pinned editor's own conversation region.
enum DotReplyMode: String, CaseIterable {
    case manual = "手动粘贴"
    case review = "自动提取，确认后回传"
    case automatic = "自动提取并回传"
}

struct DotRenderBudget {
    private var remaining: Int
    init(remaining: Int = 10) { self.remaining = remaining }
    mutating func retry(_ failure: DotSurface.Failure) -> Bool {
        guard failure == .rendering, remaining > 0 else { return false }
        remaining -= 1
        return true
    }
}

struct DotFinalGate {
    let question: String
    private var previous: String?
    private var interimSeenAt: Date?
    private(set) var waitingAfterInterim = false
    private var emittedCount = 0
    private var lastEmitted: String?
    var emittedAny: Bool { emittedCount > 0 }
    init(_ question: String) { self.question = question.trimmingCharacters(in: .whitespacesAndNewlines) }

    static func isInterim(_ raw: String) -> Bool {
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, text.unicodeScalars.count <= 48,
              !text.contains("\n"), !text.contains("："), !text.contains(":") else { return false }
        let lower = text.lowercased()
        let markers = [
            "稍等", "稍候", "等一下", "等我",
            "我看看", "来看看", "去看看", "看一下", "看下", "先看看", "先看",
            "我来查", "我去查", "来查", "去查", "先查", "查一下", "查一查", "查下", "查查看",
            "帮你查", "给你查", "为你查", "马上查", "马上看", "马上帮",
            "再试", "试一下", "试试", "先试", "测一下", "连接一下", "重连",
            "正在查", "正在搜", "正在看", "正在找", "正在获取", "正在处理", "正在整理", "正在检索",
            "查询中", "搜索中", "搜一下", "搜一搜", "搜下", "来搜", "去搜", "找一下", "找一找",
            "let me check", "let me look", "let me search", "let me try", "one moment",
            "checking", "searching", "looking up", "trying again", "hold on", "just a moment",
        ]
        if markers.contains(where: { lower.contains($0) }) { return true }
        let starts = ["我先", "先按", "先帮", "先给", "先为你"]
        let ends = ["查。", "查", "看。", "看", "搜。", "搜", "找。", "找", "试。", "试"]
        return starts.contains(where: { text.hasPrefix($0) }) && ends.contains(where: { text.hasSuffix($0) })
    }

    mutating func observe(user: String?, answer: String?, complete: Bool) -> String? {
        observe(user: user, answer: answer, complete: complete, assistantCount: 1, maxChars: nil, now: Date())
    }

    mutating func observe(user: String?, answer: String?, complete: Bool,
                          assistantCount: Int, maxChars: Int? = nil, now: Date = Date()) -> String? {
        guard complete, !question.isEmpty, user == question, let answer else {
            previous = nil
            return nil
        }
        let text: String?
        if let maxChars {
            text = ManualDotText.voiceSummary(answer, maxChars: maxChars)
        } else {
            text = ManualDotText.selected(answer)
        }
        guard let text else {
            previous = nil
            return nil
        }
        if emittedCount > 0 {
            waitingAfterInterim = false
            guard assistantCount > emittedCount, text != lastEmitted else {
                previous = nil
                return nil
            }
            if previous == text {
                emittedCount = assistantCount
                lastEmitted = text
                previous = nil
                return text
            }
            previous = text
            return nil
        }
        if assistantCount <= 1, Self.isInterim(text) {
            if interimSeenAt == nil { interimSeenAt = now }
            if now.timeIntervalSince(interimSeenAt!) < 30.0 {
                waitingAfterInterim = true
                previous = nil
                return nil
            }
        } else {
            waitingAfterInterim = false
        }
        if previous == text {
            emittedCount = max(1, assistantCount)
            lastEmitted = text
            previous = nil
            return text
        }
        previous = text
        return nil
    }
}

@MainActor
struct DotSurface {
    let stream: AXUIElement
    let anchor: AXUIElement

    static func attr(_ node: AXUIElement, _ key: String) -> CFTypeRef? {
        var value: CFTypeRef?
        guard AXUIElementCopyAttributeValue(node, key as CFString, &value) == .success else { return nil }
        return value
    }
    static func str(_ node: AXUIElement, _ key: String) -> String {
        attr(node,key) as? String ?? ""
    }
    static func kids(_ node: AXUIElement) -> [AXUIElement] {
        attr(node,"AXChildren") as? [AXUIElement] ?? []
    }
    static func role(_ node: AXUIElement) -> String { str(node,"AXRole") }
    // Only inspect button labels. Never descend into editable fields.
    static func busy(_ node: AXUIElement, depth: Int = 0) -> Bool {
        guard depth < 18 else { return true }
        switch role(node) {
        case "AXTextArea", "AXTextField", "AXStaticText": return false
        case "AXButton":
            return ["停止", "停止生成", "Stop", "Stop generating"].contains(str(node, "AXDescription"))
        case "": return true
        default: return kids(node).contains { busy($0, depth: depth + 1) }
        }
    }
    static func region(_ editor: AXUIElement, checkIdle: Bool = true) -> AXUIElement? {
        var node = editor
        for _ in 0..<14 {
            guard let parent = attr(node,"AXParent"), CFGetTypeID(parent) == AXUIElementGetTypeID() else { return nil }
            node = parent as! AXUIElement
            if str(node,"AXSubrole") == "AXLandmarkRegion" {
                let sections = kids(node)
                guard sections.count == 3, !checkIdle || !busy(sections[2]) else { return nil }
                var body = sections[0]
                for _ in 0..<2 {
                    let children = kids(body)
                    guard children.count == 1 else { return nil }
                    body = children[0]
                }
                return body
            }
        }
        return nil
    }
    static func heading(_ node: AXUIElement) -> String {
        guard role(node) == "AXHeading", let child = kids(node).first else { return "" }
        return str(child,"AXValue")
    }
    // Search only navigation labels or editor roles. Never read a draft or a message body.
    static func sidebarButton(_ window: AXUIElement) -> AXUIElement? {
        locate(window, navigation: true)
    }

    static func composer(_ window: AXUIElement) -> AXUIElement? {
        locate(window, navigation: false)
    }

    private static func locate(_ root: AXUIElement, navigation: Bool) -> AXUIElement? {
        var found = [AXUIElement]()
        var budget = 2400
        func visit(_ node: AXUIElement, _ depth: Int, _ inNav: Bool) {
            guard budget > 0, depth < 44, found.count < 2 else { return }
            budget -= 1
            let kind = role(node)
            if kind == "AXTextArea" {
                if !navigation && dotList(node) != nil { found.append(node) }
                return
            }
            if kind == "AXStaticText" || kind == "AXTextField" { return }
            if kind == "AXButton" {
                if navigation && inNav && ["AXTitle","AXDescription"].contains(where: {
                    str(node, $0).lowercased() == "dot"
                }) { found.append(node) }
                return
            }
            let sub = str(node, "AXSubrole")
            if sub == "AXDocumentArticle" || sub == "AXLandmarkRegion" || has(node, "message-list") { return }
            if navigation && sub == "AXLandmarkMain" { return }
            if !navigation && sub == "AXLandmarkNavigation" { return }
            for child in kids(node) { visit(child, depth + 1, inNav || sub == "AXLandmarkNavigation") }
        }
        visit(root, 0, false)
        return budget > 0 && found.count == 1 ? found[0] : nil
    }

    static func has(_ node: AXUIElement, _ name: String) -> Bool {
        (attr(node, "AXDOMClassList") as? [String])?.contains(name) == true
    }

    // Native Dot puts the transcript and the composer in sibling subtrees.
    static func dotList(_ editor: AXUIElement) -> (AXUIElement, AXUIElement)? {
        var child = editor
        for _ in 0..<14 {
            guard let p = attr(child, "AXParent"), CFGetTypeID(p) == AXUIElementGetTypeID() else { return nil }
            let parent = p as! AXUIElement
            if str(parent, "AXSubrole") == "AXLandmarkMain" {
                let sections = kids(parent)
                guard sections.count == 2, CFEqual(child, sections[1]),
                      has(child, "conversation-footer"), has(sections[0], "messaging-root") else { return nil }
                var list = sections[0]
                for name in ["thread-pane", "conversation-viewport", "messages-scroll", "message-list"] {
                    let next = kids(list).filter { has($0, name) }
                    guard next.count == 1 else { return nil }
                    list = next[0]
                }
                return (list, child)
            }
            child = parent
        }
        return nil
    }

    static func isRow(_ node: AXUIElement) -> Bool {
        str(node, "AXSubrole") == "AXDocumentArticle" && has(node, "message-row")
    }

    static func dotBody(_ node: AXUIElement, user: Bool) throws -> AXUIElement {
        let wrap = kids(node)
        guard isRow(node), has(node, "self") == user, wrap.count == 1,
              has(wrap[0], "message-bubble-wrap") else { throw Failure.ambiguous }
        let pair = kids(wrap[0])
        let stack: AXUIElement
        var headingNode: AXUIElement?
        if pair.count == 2, has(pair[1], "message-content-stack") {
            headingNode = pair[0]
            stack = pair[1]
        } else if pair.count == 1, has(pair[0], "message-content-stack") {
            stack = pair[0]
        } else {
            throw Failure.ambiguous
        }
        var body = stack
        for name in ["message-content", "message-body"] {
            let children = kids(body)
            guard children.count == 1, has(children[0], name) else { throw Failure.ambiguous }
            body = children[0]
        }
        if headingNode == nil {
            let bodyChildren = kids(body)
            guard bodyChildren.count >= 2, role(bodyChildren[0]) == "AXHeading",
                  bodyChildren.contains(where: { has($0, "message-surface") }) else { throw Failure.ambiguous }
            headingNode = bodyChildren[0]
        }
        let sender = heading(headingNode!)
        guard !sender.isEmpty else { throw Failure.rendering }
        if user {
            guard ["你", "You"].contains(sender) else { throw Failure.sender }
        } else {
            guard !["你", "You"].contains(sender) else { throw Failure.sender }
        }
        return body
    }

    static func dotPair(_ rows: [AXUIElement]) throws -> (String,String)? {
        guard let turn = try dotTurn(rows) else { return nil }
        return (turn.0, turn.1)
    }

    static func dotTurn(_ rows: [AXUIElement]) throws -> (String, String, Int)? {
        guard rows.count <= 5 else { throw Failure.ambiguous }
        guard rows.count >= 2 else { return nil }
        let question = kids(try dotBody(rows[0], user: true))
        var lastAnswer: [AXUIElement] = []
        for idx in 1..<rows.count {
            lastAnswer = kids(try dotBody(rows[idx], user: false))
        }
        guard lastAnswer.count >= 2 else { return nil }
        let qSurface = question.first { has($0, "message-surface") }
        let aSurface = lastAnswer.first { has($0, "message-surface") }
        let inlineActions = lastAnswer.first { has($0, "message-inline-actions") }
        guard let qSurface, let aSurface, let inlineActions,
              kids(inlineActions).contains(where: {
                  role($0) == "AXButton" && ["回复","Reply"].contains(str($0, "AXDescription"))
              }), let q = plain(qSurface), let a = plain(aSurface) else { throw Failure.ambiguous }
        return (q.trimmingCharacters(in: .whitespacesAndNewlines), a, rows.count - 1)
    }

    func readDot(_ editor: AXUIElement) throws -> (String,String)? {
        guard let turn = try readDotWithCount(editor) else { return nil }
        return (turn.0, turn.1)
    }

    func readDotWithCount(_ editor: AXUIElement) throws -> (String, String, Int)? {
        guard let (list, footer) = Self.dotList(editor), CFEqual(list, stream) else { throw Failure.moved }
        let all = Self.kids(list)
        guard let i = all.lastIndex(where: { CFEqual($0, anchor) }) else { throw Failure.anchorLost }
        if Self.busy(footer) { return nil }
        var rows = [AXUIElement]()
        var rendering = false
        for node in all[(i+1)...] {
            let kind = Self.str(node, "AXSubrole")
            if kind == "AXTimeGroup" { continue }
            if kind == "AXApplicationStatus" && Self.kids(node).isEmpty { continue }
            guard Self.isRow(node) else {
                rendering = true
                continue
            }
            rows.append(node)
            guard rows.count <= 5 else { throw Failure.extra }
            if rows.count == 1 {
                guard Self.has(node, "self") else { throw Failure.ambiguous }
            } else {
                guard !Self.has(node, "self") else { throw Failure.extra }
            }
        }
        if rendering { throw Failure.rendering }
        do {
            return try Self.dotTurn(rows)
        } catch Failure.ambiguous {
            // A streaming bubble can acquire its heading and actions in separate AX updates.
            throw Failure.rendering
        }
    }

    enum CaptureFailure: String, Error {
        case layout = "无法从输入框定位消息列表"
        case pending = "输入区仍在生成或状态不明确"
        case missing = "未找到上一轮标题，请使用已有回复的聊天"
        case role = "无法确认上一轮助手身份"
    }
    static func capture(_ editor: AXUIElement) throws -> Self {
        if let (list, footer) = dotList(editor) {
            guard !busy(footer) else { throw CaptureFailure.pending }
            guard let row = kids(list).last(where: isRow) else { throw CaptureFailure.missing }
            guard !has(row, "self") else { throw CaptureFailure.role }
            return Self(stream: list, anchor: row)
        }
        guard let stream = region(editor, checkIdle: false) else { throw CaptureFailure.layout }
        guard let current = region(editor), CFEqual(current, stream) else { throw CaptureFailure.pending }
        guard let anchor = kids(stream).last(where: { role($0) == "AXHeading" }) else {
            throw CaptureFailure.missing
        }
        guard ["ChatGPT 说：","ChatGPT said:"].contains(heading(anchor)) else {
            throw CaptureFailure.role
        }
        return Self(stream: stream, anchor: anchor)
    }

    /// Read the latest completed assistant (`dot`) message row for proactive reminder watching.
    static func latestAssistantRow(_ editor: AXUIElement) -> (AXUIElement, String)? {
        guard let (list, footer) = dotList(editor), !busy(footer) else { return nil }
        let all = kids(list)
        guard let row = all.last(where: isRow), !has(row, "self") else { return nil }
        guard let body = try? dotBody(row, user: false) else { return nil }
        let parts = kids(body)
        guard let surface = parts.first(where: { has($0, "message-surface") }),
              let actions = parts.first(where: { has($0, "message-inline-actions") }),
              kids(actions).contains(where: {
                  role($0) == "AXButton" && ["回复", "Reply"].contains(str($0, "AXDescription"))
              }),
              let text = plain(surface)?.trimmingCharacters(in: .whitespacesAndNewlines),
              !text.isEmpty else { return nil }
        return (row, text)
    }

    static func plain(_ node: AXUIElement, depth: Int = 0) -> String? {
        guard depth < 20 else { return "" }
        let kind = role(node)
        if kind == "AXStaticText" { return attr(node, "AXValue") as? String ?? "" }
        // Skip bullet markers, source-citation links/buttons, images, and dividers so voice playback stays clean.
        if ["AXListMarker", "AXLink", "AXButton", "AXPopUpButton", "AXMenuButton",
            "AXImage", "AXSplitter", "AXCheckBox", "AXDisclosureTriangle",
            "AXProgressIndicator"].contains(kind) { return "" }
        let parts = kids(node)
        if parts.isEmpty { return "" }
        var pieces: [String] = []
        for part in parts.prefix(256) {
            if let value = plain(part, depth: depth + 1), !value.isEmpty {
                pieces.append(value)
            }
        }
        let sep = ["AXList", "AXTable", "AXRow"].contains(kind) ? "\n" : ""
        return pieces.joined(separator: sep)
    }
    enum Failure: String, Error {
        case moved = "对话区域已变化"
        case anchorLost = "上一轮消息定位已失效"
        case ambiguous = "消息结构或身份无法核对"
        case rendering = "消息或操作栏尚未稳定"
        case sender = "消息发送者不符"
        case extra = "出现额外消息"
        case focus = "原输入框失焦"
        case mismatch = "提问与本轮提交不符"
        case unsupported = "回复为空、超长或包含不支持的字符"
    }
    func read(_ editor: AXUIElement) throws -> (String,String)? {
        guard let turn = try readWithCount(editor) else { return nil }
        return (turn.0, turn.1)
    }

    func readWithCount(_ editor: AXUIElement) throws -> (String, String, Int)? {
        if Self.has(stream, "message-list") { return try readDotWithCount(editor) }
        guard let current = Self.region(editor, checkIdle: false), CFEqual(current,stream) else { throw Failure.moved }
        let rows = Self.kids(stream)
        guard let base = rows.lastIndex(where: { CFEqual($0,anchor) }) else { throw Failure.moved }
        let headings = rows.indices.filter { $0 > base && Self.role(rows[$0]) == "AXHeading" }
        guard headings.count <= 2 else { throw Failure.ambiguous }
        guard headings.count == 2 else { return nil }
        let u = headings[0], a = headings[1]
        guard ["你说：","You said:"].contains(Self.heading(rows[u])),
              ["ChatGPT 说：","ChatGPT said:"].contains(Self.heading(rows[a])) else { throw Failure.ambiguous }
        let bubbles = rows[(u+1)..<a].filter {
            (Self.attr($0,"AXDOMClassList") as? [String])?.contains("bg-user-message") == true
        }
        guard bubbles.count == 1, let user = Self.plain(bubbles[0]) else { return nil }
        let rest = rows[(a+1)...]
        guard let copy = rest.firstIndex(where: {
            Self.role($0) == "AXButton" && ["复制","Copy"].contains(Self.str($0,"AXDescription"))
        }), rows[(copy+1)...].prefix(3).contains(where: { Self.role($0) == "AXCheckBox" }) else { return nil }
        guard Self.region(editor).map({ CFEqual($0, stream) }) == true else { return nil }
        let body = rows[(a+1)..<copy]
        guard (1...12).contains(body.count) else { throw Failure.ambiguous }
        let lines = body.compactMap { Self.plain($0) }
        guard lines.count == body.count else { throw Failure.ambiguous }
        return (user.trimmingCharacters(in:.whitespacesAndNewlines), lines.joined(separator:"\n"), 1)
    }
}

/// Read-only Accessibility extractor for Muse (com.meta.endo) WKWebView chat replies.
enum MuseSurface {
    private static func attr(_ node: AXUIElement, _ key: String) -> AnyObject? {
        var value: AnyObject?
        return AXUIElementCopyAttributeValue(node, key as CFString, &value) == .success ? value : nil
    }
    private static func str(_ node: AXUIElement, _ key: String) -> String { attr(node, key) as? String ?? "" }
    private static func kids(_ node: AXUIElement) -> [AXUIElement] { attr(node, "AXChildren") as? [AXUIElement] ?? [] }
    private static func role(_ node: AXUIElement) -> String { str(node, "AXRole") }

    static func chatLog(in window: AXUIElement) -> AXUIElement? {
        var budget = 3000
        func visit(_ node: AXUIElement, _ depth: Int) -> AXUIElement? {
            guard budget > 0, depth < 32 else { return nil }
            budget -= 1
            if str(node, "AXSubrole") == "AXApplicationLog" { return node }
            let kind = role(node)
            if kind == "AXStaticText" || kind == "AXButton" || kind == "AXTextField" { return nil }
            if str(node, "AXSubrole") == "AXLandmarkNavigation" { return nil }
            for child in kids(node) {
                if let found = visit(child, depth + 1) { return found }
            }
            return nil
        }
        return visit(window, 0)
    }

    private static func isAssistantRow(_ node: AXUIElement) -> Bool {
        guard role(node) == "AXGroup", str(node, "AXSubrole") != "AXEmptyGroup" else { return false }
        var hasReaction = false
        var budget = 1200
        func scan(_ el: AXUIElement, _ depth: Int) {
            guard budget > 0, depth < 12, !hasReaction else { return }
            budget -= 1
            if role(el) == "AXPopUpButton" {
                let title = str(el, "AXTitle")
                let desc = str(el, "AXDescription")
                if ["留下心情", "React"].contains(title) || ["留下心情", "React"].contains(desc) {
                    hasReaction = true
                    return
                }
            }
            // Action bar sits at the end of the row; reverse scan hits it immediately even on long replies.
            for child in kids(el).reversed() { scan(child, depth + 1) }
        }
        scan(node, 0)
        return hasReaction
    }

    private static func extractText(from row: AXUIElement) -> String {
        var parts: [String] = []
        var budget = 2000
        func collect(_ el: AXUIElement, _ depth: Int) {
            guard budget > 0, depth < 14 else { return }
            budget -= 1
            let kind = role(el)
            if kind == "AXButton" || kind == "AXPopUpButton" || kind == "AXMenuButton" { return }
            if kind == "AXStaticText" {
                let text = str(el, "AXValue").trimmingCharacters(in: .whitespacesAndNewlines)
                if !text.isEmpty { parts.append(text) }
                return
            }
            for child in kids(el) { collect(child, depth + 1) }
        }
        collect(row, 0)
        return parts.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
    }

    static func assistantRows(in window: AXUIElement) -> [(AXUIElement, String)] {
        guard let log = chatLog(in: window) else { return [] }
        var rows: [(AXUIElement, String)] = []
        for child in kids(log) where isAssistantRow(child) {
            let text = extractText(from: child)
            if !text.isEmpty { rows.append((child, text)) }
        }
        return rows
    }

    static func latestAssistantRow(in window: AXUIElement) -> (AXUIElement, String)? {
        guard let log = chatLog(in: window) else { return nil }
        for child in kids(log).reversed() where isAssistantRow(child) {
            let text = extractText(from: child)
            if !text.isEmpty { return (child, text) }
        }
        return nil
    }

    static func newAssistantRows(in window: AXUIElement, after anchor: AXUIElement?) -> [(AXUIElement, String)] {
        guard let log = chatLog(in: window) else { return [] }
        let allChildren = kids(log)
        let tail: ArraySlice<AXUIElement>
        if let anchor {
            if let idx = allChildren.lastIndex(where: { CFEqual($0, anchor) }) {
                tail = allChildren.dropFirst(idx + 1)
            } else {
                // Anchor scrolled out of virtualized DOM: only inspect from the end for the latest assistant row.
                for child in allChildren.reversed() where isAssistantRow(child) {
                    let text = extractText(from: child)
                    if !text.isEmpty { return [(child, text)] }
                }
                return []
            }
        } else {
            tail = allChildren.suffix(6)
        }
        var rows: [(AXUIElement, String)] = []
        for child in tail where isAssistantRow(child) {
            let text = extractText(from: child)
            if !text.isEmpty { rows.append((child, text)) }
        }
        return rows
    }
}
