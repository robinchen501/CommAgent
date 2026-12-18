// Compile together with ../CommVMReplyPlan.swift. No App, production files or radio.
import Foundation

@main
struct PlanTests {
    static func main() throws {
        let id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        let secondID = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        let targets: Set<String> = ["codex", "antigravity", "other"]
        let fixture: [String: Any] = ["enabled": true, "live": true, "persistentReplies": true,
            "rate": 180, "limit": 100, "voice": "Tingting", "soften": true,
            "groups": ["codex": "A", "other": "C"], "chat": id]
        func load(_ obj: [String: Any]) throws -> ReplyPlan {
            try ReplyPlan.load(JSONSerialization.data(withJSONObject: obj))
        }
        func reopen(_ plan: ReplyPlan) throws -> ReplyPlan {
            try ReplyPlan.load(JSONEncoder().encode(plan.forSaving(targets: targets)))
        }
        var plan = try load(fixture)
        precondition(plan.armed && plan["codex"].chat == id && plan["codex"].enabled)
        precondition(!plan["antigravity"].enabled && plan["antigravity"].chat.isEmpty)
        for flag in ["persistentReplies", "enabled", "live"] {
            var disabled = fixture
            disabled[flag] = false
            let p = try reopen(load(disabled))
            precondition(!p.armed && !p["codex"].enabled && p["codex"].chat == id)
        }
        var oneShot = fixture
        oneShot["persistentReplies"] = nil
        let legacy = try reopen(load(oneShot))
        precondition(!legacy.armed && !legacy["codex"].enabled)
        precondition(plan["codex"].followActive == nil)
        precondition(plan.dotGroup == nil && !plan.dotReplies)
        var dot = plan
        dot["codex"].dotMode = true
        dot = try reopen(dot)
        precondition(dot.dotGroup == "A" && dot.dotReplies)
        dot.enabled = false
        dot = try reopen(dot)
        precondition(dot.dotGroup == "A" && !dot.dotReplies)
        dot.enabled = true
        dot["codex"].enabled = false
        dot = try reopen(dot)
        precondition(dot.dotGroup == "A" && !dot.dotReplies)
        dot["codex"].enabled = true
        dot["codex"].dotMode = false
        dot = try reopen(dot)
        precondition(dot.dotGroup == nil && dot.armed && dot["codex"].chat == id)
        dot["codex"].dotMode = true
        dot["codex"].chat = ""
        precondition(dot.error == nil)
        dot.groups["codex"] = ""
        precondition(dot.error != nil)
        var follow = plan
        follow["codex"].followActive = true
        follow["codex"].chat = ""
        let follows = try reopen(follow)
        precondition(follows.armed && follows["codex"].followActive == true)
        follow["codex"].followActive = false
        precondition(follow.error != nil)
        follow["codex"].chat = id
        precondition(try! reopen(follow).armed)
        plan["antigravity"].enabled = true
        plan.groups["antigravity"] = "B"
        precondition(plan.error != nil && !plan.armed)
        plan["antigravity"].chat = secondID.uppercased()
        plan["codex"].enabled = false
        let saved = try reopen(plan)
        precondition(saved.armed && saved["antigravity"].enabled && saved["antigravity"].chat == secondID)
        precondition(!saved["codex"].enabled && saved["codex"].chat == id && saved.soften == true)
        let twice = try reopen(saved)
        precondition(saved == twice)
        plan.enabled = false
        let off = try reopen(plan)
        precondition(!off.armed && off["antigravity"].enabled && !off["codex"].enabled)
        plan.groups["antigravity"] = " a "
        precondition(plan.error != nil)
        // Voice-triggered reply mode for Vibe Coding chats vs always-on Dot mode.
        var vibe = try load(fixture)
        vibe["codex"].voiceTriggerOnly = true
        vibe = try reopen(vibe)
        precondition(vibe.matchedVoiceTrigger(for: "codex", in: "帮我重构一下登录模块") == nil)
        precondition(vibe.matchedVoiceTrigger(for: "codex", in: "请给我语音回复一下当前进度") == "语音回复")
        vibe.dotVoiceTriggers = "一休哥, 报一下进度"
        vibe.museVoiceTriggers = "缪斯, 木头"
        vibe["muse"].enabled = true
        vibe["muse"].voiceTriggerOnly = true
        vibe.groups["muse"] = "muse"
        vibe = try reopen(vibe)
        // Scoped custom triggers stay isolated per assistant; defaults remain global.
        precondition(vibe.matchedVoiceTrigger(for: "codex", in: "请给我语音回复一下", isDot: false) == "语音回复")
        precondition(vibe.matchedVoiceTrigger(for: "codex", in: "一休哥帮我查一下", isDot: false) == nil)
        precondition(vibe.matchedVoiceTrigger(for: "codex", in: "一休哥帮我查一下", isDot: true) == "一休哥")
        precondition(vibe.matchedVoiceTrigger(for: "muse", in: "一休哥帮我查一下", isDot: false) == nil)
        precondition(vibe.matchedVoiceTrigger(for: "muse", in: "缪斯帮我查一下", isDot: false) == "缪斯")
        precondition(vibe.matchedVoiceTrigger(for: "codex", in: "缪斯帮我查一下", isDot: true) == nil)
        vibe.generalVoiceTriggers = "汇报进度"
        vibe = try reopen(vibe)
        precondition(vibe.matchedVoiceTrigger(for: "codex", in: "帮我汇报进度", isDot: false) == "汇报进度")
        vibe.useDefaultVoiceTriggers = false
        vibe = try reopen(vibe)
        precondition(vibe.matchedVoiceTrigger(for: "codex", in: "请给我语音回复一下", isDot: true) == nil)
        precondition(vibe.matchedVoiceTrigger(for: "codex", in: "帮我报一下进度", isDot: true) == "报一下进度")
        // Dot mode always replies regardless of voiceTriggerOnly.
        vibe["codex"].dotMode = true
        precondition(vibe.matchedVoiceTrigger(for: "codex", in: "今天天气怎么样") == "")
        // Antigravity followActive does not require a manual UUID.
        var ag = try load(fixture)
        ag["codex"].enabled = false
        ag["antigravity"].enabled = true
        ag["antigravity"].followActive = true
        ag["antigravity"].chat = ""
        ag.groups["antigravity"] = "Antigravity"
        let agSaved = try reopen(ag)
        precondition(ag.error == nil && agSaved.armed)
        print("PASS: old settings, one-shot opt-out, separate bindings, master switch, restart, duplicate group")
    }
}
