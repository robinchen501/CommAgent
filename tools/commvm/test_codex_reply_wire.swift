import AppKit
import Foundation

@main
struct WireTests {
    @MainActor
    static func main() async throws {
        let id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        let link = "codex://threads/\(id)"
        let nonce = "0123456789abcdef0123456789abcdef"
        precondition(CodexReplyWire.localThread(from: link) == id)
        for bad in ["codex://threads/new", link + "?hostId=remote",
                    link + "?hostId=local&threadAccess=shared", link + "#x", link + "/",
                    "codex://other/\(id)", "codex://threads/../\(id)", "https://chatgpt.com/c/\(id)",
                    " \(link)", "codex://threads/\(String(id.prefix(35)))", link + "\n"] {
            precondition(CodexReplyWire.localThread(from: bad) == nil)
        }
        precondition(CodexReplyWire.validNonce(nonce) && !CodexReplyWire.validNonce(nonce + ":"))
        let tag = CodexReplyWire.answerTag(nonce: nonce, at: Date(timeIntervalSince1970: 1_798_000_002),
                                           message: "测试")
        precondition(tag.hasPrefix("codex:\(nonce):1798000002000:"))
        precondition(tag.split(separator: ":").last?.count == 64)

        // Synthetic actions on a private named pasteboard; no NSWorkspace
        // window changes, no keyboard events and no general clipboard access.
        let pb = NSPasteboard.withUniqueName()
        defer { pb.releaseGlobally() }
        func use(_ text: String) -> Bool {
            pb.clearContents()
            return pb.setString(text, forType: .string)
        }
        precondition(use("keep this"))
        let good = await CodexReplyClipboard.current(in: pb, stillInTarget: { true }, copyLink: { use(link) })
        precondition(good == .local(id) && pb.string(forType: .string) == "keep this")
        let hosted = await CodexReplyClipboard.current(in: pb, stillInTarget: { true }, copyLink: {
            use("https://chatgpt.com/c/\(id)")
        })
        precondition(hosted == .notLocal && pb.string(forType: .string) == "keep this")
        let remote = await CodexReplyClipboard.current(in: pb, stillInTarget: { true }, copyLink: {
            use(link+"?hostId=remote")
        })
        precondition(remote == .notLocal && pb.string(forType: .string) == "keep this")

        let newChat = await CodexReplyClipboard.current(in: pb, stillInTarget: { true }, copyLink: {
            use("codex://threads/new")
        })
        precondition(newChat == .newLocal && pb.string(forType: .string) == "keep this")
        let overtaken = await CodexReplyClipboard.current(in: pb, stillInTarget: { true }, copyLink: {
            use(link) && use("next user copy")
        })
        precondition(overtaken == nil && pb.string(forType: .string) == "next user copy")
        pb.clearContents()
        let unreadable = NSPasteboardItem()
        unreadable.setString("test", forType: .fileURL)
        precondition(pb.writeObjects([unreadable]))
        var touched = false
        let file = await CodexReplyClipboard.current(in: pb, stillInTarget: { true }, copyLink: {
            touched = true; return false
        })
        precondition(file == nil && !touched)
        precondition(use(String(repeating: "x", count: 140 * 1024)))
        let oversize = await CodexReplyClipboard.current(in: pb, stillInTarget: { true }, copyLink: {
            touched = true; return false
        })
        precondition(oversize == nil && !touched)
        precondition(use(link))
        let stale = await CodexReplyClipboard.current(in: pb, stillInTarget: { true }, copyLink: { true })
        precondition(stale == nil && pb.string(forType: .string) == link)
        print("PASS: native link, Dot/remote/shared rejection, private pasteboard restore, overwrite and stale guards")
    }
}
