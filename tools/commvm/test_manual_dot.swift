import Foundation
import ApplicationServices

@main
struct ManualDotTests {
    @MainActor static func main() {
        var budget = DotRenderBudget()
        for reason: DotSurface.Failure in [.sender, .extra, .focus, .mismatch, .anchorLost, .ambiguous, .moved, .unsupported] {
            precondition(!budget.retry(reason))
        }
        for _ in 0..<10 { precondition(budget.retry(.rendering)) }
        precondition(!budget.retry(.rendering))
        let unrelated = AXUIElementCreateSystemWide()
        do {
            let empty = try DotSurface.dotPair([])
            let pending = try DotSurface.dotPair([unrelated])
            precondition(empty == nil && pending == nil)
        } catch { preconditionFailure("An incomplete pair must wait") }
        for rows in [[unrelated, unrelated], [unrelated, unrelated, unrelated]] {
            do {
                _ = try DotSurface.dotPair(rows)
                preconditionFailure("Ambiguous Dot rows must be rejected")
            } catch DotSurface.Failure.ambiguous {
            } catch { preconditionFailure("Unexpected reader error") }
        }
        var dot = DotFinalGate("1+1=？")
        precondition(dot.observe(user: "1+1=?", answer: "等于二。", complete: true) == nil)
        precondition(dot.observe(user: "1+1=？", answer: "等于二。", complete: true) == nil)
        precondition(dot.observe(user: "1+1=？", answer: "等于二。", complete: true) == "等于二。")
        var gate = DotFinalGate(" 提问 ")
        precondition(gate.observe(user: "提问", answer: "一", complete: true) == nil)
        precondition(gate.observe(user: "提问", answer: "二", complete: true) == nil)
        precondition(gate.observe(user: "提问", answer: "二", complete: false) == nil)
        precondition(gate.observe(user: "提问", answer: "二", complete: true) == nil)
        precondition(gate.observe(user: "其他", answer: "二", complete: true) == nil)
        precondition(gate.observe(user: "提问", answer: "二", complete: true) == nil)
        precondition(gate.observe(user: "提问", answer: "二", complete: true) == "二")
        for _ in 0..<2 {
            precondition(gate.observe(user: "提问", answer: String(repeating: "字", count: 1001), complete: true) == nil)
        }
        // Interim ack bubble must wait for the real second bubble, then cleanly fit maxChars.
        let t0 = Date(timeIntervalSince1970: 1_798_000_100)
        var multi = DotFinalGate("今天有什么热点新闻?")
        let interim = "稍等，我看看今天有哪些值得关注的新闻。"
        precondition(DotFinalGate.isInterim(interim))
        precondition(!DotFinalGate.isInterim("等于二。"))
        precondition(multi.observe(user: "今天有什么热点新闻?", answer: interim, complete: true, assistantCount: 1, maxChars: 100, now: t0) == nil)
        precondition(multi.waitingAfterInterim)
        precondition(multi.observe(user: "今天有什么热点新闻?", answer: interim, complete: true, assistantCount: 1, maxChars: 100, now: t0.addingTimeInterval(2)) == nil)
        let news = "12 月 17 日热点速览：\n中美在 G20 期间会晤。中方通报称双方达成重要共识。\n充电宝乘机规则拟收紧。民航局拟要求符合新国标。\n隔夜美股和油价上涨。标普 500 涨 1.17%，纳斯达克涨 1.48%，布伦特原油期货涨 3.62%。"
        precondition(multi.observe(user: "今天有什么热点新闻?", answer: news, complete: true, assistantCount: 2, maxChars: 100, now: t0.addingTimeInterval(5)) == nil)
        let spoken = multi.observe(user: "今天有什么热点新闻?", answer: news, complete: true, assistantCount: 2, maxChars: 100, now: t0.addingTimeInterval(6))
        precondition(spoken != nil && spoken!.unicodeScalars.count <= 100 && spoken!.hasSuffix("。"))
        precondition(!multi.waitingAfterInterim)
        // Interim timeout fallback after 30s if no second bubble ever arrives.
        var fallback = DotFinalGate("查一下")
        precondition(fallback.observe(user: "查一下", answer: "请稍等，我去查一下。", complete: true, assistantCount: 1, maxChars: 100, now: t0) == nil)
        precondition(fallback.observe(user: "查一下", answer: "请稍等，我去查一下。", complete: true, assistantCount: 1, maxChars: 100, now: t0.addingTimeInterval(31)) == nil)
        precondition(fallback.observe(user: "查一下", answer: "请稍等，我去查一下。", complete: true, assistantCount: 1, maxChars: 100, now: t0.addingTimeInterval(32)) == "请稍等，我去查一下。")
        let nonce = "0123456789abcdef0123456789abcdef"
        let group = "A、测试"
        let base = Date(timeIntervalSince1970: 1_798_000_002)
        let wire = nonce + ":" + Data(group.utf8).base64EncodedString()
        precondition(ManualDotTicket.offered(wire, awaiting: nil, group: group, at: base) == nil)
        precondition(ManualDotTicket.offered(wire, awaiting: nonce, group: "B", at: base) == nil)
        precondition(ManualDotTicket.offered(wire, awaiting: "1"+nonce, group: group, at: base) == nil)
        let ticket = ManualDotTicket.offered(wire, awaiting: nonce, group: group, at: base)!
        precondition(ticket.shortCode == "01234567" && ticket.group == group)
        let nextNonce = "543210fedcba9876543210fedcba9876"
        let nextWire = nextNonce + ":" + Data(group.utf8).base64EncodedString()
        let next = ManualDotTicket.offered(nextWire, awaiting: nextNonce, group: group, at: base)!
        let prior = ticket.approvalKey(for: "先前的答复")
        precondition(prior != nil && prior != next.approvalKey(for: "先前的答复"))
        precondition(prior != ticket.approvalKey(for: "编辑后"))
        precondition(next.approvalKey(for: "") == nil)
        precondition(ticket.command("处理中", confirmed: false, at: base) == nil)
        precondition(ticket.command("过期回复", confirmed: true, at: base.addingTimeInterval(90)) == nil)
        precondition(ticket.command("长"+String(repeating: "字", count: 1000), confirmed: true, at: base) == nil)
        precondition(ticket.command(String(repeating: "字", count: 500), confirmed: true, at: base) != nil)
        precondition(ticket.command(String(repeating: "字", count: 1000), confirmed: true, at: base) != nil)
        precondition(ticket.command("不可见\u{200B}", confirmed: true, at: base) == nil)
        let expected = Data("这是完整的回复。\n第二句话也保留。".utf8).base64EncodedString()
        precondition(ticket.command("这是完整的回复。\n第二句话也保留。", confirmed: true, at: base)
                     == "DOT_SEND:\(nonce):final:\(expected)\n")
        precondition(ManualDotText.selected("仅试听也可以") != nil)
        testPinnedEditor()
        testPublicPromptProjection()
        testPickerPhases()
        testInterimGate()
        print("PASS: manual reply, exact range, two-step picker, and strict prompt/attachment negatives")
    }

    private static func testPinnedEditor() {
        typealias Snapshot = ManualDotEditorSnapshot
        typealias Geometry = Snapshot.Geometry
        typealias Anchor = ManualDotInsertionAnchor
        func metadata(_ text: String, at: Int? = nil, selection: Int = 0) -> Geometry {
            .init(characters: text.utf16.count,
                  caret: NSRange(location: at ?? text.utf16.count, length: selection))
        }
        func read(_ text: String, at: Int? = nil, selection: Int = 0, same: Bool = true) -> Snapshot? {
            let state = metadata(text, at: at, selection: selection)
            return Snapshot.proven(text, before: state, after: state, sameEditor: same)
        }

        let empty = read("")!
        let emptyGeometry = metadata("")
        precondition(empty.equals("", caretAt: 0))
        precondition(Snapshot.proven(nil, before: emptyGeometry, after: emptyGeometry, sameEditor: true)?
            .equals("", caretAt: 0) == true)  // Empty but no zero-length range implementation.
        precondition(Snapshot.proven(nil, before: emptyGeometry, after: emptyGeometry, sameEditor: false) == nil)
        precondition(Snapshot.proven("非空", before: emptyGeometry, after: emptyGeometry, sameEditor: true) == nil)
        precondition(Snapshot.proven(nil, before: emptyGeometry, after: metadata("非空"), sameEditor: true) == nil)
        let invalidEmptyCaret = metadata("", at: 0, selection: 1)
        precondition(Snapshot.proven(nil, before: invalidEmptyCaret, after: invalidEmptyCaret, sameEditor: true) == nil)
        let first = "合成🙂测试，完毕"
        let cleanAnchor = Anchor(empty, acceptedDraft: "")!
        precondition(cleanAnchor.inserted(in: first, caret: metadata(first).caret) ==
                     NSRange(location: 0, length: first.utf16.count))
        precondition(cleanAnchor.inserted(in: first, caret: metadata(first, at: 2).caret) == nil)
        precondition(cleanAnchor.inserted(in: "", caret: empty.caret) == nil)
        precondition(read(first, same: false) == nil)                 // Field rerendered.
        precondition(read("😀", at: 1) == nil)                        // Half a UTF-16 surrogate pair.
        precondition(read("旧草稿", at: 1, selection: 1)
            .flatMap { Anchor($0, acceptedDraft: "旧草稿") } == nil)   // Selection is not a caret.
        precondition(read("之前的未提交问题").flatMap { Anchor($0, acceptedDraft: "") } == nil)
        precondition(Anchor(empty, acceptedDraft: "旧内容") != nil)     // Explicit empty reset is safe.
        precondition(Snapshot.proven(nil, before: metadata(first), after: metadata(first), sameEditor: true) == nil)
        precondition(Snapshot.proven(first, before: metadata(first), after: metadata(first, at: 1), sameEditor: true) == nil)
        precondition(Snapshot.proven(first, before: metadata(first), after: metadata(first+"字"), sameEditor: true) == nil)
        precondition(Snapshot.proven(first, before: metadata("短"), after: metadata("短"), sameEditor: true) == nil)
        precondition(Snapshot.proven("", before: metadata("", at: -1), after: metadata("", at: -1), sameEditor: true) == nil)

        let old = "前缀🙂后缀"
        let offset = "前缀🙂".utf16.count
        let anchor = Anchor(read(old, at: offset)!, acceptedDraft: old)!
        let new = "前缀🙂摘录后缀"
        precondition(anchor.inserted(in: new, caret: metadata(new, at: offset + 2).caret) ==
                     NSRange(location: offset, length: 2))
        precondition(anchor.inserted(in: "旧缀🙂摘录后缀", caret: metadata(new, at: offset + 2).caret) == nil)
        precondition(anchor.inserted(in: "前缀🙂摘录后改", caret: metadata(new, at: offset + 2).caret) == nil)
        precondition(anchor.inserted(in: new, caret: metadata(new, at: offset + 2, selection: 1).caret) == nil)
        precondition(anchor.inserted(in: "完整替换了旧草稿，完毕", caret: metadata("完整替换了旧草稿，完毕").caret) == nil)
        // Swift strings compare canonically. The accessibility offsets must not.
        precondition(!Snapshot.sameText("é", "e\u{0301}"))
        precondition(Anchor(read("e\u{0301}")!, acceptedDraft: "é") == nil)
    }

    private static func testPublicPromptProjection() {
        typealias Snapshot = ManualDotEditorSnapshot
        typealias Projection = ManualDotPromptProjection
        let observed = Projection.observed
        let size = observed.utf16.count
        let origin = Snapshot.Geometry(characters: size, caret: NSRange(location: 0, length: 0))
        let selected = Snapshot.Geometry(characters: size, caret: NSRange(location: 0, length: 1))
        let moved = Snapshot.Geometry(characters: size, caret: NSRange(location: 1, length: 0))
        let emptyIndices = Array(repeating: 0, count: size)
        func variant(_ value: String = Projection.observed, direct: String? = Projection.observed,
                     attributed: String? = Projection.observed, indices: [Int]? = nil,
                     full: Double? = 0, end: Double? = 0, attachmentClear: Bool = true,
                     before: Snapshot.Geometry? = nil, after: Snapshot.Geometry? = nil,
                     sameEditor: Bool = true) -> Snapshot? {
            Projection.prove(ranged: value, direct: direct, attributed: attributed,
                             indexLengths: indices ?? emptyIndices, wholeWidth: full, trailingWidth: end,
                             attachmentsClear: attachmentClear, before: before ?? origin,
                             after: after ?? origin, sameEditor: sameEditor)
        }
        let empty = variant()
        precondition(empty?.projectedPrompt == true && empty?.equals("", caretAt: 0) == true)
        // Actual typed characters of the identical spelling and newline must not
        // pass even if the caret is at the start and another AX signal reports zero.
        precondition(variant(indices: [1, 1, 1, 1, 0], full: 0) == nil)
        precondition(variant(full: 20) == nil)
        precondition(variant(end: 2) == nil)
        precondition(variant(indices: []) == nil && variant(indices: [0, 0, 0, 0]) == nil)
        precondition(variant(full: nil) == nil && variant(end: nil) == nil)
        precondition(variant(full: .nan) == nil && variant(full: -1) == nil)
        precondition(variant(direct: nil) == nil && variant(attributed: nil) == nil)
        precondition(variant(direct: "发送消息") == nil)
        precondition(variant(attributed: "另有正文") == nil)
        for draft in ["发送消息", "发送消息\n\n", "发送消息\u{200B}", "\n\n", " \n", "\u{FFFC}", "输入消息\n"] {
            let shape = Snapshot.Geometry(characters: draft.utf16.count, caret: origin.caret)
            precondition(variant(draft, direct: draft, attributed: draft,
                                 indices: Array(repeating: 0, count: draft.utf16.count),
                                 before: shape, after: shape) == nil)
        }
        precondition(variant(attachmentClear: false) == nil)
        precondition(variant(before: selected, after: selected) == nil)
        precondition(variant(after: moved) == nil && variant(sameEditor: false) == nil)
    }

    private static func testPickerPhases() {
        var picker = ManualDotPickerGate()
        precondition(!picker.requestStart() && !picker.lock(false))
        precondition(picker.lock(true) && picker.stage == .locked)
        precondition(!picker.lock(true) && picker.stage == .locked)  // Repeat click doesn't start.
        precondition(picker.requestStart() && picker.stage == .starting)
        precondition(!picker.requestStart() && !picker.lock(true))
        picker.retry()  // E.g. focus moved between selecting and pressing Start.
        precondition(!picker.requestStart() && picker.stage == .choosing)
        precondition(picker.lock(true) && picker.requestStart())
        picker.finish()
        precondition(!picker.requestStart() && !picker.lock(true))
        var cancelled = ManualDotPickerGate()
        precondition(cancelled.lock(true))
        cancelled.finish()
        precondition(cancelled.stage == .finished && !cancelled.requestStart())
    }

    private static func testInterimGate() {
        precondition(DotFinalGate.isInterim("稍等，我看看今天有哪些值得关注的新闻。"))
        precondition(DotFinalGate.isInterim("我先按你之前问过的广州来查。"))
        precondition(DotFinalGate.isInterim("好，我再试一次。"))
        precondition(DotFinalGate.isInterim("好的，马上帮你查一下。"))
        precondition(!DotFinalGate.isInterim("今天广州阴，约十四度，傍晚可能有阵雨。"))
        precondition(!DotFinalGate.isInterim("好的，已经记下了。"))

        var gate = DotFinalGate("给我播放一下今天的天气吧。")
        let t0 = Date(timeIntervalSince1970: 1_700_000_000)
        // First bubble is an interim ack: must keep waiting and NOT emit.
        precondition(gate.observe(user: "给我播放一下今天的天气吧。", answer: "我先按你之前问过的广州来查。",
                                  complete: true, assistantCount: 1, maxChars: 300, now: t0) == nil)
        precondition(gate.waitingAfterInterim)
        precondition(gate.observe(user: "给我播放一下今天的天气吧。", answer: "我先按你之前问过的广州来查。",
                                  complete: true, assistantCount: 1, maxChars: 300, now: t0.addingTimeInterval(1)) == nil)
        // Second bubble arrives with actual weather answer: emit once stable.
        let weather = "十二月十七日天气。加州库卡蒙格牧场今天晴，早晨约八度，午后约二十四度。广州现在阴，约十四度。"
        precondition(gate.observe(user: "给我播放一下今天的天气吧。", answer: weather,
                                  complete: true, assistantCount: 2, maxChars: 300, now: t0.addingTimeInterval(3)) == nil)
        precondition(!gate.waitingAfterInterim)
        precondition(gate.observe(user: "给我播放一下今天的天气吧。", answer: weather,
                                  complete: true, assistantCount: 2, maxChars: 300, now: t0.addingTimeInterval(4)) == weather)
        // Follow-up bubble even after an emitted first bubble: emit once stable when assistantCount increases.
        var multi = DotFinalGate("你看看能连吗?")
        let b1 = "收到，开始执行。"
        let b2 = "刚试了，Mac mini 在我这边仍显示离线，可以在设备里点重试连接。"
        precondition(multi.observe(user: "你看看能连吗?", answer: b1, complete: true, assistantCount: 1, maxChars: 300, now: t0) == nil)
        precondition(multi.observe(user: "你看看能连吗?", answer: b1, complete: true, assistantCount: 1, maxChars: 300, now: t0.addingTimeInterval(1)) == b1)
        precondition(multi.emittedAny)
        // Same bubble must not emit again.
        precondition(multi.observe(user: "你看看能连吗?", answer: b1, complete: true, assistantCount: 1, maxChars: 300, now: t0.addingTimeInterval(2)) == nil)
        // New second bubble arrives: stabilizes and emits!
        precondition(multi.observe(user: "你看看能连吗?", answer: b2, complete: true, assistantCount: 2, maxChars: 300, now: t0.addingTimeInterval(4)) == nil)
        precondition(multi.observe(user: "你看看能连吗?", answer: b2, complete: true, assistantCount: 2, maxChars: 300, now: t0.addingTimeInterval(5)) == b2)
    }
}
