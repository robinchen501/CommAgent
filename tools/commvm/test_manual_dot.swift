import Foundation

@main
struct ManualDotTests {
    static func main() {
        let nonce = "0123456789abcdef0123456789abcdef"
        let group = "A、测试"
        let base = Date(timeIntervalSince1970: 1_798_000_002)
        let wire = nonce + ":" + Data(group.utf8).base64EncodedString()
        precondition(ManualDotTicket.offered(wire, awaiting: nil, group: group, at: base) == nil)
        precondition(ManualDotTicket.offered(wire, awaiting: nonce, group: "B", at: base) == nil)
        precondition(ManualDotTicket.offered(wire, awaiting: "1"+nonce, group: group, at: base) == nil)
        let ticket = ManualDotTicket.offered(wire, awaiting: nonce, group: group, at: base)!
        precondition(ticket.shortCode == "01234567" && ticket.group == group)
        precondition(ticket.command("处理中", confirmed: false, at: base) == nil)
        precondition(ticket.command("过期回复", confirmed: true, at: base.addingTimeInterval(90)) == nil)
        precondition(ticket.command("长"+String(repeating: "字", count: 160), confirmed: true, at: base) == nil)
        precondition(ticket.command("不可见\u{200B}", confirmed: true, at: base) == nil)
        let expected = Data("这是完整的回复。\n第二句话也保留。".utf8).base64EncodedString()
        precondition(ticket.command("这是完整的回复。\n第二句话也保留。", confirmed: true, at: base)
                     == "DOT_SEND:\(nonce):final:\(expected)\n")
        precondition(ManualDotText.selected("仅试听也可以") != nil)
        print("PASS: confirmed whole reply, same group, live ticket, no auto clipboard")
    }
}
