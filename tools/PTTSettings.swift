import AppKit
import AVFoundation
import CryptoKit
import ApplicationServices
import Carbon
import CoreAudio
import SwiftUI

struct TypingApp: Codable, Identifiable, Equatable, Hashable {
    var id: String
    var name: String
    var bundleIdentifier: String
    var channelKeyword: String
    var builtIn: Bool = false

    var label: String { name }
    var isCodex: Bool { bundleIdentifier == Self.codex.bundleIdentifier }
    var isMuse: Bool { bundleIdentifier == "com.meta.endo" }
    var replyClientId: String { isMuse ? "muse" : id }
    var usesElectronCompat: Bool { !isCodex }
    var enablesManualAccessibility: Bool { true }

    static let codex = TypingApp(
        id: "codex",
        name: "Codex",
        bundleIdentifier: "com.openai.codex",
        channelKeyword: "codex",
        builtIn: true
    )

    static let antigravity = TypingApp(
        id: "antigravity",
        name: "Antigravity",
        bundleIdentifier: "com.google.antigravity",
        channelKeyword: "antigravity",
        builtIn: true
    )

    static let defaults: [TypingApp] = [.codex, .antigravity]

    private static var storeURL: URL {
        Bundle.main.bundleURL
            .deletingLastPathComponent()
            .appendingPathComponent(".ptt-runtime/targets.json")
    }

    static func loadAll() -> [TypingApp] {
        guard let data = try? Data(contentsOf: storeURL),
              let decoded = try? JSONDecoder().decode([TypingApp].self, from: data),
              !decoded.isEmpty else {
            saveAll(defaults)
            return defaults
        }
        var result = decoded
        for item in defaults where !result.contains(where: { $0.id == item.id }) {
            result.insert(item, at: 0)
        }
        return result
    }

    static func saveAll(_ items: [TypingApp]) {
        let url = storeURL
        let fm = FileManager.default
        try? fm.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        if let data = try? encoder.encode(items) {
            try? data.write(to: url, options: .atomic)
        }
    }

    static func matching(id: String) -> TypingApp? {
        loadAll().first { $0.id == id }
    }

    static func matching(bundleIdentifier: String?) -> TypingApp? {
        guard let bundleIdentifier else { return nil }
        return loadAll().first { $0.bundleIdentifier == bundleIdentifier }
    }

    static func matching(channelName: String?) -> TypingApp? {
        guard let raw = channelName?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else {
            return nil
        }
        let lower = raw.lowercased()
        return loadAll().first { item in
            let kw = item.channelKeyword.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            return !kw.isEmpty && lower.contains(kw)
        }
    }

    static func resolve(selectionID: String, channelName: String?) -> TypingApp? {
        if selectionID == "auto" {
            return matching(channelName: channelName)
        }
        return matching(id: selectionID)
    }

    static func selectionLabel(for selectionID: String, in list: [TypingApp]? = nil) -> String {
        if selectionID == "auto" { return "自动（按当前群名）" }
        let items = list ?? loadAll()
        return items.first(where: { $0.id == selectionID })?.label ?? selectionID
    }
}

@MainActor
struct TypingTarget {
    let app: NSRunningApplication
    let window: AXUIElement
    let field: AXUIElement
    var automaticallySelected = false
    var targetApp: TypingApp?
    var clipboardCompat = false
    var pinnedManualDotEditor = false

    var name: String { targetApp?.label ?? app.localizedName ?? "目标 App" }

    static func enableWebAccessibility(for application: AXUIElement) {
        _ = AXUIElementSetAttributeValue(application, "AXManualAccessibility" as CFString, kCFBooleanTrue)
        _ = AXUIElementSetAttributeValue(application, "AXEnhancedUserInterface" as CFString, kCFBooleanTrue)
    }

    static func enableFrontmostWebAccessibility() {
        guard let app = NSWorkspace.shared.frontmostApplication,
              app.processIdentifier != ProcessInfo.processInfo.processIdentifier else { return }
        let application = AXUIElementCreateApplication(app.processIdentifier)
        AXUIElementSetMessagingTimeout(application, 0.25)
        enableWebAccessibility(for: application)
    }

    static func frontmostFocusDiagnostic() -> String {
        guard let app = NSWorkspace.shared.frontmostApplication else { return "无前台应用" }
        let application = AXUIElementCreateApplication(app.processIdentifier)
        AXUIElementSetMessagingTimeout(application, 0.25)
        let windows = (value(application, kAXWindowsAttribute) as? [AXUIElement]) ?? []
        let focusedWin = element(application, kAXFocusedWindowAttribute) ?? windows.first
        let hasWin = element(application, kAXFocusedWindowAttribute) != nil
        var focusDesc = "nil"
        if let focus = element(application, kAXFocusedUIElementAttribute) {
            let role = value(focus, kAXRoleAttribute) as? String ?? "nil"
            let sub = value(focus, kAXSubroleAttribute) as? String ?? ""
            let hasRange = value(focus, kAXSelectedTextRangeAttribute) != nil
            focusDesc = "\(role)/\(sub)(range=\(hasRange))"
        }
        var found: [String] = []
        if let win = focusedWin {
            var q = [win]
            var i = 0
            while i < q.count && i < 3000 && found.count < 8 {
                let n = q[i]; i += 1
                let role = value(n, kAXRoleAttribute) as? String ?? ""
                let hasRange = value(n, kAXSelectedTextRangeAttribute) != nil
                var settable: DarwinBoolean = false
                let writable = AXUIElementIsAttributeSettable(n, kAXValueAttribute as CFString, &settable) == .success && settable.boolValue
                if [kAXTextAreaRole, kAXTextFieldRole, "AXWebArea", "AXComboBox"].contains(role) || (role == "AXGroup" && (hasRange || writable)) {
                    let f = bounds(of: n).map { "\(Int($0.width))x\(Int($0.height))@y\(Int($0.midY))" } ?? "?"
                    found.append("\(role)(w=\(writable),r=\(hasRange),\(f))")
                }
                if let ch = value(n, kAXChildrenAttribute) as? [AXUIElement] {
                    // Traverse children in reverse so bottom chat composers in long WebViews are found first.
                    q.append(contentsOf: ch.reversed().prefix(max(0, 3000 - q.count)))
                }
            }
        }
        let candStr = found.isEmpty ? "无" : found.joined(separator: ",")
        return "前台=\(app.localizedName ?? "?")(\(app.bundleIdentifier ?? "?")), 窗口=\(windows.count)(focused=\(hasWin)), 焦点=\(focusDesc), 候选=[\(candStr)]"
    }

    static func selectedField() -> Self? {
        guard let app = NSWorkspace.shared.frontmostApplication,
              app.processIdentifier != ProcessInfo.processInfo.processIdentifier else { return nil }
        let application = AXUIElementCreateApplication(app.processIdentifier)
        AXUIElementSetMessagingTimeout(application, 0.25)
        enableWebAccessibility(for: application)
        guard let window = element(application, kAXFocusedWindowAttribute) ?? element(application, kAXMainWindowAttribute),
              let focused = element(application, kAXFocusedUIElementAttribute),
              let field = isEditable(focused) ? focused : ancestor(of: focused, matching: { isEditable($0) }, limit: 6)
        else { return nil }
        return Self(app: app, window: window, field: field,
                    targetApp: TypingApp.matching(bundleIdentifier: app.bundleIdentifier))
    }

    enum DotPickFailure: Error {
        case permission, desktop, window, composer, characters, nonempty, caret, selection, moved, unsettled, attachments

        var message: String {
            switch self {
            case .permission: return "未授权辅助功能：请在 CommAgent 打开辅助功能设置。"
            case .desktop: return "桌面 Dot 不在前台。先点原 Dot 对话底部的输入框。"
            case .window: return "没读到 Dot 的前台窗口。请先打开原对话。"
            case .composer: return "没选到 Dot 对话输入框。请点对话最下方的输入区域。"
            case .characters: return "系统没有提供该输入框的字数，无法确认空白。不会启动。"
            case .nonempty: return "系统报告输入框有文字，且没能证明它只是提示文字。已保留草稿，不会启动。"
            case .attachments: return "没法确认没有附件。不会启动或提交，也不会移除任何附件。"
            case .caret: return "没有读到光标。请点输入框里面，让光标闪烁后再锁定。"
            case .selection: return "输入框没有空白光标，可能仍选中文字。请点空白输入区。"
            case .moved: return "刚才锁定的输入框不再聚焦。请回到原 Dot 输入框，再手动锁定。"
            case .unsettled: return "刚才输入框位置或光标发生变化。请在原输入框内停稳后再锁定。"
            }
        }
    }

    static func openDot() async -> Self? {
        guard let app = NSRunningApplication.runningApplications(withBundleIdentifier: TypingApp.codex.bundleIdentifier)
            .first(where: { !$0.isTerminated }), await bringToFront(app, window: nil) else { return nil }
        let ax = AXUIElementCreateApplication(app.processIdentifier)
        enableWebAccessibility(for: ax)
        guard let window = element(ax, kAXFocusedWindowAttribute) else { return nil }
        if DotSurface.composer(window) == nil, let button = DotSurface.sidebarButton(window) {
            guard AXUIElementPerformAction(button, kAXPressAction as CFString) == .success else { return nil }
        }
        for _ in 0..<16 {
            try? await Task.sleep(for: .milliseconds(150))
            guard app.isActive, !Task.isCancelled, let current = element(ax, kAXFocusedWindowAttribute),
                  CFEqual(current, window) else { return nil }
            if let field = DotSurface.composer(window) {
                _ = AXUIElementSetAttributeValue(field, kAXFocusedAttribute as CFString, kCFBooleanTrue)
                if case .success(let pinned) = pickDotEditor(), CFEqual(pinned.field, field),
                   DotSurface.dotList(field) != nil { return pinned }
            }
        }
        return nil
    }

    static func switchToDotChat() async -> Self? {
        guard let app = NSRunningApplication.runningApplications(withBundleIdentifier: TypingApp.codex.bundleIdentifier)
            .first(where: { !$0.isTerminated }), await bringToFront(app, window: nil) else { return nil }
        let ax = AXUIElementCreateApplication(app.processIdentifier)
        AXUIElementSetMessagingTimeout(ax, 0.35)
        enableWebAccessibility(for: ax)
        guard let window = element(ax, kAXFocusedWindowAttribute)
            ?? element(ax, kAXMainWindowAttribute) else { return nil }
        if let existing = DotSurface.composer(window) {
            let target = Self(app: app, window: window, field: existing,
                              automaticallySelected: true, targetApp: .codex)
            _ = await target.activate(forceClick: !target.isFocused)
            return target
        }
        guard let button = DotSurface.sidebarButton(window) ?? fallbackDotSidebarButton(in: window) else { return nil }
        if AXUIElementPerformAction(button, kAXPressAction as CFString) != .success {
            guard let frame = bounds(of: button) else { return nil }
            _ = click(at: CGPoint(x: frame.midX, y: frame.midY))
        }
        for _ in 0..<25 {
            try? await Task.sleep(for: .milliseconds(80))
            guard !Task.isCancelled,
                  let current = element(ax, kAXFocusedWindowAttribute) ?? element(ax, kAXMainWindowAttribute)
            else { return nil }
            if let field = DotSurface.composer(current) {
                let target = Self(app: app, window: current, field: field,
                                  automaticallySelected: true, targetApp: .codex)
                _ = AXUIElementSetAttributeValue(field, kAXFocusedAttribute as CFString, kCFBooleanTrue)
                try? await Task.sleep(for: .milliseconds(60))
                if !target.isFocused {
                    _ = await target.activate(forceClick: true)
                }
                return target
            }
        }
        return nil
    }

    /// Fallback for Codex Desktop builds where top `sidebar-item` buttons expose empty AXTitle
    /// (or "未读消息：N 条" / "N unread" when DOT has an unread badge):
    /// DOT sits in the sticky top nav band at relY ≈ 131 (between New Chat at ~100 and Spaces/Plugins at ~161+).
    private static func fallbackDotSidebarButton(in window: AXUIElement) -> AXUIElement? {
        guard let winBounds = bounds(of: window) else { return nil }
        var queue: [(AXUIElement, Int, Bool)] = [(window, 0, false)]
        var visited = 0
        var dotCandidates: [(CGFloat, Bool, AXUIElement)] = []
        while !queue.isEmpty && visited < 1800 {
            let (node, depth, inNav) = queue.removeFirst()
            visited += 1
            let role = value(node, kAXRoleAttribute) as? String ?? ""
            let sub = value(node, kAXSubroleAttribute) as? String ?? ""
            if inNav && role == kAXButtonRole,
               let frame = bounds(of: node),
               frame.width > 100 {
                let relY = frame.minY - winBounds.minY
                if relY >= 118 && relY <= 148 {
                    let classes = value(node, "AXDOMClassList") as? [String] ?? []
                    if classes.contains("sidebar-item") {
                        let title = (value(node, kAXTitleAttribute) as? String ?? "")
                            .trimmingCharacters(in: .whitespacesAndNewlines)
                        let lower = title.lowercased()
                        let isUnreadOrDot = lower.contains("dot") || title.contains("未读") || lower.contains("unread")
                        if isUnreadOrDot || title.isEmpty {
                            dotCandidates.append((abs(relY - 131), isUnreadOrDot, node))
                        }
                    }
                }
                continue
            }
            if sub == "AXLandmarkMain" || sub == "AXDocumentArticle" { continue }
            if depth < 32, let children = value(node, kAXChildrenAttribute) as? [AXUIElement] {
                let nextNav = inNav || sub == "AXLandmarkNavigation"
                for child in children { queue.append((child, depth + 1, nextNav)) }
            }
        }
        return dotCandidates.sorted {
            if $0.1 != $1.1 { return $0.1 && !$1.1 }
            return $0.0 < $1.0
        }.first?.2
    }

    static func pickDotEditor() -> Result<Self, DotPickFailure> {
        guard AXIsProcessTrusted() else { return .failure(.permission) }
        guard let app = NSWorkspace.shared.frontmostApplication,
              app.bundleIdentifier == TypingApp.codex.bundleIdentifier else { return .failure(.desktop) }
        let application = AXUIElementCreateApplication(app.processIdentifier)
        AXUIElementSetMessagingTimeout(application, 0.25)
        enableWebAccessibility(for: application)
        guard let window = element(application, kAXFocusedWindowAttribute),
              let frame = bounds(of: window) else { return .failure(.window) }
        // Only the operator's exact focused element. Don't search the window or
        // guess an editor behind a newly focused field.
        guard let field = element(application, kAXFocusedUIElementAttribute),
              value(field, kAXRoleAttribute) as? String == kAXTextAreaRole,
              value(field, kAXSubroleAttribute) as? String != kAXSecureTextFieldSubrole
        else { return .failure(.composer) }
        let target = Self(app: app, window: window, field: field,
                          targetApp: .codex, pinnedManualDotEditor: true)
        if let failure = target.dotEmptyBlocker() { return .failure(failure) }
        guard isComposerCandidate(field, for: .codex, in: frame) else { return .failure(.composer) }
        guard target.isFocused else { return .failure(.moved) }
        return .success(target)
    }

    func dotEmptyBlocker() -> DotPickFailure? {
        guard pinnedManualDotEditor, isFocused else { return .moved }
        guard let count = Self.value(field, kAXNumberOfCharactersAttribute) as? Int, count >= 0 else { return .characters }
        guard let caret = selection else { return .caret }
        guard caret.location == 0, caret.length == 0 else { return count == 0 ? .selection : .nonempty }
        guard dotComposerAttachmentsClear() else { return .attachments }
        if count != 0 {
            // Don't read arbitrary drafts when choosing a target. Only the exact
            // candidate size can even trigger a read; all AX projections must agree.
            guard count == ManualDotPromptProjection.observed.utf16.count,
                  readPinnedDotEditor()?.projectedPrompt == true else { return .nonempty }
            return nil
        }
        // The same focused element must still report the same empty metadata twice.
        // No text, clipboard, selection change, or zero-length AX request.
        let before = ManualDotEditorSnapshot.Geometry(characters: count,
            caret: NSRange(location: caret.location, length: caret.length))
        guard let after = dotEditorGeometry(), isFocused else { return .moved }
        guard ManualDotEditorSnapshot.proven(nil, before: before, after: after, sameEditor: true) != nil
        else { return .unsettled }
        return nil
    }

    enum ComposerLookup {
        case ready(TypingTarget)
        case unavailable
        case background
        case noComposer
    }

    private static var compatBundleIDs = Set<String>()

    static func currentComposer(for targetApp: TypingApp) async -> ComposerLookup {
        guard let app = NSRunningApplication.runningApplications(withBundleIdentifier: targetApp.bundleIdentifier)
            .first(where: { !$0.isTerminated }) else { return .unavailable }
        if app.isHidden { _ = app.unhide() }
        let application = AXUIElementCreateApplication(app.processIdentifier)
        AXUIElementSetMessagingTimeout(application, 0.5)
        if targetApp.enablesManualAccessibility {
            enableWebAccessibility(for: application)
        }
        let window = element(application, kAXFocusedWindowAttribute)
            ?? element(application, kAXMainWindowAttribute)
            ?? (value(application, kAXWindowsAttribute) as? [AXUIElement])?.first
        guard await bringToFront(app, window: window) else { return .background }
        if targetApp.enablesManualAccessibility {
            enableWebAccessibility(for: application)
        }
        let knownCompat = !targetApp.builtIn && compatBundleIDs.contains(targetApp.bundleIdentifier)
        if !knownCompat, let target = await locateComposer(for: targetApp, in: application, app: app) {
            return .ready(target)
        }
        if !targetApp.builtIn,
           let compatWin = element(application, kAXFocusedWindowAttribute)
               ?? element(application, kAXMainWindowAttribute)
               ?? window {
            compatBundleIDs.insert(targetApp.bundleIdentifier)
            let compatTarget = Self(app: app, window: compatWin, field: compatWin,
                                    automaticallySelected: true, targetApp: targetApp,
                                    clipboardCompat: true)
            _ = await compatTarget.focusEditor(in: application)
            return .ready(compatTarget)
        }
        return .noComposer
    }

    private static func locateComposer(for targetApp: TypingApp, in application: AXUIElement,
                                       app: NSRunningApplication,
                                       matchingWindow: AXUIElement? = nil) async -> TypingTarget? {
        var triedComposerSurface = false
        let attempts = matchingWindow == nil ? 8 : 3
        let deadline = matchingWindow.map { _ in ProcessInfo.processInfo.systemUptime + 2 }
        for attempt in 0..<attempts {
            guard !Task.isCancelled else { return nil }
            if let deadline, ProcessInfo.processInfo.systemUptime >= deadline { return nil }
            if NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier,
               let window = element(application, kAXFocusedWindowAttribute),
               matchingWindow.map({ CFEqual($0, window) }) ?? true,
               (value(window, kAXMinimizedAttribute) as? Bool) != true,
               let frame = bounds(of: window) {
                if let rawFocused = element(application, kAXFocusedUIElementAttribute),
                   let focused = isEditable(rawFocused) ? rawFocused
                       : ancestor(of: rawFocused, matching: { isEditable($0) }, limit: 6),
                   isComposerCandidate(focused, for: targetApp, in: frame) {
                    return Self(app: app, window: window, field: focused,
                                automaticallySelected: true, targetApp: targetApp)
                }
                let field = (targetApp.isCodex ? DotSurface.composer(window) : nil)
                    ?? visibleComposer(for: targetApp, in: application, window: window,
                                       frame: frame, deadline: deadline)
                    ?? composer(for: targetApp, in: window, deadline: deadline)
                if let deadline, ProcessInfo.processInfo.systemUptime >= deadline { return nil }
                if let field {
                    let target = Self(app: app, window: window, field: field,
                                      automaticallySelected: true, targetApp: targetApp)
                    if target.isFocused { return target }
                    _ = AXUIElementSetAttributeValue(field, kAXFocusedAttribute as CFString, kCFBooleanTrue)
                    for _ in 0..<5 {
                        try? await Task.sleep(for: .milliseconds(40))
                        if target.isFocused { return target }
                    }
                    guard !Task.isCancelled else { return nil }
                    if target.clickVerifiedEditor(in: application) {
                        for _ in 0..<5 {
                            try? await Task.sleep(for: .milliseconds(40))
                            if target.isFocused { return target }
                        }
                    }
                }
                // The web editor may only become an accessibility text area after a click.
                // Try the chat's text region once, kept away from both the sidebar and send controls.
                if attempt >= 2 && !triedComposerSurface {
                    triedComposerSurface = true
                    if clickComposerSurface(for: targetApp, app: app, window: window, frame: frame) {
                        for _ in 0..<6 {
                            try? await Task.sleep(for: .milliseconds(50))
                            if var focused = selectedField(), focused.app.processIdentifier == app.processIdentifier,
                               CFEqual(focused.window, window),
                               isComposerCandidate(focused.field, for: targetApp, in: frame) {
                                focused.automaticallySelected = true
                                focused.targetApp = targetApp
                                return focused
                            }
                        }
                    }
                }
            }
            try? await Task.sleep(for: .milliseconds(80))
        }
        return nil
    }

    func recoverComposer() async -> TypingTarget? {
        guard automaticallySelected,
              let resolved = targetApp ?? TypingApp.matching(bundleIdentifier: app.bundleIdentifier),
              !app.isTerminated else { return nil }
        let application = AXUIElementCreateApplication(app.processIdentifier)
        AXUIElementSetMessagingTimeout(application, 0.25)
        if resolved.enablesManualAccessibility {
            Self.enableWebAccessibility(for: application)
        }
        return await Self.locateComposer(for: resolved, in: application, app: app, matchingWindow: window)
    }

    private static func bringToFront(_ app: NSRunningApplication, window: AXUIElement?) async -> Bool {
        guard !app.isTerminated else { return false }
        if NSWorkspace.shared.frontmostApplication?.processIdentifier != app.processIdentifier {
            _ = app.activate(options: [.activateAllWindows, .activateIgnoringOtherApps])
            if let window {
                if (value(window, kAXMinimizedAttribute) as? Bool) == true {
                    _ = AXUIElementSetAttributeValue(window, kAXMinimizedAttribute as CFString, kCFBooleanFalse)
                }
                _ = AXUIElementPerformAction(window, kAXRaiseAction as CFString)
            }
            for _ in 0..<4 {
                if NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier { return true }
                try? await Task.sleep(for: .milliseconds(25))
            }
            if let url = app.bundleURL {
                let configuration = NSWorkspace.OpenConfiguration()
                configuration.activates = true
                configuration.addsToRecentItems = false
                _ = try? await NSWorkspace.shared.openApplication(at: url, configuration: configuration)
            }
        }
        if let window {
            if (value(window, kAXMinimizedAttribute) as? Bool) == true {
                _ = AXUIElementSetAttributeValue(window, kAXMinimizedAttribute as CFString, kCFBooleanFalse)
            }
            _ = AXUIElementPerformAction(window, kAXRaiseAction as CFString)
        }
        for _ in 0..<24 {
            if NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier { return true }
            try? await Task.sleep(for: .milliseconds(40))
        }
        return false
    }

    private static func clickComposerSurface(for targetApp: TypingApp, app: NSRunningApplication,
                                             window: AXUIElement, frame: CGRect) -> Bool {
        guard frame.width >= 520, frame.height >= 380,
              NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier else { return false }
        if targetApp.isCodex, let dotField = DotSurface.composer(window), let dotFrame = bounds(of: dotField),
           frame.contains(CGPoint(x: dotFrame.midX, y: dotFrame.midY)) {
            return click(at: CGPoint(x: dotFrame.midX, y: dotFrame.midY))
        }
        let system = AXUIElementCreateSystemWide()
        let xRatio: CGFloat = targetApp.isCodex ? 0.62 : 0.50
        let point = CGPoint(x: frame.minX + frame.width * xRatio, y: frame.maxY - 72)
        guard let hit = hitTest(system, at: point),
              ancestor(of: hit, matching: { CFEqual($0, window) }, limit: 30) != nil,
              ancestor(of: hit, matching: { node in
                  guard let role = value(node, kAXRoleAttribute) as? String else { return false }
                  return [kAXButtonRole, "AXLink", kAXCheckBoxRole, kAXMenuButtonRole,
                          kAXPopUpButtonRole, kAXMenuItemRole].contains(role)
              }, limit: 8) == nil else { return false }
        return click(at: point)
    }

    private static func click(at point: CGPoint) -> Bool {
        guard let down = CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: point, mouseButton: .left),
              let up = CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: point, mouseButton: .left)
        else { return false }
        down.setIntegerValueField(.mouseEventClickState, value: 1)
        up.setIntegerValueField(.mouseEventClickState, value: 1)
        down.post(tap: .cghidEventTap)
        up.post(tap: .cghidEventTap)
        return true
    }

    private static func visibleComposer(for targetApp: TypingApp, in application: AXUIElement,
                                        window: AXUIElement, frame: CGRect,
                                        deadline: TimeInterval?) -> AXUIElement? {
        var candidates: [AXUIElement] = []
        let ys: [CGFloat] = targetApp.isCodex ? [0.88, 0.92, 0.84, 0.95] : [0.88, 0.92, 0.84, 0.95, 0.78]
        let xs: [CGFloat] = targetApp.isCodex ? [0.52, 0.66, 0.78] : [0.50, 0.78, 0.88, 0.35, 0.65]
        for y in ys {
            for x in xs {
                if let deadline, ProcessInfo.processInfo.systemUptime >= deadline { return nil }
                let point = CGPoint(x: frame.minX + frame.width * x, y: frame.minY + frame.height * y)
                guard let hit = hitTest(application, at: point),
                      let field = ancestor(of: hit, matching: { isComposerCandidate($0, for: targetApp, in: frame) }),
                      ancestor(of: field, matching: { CFEqual($0, window) }, limit: 24) != nil
                else { continue }
                if !candidates.contains(where: { CFEqual($0, field) }) { candidates.append(field) }
            }
        }
        let labeled = candidates.filter { composerHint(hints(for: $0), for: targetApp) }
        if labeled.count == 1 { return labeled[0] }
        if candidates.count == 1 { return candidates[0] }
        return candidates.max { a, b in
            let fa = bounds(of: a) ?? .zero
            let fb = bounds(of: b) ?? .zero
            return (fa.midY, fa.width) < (fb.midY, fb.width)
        }
    }

    private static func isComposerCandidate(_ field: AXUIElement, for targetApp: TypingApp,
                                            in window: CGRect) -> Bool {
        guard isEditable(field) else { return false }
        let labels = hints(for: field)
        if composerHint(labels, for: targetApp) { return true }
        let excluded: [String] = targetApp.isCodex
            ? ["search", "搜索", "查找"]
            : ["search", "搜索", "查找", "terminal", "终端", "filter", "过滤", "console", "editor", "代码编辑器"]
        guard !labels.contains(where: { label in
            let lower = label.lowercased()
            return excluded.contains(where: { lower.contains($0) })
        }), let frame = bounds(of: field) else { return false }
        return inChatInputRegion(frame, for: targetApp, window: window)
    }

    private static func inChatInputRegion(_ field: CGRect, for targetApp: TypingApp, window: CGRect) -> Bool {
        if targetApp.isCodex {
            return field.width >= min(180, window.width * 0.28)
                && field.midY >= window.minY + window.height * 0.72
                && field.midX >= window.minX + window.width * 0.38
                && window.contains(CGPoint(x: field.midX, y: field.midY))
        }
        return field.width >= min(160, window.width * 0.18)
            && field.height <= window.height * 0.35
            && field.midY >= window.minY + window.height * 0.42
            && window.contains(CGPoint(x: field.midX, y: field.midY))
    }

    private static func hints(for field: AXUIElement) -> [String] {
        [kAXIdentifierAttribute, kAXPlaceholderValueAttribute, kAXTitleAttribute, kAXDescriptionAttribute]
            .compactMap { value(field, $0) as? String }
    }

    private static func ancestor(of element: AXUIElement, matching predicate: (AXUIElement) -> Bool,
                                 limit: Int = 8) -> AXUIElement? {
        var current: AXUIElement? = element
        for _ in 0..<limit {
            guard let node = current else { return nil }
            if predicate(node) { return node }
            current = Self.element(node, kAXParentAttribute)
        }
        return nil
    }

    private static func hitTest(_ application: AXUIElement, at point: CGPoint) -> AXUIElement? {
        var hit: AXUIElement?
        return AXUIElementCopyElementAtPosition(application, Float(point.x), Float(point.y), &hit) == .success
            ? hit : nil
    }

    private static func composer(for targetApp: TypingApp, in window: AXUIElement,
                                 deadline: TimeInterval?) -> AXUIElement? {
        var nodes = [window]
        var offset = 0
        var matches: [AXUIElement] = []
        var textAreas: [AXUIElement] = []
        let frame = bounds(of: window)
        let limit = 4000
        while offset < nodes.count && offset < limit {
            if let deadline, ProcessInfo.processInfo.systemUptime >= deadline { return nil }
            let node = nodes[offset]
            offset += 1
            if let role = value(node, kAXRoleAttribute) as? String,
               [kAXTextAreaRole, kAXTextFieldRole, "AXGroup"].contains(role),
               (value(node, "AXHidden") as? Bool) != true,
               isEditable(node) {
                if composerHint(hints(for: node), for: targetApp) {
                    if !matches.contains(where: { CFEqual($0, node) }) { matches.append(node) }
                } else if let frame, isComposerCandidate(node, for: targetApp, in: frame),
                          !textAreas.contains(where: { CFEqual($0, node) }) {
                    textAreas.append(node)
                }
            }
            if let children = value(node, kAXChildrenAttribute) as? [AXUIElement] {
                // Reverse order so bottom chat composers inside deep WebView DOMs are visited before long message histories.
                nodes.append(contentsOf: children.reversed().prefix(max(0, limit - nodes.count)))
            }
        }
        if matches.count == 1 { return matches[0] }
        if matches.isEmpty, textAreas.count == 1 { return textAreas[0] }
        if matches.isEmpty, textAreas.count > 1 {
            return textAreas.max { a, b in
                let fa = bounds(of: a) ?? .zero
                let fb = bounds(of: b) ?? .zero
                return (fa.midY, fa.width) < (fb.midY, fb.width)
            }
        }
        return nil
    }

    private static func composerHint(_ hints: [String], for targetApp: TypingApp) -> Bool {
        hints.contains { hint in
            let text = hint.lowercased()
            if ["prompt-textarea", "chat-composer", "message-input"].contains(text) {
                return true
            }
            if targetApp.isCodex {
                return text.contains("和 codex 一起工作")
                    || text.contains("work with codex")
                    || text.contains("ask codex")
            }
            return text.contains("ask anything")
                || text.contains("ask antigravity")
                || text.contains("chat input")
                || text.contains("follow-up")
                || text.contains("发送消息")
                || text.contains("提问")
                || text.contains("输入消息")
                || text.contains("发消息")
        }
    }

    private static func isEditable(_ field: AXUIElement) -> Bool {
        guard let role = value(field, kAXRoleAttribute) as? String,
              (value(field, kAXEnabledAttribute) as? Bool) != false,
              (value(field, kAXSubroleAttribute) as? String) != kAXSecureTextFieldSubrole else { return false }
        if [kAXTextAreaRole, kAXTextFieldRole].contains(role) {
            if value(field, kAXSelectedTextRangeAttribute) != nil { return true }
            var settable: DarwinBoolean = false
            return AXUIElementIsAttributeSettable(field, kAXValueAttribute as CFString, &settable) == .success && settable.boolValue
        }
        if role == "AXGroup" {
            // Support WebKit/WKWebView contenteditable divs exposed as AXGroup with AXSelectedTextRange.
            return value(field, kAXSelectedTextRangeAttribute) != nil
        }
        return false
    }

    private static func bounds(of target: AXUIElement) -> CGRect? {
        guard let position = value(target, kAXPositionAttribute), let size = value(target, kAXSizeAttribute),
              CFGetTypeID(position) == AXValueGetTypeID(), CFGetTypeID(size) == AXValueGetTypeID() else { return nil }
        var origin = CGPoint.zero
        var extent = CGSize.zero
        guard AXValueGetValue(position as! AXValue, .cgPoint, &origin),
              AXValueGetValue(size as! AXValue, .cgSize, &extent),
              extent.width > 0, extent.height > 0 else { return nil }
        return CGRect(origin: origin, size: extent)
    }

    private func clickVerifiedEditor(in application: AXUIElement) -> Bool {
        guard NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier,
              let current = Self.element(application, kAXFocusedWindowAttribute), CFEqual(current, window),
              let frame = Self.bounds(of: field) else { return false }
        for x in [0.5, 0.3, 0.7] {
            let point = CGPoint(x: frame.minX + frame.width * x, y: frame.midY)
            guard let hit = Self.hitTest(application, at: point),
                  Self.ancestor(of: hit, matching: { CFEqual($0, field) }) != nil
            else { continue }
            return Self.click(at: point)
        }
        return false
    }

    private func isWindowFocused(in application: AXUIElement) -> Bool {
        guard !app.isTerminated,
              NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier,
              let current = Self.element(application, kAXFocusedWindowAttribute) else { return false }
        return CFEqual(current, window)
    }

    private func clickCompatComposer(in application: AXUIElement) {
        guard NSWorkspace.shared.frontmostApplication?.processIdentifier == app.processIdentifier,
              let current = Self.element(application, kAXFocusedWindowAttribute), CFEqual(current, window),
              let winFrame = Self.bounds(of: window), winFrame.width >= 400, winFrame.height >= 300 else { return }
        // Prefer AXWebArea bounds if present so we hit the bottom-center of the chat pane (e.g. Muse '+ 消息').
        var targetFrame = winFrame
        var q = [window]
        var i = 0
        while i < q.count && i < 120 {
            let n = q[i]; i += 1
            if (Self.value(n, kAXRoleAttribute) as? String) == "AXWebArea", let f = Self.bounds(of: n), f.width >= 300 {
                targetFrame = f
                break
            }
            if let ch = Self.value(n, kAXChildrenAttribute) as? [AXUIElement] {
                q.append(contentsOf: ch.prefix(max(0, 120 - q.count)))
            }
        }
        let point = CGPoint(x: targetFrame.minX + targetFrame.width * 0.46, y: targetFrame.maxY - 44)
        _ = Self.click(at: point)
    }

    private func focusEditor(in application: AXUIElement, forceClick: Bool = false) async -> Bool {
        guard !Task.isCancelled, isWindowFocused(in: application) else { return false }
        if clipboardCompat {
            clickCompatComposer(in: application)
            try? await Task.sleep(for: .milliseconds(90))
            // Snap caret to the very end of any existing draft so clicking never inserts mid-sentence.
            _ = pressHID(CGKeyCode(kVK_DownArrow), flags: .maskCommand)
            try? await Task.sleep(for: .milliseconds(25))
            _ = pressHID(CGKeyCode(kVK_RightArrow), flags: .maskCommand)
            try? await Task.sleep(for: .milliseconds(25))
            return !Task.isCancelled && isWindowFocused(in: application)
        }
        if !forceClick, isFocused { return true }

        // A changed chat or detached AX element must be reselected.
        if !forceClick, Self.ancestor(of: field, matching: { CFEqual($0, window) }, limit: 30) != nil {
            _ = AXUIElementSetAttributeValue(field, kAXFocusedAttribute as CFString, kCFBooleanTrue)
            try? await Task.sleep(for: .milliseconds(250))
            guard !Task.isCancelled else { return false }
            if isFocused { return true }
        }
        guard clickVerifiedEditor(in: application) else { return false }
        try? await Task.sleep(for: .milliseconds(120))
        if forceClick {
            _ = pressHID(CGKeyCode(kVK_DownArrow), flags: .maskCommand)
            try? await Task.sleep(for: .milliseconds(25))
            _ = pressHID(CGKeyCode(kVK_RightArrow), flags: .maskCommand)
            try? await Task.sleep(for: .milliseconds(25))
        } else {
            try? await Task.sleep(for: .milliseconds(130))
        }
        return !Task.isCancelled && isFocused
    }

    func activate(forceClick: Bool = false) async -> Bool {
        if !forceClick, isFocused { return true }
        guard !Task.isCancelled, await Self.bringToFront(app, window: window) else { return false }
        let application = AXUIElementCreateApplication(app.processIdentifier)
        AXUIElementSetMessagingTimeout(application, 0.25)
        for _ in 0..<10 {
            guard !Task.isCancelled else { return false }
            if isWindowFocused(in: application), (Self.value(window, kAXMinimizedAttribute) as? Bool) != true {
                return await focusEditor(in: application, forceClick: forceClick)
            }
            try? await Task.sleep(for: .milliseconds(100))
        }
        return false
    }

    var isFocused: Bool {
        let application = AXUIElementCreateApplication(app.processIdentifier)
        guard isWindowFocused(in: application) else { return false }
        if clipboardCompat { return true }
        guard let focus = Self.element(application, kAXFocusedUIElementAttribute) else { return false }
        if pinnedManualDotEditor { return CFEqual(focus, field) }
        return CFEqual(focus, field)
            || Self.ancestor(of: focus, matching: { CFEqual($0, field) }, limit: 6) != nil
    }

    private func dotEditorGeometry() -> ManualDotEditorSnapshot.Geometry? {
        guard let count = Self.value(field, kAXNumberOfCharactersAttribute) as? Int,
              let caret = selection else { return nil }
        return .init(characters: count, caret: NSRange(location: caret.location, length: caret.length))
    }

    /// Only the selected composer's bounded local controls, never the window or
    /// message history. Unknown geometry, unexpected roles, or a suspected
    /// attachment are checked as failures before lock and before Return.
    func dotComposerAttachmentsClear(expectedDraft: String? = nil) -> Bool {
        guard isDotEditor, isFocused, let editFrame = Self.bounds(of: field),
              let enclosing = Self.element(field, kAXParentAttribute),
              let form = Self.bounds(of: enclosing), form.height <= max(160, editFrame.height + 116),
              form.contains(CGPoint(x: editFrame.midX, y: editFrame.midY)),
              let local = Self.value(enclosing, kAXChildrenAttribute) as? [AXUIElement],
              local.contains(where: { CFEqual($0, field) }), local.count <= 16
        else { return false }

        if let expectedDraft {
            let count = expectedDraft.utf16.count
            guard (1...16_384).contains(count), !expectedDraft.unicodeScalars.contains(where: { $0.value == 0xFFFC }),
                  Self.value(field, kAXNumberOfCharactersAttribute) as? Int == count else { return false }
            var span = CFRange(location: 0, length: count)
            guard let parameter = AXValueCreate(.cfRange, &span),
                  let rich = dotParameter(kAXAttributedStringForRangeParameterizedAttribute, parameter) as? NSAttributedString,
                  ManualDotEditorSnapshot.sameText(rich.string, expectedDraft),
                  Self.dotRichHasNoAttachments(rich) else { return false }
        }
        var queue = local.map { ($0, 0) }
        var i = 0
        let attachmentRoles = [kAXImageRole, "AXAttachment", "AXTextAttachment", "AXFile", "AXImageMap"]
        let deniedMarkers = ["attachment-chip", "remove-attachment", "remove attachment",
                             "file-preview", "image-preview", "remove file", "remove image",
                             "移除附件", "删除附件", "移除文件", "删除文件", "移除图片", "删除图片"]
        while i < queue.count {
            guard queue.count <= 32 else { return false }
            let (node, depth) = queue[i]; i += 1
            // A leaf may not advertise AXChildren. Group containers must be inspectable.
            guard let role = Self.value(node, kAXRoleAttribute) as? String,
                  !attachmentRoles.contains(role) else { return false }
            let tags = [kAXIdentifierAttribute, kAXTitleAttribute, kAXDescriptionAttribute]
                .compactMap { Self.value(node, $0) as? String }.map { $0.lowercased() }
            guard !tags.contains(where: { name in deniedMarkers.contains(where: { name.contains($0) }) })
            else { return false }
            if let children = Self.value(node, kAXChildrenAttribute) as? [AXUIElement], !children.isEmpty {
                guard depth < 4 else { return false }
                queue += children.map { ($0, depth + 1) }
            } else if role == kAXGroupRole && Self.value(node, kAXChildrenAttribute) == nil {
                return false
            }
        }
        return isFocused
    }

    private func dotParameter(_ key: String, _ parameter: CFTypeRef) -> CFTypeRef? {
        var out: CFTypeRef?
        guard AXUIElementCopyParameterizedAttributeValue(field, key as CFString, parameter, &out) == .success
        else { return nil }
        return out
    }

    private static func dotRichHasNoAttachments(_ rich: NSAttributedString) -> Bool {
        let attachmentKey = NSAttributedString.Key(rawValue: kAXAttachmentTextAttribute.takeUnretainedValue() as String)
        var hasAttachment = false
        if rich.length > 0 {
            rich.enumerateAttributes(in: NSRange(location: 0, length: rich.length), options: []) { attrs, _, _ in
                hasAttachment = hasAttachment || attrs[attachmentKey] != nil || attrs[.attachment] != nil
            }
        }
        return !hasAttachment
    }

    /// Synchronous local proof for the one observed UI prompt. No trimming, no
    /// generalizing to invisible characters or unknown placeholder strings.
    private func dotPromptProjection(_ ranged: String, before: ManualDotEditorSnapshot.Geometry) -> ManualDotEditorSnapshot? {
        let length = ManualDotPromptProjection.observed.utf16.count
        guard before.characters == length, before.caret.location == 0, before.caret.length == 0,
              ManualDotEditorSnapshot.sameText(ranged, ManualDotPromptProjection.observed)
        else { return nil }
        func param(offset: Int, length: Int) -> AXValue? {
            var span = CFRange(location: offset, length: length)
            return AXValueCreate(.cfRange, &span)
        }
        func width(_ span: AXValue) -> Double? {
            guard let out = dotParameter(kAXBoundsForRangeParameterizedAttribute, span),
                  CFGetTypeID(out) == AXValueGetTypeID() else { return nil }
            var rect = CGRect.zero
            guard AXValueGetValue(out as! AXValue, .cgRect, &rect) else { return nil }
            return Double(rect.width)
        }
        guard let full = param(offset: 0, length: length), let last = param(offset: length - 1, length: 1),
              let rich = dotParameter(kAXAttributedStringForRangeParameterizedAttribute, full) as? NSAttributedString
        else { return nil }
        guard Self.dotRichHasNoAttachments(rich) else { return nil }
        var indexed: [Int] = []
        for i in 0..<length {
            guard let out = dotParameter(kAXRangeForIndexParameterizedAttribute, NSNumber(value: i)),
                  CFGetTypeID(out) == AXValueGetTypeID() else { return nil }
            var result = CFRange()
            guard AXValueGetValue(out as! AXValue, .cfRange, &result), result.location >= 0
            else { return nil }
            indexed.append(result.length)
        }
        let allWidth = width(full)
        let trailingWidth = width(last)
        let direct = Self.value(field, kAXValueAttribute) as? String
        guard let after = dotEditorGeometry(), isFocused else { return nil }
        return ManualDotPromptProjection.prove(ranged: ranged, direct: direct, attributed: rich.string,
                                               indexLengths: indexed, wholeWidth: allWidth, trailingWidth: trailingWidth,
                                               attachmentsClear: dotComposerAttachmentsClear(),
                                               before: before, after: after, sameEditor: isFocused)
    }

    var isDotEditor: Bool {
        pinnedManualDotEditor || (targetApp?.id == TypingApp.codex.id && DotSurface.dotList(field) != nil)
    }

    func readPinnedDotEditor() -> ManualDotEditorSnapshot? {
        guard isDotEditor, isFocused else { return nil }
        guard let before = dotEditorGeometry(), before.isBounded else { return nil }
        let current: String?
        if before.characters == 0 {
            // A focused, independently double-checked count of zero is the empty editor.
            // Some AX implementations do not answer a zero-length parameterized query.
            current = nil
        } else {
            var range = CFRange(location: 0, length: before.characters)
            guard let axRange = AXValueCreate(.cfRange, &range) else { return nil }
            var result: CFTypeRef?
            guard AXUIElementCopyParameterizedAttributeValue(
                field, kAXStringForRangeParameterizedAttribute as CFString, axRange, &result
            ) == .success else { return nil }
            current = result as? String
        }
        if let current, let prompt = dotPromptProjection(current, before: before) { return prompt }
        guard let after = dotEditorGeometry() else { return nil }
        return ManualDotEditorSnapshot.proven(current, before: before, after: after, sameEditor: isFocused)
    }

    var text: String? {
        if isDotEditor { return readPinnedDotEditor()?.text }
        return Self.value(field, kAXValueAttribute) as? String
    }
    var placeholder: String? { Self.value(field, kAXPlaceholderValueAttribute) as? String }

    func draftSample(readOrdinaryCaret: Bool = true) -> (text: String, caret: CFRange?)? {
        if isDotEditor {
            guard let sample = readPinnedDotEditor() else { return nil }
            return (sample.text, CFRange(location: sample.caret.location, length: sample.caret.length))
        }
        guard let text else { return nil }
        return (text, readOrdinaryCaret ? selection : nil)
    }

    var liveText: String? {
        if isDotEditor { return readPinnedDotEditor()?.text }
        if targetApp?.usesElectronCompat == true,
           let count = Self.value(field, kAXNumberOfCharactersAttribute) as? Int,
           count >= 0 {
            var range = CFRange(location: 0, length: count)
            if let axRange = AXValueCreate(.cfRange, &range) {
                var result: CFTypeRef?
                if AXUIElementCopyParameterizedAttributeValue(
                    field,
                    kAXStringForRangeParameterizedAttribute as CFString,
                    axRange,
                    &result
                ) == .success, let str = result as? String {
                    return str
                }
            }
        }
        return text
    }

    var selection: CFRange? {
        guard let range = Self.value(field, kAXSelectedTextRangeAttribute),
              CFGetTypeID(range) == AXValueGetTypeID() else { return nil }
        var selection = CFRange()
        return AXValueGetValue(range as! AXValue, .cfRange, &selection) ? selection : nil
    }

    func select(_ range: NSRange) -> Bool {
        var value = CFRange(location: range.location, length: range.length)
        guard isFocused, let selection = AXValueCreate(.cfRange, &value) else { return false }
        return AXUIElementSetAttributeValue(field, kAXSelectedTextRangeAttribute as CFString,
                                            selection) == .success
    }

    func fn(_ down: Bool) -> Bool {
        if down && !isFocused { return false }
        guard let event = CGEvent(keyboardEventSource: nil, virtualKey: 63, keyDown: down) else { return false }
        event.type = .flagsChanged
        event.flags = down ? .maskSecondaryFn : []
        event.post(tap: .cghidEventTap)
        return true
    }

    static let handsFreeShortcutLabel = "左 Option（Alt）+ 右 Shift"

    func pressHandsFreeShortcut() async -> Bool {
        guard isFocused, let source = CGEventSource(stateID: .hidSystemState) else { return false }

        func modifier(_ key: Int, down: Bool, flags: CGEventFlags) -> CGEvent? {
            guard let event = CGEvent(keyboardEventSource: source, virtualKey: CGKeyCode(key), keyDown: down)
            else { return nil }
            event.type = .flagsChanged
            event.flags = flags
            return event
        }

        let option: CGEventFlags = [.maskAlternate, CGEventFlags(rawValue: 0x20)]
        let rightShift: CGEventFlags = [.maskShift, CGEventFlags(rawValue: 0x04)]
        guard let optionDown = modifier(kVK_Option, down: true, flags: option),
              let optionUp = modifier(kVK_Option, down: false, flags: []),
              let shiftDown = modifier(kVK_RightShift, down: true, flags: option.union(rightShift)),
              let shiftUp = modifier(kVK_RightShift, down: false, flags: option)
        else { return false }

        optionDown.post(tap: .cghidEventTap)
        defer { optionUp.post(tap: .cghidEventTap) }
        try? await Task.sleep(for: .milliseconds(55))
        guard !Task.isCancelled, isFocused else { return false }
        shiftDown.post(tap: .cghidEventTap)
        try? await Task.sleep(for: .milliseconds(55))
        shiftUp.post(tap: .cghidEventTap)
        return true
    }

    func pressHID(_ key: CGKeyCode, flags: CGEventFlags = []) -> Bool {
        guard isFocused,
              let down = CGEvent(keyboardEventSource: nil, virtualKey: key, keyDown: true),
              let up = CGEvent(keyboardEventSource: nil, virtualKey: key, keyDown: false)
        else { return false }
        down.flags = flags
        up.flags = flags
        down.post(tap: .cghidEventTap)
        up.post(tap: .cghidEventTap)
        return true
    }

    func readTextViaClipboard() async -> String? {
        guard isFocused else { return nil }
        let pb = NSPasteboard.general
        let savedString = pb.string(forType: .string)
        var copied: String? = nil
        for attempt in 0..<2 {
            let beforeCount = pb.changeCount
            guard pressHID(CGKeyCode(kVK_ANSI_A), flags: .maskCommand) else { return nil }
            try? await Task.sleep(for: .milliseconds(50))
            guard pressHID(CGKeyCode(kVK_ANSI_C), flags: .maskCommand) else { return nil }
            var current: String? = nil
            for _ in 0..<12 {
                try? await Task.sleep(for: .milliseconds(25))
                if pb.changeCount != beforeCount {
                    current = pb.string(forType: .string) ?? ""
                    break
                }
            }
            _ = pressHID(CGKeyCode(kVK_RightArrow))
            try? await Task.sleep(for: .milliseconds(30))
            if let current, !current.isEmpty, !(attempt == 0 && savedString != nil && current == savedString) {
                copied = current
                break
            }
            if attempt == 0 {
                try? await Task.sleep(for: .milliseconds(200))
            } else if copied == nil {
                copied = current
            }
        }
        if let savedString {
            pb.clearContents()
            pb.setString(savedString, forType: .string)
        }
        return copied ?? ""
    }

    func press(_ key: CGKeyCode, flags: CGEventFlags = []) -> Bool {
        guard isFocused,
              let down = CGEvent(keyboardEventSource: nil, virtualKey: key, keyDown: true),
              let up = CGEvent(keyboardEventSource: nil, virtualKey: key, keyDown: false)
        else { return false }
        down.flags = flags
        up.flags = flags
        down.postToPid(app.processIdentifier)
        up.postToPid(app.processIdentifier)
        return true
    }

    func restoreEmptyDraft(_ draft: String) async -> Bool {
        guard let current = text, current.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return false
        }
        return await restoreDraft(draft, replacing: current)
    }

    func restoreDraft(_ draft: String, replacing expected: String) async -> Bool {
        guard isFocused, !Task.isCancelled, text == expected else {
            return false
        }
        if AXUIElementSetAttributeValue(field, kAXValueAttribute as CFString, draft as CFTypeRef) == .success,
           text == draft {
            return true
        }
        // Some web editors do not support AXValue writes. Append only to the verified draft.
        guard draft.hasPrefix(expected) else { return false }
        let suffix = draft.dropFirst(expected.count)
        guard !suffix.contains(where: \.isNewline) else { return false }
        var current = expected
        for character in suffix {
            guard isFocused, !Task.isCancelled, text == current,
                  let caret = selection, caret.length == 0, caret.location == current.utf16.count,
                  let down = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: true),
                  let up = CGEvent(keyboardEventSource: nil, virtualKey: 0, keyDown: false) else { return false }
            let units = Array(String(character).utf16)
            for event in [down, up] {
                event.flags = []
                units.withUnsafeBufferPointer {
                    event.keyboardSetUnicodeString(stringLength: $0.count, unicodeString: $0.baseAddress)
                }
                event.postToPid(app.processIdentifier)
            }
            let previous = current
            current.append(character)
            for _ in 0..<10 {
                try? await Task.sleep(for: .milliseconds(20))
                guard isFocused, !Task.isCancelled, let observed = text else { return false }
                if observed == current { break }
                if observed != previous { return false }
            }
        }
        return isFocused && text == draft
    }

    private static func element(_ element: AXUIElement, _ attribute: String) -> AXUIElement? {
        guard let value = value(element, attribute), CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
        return (value as! AXUIElement)
    }

    private static func value(_ element: AXUIElement, _ attribute: String) -> CFTypeRef? {
        var result: CFTypeRef?
        return AXUIElementCopyAttributeValue(element, attribute as CFString, &result) == .success ? result : nil
    }
}

struct NativeVoiceShortcut: Decodable {
    enum Kind: String, Decodable {
        case delete
        case removeLast = "remove_last"
        case clear
        case undo
    }

    let kind: Kind
    let count: Int

    static func classify(_ text: String, options: [String], root: URL) -> Self? {
        let task = Process()
        task.executableURL = root.appendingPathComponent(".ptt-runtime/venv/bin/python")
        task.arguments = [root.appendingPathComponent("tools/ptt_command_buffer.py").path, "--classify-shortcut"] + options
        let input = Pipe()
        let output = Pipe()
        task.standardInput = input
        task.standardOutput = output
        task.standardError = FileHandle.nullDevice
        do {
            try task.run()
            try input.fileHandleForWriting.write(contentsOf: Data(text.utf8))
            try input.fileHandleForWriting.close()
            let response = output.fileHandleForReading.readDataToEndOfFile()
            task.waitUntilExit()
            guard task.terminationStatus == 0 else { return nil }
            return try JSONDecoder().decode(Self?.self, from: response)
        } catch {
            return nil
        }
    }
}

/// This panel never becomes main or key. Its two distinct buttons let the operator
/// identify the chat editor without giving its keyboard focus to CommAgent.
@MainActor
private final class DotFocusPicker: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }

    private var flow = ManualDotPickerGate()
    private let lockAction: () -> String?
    private let startAction: () -> String?
    private let cancelAction: () -> Void
    private let hint = NSTextField(wrappingLabelWithString: "先点原 Dot 对话底部的空输入框，然后点「锁定输入框」。")
    private let chooseButton = NSButton(title: "锁定输入框", target: nil, action: nil)
    private let startButton = NSButton(title: "启动监听", target: nil, action: nil)

    init(lock: @escaping () -> String?, start: @escaping () -> String?, cancel: @escaping () -> Void) {
        lockAction = lock
        startAction = start
        cancelAction = cancel
        super.init(contentRect: NSRect(x: 0, y: 0, width: 376, height: 133),
                   styleMask: [.titled, .utilityWindow, .nonactivatingPanel], backing: .buffered, defer: false)
        title = "选择 Dot 输入框"
        level = .floating
        hidesOnDeactivate = false
        isReleasedWhenClosed = false
        isMovableByWindowBackground = true
        hint.maximumNumberOfLines = 4
        chooseButton.target = self
        chooseButton.action = #selector(lockPressed)
        startButton.target = self
        startButton.action = #selector(startPressed)
        startButton.isEnabled = false
        let cancelButton = NSButton(title: "取消", target: self, action: #selector(cancelPressed))
        let buttons = NSStackView(views: [cancelButton, chooseButton, startButton])
        buttons.orientation = .horizontal
        buttons.spacing = 9
        let stack = NSStackView(views: [hint, buttons])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 12
        stack.translatesAutoresizingMaskIntoConstraints = false
        guard let contentView else { return }
        contentView.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: contentView.leadingAnchor, constant: 17),
            stack.trailingAnchor.constraint(equalTo: contentView.trailingAnchor, constant: -17),
            stack.centerYAnchor.constraint(equalTo: contentView.centerYAnchor),
            hint.widthAnchor.constraint(equalTo: stack.widthAnchor)
        ])
    }

    func present() {
        if let screen = NSApp.keyWindow?.screen ?? NSScreen.main {
            let frame = screen.visibleFrame
            setFrameOrigin(CGPoint(x: frame.midX - self.frame.width / 2, y: frame.maxY - self.frame.height - 36))
        }
        orderFrontRegardless()
    }

    @objc private func lockPressed() {
        guard flow.stage == .choosing else { return }
        if let problem = lockAction() {
            hint.stringValue = problem
        } else if flow.lock(true) {
            hint.stringValue = "已锁定 Dot 输入框 · 尚未启动监听。保持原对话，需要测试时再点「启动监听」。"
            chooseButton.isEnabled = false
            startButton.isEnabled = true
        }
    }

    @objc private func startPressed() {
        guard flow.requestStart() else { return }
        if let problem = startAction() {
            flow.retry()
            hint.stringValue = problem
            chooseButton.isEnabled = true
            startButton.isEnabled = false
        } else {
            flow.finish()
            close()
        }
    }

    @objc private func cancelPressed() {
        flow.finish()
        cancelAction()
        close()
    }
}

@MainActor
final class TestSession: ObservableObject {
    enum InputMode {
        case direct
        case assisted

        var label: String {
            switch self {
            case .direct: return "实时打字"
            case .assisted: return "软件辅助输入"
            }
        }
    }

    struct LogEntry: Identifiable, Equatable {
        let id: Int
        let text: String
    }

    @Published private(set) var inputMode: InputMode?
    @Published var status = "等待开始"
    var output = ""
    @Published private(set) var logEntries: [LogEntry] = []
    private var nextLogID = 0
    @Published var running = false
    @Published private(set) var needsAccessibility = false
    @Published private(set) var preparingDoubao = false
    @Published private(set) var doubaoFocusRequest = 0

    private var process: Process?
    private var keepAwakeActivity: NSObjectProtocol?
    private var transcriptInput: FileHandle?
    @Published private(set) var stopping = false
    private var formal = false
    private struct DraftSnapshot {
        let prefix: String
        let suffix: String
        var dot: ManualDotInsertionAnchor? = nil

        func matchesBaseline(_ text: String) -> Bool {
            if let dot { return ManualDotEditorSnapshot.sameText(dot.baseline, text) }
            return text == prefix + suffix
        }

        private static let editorPadding = CharacterSet.whitespacesAndNewlines
            .union(CharacterSet(charactersIn: "\u{200B}\u{FEFF}"))

        func addedRange(in text: String, caret: CFRange?) -> NSRange? {
            if let dot {
                guard let caret else { return nil }
                return dot.inserted(in: text, caret: NSRange(location: caret.location, length: caret.length))
            }
            let prefixLength = prefix.utf16.count
            let suffixLength = suffix.utf16.count
            let length = text.utf16.count
            if text.hasPrefix(prefix), text.hasSuffix(suffix), length >= prefixLength + suffixLength {
                let end = length - suffixLength
                if let caret, caret.length == 0, caret.location >= prefixLength, caret.location < end,
                   (text as NSString).substring(with: NSRange(location: caret.location, length: end - caret.location))
                    .trimmingCharacters(in: Self.editorPadding).isEmpty {
                    return NSRange(location: prefixLength, length: caret.location - prefixLength)
                }
                return NSRange(location: prefixLength, length: end - prefixLength)
            }

            // Some web editors add or remove a final newline or zero-width spacer when the draft changes.
            if suffix.trimmingCharacters(in: Self.editorPadding).isEmpty,
               let caret, caret.length == 0, caret.location >= 0, caret.location <= length,
               (text as NSString).substring(from: caret.location)
                .trimmingCharacters(in: Self.editorPadding).isEmpty {
                let start: Int?
                if text.hasPrefix(prefix) {
                    start = prefixLength
                } else {
                    // A web editor can trim spacing at the end of the existing draft during insertion.
                    // Require every non-padding character of the old draft to still match.
                    var source = prefix.unicodeScalars
                    while let last = source.last, Self.editorPadding.contains(last) { source.removeLast() }
                    let stablePrefix = String(source)
                    start = text.hasPrefix(stablePrefix) ? stablePrefix.utf16.count : nil
                }
                if let start, caret.location >= start {
                    return NSRange(location: start, length: caret.location - start)
                }
            }

            // Rich-text Electron editors (e.g. Antigravity) can normalize newlines/spaces inside a
            // pasted multi-line draft when Doubao inserts text. Fall back to UTF-16 common prefix/suffix
            // diff only when almost the entire previous draft is preserved and net new text was added.
            let oldUnits = Array((prefix + suffix).utf16)
            let newUnits = Array(text.utf16)
            guard newUnits.count > oldUnits.count else { return nil }
            var cp = 0
            let minLen = min(oldUnits.count, newUnits.count)
            while cp < minLen && oldUnits[cp] == newUnits[cp] { cp += 1 }
            var cs = 0
            while cs < (minLen - cp) && oldUnits[oldUnits.count - 1 - cs] == newUnits[newUnits.count - 1 - cs] {
                cs += 1
            }
            let unmatchedOld = oldUnits.count - cp - cs
            guard unmatchedOld <= 8 else { return nil }
            let addedLen = newUnits.count - cp - cs
            guard addedLen > 0 else { return nil }
            return NSRange(location: cp, length: addedLen)
        }
    }
    private struct NativeSegment {
        let range: NSRange
        let text: String
    }
    private struct NativeEdit {
        let before: String
        let after: String
        let segments: [NativeSegment]
    }
    private var nativeSegments: [NativeSegment] = []
    private var lastNativeEdit: NativeEdit?
    private var loggedFirstText = false
    private let logClock: DateFormatter = {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "HH:mm:ss.SSS"
        return formatter
    }()
    private var nativeShortcutOptions: [String] = []

    private var typingTarget: TypingTarget?
    private var staleAntigravityDraft: (staleAX: String, actual: String)?
    @Published var armReplies = false
    var savedReplyHash: String?
    private var replyDigest: String?
    @Published var manualDotEnabled = false
    var savedDotGroup: String?
    var savedDotReplies = false
    var savedDotProactive = false
    var savedDotLimit = 300
    var savedReplyPlan = ReplyPlan()
    private var dotList: AXUIElement?
    private var dotProactiveWatcher: Task<Void, Never>?
    private var lastProactiveDotRow: AXUIElement?
    private var inlineDotReader: Task<Void, Never>?
    private var inlineDotReading = false
    private var effectiveDotMode: DotReplyMode { dotList == nil ? dotMode : (savedDotReplies ? .automatic : .manual) }
    private func matchesDotList(_ target: TypingTarget) -> Bool {
        guard let dotList else { return true }
        return DotSurface.dotList(target.field).map { CFEqual($0.0, dotList) } == true
    }
    @Published var dotSingleTurn = true
    private var dotTurnUsed = false
    @Published var dotMode = DotReplyMode.manual
    @Published private(set) var extractedDotReply: String?
    private var dotReader: Task<Void, Never>?
    private var dotBaseline: (String, DotSurface, String)?

    private func watchDotReply(_ ticket: ManualDotTicket) {
        guard effectiveDotMode != .manual, let (nonce, surface, question) = dotBaseline,
              nonce == ticket.nonce, let target = typingTarget else {
            if effectiveDotMode != .manual {
                manualDotStatus = "未能核对提交前的对话，请手动粘贴"
                log("Dot 未启动自动提取 · 本轮无有效对话定位")
            }
            return
        }
        dotBaseline = nil
        manualDotStatus = "正在等待本轮短回复，请保持原窗口和输入框聚焦"
        log("Dot 已核对来源群和轮次 · 等待回复")
        let mode = effectiveDotMode
        let maxChars = min(ManualDotText.limit, max(20, savedDotLimit))
        dotReader = Task { @MainActor [weak self] in
            var gate = DotFinalGate(question)
            var budget = DotRenderBudget(remaining: 240)
            var reportedWait = false
            var reportedInterim = false
            var followUpUntil = ticket.until
            while !Task.isCancelled, Date() < min(ticket.until, followUpUntil) {
                try? await Task.sleep(for: .milliseconds(250))
                guard !Task.isCancelled, let self, self.manualDotTurn == ticket,
                      self.manualDotRunning, !self.stopping, self.effectiveDotMode == mode else { return }
                do {
                    guard self.matchesDotList(target) else { throw DotSurface.Failure.moved }
                    let row = try surface.readWithCount(target.field)
                    let wasEmitted = gate.emittedAny
                    if let text = gate.observe(user: row?.0, answer: row?.1, complete: row != nil,
                                               assistantCount: row?.2 ?? 1, maxChars: maxChars) {
                        guard self.matchesDotList(target), self.manualDotTurn == ticket,
                              Date() < ticket.until, !Task.isCancelled else { return }
                        if mode == .automatic {
                            self.lastProactiveDotRow = DotSurface.latestAssistantRow(target.field)?.0
                            self.returnDotReply(text, confirmed: true, keepWatching: true, followUp: wasEmitted)
                            followUpUntil = min(ticket.until, Date().addingTimeInterval(wasEmitted ? 35 : 45))
                            continue
                        } else {
                            self.extractedDotReply = text
                            self.manualDotStatus = "已提取本轮回复，请核对群名和全文后确认"
                            return
                        }
                    }
                    if gate.waitingAfterInterim && !reportedInterim {
                        reportedInterim = true
                        self.manualDotStatus = "Dot 正在查询中 · 等待最终回复"
                        self.log("Dot 收到过渡提示 · 继续等待最终回复")
                    }
                    if let row {
                        guard row.0 == gate.question else { throw DotSurface.Failure.mismatch }
                        guard ManualDotText.voiceSummary(row.1, maxChars: maxChars) != nil else { throw DotSurface.Failure.unsupported }
                    }
                } catch {
                    let failure = error as? DotSurface.Failure ?? .ambiguous
                    if budget.retry(failure) {
                        if !gate.emittedAny {
                            gate = DotFinalGate(question)
                        }
                        if !reportedWait {
                            self.log("Dot 消息区域更新中 · 等待结构稳定")
                            reportedWait = true
                        }
                        continue
                    }
                    if gate.emittedAny {
                        return
                    }
                    self.manualDotStatus = "Dot 已停止提取 · " + failure.rawValue + "。可手动粘贴确认"
                    self.log(self.manualDotStatus)
                    return
                }
            }
            if !Task.isCancelled, let self, self.manualDotTurn == ticket, gate.emittedAny {
                self.lastProactiveDotRow = DotSurface.latestAssistantRow(target.field)?.0
                self.manualDotTurn = nil
            }
        }
    }

    private func stopDotProactiveWatcher() {
        dotProactiveWatcher?.cancel()
        dotProactiveWatcher = nil
        lastProactiveDotRow = nil
    }

    private static func normalizeDotQuestion(_ text: String) -> String {
        text.trimmingCharacters(in: .whitespacesAndNewlines)
            .trimmingCharacters(in: CharacterSet(charactersIn: "，。？！、,.?!:：;；"))
            .trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private func watchInlineDotReply(nonce: String, surface: DotSurface, question: String, target: TypingTarget) {
        inlineDotReader?.cancel()
        inlineDotReading = true
        let maxChars = min(ManualDotText.limit, max(20, savedDotLimit))
        let deadline = Date().addingTimeInterval(150)
        let targetNorm = Self.normalizeDotQuestion(question)
        inlineDotReader = Task { @MainActor [weak self] in
            defer { self?.inlineDotReading = false }
            var gate = DotFinalGate(question)
            var budget = DotRenderBudget(remaining: 240)
            var reportedInterim = false
            var seenQuestion = false
            var lastDiag = "等待页面更新"
            var followUpUntil = deadline
            while !Task.isCancelled, Date() < min(deadline, followUpUntil) {
                try? await Task.sleep(for: .milliseconds(250))
                guard !Task.isCancelled, let self, self.running, !self.stopping, !self.manualDotRunning else { return }
                do {
                    let row = try surface.readWithCount(target.field)
                    if row == nil { lastDiag = "等待回复完成" }
                    let rowMatches = row.map {
                        $0.0 == gate.question || (!targetNorm.isEmpty && Self.normalizeDotQuestion($0.0) == targetNorm)
                    } ?? false
                    if rowMatches { seenQuestion = true }
                    if row != nil, !rowMatches {
                        if seenQuestion { return }
                        lastDiag = "等待新问题气泡渲染"
                        // Dot has not rendered the newly submitted user bubble yet; keep waiting.
                        continue
                    }
                    let wasEmitted = gate.emittedAny
                    if let text = gate.observe(user: rowMatches ? gate.question : row?.0,
                                               answer: row?.1, complete: row != nil,
                                               assistantCount: row?.2 ?? 1, maxChars: maxChars) {
                        guard !Task.isCancelled, self.running, !self.stopping else { return }
                        if let latest = DotSurface.latestAssistantRow(target.field)?.0 {
                            self.lastProactiveDotRow = latest
                        }
                        if let directInput = self.directInput {
                            let b64 = Data(text.utf8).base64EncodedString()
                            try? directInput.write(contentsOf: Data("CODEX_DOT_REPLY:\(nonce):\(b64)\n".utf8))
                            self.log("Dot 收到回复（\(text.count) 字）· 正在合成播报")
                        }
                        followUpUntil = min(deadline, Date().addingTimeInterval(wasEmitted ? 45 : 120))
                        continue
                    }
                    if gate.waitingAfterInterim && !reportedInterim {
                        reportedInterim = true
                        self.log("Dot 收到过渡提示 · 继续等待最终回复")
                    }
                } catch {
                    let failure = error as? DotSurface.Failure ?? .ambiguous
                    lastDiag = failure.rawValue
                    if budget.retry(failure) {
                        if !gate.emittedAny { gate = DotFinalGate(question) }
                        continue
                    }
                    self.log("Dot 动态提取已停止 · \(failure.rawValue)")
                    return
                }
            }
            if !Task.isCancelled, let self, self.running, !self.stopping, !gate.emittedAny {
                self.log("Dot 等待回复超时（\(lastDiag)）")
            }
        }
    }

    private func watchMuseReply(nonce: String, window: AXUIElement, anchor: AXUIElement?) {
        noteMuseActivity()
        inlineDotReader?.cancel()
        inlineDotReading = true
        let maxChars = min(ManualDotText.limit, max(20, savedDotLimit))
        let deadline = Date().addingTimeInterval(110)
        inlineDotReader = Task { @MainActor [weak self] in
            defer { self?.inlineDotReading = false }
            var emittedCount = 0
            var emittedTexts = Set<String>()
            var pendingKey: String?
            var stableCount = 0
            var followUpUntil = deadline
            while !Task.isCancelled, Date() < min(deadline, followUpUntil) {
                try? await Task.sleep(for: .milliseconds(350))
                guard !Task.isCancelled, let self, self.running, !self.stopping else { return }
                let rows = MuseSurface.newAssistantRows(in: window, after: anchor)
                guard rows.count > emittedCount else {
                    pendingKey = nil
                    stableCount = 0
                    continue
                }
                let (_, rawText) = rows[emittedCount]
                guard let text = ManualDotText.voiceSummary(rawText, maxChars: maxChars) else {
                    emittedCount += 1
                    continue
                }
                if pendingKey == text {
                    stableCount += 1
                } else {
                    pendingKey = text
                    stableCount = 1
                }
                if stableCount >= 2 {
                    emittedCount += 1
                    pendingKey = nil
                    stableCount = 0
                    if emittedTexts.insert(text).inserted, let directInput = self.directInput {
                        let b64 = Data(text.utf8).base64EncodedString()
                        try? directInput.write(contentsOf: Data("CODEX_DOT_REPLY:\(nonce):\(b64)\n".utf8))
                        self.log("Muse 收到回复（\(text.count) 字）· 正在合成播报")
                        followUpUntil = min(deadline, Date().addingTimeInterval(emittedTexts.count == 1 ? 45 : 35))
                    }
                }
            }
        }
    }

    private func startDotProactiveWatcher() {
        stopDotProactiveWatcher()
        guard savedDotProactive else { return }
        if let target = typingTarget, target.isDotEditor {
            lastProactiveDotRow = DotSurface.latestAssistantRow(target.field)?.0
        }
        let maxChars = min(ManualDotText.limit, max(20, savedDotLimit))
        log("Dot 主动提醒监听已开启 · 定时/推送消息将自动播报")
        dotProactiveWatcher = Task { @MainActor [weak self] in
            var pendingRow: AXUIElement?
            var pendingText: String?
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(1500))
                guard !Task.isCancelled, let self, self.running, !self.stopping else { return }
                guard let currentTarget = self.typingTarget,
                      self.manualDotRunning ? self.matchesDotList(currentTarget) : currentTarget.isDotEditor else {
                    self.lastProactiveDotRow = nil
                    pendingRow = nil
                    pendingText = nil
                    continue
                }
                // Never interfere with active PTT dictation or an active Q&A turn.
                if self.handsFreeActive || self.preparingDoubao || self.manualDotTurn != nil || self.inlineDotReading {
                    if let latest = DotSurface.latestAssistantRow(currentTarget.field)?.0 {
                        self.lastProactiveDotRow = latest
                    }
                    pendingRow = nil
                    pendingText = nil
                    continue
                }
                guard let (row, rawText) = DotSurface.latestAssistantRow(currentTarget.field) else {
                    pendingRow = nil
                    pendingText = nil
                    continue
                }
                if self.lastProactiveDotRow == nil {
                    self.lastProactiveDotRow = row
                    pendingRow = nil
                    pendingText = nil
                    continue
                }
                if let last = self.lastProactiveDotRow, CFEqual(row, last) {
                    pendingRow = nil
                    pendingText = nil
                    continue
                }
                guard let text = ManualDotText.voiceSummary(rawText, maxChars: maxChars) else {
                    continue
                }
                if let prevRow = pendingRow, CFEqual(row, prevRow), pendingText == text {
                    self.lastProactiveDotRow = row
                    pendingRow = nil
                    pendingText = nil
                    if let directInput = self.directInput {
                        let b64 = Data(text.utf8).base64EncodedString()
                        let prefix = self.manualDotRunning ? "DOT_PUSH:" : "CODEX_DOT_PUSH:"
                        try? directInput.write(contentsOf: Data("\(prefix)\(b64)\n".utf8))
                        self.log("Dot 检测到主动提醒 · 已提交播报")
                    }
                } else {
                    pendingRow = row
                    pendingText = text
                }
            }
        }
    }
    @Published var manualDotGroup = ""
    @Published private(set) var manualDotRunning = false
    @Published private(set) var manualDotTurn: ManualDotTicket?
    @Published private(set) var manualDotStatus = ""
    private var activeDotGroup = ""
    private var advertisedDotNonce: String?
    private var captureDotNonce: String?
    private var awaitingDotNonce: String?
    private var manualDotConfirmedDraft = ""
    private var dotPicker: DotFocusPicker?
    private var dotSelectedEditor: TypingTarget?
    private let dotPreview = AVSpeechSynthesizer()
    private var advertisedCodexReply: String?
    private var captureCodexReply: String?
    private var preparedCodexReply: Bool?
    private var directInput: FileHandle?
    private var typingTask: Task<Void, Never>?
    private var draftSnapshot: DraftSnapshot?
    private var fnHeld = false
    private var handsFreeActive = false
    private var handsFreeRetryText: String?
    private var needsComposerForceClick = false
    private var draftWatch: Task<Void, Never>?
    private var directEndPhrase = "完毕"
    private var desiredTargetApp: TypingApp?
    @Published private(set) var selectingTypingTarget = false
    @Published private(set) var offerManualTypingTarget = false
    @Published private(set) var missingTargetApp: TypingApp?
    @Published private(set) var missingTargetClosedMidSession = false
    @Published private(set) var typingMode = false
    @Published private(set) var savedDraft: String?
    @Published private(set) var activeChannelName: String?
    @Published private(set) var museMemoryMB: Double?
    @Published private(set) var restartingMuse = false
    private var museWatchTask: Task<Void, Never>?
    private var lastMuseActivityAt: Date = .distantPast
    private var lastMuseAutoRestartAt: Date = .distantPast
    private var restartingMuseInternally = false

    func noteMuseActivity() {
        lastMuseActivityAt = Date()
    }

    func startMuseMemoryMonitor() {
        guard museWatchTask == nil else { return }
        museWatchTask = Task { @MainActor [weak self] in
            try? await Task.sleep(for: .seconds(3))
            while !Task.isCancelled {
                guard let self else { return }
                await self.checkMuseMemory(allowAutoRestart: true)
                try? await Task.sleep(for: .seconds(60))
            }
        }
    }

    func restartMuseNow() {
        Task { @MainActor [weak self] in
            guard let self else { return }
            await self.restartMuse(background: false, reason: "手动重启 Muse 释放内存")
        }
    }

    private func checkMuseMemory(allowAutoRestart: Bool) async {
        let museApp = NSRunningApplication.runningApplications(withBundleIdentifier: "com.meta.endo")
            .first(where: { !$0.isTerminated })
        guard let museApp else {
            museMemoryMB = nil
            return
        }
        let launchSec = museApp.launchDate?.timeIntervalSince1970
        let safariLaunchSec = NSRunningApplication.runningApplications(withBundleIdentifier: "com.apple.Safari")
            .first(where: { !$0.isTerminated })?.launchDate?.timeIntervalSince1970
        let measured = await Task.detached(priority: .utility) {
            Self.measureMuseMemoryMB(museLaunchSec: launchSec, safariLaunchSec: safariLaunchSec)
        }.value
        museMemoryMB = measured
        guard allowAutoRestart, !restartingMuseInternally, let mb = measured else { return }
        let enabled = UserDefaults.standard.object(forKey: "pttMuseAutoRestartEnabled") as? Bool ?? true
        guard enabled else { return }
        let storedThreshold = UserDefaults.standard.integer(forKey: "pttMuseRestartThresholdMB")
        let thresholdMB = Double(storedThreshold > 0 ? storedThreshold : 1228)
        guard mb >= thresholdMB else { return }
        // Guardrails: only restart when Muse has been running >= 3 min, is in background,
        // no voice/reply session is active, idle >= 90s, and cooldown >= 15 min.
        let now = Date()
        if let launched = museApp.launchDate, now.timeIntervalSince(launched) < 180 { return }
        if NSWorkspace.shared.frontmostApplication?.bundleIdentifier == "com.meta.endo" { return }
        if inlineDotReading || preparingDoubao || handsFreeActive { return }
        if now.timeIntervalSince(lastMuseActivityAt) < 90 { return }
        if now.timeIntervalSince(lastMuseAutoRestartAt) < 900 { return }
        let gbStr = String(format: "%.2f", mb / 1024.0)
        let thStr = String(format: "%.1f", thresholdMB / 1024.0)
        await restartMuse(background: true, reason: "Muse 后台空闲内存已达 \(gbStr) GB（阈值 \(thStr) GB）· 自动静默重启释放内存")
    }

    private func restartMuse(background: Bool, reason: String) async {
        guard !restartingMuseInternally else { return }
        restartingMuseInternally = true
        restartingMuse = true
        defer {
            restartingMuseInternally = false
            restartingMuse = false
        }
        log(reason)
        let runningApps = NSRunningApplication.runningApplications(withBundleIdentifier: "com.meta.endo")
            .filter { !$0.isTerminated }
        for app in runningApps {
            _ = app.terminate()
        }
        let quitDeadline = Date().addingTimeInterval(4.0)
        while Date() < quitDeadline && Self.isAppRunning(bundleIdentifier: "com.meta.endo") {
            try? await Task.sleep(for: .milliseconds(150))
        }
        if Self.isAppRunning(bundleIdentifier: "com.meta.endo") {
            for app in NSRunningApplication.runningApplications(withBundleIdentifier: "com.meta.endo") where !app.isTerminated {
                _ = app.forceTerminate()
            }
            try? await Task.sleep(for: .milliseconds(400))
        }
        if typingTarget?.targetApp?.isMuse == true {
            needsComposerForceClick = true
            if desiredTargetApp == nil {
                desiredTargetApp = typingTarget?.targetApp
            }
        }
        guard let appURL = NSWorkspace.shared.urlForApplication(withBundleIdentifier: "com.meta.endo") else {
            log("未找到 Muse 安装路径，无法自动重新打开")
            return
        }
        let config = NSWorkspace.OpenConfiguration()
        config.activates = !background
        do {
            _ = try await NSWorkspace.shared.openApplication(at: appURL, configuration: config)
            if background { lastMuseAutoRestartAt = Date() }
            try? await Task.sleep(for: .seconds(3))
            await checkMuseMemory(allowAutoRestart: false)
            if let afterMB = museMemoryMB {
                log(String(format: "Muse 已重启完成 · 当前内存约 %.2f GB", afterMB / 1024.0))
            } else {
                log("Muse 已重启完成")
            }
        } catch {
            log("自动重新打开 Muse 失败：\(error.localizedDescription)")
        }
    }

    private nonisolated static func physFootprintMB(pid: Int32) -> Double? {
        var rusage = rusage_info_v4()
        let rc = withUnsafeMutablePointer(to: &rusage) {
            $0.withMemoryRebound(to: rusage_info_t?.self, capacity: 1) {
                proc_pid_rusage(pid, RUSAGE_INFO_V4, $0)
            }
        }
        guard rc == 0 else { return nil }
        return Double(rusage.ri_phys_footprint) / 1_048_576.0
    }

    private nonisolated static func measureMuseMemoryMB(museLaunchSec: TimeInterval?, safariLaunchSec: TimeInterval?) -> Double? {
        let task = Process()
        task.executableURL = URL(fileURLWithPath: "/bin/ps")
        task.arguments = ["-axo", "pid=,lstart=,command="]
        let out = Pipe()
        task.standardOutput = out
        task.standardError = FileHandle.nullDevice
        do {
            try task.run()
            let data = out.fileHandleForReading.readDataToEndOfFile()
            task.waitUntilExit()
            guard task.terminationStatus == 0, let text = String(data: data, encoding: .utf8) else { return nil }
            let df = DateFormatter()
            df.locale = Locale(identifier: "en_US_POSIX")
            df.dateFormat = "EEE MMM d HH:mm:ss yyyy"
            var totalMB: Double = 0
            var foundMuse = false
            for rawLine in text.split(separator: "\n") {
                let line = rawLine.trimmingCharacters(in: .whitespaces)
                if line.isEmpty { continue }
                let tokens = line.split(maxSplits: 6, omittingEmptySubsequences: true, whereSeparator: { $0.isWhitespace })
                guard tokens.count >= 7, let pid = Int32(tokens[0]) else { continue }
                let cmd = String(tokens[6])
                if cmd.contains("/Applications/Muse.app/Contents/MacOS/Muse")
                    || (cmd.contains("EndoCrashpadHandler") && cmd.contains("com.meta.endo")) {
                    foundMuse = true
                    totalMB += physFootprintMB(pid: pid) ?? 0
                } else if cmd.contains("com.apple.WebKit.WebContent.xpc")
                            && !cmd.contains("EnhancedSecurity"),
                          let museLaunchSec {
                    let lstart = tokens[1...5].joined(separator: " ")
                    if let procDate = df.date(from: lstart) {
                        let procSec = procDate.timeIntervalSince1970
                        let deltaMuse = abs(procSec - museLaunchSec)
                        if deltaMuse <= 15 {
                            if let safariLaunchSec, abs(procSec - safariLaunchSec) < deltaMuse {
                                continue
                            }
                            totalMB += physFootprintMB(pid: pid) ?? 0
                        }
                    }
                }
            }
            return foundMuse ? totalMB : nil
        } catch {
            return nil
        }
    }

    static func isAppRunning(bundleIdentifier: String) -> Bool {
        NSRunningApplication.runningApplications(withBundleIdentifier: bundleIdentifier)
            .contains { !$0.isTerminated }
    }

    func dismissMissingTargetAlert() {
        missingTargetApp = nil
        missingTargetClosedMidSession = false
    }

    private func clearMissingTargetAlert() {
        if missingTargetApp != nil || missingTargetClosedMidSession {
            missingTargetApp = nil
            missingTargetClosedMidSession = false
        }
    }

    private func alertMissingTarget(_ app: TypingApp, closedMidSession: Bool, statusMessage: String, logMessage: String? = nil) {
        missingTargetApp = app
        missingTargetClosedMidSession = closedMidSession
        status = statusMessage
        log(logMessage ?? statusMessage)
        playFeedbackSound("Basso")
        NSApp.requestUserAttention(closedMidSession ? .criticalRequest : .informationalRequest)
    }

    private var lastAutoLaunchAt: [String: Date] = [:]

    private enum AutoLaunchResult {
        case launched
        case coolingDown
        case notInstalled
    }

    private func autoLaunchTargetAppIfNeeded(_ app: TypingApp) -> AutoLaunchResult {
        guard NSWorkspace.shared.urlForApplication(withBundleIdentifier: app.bundleIdentifier) != nil else {
            return .notInstalled
        }
        let now = Date()
        if let prev = lastAutoLaunchAt[app.bundleIdentifier], now.timeIntervalSince(prev) < 8.0 {
            return .coolingDown
        }
        lastAutoLaunchAt[app.bundleIdentifier] = now
        openTargetApp(app)
        return .launched
    }

    func openTargetApp(_ app: TypingApp) {
        guard let appURL = NSWorkspace.shared.urlForApplication(withBundleIdentifier: app.bundleIdentifier) else {
            status = "未找到 \(app.label) 安装路径 · 请手动打开"
            log(status)
            playFeedbackSound("Basso")
            return
        }
        let config = NSWorkspace.OpenConfiguration()
        config.activates = true
        NSWorkspace.shared.openApplication(at: appURL, configuration: config) { [weak self] _, error in
            Task { @MainActor in
                guard let self else { return }
                if let error {
                    self.status = "打开 \(app.label) 失败：\(error.localizedDescription)"
                    self.log(self.status)
                    self.playFeedbackSound("Basso")
                } else {
                    self.log("正在打开 \(app.label) · 请进入目标聊天窗口")
                }
            }
        }
    }

    func handleWorkspaceAppTerminated(_ app: NSRunningApplication) {
        guard let bid = app.bundleIdentifier, !Self.isAppRunning(bundleIdentifier: bid) else { return }
        if bid == "com.meta.endo" && restartingMuseInternally { return }
        guard running && typingMode else { return }
        let activeApp = desiredTargetApp ?? typingTarget?.targetApp ?? TypingApp.matching(bundleIdentifier: typingTarget?.app.bundleIdentifier)
        if let activeApp, activeApp.bundleIdentifier == bid {
            alertMissingTarget(
                activeApp,
                closedMidSession: true,
                statusMessage: "⚠️ \(activeApp.label) 已被关闭 · 请重新打开目标聊天",
                logMessage: "⚠️ 检测到 \(activeApp.label) 已被关闭，请重新打开目标聊天后继续（打开后下次按键会自动重连）"
            )
        } else if let otherApp = TypingApp.matching(bundleIdentifier: bid) {
            log("提示：\(otherApp.label) 已被关闭（切到对应群前请重新打开）")
        }
    }

    func handleWorkspaceAppLaunched(_ app: NSRunningApplication) {
        guard let bid = app.bundleIdentifier,
              let missing = missingTargetApp,
              missing.bundleIdentifier == bid else { return }
        let wasMidSession = missingTargetClosedMidSession
        clearMissingTargetAlert()
        if running && typingMode {
            status = "\(missing.label) 已重新打开 · 正在切到前台并绑定输入框"
            log("已检测到 \(missing.label) 重新打开 · 正在切到前台并自动绑定输入框")
            playFeedbackSound("Pop")
            Task { @MainActor [weak self] in
                for _ in 0..<8 {
                    try? await Task.sleep(for: .milliseconds(500))
                    guard let self, self.running, !self.stopping,
                          self.desiredTargetApp?.bundleIdentifier == bid else { return }
                    _ = app.activate(options: [.activateAllWindows, .activateIgnoringOtherApps])
                    if case .ready(let newTarget) = await TypingTarget.currentComposer(for: missing) {
                        guard self.running, !self.stopping,
                              self.desiredTargetApp?.bundleIdentifier == bid else { return }
                        self.typingTarget = newTarget
                        self.staleAntigravityDraft = nil
                        self.nativeSegments.removeAll()
                        self.lastNativeEdit = nil
                        self.handsFreeRetryText = nil
                        self.status = "已自动切换到 \(missing.label)"
                        self.log("已自动切换到新打开的 \(missing.label) 窗口")
                        return
                    }
                }
            }
        } else if !wasMidSession {
            status = "\(missing.label) 已打开 · 请进入目标聊天后点「启动」"
            log("已检测到 \(missing.label) 启动 · 请进入目标聊天后点「启动」")
        }
    }

    func copySavedDraft() {
        guard let savedDraft else { return }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(savedDraft, forType: .string)
        status = "已复制备份草稿"
    }

    func reserve(_ mode: InputMode) -> Bool {
        guard inputMode == nil, !running, !selectingTypingTarget else { return false }
        inputMode = mode
        return true
    }

    func release(_ mode: InputMode) {
        if inputMode == mode && !running { inputMode = nil }
    }

    func selectTypingTarget(forSelectionID selectionID: String, root: URL,
                            onChannelResolved: @MainActor @escaping (GroupChannel) -> Void,
                            onReady: @MainActor @escaping (TypingTarget) -> Void) {
        if manualDotEnabled {
            chooseManualDotEditor(onReady: onReady)
            return
        }
        guard reserve(.direct) else { return }
        guard AXIsProcessTrusted() else {
            needsAccessibility = true
            status = "实时打字需要辅助功能权限"
            release(.direct)
            return
        }
        selectingTypingTarget = true
        offerManualTypingTarget = false
        clearMissingTargetAlert()
        let label = TypingApp.selectionLabel(for: selectionID)
        status = selectionID == "auto" ? "正在读取当前群名并定位目标输入框" : "正在定位当前 \(label) 聊天的输入框"
        Task { @MainActor in
            var resolvedChannel: String?
            var resolvedApp = TypingApp.resolve(selectionID: selectionID, channelName: nil)
            if selectionID == "auto" {
                let channel = await Task.detached(priority: .utility) { GroupChannel.read(from: root) }.value
                resolvedChannel = channel.name
                onChannelResolved(channel)
                resolvedApp = TypingApp.resolve(selectionID: selectionID, channelName: channel.name)
                if let app = resolvedApp, let channelName = channel.name {
                    self.log("已按当前群名「\(channelName)」匹配目标：\(app.label)")
                } else {
                    selectingTypingTarget = false
                    if let channelName = channel.name {
                        status = "当前群「\(channelName)」未匹配任何目标客户端"
                        self.log("当前群「\(channelName)」未匹配目标客户端，请在「连接与音频 → 管理目标」添加映射或手动选择目标")
                    } else {
                        status = channel.detail ?? "未读到当前群名 · 请切换目标客户端或刷新通道"
                        self.log(status)
                    }
                    offerManualTypingTarget = true
                    release(.direct)
                    return
                }
            }
            guard let app = resolvedApp else {
                selectingTypingTarget = false
                offerManualTypingTarget = true
                release(.direct)
                return
            }
            status = "正在定位当前 \(app.label) 聊天的输入框"
            if app.id == TypingApp.codex.id, let group = savedDotGroup {
                if selectionID != "auto" {
                    let channel = await Task.detached(priority: .utility) { GroupChannel.read(from: root) }.value
                    resolvedChannel = channel.name
                    onChannelResolved(channel)
                }
                guard resolvedChannel == group, let pinned = await TypingTarget.openDot() else {
                    selectingTypingTarget = false
                    if resolvedChannel == group && !Self.isAppRunning(bundleIdentifier: app.bundleIdentifier) {
                        alertMissingTarget(
                            app,
                            closedMidSession: false,
                            statusMessage: "\(app.label) 未运行 · 请先打开 \(app.label)（Dot）并确认输入框为空"
                        )
                    } else {
                        status = resolvedChannel == group ? "Dot 未启动 · 请打开 Dot 并确认输入框为空" : "Dot 未启动 · 当前群与 Codex 设置不符"
                        log(status)
                    }
                    release(.direct)
                    return
                }
                selectingTypingTarget = false
                onReady(pinned)
                return
            }
            var result = await TypingTarget.currentComposer(for: app)
            if case .unavailable = result {
                switch autoLaunchTargetAppIfNeeded(app) {
                case .launched, .coolingDown:
                    status = "正在自动打开 \(app.label) · 等待聊天窗口就绪…"
                    log("检测到 \(app.label) 未运行 · 正在自动打开并等待窗口就绪…")
                    for _ in 0..<12 {
                        try? await Task.sleep(for: .milliseconds(500))
                        guard !Task.isCancelled else { break }
                        let retry = await TypingTarget.currentComposer(for: app)
                        if case .ready = retry {
                            result = retry
                            break
                        }
                    }
                case .notInstalled:
                    break
                }
            }
            selectingTypingTarget = false
            switch result {
            case .ready(let target):
                clearMissingTargetAlert()
                if target.clipboardCompat {
                    self.log("\(app.label) 未暴露标准输入框，已启用兼容模式（请确保光标停留在聊天输入框内）")
                }
                onReady(target)
                return
            case .unavailable:
                alertMissingTarget(
                    app,
                    closedMidSession: false,
                    statusMessage: "\(app.label) 正在启动或未就绪 · 请待窗口打开后再点「启动」",
                    logMessage: "⚠️ \(app.label) 尚未就绪 · 请待 \(app.label) 聊天窗口打开后再点「启动」"
                )
            case .background:
                status = "未能将 \(app.label) 窗口切到前台"
                self.log(status)
            case .noComposer:
                status = "\(app.label) 已在前台 · 未确认聊天输入框"
                self.log("\(status)（\(TypingTarget.frontmostFocusDiagnostic())）")
            }
            offerManualTypingTarget = (missingTargetApp == nil)
            release(.direct)
        }
    }

    func selectTypingTarget(onReady: @MainActor @escaping (TypingTarget) -> Void) {
        if manualDotEnabled {
            chooseManualDotEditor(onReady: onReady)
            return
        }
        guard reserve(.direct) else { return }
        guard AXIsProcessTrusted() else {
            needsAccessibility = true
            status = "实时打字需要辅助功能权限"
            release(.direct)
            return
        }
        selectingTypingTarget = true
        status = "请在 6 秒内点一下目标输入框"
        Task { @MainActor in
            for _ in 0..<12 {
                TypingTarget.enableFrontmostWebAccessibility()
                try? await Task.sleep(for: .milliseconds(500))
            }
            selectingTypingTarget = false
            guard let target = TypingTarget.selectedField() else {
                status = "没有选到可输入文字的编辑框"
                self.log("\(status)（\(TypingTarget.frontmostFocusDiagnostic())）")
                release(.direct)
                return
            }
            offerManualTypingTarget = false
            onReady(target)
        }
    }

    private func chooseManualDotEditor(onReady: @MainActor @escaping (TypingTarget) -> Void) {
        guard reserve(.direct) else { return }
        guard ManualDotText.group(manualDotGroup) != nil else {
            status = "请先填已获准的测试群全名"
            manualDotStatus = status
            release(.direct)
            return
        }
        guard AXIsProcessTrusted() else {
            needsAccessibility = true
            status = TypingTarget.DotPickFailure.permission.message
            manualDotStatus = status
            release(.direct)
            return
        }
        selectingTypingTarget = true
        offerManualTypingTarget = false
        reportDotPicker("已打开选择小窗 · 还没启动监听")
        let picker = DotFocusPicker(lock: { [weak self] () -> String? in
            guard let self else { return "请重新打开选择小窗。" }
            switch TypingTarget.pickDotEditor() {
            case .success(let target):
                self.dotSelectedEditor = target
                self.reportDotPicker("已锁定 Dot 输入框 · 尚未启动监听")
                return nil
            case .failure(let why):
                self.dotSelectedEditor = nil
                self.reportDotPicker(why.message)
                return why.message
            }
        }, start: { [weak self] () -> String? in
            guard let self, let selected = self.dotSelectedEditor else { return TypingTarget.DotPickFailure.moved.message }
            if let why = selected.dotEmptyBlocker() {
                self.dotSelectedEditor = nil
                self.reportDotPicker(why.message)
                return why.message
            }
            self.dotSelectedEditor = nil
            self.dotPicker = nil
            self.selectingTypingTarget = false
            onReady(selected)
            return nil
        }, cancel: { [weak self] in
            guard let self else { return }
            self.dotSelectedEditor = nil
            self.dotPicker = nil
            self.selectingTypingTarget = false
            self.release(.direct)
            self.reportDotPicker("已取消选择 · 未启动监听")
        })
        dotPicker = picker
        picker.present()
    }

    private func reportDotPicker(_ message: String) {
        status = message
        manualDotStatus = message
        log(message)
    }

    func start(phrase: String, seconds: Int, options: [String], manualDictation: Bool, automaticDictation: Bool, thread: String?, typing: TypingTarget? = nil, handsFree: Bool = false) {
        let requestedMode: InputMode? = typing != nil ? .direct : (thread != nil ? .assisted : nil)
        guard process == nil, inputMode == requestedMode else { return }
        defer {
            if let requestedMode { release(requestedMode) }
        }
        guard phrase.range(of: #"^[\u3400-\u9fff]{2,12}$"#, options: .regularExpression) != nil else {
            status = "请输入 2–12 个汉字作为结束词"
            return
        }

        let root = Bundle.main.bundleURL.deletingLastPathComponent()
        let launcher = root.appendingPathComponent("tools/start_codex_voice.sh")
        guard FileManager.default.isExecutableFile(atPath: launcher.path) else {
            status = "找不到测试脚本，请把 App 放在项目根目录"
            return
        }

        let task = Process()
        let pipe = Pipe()
        replyDigest = nil
        advertisedCodexReply = nil
        captureCodexReply = nil
        preparedCodexReply = nil
        var env = ProcessInfo.processInfo.environment
        env.removeValue(forKey: "COMMVM_ARMED")
        env.removeValue(forKey: "COMMVM_MANUAL_DOT")
        env.removeValue(forKey: "COMMVM_DOT_EARLY_CHECK")
        env.removeValue(forKey: "COMMVM_DOT_PLAN")
        env.removeValue(forKey: "COMMVM_DOT_INBOUND")
        stopDotProactiveWatcher()
        inlineDotReader?.cancel()
        inlineDotReader = nil
        dotList = nil
        manualDotRunning = false
        activeDotGroup = ""
        advertisedDotNonce = nil
        clearManualDotReview()
        manualDotConfirmedDraft = ""
        let savedDot = !manualDotEnabled && typing?.pinnedManualDotEditor == true
        if manualDotEnabled || savedDot {
            guard let group = ManualDotText.group(savedDot ? (savedDotGroup ?? "") : manualDotGroup),
                  let typing, handsFree, automaticDictation, !manualDictation, typing.pinnedManualDotEditor,
                  typing.app.bundleIdentifier == TypingApp.codex.bundleIdentifier,
                  !typing.clipboardCompat,
                  FileManager.default.fileExists(atPath: root.appendingPathComponent(".ptt-runtime/avd-lab/use-live").path) else {
                status = "Dot 模式需要桌面 Dot 输入框、CommVM 实时取音和完整群名；未启动"
                manualDotStatus = status
                return
            }
            if let why = typing.dotEmptyBlocker() {
                reportDotPicker(why.message)
                return
            }
            if savedDot {
                guard let (list, _) = DotSurface.dotList(typing.field) else {
                    status = "Dot 窗口已变化，请重新启动"
                    return
                }
                if savedDotReplies {
                    guard armReplies, let savedReplyHash else { status = "请重新保存双向语音设置"; return }
                    env["COMMVM_DOT_PLAN"] = savedReplyHash
                } else {
                    env["COMMVM_DOT_INBOUND"] = "1"
                }
                dotList = list
                log(savedDotReplies ? "Dot 模式 · 连续双向语音" : "Dot 模式 · 单向听写，不回传")
            }
            env["COMMVM_MANUAL_DOT"] = group
            if effectiveDotMode == .automatic { env["COMMVM_DOT_EARLY_CHECK"] = "1" }
            activeDotGroup = group
            dotTurnUsed = false
            manualDotRunning = true
            manualDotStatus = "等待已确认来源群的本轮提问"
        } else if armReplies && typing != nil && handsFree {
            guard let savedReplyHash,
                  FileManager.default.fileExists(atPath: root.appendingPathComponent(".ptt-runtime/avd-lab/use-live").path) else {
                status = "回传需要保存绑定并启用 Android 实时入站"
                return
            }
            env["COMMVM_ARMED"] = savedReplyHash
        }
        task.environment = env
        task.executableURL = launcher
        task.currentDirectoryURL = root
        var mode = manualDictation ? ["--transcript-stdin"] : ["--seconds", String(thread == nil && typing == nil ? seconds : 0)]
        if automaticDictation { mode.append("--doubao-auto") }
        if let thread { mode += ["--send", "--thread", thread] }
        if typing != nil { mode.append("--live-typing") }
        if handsFree { mode.append("--hands-free") }
        task.arguments = mode + ["--end-phrase", phrase] + options.filter { !handsFree || $0 != "--long-capture" }
        typingTarget = typing
        desiredTargetApp = typing?.targetApp
        needsComposerForceClick = (typing != nil && !manualDotRunning)
        clearMissingTargetAlert()
        nativeSegments.removeAll()
        lastNativeEdit = nil
        nativeShortcutOptions = []
        for (index, flag) in options.enumerated() where ["--delete-phrase", "--remove-last-phrase", "--clear-phrase", "--undo-phrase"].contains(flag) {
            if options.indices.contains(index + 1) { nativeShortcutOptions += [flag, options[index + 1]] }
        }
        typingMode = typing != nil
        directEndPhrase = phrase
        draftSnapshot = nil
        handsFreeRetryText = nil
        savedDraft = nil
        if manualDictation {
            let input = Pipe()
            task.standardInput = input
            transcriptInput = input.fileHandleForWriting
        } else if typing != nil {
            let input = Pipe()
            task.standardInput = input
            directInput = input.fileHandleForWriting
        } else {
            task.standardInput = FileHandle.nullDevice
        }
        task.standardOutput = pipe
        task.standardError = pipe
        output = ""
        logEntries.removeAll()
        nextLogID = 0
        needsAccessibility = false
        formal = thread != nil
        status = typingMode ? "正在启动实时打字" : (formal ? "正在启动正式监听" : "正在启动测试")
        stopping = false
        running = true
        process = task

        do {
            try task.run()
        } catch {
            output = ""
            log(error.localizedDescription)
            status = "无法启动测试脚本"
            try? transcriptInput?.close()
            transcriptInput = nil
            try? directInput?.close()
            directInput = nil
            process = nil
            running = false
            if manualDotRunning { manualDotEnabled = false }
            stopDotProactiveWatcher()
            inlineDotReader?.cancel()
            inlineDotReader = nil
            manualDotRunning = false
            clearManualDotReview()
            return
        }
        if savedDotProactive && ((savedDot && savedDotReplies) || (!savedDot && armReplies)) {
            startDotProactiveWatcher()
        }
        beginKeepAwake()

        // Read on a single worker to preserve log order and split UTF-8 only at line boundaries.
        DispatchQueue.global(qos: .utility).async { [weak self] in
            var pending = Data()
            while true {
                let data = pipe.fileHandleForReading.availableData
                if data.isEmpty { break }
                pending.append(data)
                if let newline = pending.lastIndex(of: 10) {
                    let end = pending.index(after: newline)
                    let lines = String(decoding: pending[..<end], as: UTF8.self)
                    pending.removeSubrange(..<end)
                    DispatchQueue.main.async { self?.append(lines) }
                }
            }
            let tail = String(decoding: pending, as: UTF8.self)
            task.waitUntilExit()
            let succeeded = task.terminationStatus == 0
            Task { @MainActor in
                guard let self else { return }
                self.append(tail)
                if self.output.contains("未能恢复模拟器音量") {
                    self.status = "未能恢复模拟器音量 · 请查看日志"
                } else if self.stopping {
                    self.status = self.typingMode ? "实时打字已停止" : (self.formal ? "正式监听已停止" : "测试已停止")
                } else if succeeded {
                    self.status = self.formal ? "正式监听已结束" : "测试结束"
                } else if self.output.contains("豆包 Fn 工具需要 macOS 辅助功能权限") {
                    self.needsAccessibility = true
                    self.status = "豆包自动听写需要辅助功能权限"
                } else if self.output.contains("BlockingIOError") {
                    self.status = "已有 PTT 监听在运行，请先结束该监听"
                } else {
                    self.status = self.formal ? "正式监听失败，请查看日志" : "测试失败，请查看下方日志"
                }
                self.preparingDoubao = false
                let pendingTyping = self.typingTask
                pendingTyping?.cancel()
                await pendingTyping?.value
                _ = await self.endNativeInput()
                self.handsFreeActive = false
                self.handsFreeRetryText = nil
                if self.manualDotRunning { self.manualDotEnabled = false }
                self.stopDotProactiveWatcher()
                self.inlineDotReader?.cancel()
                self.inlineDotReader = nil
                self.manualDotRunning = false
                self.manualDotConfirmedDraft = ""
                self.clearManualDotReview()
                try? self.directInput?.close()
                self.directInput = nil
                self.typingTarget = nil
                self.desiredTargetApp = nil
                self.clearMissingTargetAlert()
                try? self.transcriptInput?.close()
                self.transcriptInput = nil
                self.process = nil
                self.endKeepAwake()
                self.running = false
                self.inputMode = nil
            }
        }


    }

    func openAccessibilitySettings() {
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility") {
            NSWorkspace.shared.open(url)
        }
    }

    private func beginKeepAwake() {
        guard keepAwakeActivity == nil else { return }
        keepAwakeActivity = ProcessInfo.processInfo.beginActivity(
            options: [.idleDisplaySleepDisabled, .idleSystemSleepDisabled, .userInitiated],
            reason: "CommAgent listening for PTT voice"
        )
    }

    private func endKeepAwake() {
        guard let activity = keepAwakeActivity else { return }
        ProcessInfo.processInfo.endActivity(activity)
        keepAwakeActivity = nil
    }

    func stop() {
        guard !stopping, let process, process.isRunning else { return }
        stopping = true
        endKeepAwake()
        clearManualDotReview()
        let pendingTyping = typingTask
        pendingTyping?.cancel()
        status = typingMode ? "正在停止实时打字" : (formal ? "正在停止正式监听" : "正在停止测试")
        Task { @MainActor in
            await pendingTyping?.value
            _ = await self.endNativeInput()
            if let transcriptInput {
                // The manually entered transcript mode exits when its input pipe closes.
                try? transcriptInput.close()
                self.transcriptInput = nil
            } else if process.isRunning {
                process.terminate()
            }
        }
    }

    func submitDictation(_ text: String) -> Bool {
        guard !stopping, process?.isRunning == true, let transcriptInput else { return false }
        let segment = text.split(whereSeparator: \.isNewline).joined(separator: " ")
            .trimmingCharacters(in: .whitespaces)
        guard !segment.isEmpty else { return false }
        do {
            try transcriptInput.write(contentsOf: Data((segment + "\n").utf8))
            return true
        } catch {
            status = "无法加入听写文本"
            return false
        }
    }

    func copyLogs() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(output, forType: .string)
        status = "已复制日志"
    }

    private let logFileQueue = DispatchQueue(label: "local.ptt.commagent.log", qos: .utility)
    private lazy var logFileURL: URL = {
        let dir = Bundle.main.bundleURL.deletingLastPathComponent().appendingPathComponent(".ptt-runtime", isDirectory: true)
        return dir.appendingPathComponent("commagent.log")
    }()
    private let logDateStamp: DateFormatter = {
        let f = DateFormatter()
        f.dateFormat = "yyyy-MM-dd"
        return f
    }()

    private func log(_ message: String) {
        let now = Date()
        let stamp = logClock.string(from: now)
        let day = logDateStamp.string(from: now)
        var diskLines: [String] = []
        for line in message.split(whereSeparator: \.isNewline) {
            let formatted = "[\(stamp)] \(line)"
            output += formatted + "\n"
            nextLogID += 1
            logEntries.append(LogEntry(id: nextLogID, text: formatted))
            diskLines.append("\(day) \(formatted)\n")
        }
        if output.count > 40_000 { output = String(output.suffix(40_000)) }
        if logEntries.count > 180 { logEntries.removeFirst(logEntries.count - 180) }
        if !diskLines.isEmpty {
            let payload = Data(diskLines.joined().utf8)
            let url = logFileURL
            logFileQueue.async {
                let fm = FileManager.default
                try? fm.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
                if let attrs = try? fm.attributesOfItem(atPath: url.path),
                   let size = attrs[.size] as? UInt64, size > 2_097_152 {
                    let backup = url.appendingPathExtension("1")
                    try? fm.removeItem(at: backup)
                    try? fm.moveItem(at: url, to: backup)
                }
                if fm.fileExists(atPath: url.path), let fh = try? FileHandle(forWritingTo: url) {
                    defer { try? fh.close() }
                    _ = try? fh.seekToEnd()
                    try? fh.write(contentsOf: payload)
                } else {
                    try? payload.write(to: url, options: .atomic)
                }
            }
        }
    }

    private func logFirstText(_ text: String) {
        guard !loggedFirstText, !text.isEmpty else { return }
        loggedFirstText = true
        log("首次检测到文字上屏")
    }

    private func append(_ text: String) {
        var visible = text
        if typingMode {
            visible = text.split(separator: "\n", omittingEmptySubsequences: false).compactMap { line in
                switch line {
                case "PTT_DIRECT_BEGIN":
                    loggedFirstText = false
                    startNativeDictation()
                case "PTT_DIRECT_RETRY_BEGIN": startNativeDictation(isRetry: true)
                case "PTT_DIRECT_RETRY_CHECK": confirmRetryDraft()
                case "PTT_HANDSFREE_BEGIN":
                    if manualDotRunning && dotList != nil && advertisedDotNonce == nil {
                        skipNativeDictation("Dot 未确认来源群或本轮按键 · 已跳过")
                        return nil
                    }
                    if manualDotRunning && dotList == nil && dotSingleTurn {
                        guard !dotTurnUsed, advertisedDotNonce != nil else {
                            stop()
                            return nil
                        }
                        dotTurnUsed = true
                    }
                    clearManualDotReview()
                    captureDotNonce = advertisedDotNonce
                    advertisedDotNonce = nil
                    captureCodexReply = advertisedCodexReply
                    advertisedCodexReply = nil
                    preparedCodexReply = nil
                    loggedFirstText = false
                    startNativeDictation(handsFree: true)
                case "PTT_DIRECT_END": finishNativeDictation(allowEnding: true)
                case "PTT_DIRECT_END_MORE": finishNativeDictation(allowEnding: false)
                case "PTT_DIRECT_END_EMPTY": finishNativeDictation(allowEnding: false, fastEmptyExit: true)
                default:
                    if line.hasPrefix("PTT_DOT_") {
                        acceptDotControl(String(line))
                        return nil
                    }
                    if line.hasPrefix("PTT_REPLY_SOURCE:") {
                        let nonce = String(line.dropFirst("PTT_REPLY_SOURCE:".count))
                        advertisedCodexReply = CodexReplyWire.validNonce(nonce) ? nonce : nil
                        return nil
                    }
                    if line.hasPrefix("PTT_REPLY_PREPARED:") || line.hasPrefix("PTT_REPLY_UNAVAILABLE:") {
                        if let nonce = captureCodexReply {
                            if line == "PTT_REPLY_PREPARED:" + nonce { preparedCodexReply = true }
                            if line == "PTT_REPLY_UNAVAILABLE:" + nonce { preparedCodexReply = false }
                        }
                        return nil
                    }
                    if line.hasPrefix("PTT_SWITCH_GROUP:") {
                        advertisedDotNonce = nil
                        clearManualDotReview()
                        advertisedCodexReply = nil
                        captureCodexReply = nil
                        preparedCodexReply = nil
                        let groupName = String(line.dropFirst("PTT_SWITCH_GROUP:".count))
                        switchTypingTarget(forChannel: groupName)
                        return nil
                    }
                    return String(line)
                }
                return nil
            }.joined(separator: "\n")
        }
        if text.contains("PTT_DOUBAO_PREPARE\n") {
            if !stopping {
                preparingDoubao = true
                doubaoFocusRequest += 1
                status = "正在准备豆包听写"
            }
            visible = visible.replacingOccurrences(of: "PTT_DOUBAO_PREPARE\n", with: "")
        }
        if text.contains("PTT_DOUBAO_DONE\n") {
            preparingDoubao = false
            visible = visible.replacingOccurrences(of: "PTT_DOUBAO_DONE\n", with: "")
        }
        log(visible)
        if stopping { return }
        if text.contains("等待小米对讲机语音缓存") {
            status = "已待命 · BlueStacks 已静音"
        } else if text.contains("开始送入 Telemic") {
            status = "豆包正在听写 · Telemic"
        } else if text.contains("免按已待命") {
            status = "已待命 · 等待对讲语音"
        } else if text.contains("长段转写结束") {
            status = "长段转写结束 · 可单独说结束词"
        } else if text.contains("60 秒录音完成") {
            status = "长段录音完成 · 正在转写"
        } else if text.contains("长段录音开始") {
            status = "正在连续录制 60 秒"
        } else if text.contains("DRY RUN") {
            status = transcriptInput == nil ? "已识别结束词 · 正在监听" : "已识别结束词 · 等待听写"
        } else if text.contains("豆包正在听写") {
            status = "豆包正在听写"
        } else if text.contains("豆包未返回文字") || (status == "豆包正在听写" && text.contains("Transcript:")) {
            status = "正在监听 BlackHole 2ch"
        } else if text.contains("READY") {
            if let typingTarget {
                status = "实时打字 · \(typingTarget.name)"
            } else {
                status = transcriptInput == nil ? "正在监听 BlackHole 2ch" : "等待豆包听写"
            }
        }
    }

    private func clearManualDotReview() {
        dotReader?.cancel()
        dotReader = nil
        dotBaseline = nil
        extractedDotReply = nil
        awaitingDotNonce = nil
        captureDotNonce = nil
        manualDotTurn = nil
        if dotPreview.isSpeaking { dotPreview.stopSpeaking(at: .immediate) }
    }

    private func acceptDotControl(_ line: String) {
        guard manualDotRunning, running, !stopping else { return }
        if line.hasPrefix("PTT_DOT_SOURCE:") {
            let nonce = String(line.dropFirst("PTT_DOT_SOURCE:".count))
            advertisedDotNonce = CodexReplyWire.validNonce(nonce) ? nonce : nil
        } else if line.hasPrefix("PTT_DOT_TURN:") {
            let value = String(line.dropFirst("PTT_DOT_TURN:".count))
            if let ticket = ManualDotTicket.offered(value, awaiting: awaitingDotNonce, group: activeDotGroup) {
                awaitingDotNonce = nil
                manualDotTurn = ticket
                manualDotStatus = "本轮提问已按回车并核对输入框清空，等待你确认回复"
                watchDotReply(ticket)
            }
        } else if line.hasPrefix("PTT_DOT_RESET:") {
            let nonce = String(line.dropFirst("PTT_DOT_RESET:".count))
            if nonce == manualDotTurn?.nonce || nonce == awaitingDotNonce {
                clearManualDotReview()
                manualDotStatus = "上轮已作废：超时、切群或收到新提问"
            }
        }
    }

    func previewDotReply(_ draft: String) {
        guard let text = ManualDotText.selected(draft) else { return }
        guard !handsFreeActive, !preparingDoubao, AudioRoute.safeLocalPreview else {
            manualDotStatus = "请等听写结束并选用物理扬声器或耳机。未知、虚拟或聚合输出不试听。"
            return
        }
        dotPreview.stopSpeaking(at: .immediate)
        let voice = AVSpeechUtterance(string: text)
        voice.voice = AVSpeechSynthesisVoice(language: "zh-CN")
        dotPreview.speak(voice)
        manualDotStatus = "本机试听，未向群发射"
    }

    func cancelDotReply() {
        if let turn = manualDotTurn, let directInput, running, !stopping {
            try? directInput.write(contentsOf: Data("DOT_CANCEL:\(turn.nonce)\n".utf8))
        }
        clearManualDotReview()
        manualDotStatus = "本轮已放弃"
    }

    func returnDotReply(_ draft: String, confirmed: Bool, keepWatching: Bool = false, followUp: Bool = false) {
        guard manualDotRunning, running, !stopping, !handsFreeActive, !preparingDoubao,
              let directInput, let turn = manualDotTurn, turn.group == activeDotGroup,
              let command = (followUp
                             ? turn.followUpCommand(draft, confirmed: confirmed)
                             : turn.command(draft, confirmed: confirmed)) else {
            if !followUp {
                manualDotStatus = "没有可回传的已确认轮次，可仅试听"
            }
            return
        }
        if !keepWatching {
            clearManualDotReview()  // Cannot requeue on click, error, or uncertain send.
        }
        do {
            try directInput.write(contentsOf: Data(command.utf8))
            manualDotStatus = followUp
                ? "Dot 收到后续回复 · 已加入播报队列"
                : "已交给 CommVM 自检；不是实体机接收确认。失败不重发。"
        } catch {
            manualDotStatus = "回传请求未能写入，已取消"
        }
    }

    private func replyToCapture(_ ok: Bool, unchanged: Bool = false) {
        defer { replyDigest = nil }
        let response = ok && replyDigest != nil ? "OK:" + (replyDigest ?? "") : ok ? "OK" : (unchanged ? "NO_TEXT" : "SKIP")
        try? directInput?.write(contentsOf: Data((response + "\n").utf8))
    }

    private func endNativeInput() async -> Bool {
        draftWatch?.cancel()
        draftWatch = nil
        if handsFreeActive {
            handsFreeActive = false
            let ended = await typingTarget?.pressHandsFreeShortcut() == true
            if ended {
                log("已按左 Option + 右 Shift 结束免按听写")
            } else {
                handsFreeActive = true
            }
            return ended
        }
        if fnHeld {
            fnHeld = false
            return typingTarget?.fn(false) == true
        }
        return true
    }

    private func playFeedbackSound(_ name: String) {
        guard UserDefaults.standard.object(forKey: "pttFeedbackSoundsEnabled") as? Bool ?? true else { return }
        if let sound = NSSound(named: NSSound.Name(name)) {
            sound.volume = 0.45
            sound.play()
        }
    }

    private func switchTypingTarget(forChannel channelName: String) {
        activeChannelName = channelName
        if manualDotRunning {
            let allowed = channelName == activeDotGroup && typingTarget?.pinnedManualDotEditor == true
            if !allowed { log("Dot 模式不切换输入框：已跳过其他群") }
            replyToCapture(allowed)
            return
        }
        let selectionID = UserDefaults.standard.string(forKey: "pttTargetSelection") ?? "auto"
        guard selectionID == "auto" else {
            log("群已切到「\(channelName)」，当前保持固定目标：\(TypingApp.selectionLabel(for: selectionID))")
            replyToCapture(true)
            return
        }
        guard let nextApp = TypingApp.matching(channelName: channelName) else {
            log("群「\(channelName)」未匹配任何已配置目标，保持原上屏目标")
            replyToCapture(false)
            return
        }
        if nextApp.id == TypingApp.codex.id && savedDotGroup != nil {
            log("已切到 Dot 群，请重新启动 Dot 模式")
            replyToCapture(false)
            stop()
            return
        }
        desiredTargetApp = nextApp
        if nextApp.isMuse { noteMuseActivity() }
        if let existing = typingTarget, existing.targetApp == nextApp,
           !existing.app.isTerminated, Self.isAppRunning(bundleIdentifier: nextApp.bundleIdentifier) {
            replyToCapture(true)
            return
        }
        typingTask = Task { @MainActor in
            var result = await TypingTarget.currentComposer(for: nextApp)
            if case .ready = result {
            } else if case .unavailable = result {
            } else if !Task.isCancelled, !self.stopping {
                // Background Electron windows can take ~200ms after activation to paint AX composer nodes.
                try? await Task.sleep(for: .milliseconds(200))
                if !Task.isCancelled, !self.stopping {
                    result = await TypingTarget.currentComposer(for: nextApp)
                }
            }
            guard !Task.isCancelled, !self.stopping else {
                self.replyToCapture(false)
                return
            }
            if case .ready(let newTarget) = result {
                self.typingTarget = newTarget
                self.needsComposerForceClick = true
                self.clearMissingTargetAlert()
                self.staleAntigravityDraft = nil
                self.nativeSegments.removeAll()
                self.lastNativeEdit = nil
                self.handsFreeRetryText = nil
                self.status = "已自动切换到 \(nextApp.label)"
                self.log("已自动切换上屏目标：\(nextApp.label)")
                self.playFeedbackSound("Pop")
                self.replyToCapture(true)
            } else if case .unavailable = result {
                self.missingTargetApp = nextApp
                self.missingTargetClosedMidSession = true
                switch self.autoLaunchTargetAppIfNeeded(nextApp) {
                case .launched:
                    self.status = "正在自动打开 \(nextApp.label) · 启动就绪后下次按键自动上屏"
                    self.log("检测到 \(nextApp.label) 未运行 · 正在自动打开，启动就绪后下次按键自动上屏")
                case .coolingDown:
                    self.status = "正在等待 \(nextApp.label) 启动就绪 · 本段已跳过"
                    self.log("正在等待 \(nextApp.label) 启动就绪 · 本段已跳过")
                case .notInstalled:
                    self.alertMissingTarget(
                        nextApp,
                        closedMidSession: true,
                        statusMessage: "⚠️ \(nextApp.label) 未运行 · 切群失败，请先打开目标聊天",
                        logMessage: "⚠️ 切群到 \(nextApp.label) 失败：应用未运行且未找到安装路径，请手动打开 \(nextApp.label) 后再试"
                    )
                }
                self.replyToCapture(false)
            } else {
                let reason = Self.describeLookupFailure(result)
                self.status = "切群后未能定位 \(nextApp.label) 输入框（\(reason)）"
                self.log(self.status)
                self.playFeedbackSound("Basso")
                self.replyToCapture(false)
            }
        }
    }

    private static func describeLookupFailure(_ result: TypingTarget.ComposerLookup) -> String {
        switch result {
        case .ready: return "就绪"
        case .unavailable: return "应用未运行"
        case .background: return "未能切到前台"
        case .noComposer: return "已在前台但未找到输入框"
        }
    }

    private func skipNativeDictation(_ reason: String) {
        status = reason
        log(reason)
        playFeedbackSound("Basso")
        replyToCapture(false)
    }

    private func startNativeDictation(handsFree: Bool = false, isRetry: Bool = false) {
        guard !stopping else { replyToCapture(false); return }
        let pendingDesired = manualDotRunning ? nil : desiredTargetApp
        if typingTarget == nil && pendingDesired == nil {
            skipNativeDictation("未找到已选的目标输入框")
            return
        }
        let initialTarget = typingTarget
        typingTask = Task { @MainActor in
            var target: TypingTarget
            if let existing = initialTarget {
                target = existing
            } else if let desired = pendingDesired {
                let rebound = await TypingTarget.currentComposer(for: desired)
                guard !Task.isCancelled, !self.stopping else {
                    self.replyToCapture(false)
                    return
                }
                if case .ready(let newTarget) = rebound {
                    target = newTarget
                    self.typingTarget = newTarget
                    self.clearMissingTargetAlert()
                    self.staleAntigravityDraft = nil
                    self.nativeSegments.removeAll()
                    self.lastNativeEdit = nil
                    self.handsFreeRetryText = nil
                    self.log("已自动重新连接 \(desired.label) 窗口并定位输入框")
                } else {
                    let reason = Self.describeLookupFailure(rebound)
                    self.skipNativeDictation("未能重新定位 \(desired.label) 输入框（\(reason)）")
                    return
                }
            } else {
                self.skipNativeDictation("未找到已选的目标输入框")
                return
            }
            if let desired = pendingDesired, target.targetApp != desired {
                let retryResult = await TypingTarget.currentComposer(for: desired)
                guard !Task.isCancelled, !self.stopping else {
                    self.replyToCapture(false)
                    return
                }
                if case .ready(let newTarget) = retryResult {
                    target = newTarget
                    self.typingTarget = newTarget
                    self.clearMissingTargetAlert()
                    self.staleAntigravityDraft = nil
                    self.nativeSegments.removeAll()
                    self.lastNativeEdit = nil
                    self.handsFreeRetryText = nil
                    self.status = "已自动补切到 \(desired.label)"
                    self.log("已自动补切上屏目标：\(desired.label)")
                    self.playFeedbackSound("Pop")
                } else if case .unavailable = retryResult {
                    self.missingTargetApp = desired
                    self.missingTargetClosedMidSession = true
                    switch self.autoLaunchTargetAppIfNeeded(desired) {
                    case .launched:
                        self.status = "正在自动打开 \(desired.label) · 本段已跳过以防串台"
                        self.log("检测到目标 \(desired.label) 未运行 · 正在自动打开，本段已跳过以防串台")
                    case .coolingDown:
                        self.status = "正在等待 \(desired.label) 启动就绪 · 本段已跳过以防串台"
                        self.log("正在等待 \(desired.label) 启动就绪 · 本段已跳过以防串台")
                    case .notInstalled:
                        self.alertMissingTarget(
                            desired,
                            closedMidSession: true,
                            statusMessage: "⚠️ 目标 \(desired.label) 未运行 · 已跳过以防串台",
                            logMessage: "⚠️ 目标 \(desired.label) 已被关闭（未运行）· 已跳过以防串台，请先重新打开目标聊天"
                        )
                    }
                    self.replyToCapture(false)
                    return
                } else {
                    let reason = Self.describeLookupFailure(retryResult)
                    self.skipNativeDictation("目标 \(desired.label) 仍未就绪（\(reason)）· 已跳过以防串台")
                    return
                }
            }
            let focused: Bool
            if self.manualDotRunning {
                var ok = target.isFocused && self.matchesDotList(target)
                if !ok {
                    let activated = await target.activate()
                    ok = activated && target.isFocused && self.matchesDotList(target)
                }
                if !ok, self.dotList != nil, !Task.isCancelled, !self.stopping,
                   let reopened = await TypingTarget.openDot(),
                   let (newList, _) = DotSurface.dotList(reopened.field) {
                    target = reopened
                    self.typingTarget = reopened
                    self.dotList = newList
                    self.nativeSegments.removeAll()
                    self.lastNativeEdit = nil
                    self.handsFreeRetryText = nil
                    self.log("已自动切回 Dot 输入框")
                    ok = reopened.isFocused
                }
                focused = ok
            } else {
                let forceClick = self.needsComposerForceClick
                self.needsComposerForceClick = false
                focused = await target.activate(forceClick: forceClick)
                if forceClick, focused {
                    self.log("已自动重新点击激活 \(target.name) 输入框光标")
                }
            }
            if !self.manualDotRunning, !focused, !isRetry, !self.handsFreeActive, !Task.isCancelled, !self.stopping {
                if let recovered = await target.recoverComposer(), await recovered.activate(forceClick: true),
                   !Task.isCancelled, !self.stopping {
                    target = recovered
                    self.typingTarget = recovered
                    self.nativeSegments.removeAll()
                    self.lastNativeEdit = nil
                    self.handsFreeRetryText = nil
                    self.log("已在原 \(recovered.name) 窗口重新定位并点击激活聊天输入框")
                } else if let appToRebind = target.targetApp ?? TypingApp.matching(bundleIdentifier: target.app.bundleIdentifier),
                          case .ready(let rebound) = await TypingTarget.currentComposer(for: appToRebind),
                          !Task.isCancelled, !self.stopping {
                    _ = await rebound.activate(forceClick: true)
                    target = rebound
                    self.typingTarget = rebound
                    self.clearMissingTargetAlert()
                    self.staleAntigravityDraft = nil
                    self.nativeSegments.removeAll()
                    self.lastNativeEdit = nil
                    self.handsFreeRetryText = nil
                    self.log("已重新连接 \(appToRebind.label) 新窗口并点击激活输入框")
                }
            }
            guard !Task.isCancelled, !self.stopping else {
                self.replyToCapture(false)
                return
            }
            guard target.isFocused, self.matchesDotList(target) else {
                if let bid = target.app.bundleIdentifier, !Self.isAppRunning(bundleIdentifier: bid) {
                    if let closedApp = target.targetApp ?? TypingApp.matching(bundleIdentifier: bid) {
                        self.missingTargetApp = closedApp
                        self.missingTargetClosedMidSession = true
                        switch self.autoLaunchTargetAppIfNeeded(closedApp) {
                        case .launched:
                            self.status = "正在自动打开 \(closedApp.label) · 启动就绪后下次按键自动上屏"
                            self.log("检测到 \(closedApp.label) 已被关闭 · 正在自动重新打开，启动就绪后下次按键自动上屏")
                        case .coolingDown:
                            self.status = "正在等待 \(closedApp.label) 启动就绪 · 本段已跳过"
                            self.log("正在等待 \(closedApp.label) 启动就绪 · 本段已跳过")
                        case .notInstalled:
                            self.alertMissingTarget(
                                closedApp,
                                closedMidSession: true,
                                statusMessage: "⚠️ \(closedApp.label) 已被关闭（未运行）· 请先重新打开目标聊天"
                            )
                        }
                        self.replyToCapture(false)
                    } else {
                        self.skipNativeDictation("⚠️ \(target.name) 已被关闭（未运行）· 请先重新打开目标聊天")
                    }
                } else {
                    self.skipNativeDictation(self.manualDotRunning
                        ? "原 Dot 输入框不再聚焦 · 跳过；请回到所选输入框，不会自动重绑"
                        : "未能恢复或重新定位原窗口的输入框 · 本段已跳过")
                }
                return
            }
            self.clearMissingTargetAlert()
            if self.handsFreeActive {
                let ended = await self.endNativeInput()
                self.skipNativeDictation(ended
                    ? "已结束上一轮免按听写 · 本段已跳过"
                    : "上一轮免按听写尚未结束 · 本段已跳过")
                return
            }
            if target.clipboardCompat {
                self.draftSnapshot = DraftSnapshot(prefix: "", suffix: "")
                let started = handsFree ? await target.pressHandsFreeShortcut() : target.fn(true)
                self.handsFreeActive = handsFree && started
                self.fnHeld = !handsFree && started
                guard started else {
                    self.draftSnapshot = nil
                    self.skipNativeDictation("未能触发豆包听写快捷键 · 本段已跳过")
                    return
                }
                self.status = "豆包免按听写（兼容模式）· 请开始说话"
                self.replyToCapture(true)
                return
            }
            var rawSample = target.draftSample()
            if !self.manualDotRunning {
                if let caret = rawSample?.caret, caret.length > 0 {
                    // Collapse an active text selection (e.g., right after paste/click in Electron)
                    // with Right Arrow so dictation appends cleanly without overwriting selected text.
                    _ = target.press(124)
                    try? await Task.sleep(for: .milliseconds(50))
                    rawSample = target.draftSample()
                } else if rawSample == nil || rawSample?.caret == nil {
                    try? await Task.sleep(for: .milliseconds(60))
                    rawSample = target.draftSample()
                }
            }
            guard let sample = rawSample, let selection = sample.caret,
                  selection.length == 0, selection.location >= 0 else {
                self.skipNativeDictation("无法读取草稿或光标未收起选区 · 本段已跳过")
                return
            }
            var text = sample.text
            if target.targetApp?.usesElectronCompat == true, let stale = self.staleAntigravityDraft {
                if text == stale.staleAX, selection.location <= (stale.actual as NSString).length {
                    text = stale.actual
                } else {
                    self.staleAntigravityDraft = nil
                }
            }
            var caretLocation = selection.location
            if caretLocation > (text as NSString).length {
                if !self.manualDotRunning, target.targetApp?.usesElectronCompat == true {
                    // Electron/Lexical AXValue can lag behind AXSelectedTextRange after a multi-line paste.
                    // Clamp to end of readable AXValue so dictation still proceeds via prefix/suffix diff.
                    caretLocation = (text as NSString).length
                } else {
                    self.skipNativeDictation("无法读取草稿或光标未收起选区 · 本段已跳过")
                    return
                }
            }
            if isRetry {
                let earlierText = self.handsFreeRetryText
                self.handsFreeRetryText = nil
                guard earlierText == text else {
                    self.status = "豆包已落字 · 不再补听"
                    self.log(self.status)
                    self.replyToCapture(false)
                    return
                }
            }
            let value = text as NSString
            if self.manualDotRunning {
                let snap = ManualDotEditorSnapshot(text: text,
                    caret: NSRange(location: caretLocation, length: selection.length))
                guard target.pinnedManualDotEditor,
                      let anchor = ManualDotInsertionAnchor(snap, acceptedDraft: self.manualDotConfirmedDraft) else {
                    self.skipNativeDictation("Dot 草稿与上次确认不一致 · 已保留，本段未启动")
                    return
                }
                self.draftSnapshot = DraftSnapshot(prefix: "", suffix: "", dot: anchor)
            } else if caretLocation == 0, text == target.placeholder {
                self.draftSnapshot = DraftSnapshot(prefix: "", suffix: "")
            } else {
                self.draftSnapshot = DraftSnapshot(prefix: value.substring(to: caretLocation),
                                                   suffix: value.substring(from: caretLocation))
            }
            let started = handsFree ? await target.pressHandsFreeShortcut() : target.fn(true)
            self.handsFreeActive = handsFree && started
            self.fnHeld = !handsFree && started
            guard started else {
                self.draftSnapshot = nil
                self.skipNativeDictation("未能触发豆包听写快捷键 · 本段已跳过")
                return
            }
            self.status = handsFree ? "豆包免按听写 · 请开始说话" : "豆包正在目标输入框听写"
            self.replyToCapture(true)
            self.watchForDraftChanges(in: target)
        }
    }

    private func watchForDraftChanges(in target: TypingTarget) {
        draftWatch?.cancel()
        guard let before = draftSnapshot else { return }
        draftWatch = Task { @MainActor in
            while (self.handsFreeActive || self.fnHeld) && !self.stopping && !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(120))
                guard !Task.isCancelled, !self.stopping else { return }
                guard target.isFocused, let sample = target.draftSample(),
                      let range = before.addedRange(in: sample.text, caret: sample.caret) else { continue }
                let added = (sample.text as NSString).substring(with: range)
                self.logFirstText(added)
                guard self.handsFreeActive,
                      self.withoutTrailingPunctuation(added).hasSuffix(self.directEndPhrase) else { continue }
                do {
                    try self.directInput?.write(contentsOf: Data("END\n".utf8))
                    self.status = "已识别结束词 · 正在退出免按听写"
                } catch {
                    self.status = "无法立即结束免按 · 将按静音设定退出"
                }
                return
            }
        }
    }

    private func confirmRetryDraft() {
        guard !stopping, let target = typingTarget, target.isFocused, let before = draftSnapshot,
              let text = target.text, before.matchesBaseline(text) else {
            status = "补听前草稿已变化 · 跳过回放"
            log(status)
            replyToCapture(false)
            return
        }
        replyToCapture(true)
    }

    private func finishNativeDictation(allowEnding: Bool, fastEmptyExit: Bool = false) {
        let wasHandsFree = handsFreeActive
        typingTask = Task { @MainActor in
            var textReceived = false
            var unchanged = false
            defer {
                self.replyToCapture(textReceived, unchanged: unchanged)
                self.captureCodexReply = nil
                self.preparedCodexReply = nil
                self.captureDotNonce = nil
            }
            guard !self.stopping, await self.endNativeInput() else {
                if !self.stopping {
                    self.status = "输入框已失焦 · 无法结束豆包免按听写"
                }
                return
            }
            guard let target = self.typingTarget, let before = self.draftSnapshot, !self.stopping else { return }
            self.draftSnapshot = nil
            if target.clipboardCompat {
                if fastEmptyExit {
                    try? await Task.sleep(for: .milliseconds(250))
                    unchanged = true
                    self.status = "本轮无有效语音 · 已退出免按"
                    self.log(self.status)
                    return
                }
                try? await Task.sleep(for: .milliseconds(650))
                guard !Task.isCancelled, !self.stopping, target.isFocused else {
                    self.status = "窗口已切换 · 未按回车"
                    return
                }
                let observed = (await target.readTextViaClipboard() ?? "")
                    .trimmingCharacters(in: .whitespacesAndNewlines)
                if observed.isEmpty {
                    unchanged = true
                    self.status = "兼容模式未读到新文字"
                    self.log(self.status)
                    return
                }
                if observed.count > 1000 && observed.contains("\n") {
                    unchanged = true
                    self.status = "兼容模式疑似未聚焦输入框（读到过长页面文本）· 已跳过"
                    self.log(self.status)
                    return
                }
                textReceived = true
                self.log(self.manualDotRunning ? "豆包已写入（兼容模式）" : "豆包已写入（兼容模式）：\(observed)")
                let spoken = self.withoutTrailingPunctuation(observed)
                if allowEnding, spoken.hasSuffix(self.directEndPhrase) {
                    let body = String(spoken.dropLast(self.directEndPhrase.count))
                        .trimmingCharacters(in: .whitespacesAndNewlines)
                    var museReplyContext: (nonce: String, anchor: AXUIElement?)?
                    if !self.manualDotRunning, self.armReplies,
                       target.targetApp?.replyClientId == "muse",
                       let nonce = self.captureCodexReply,
                       !body.isEmpty,
                       let phrase = self.savedReplyPlan.matchedVoiceTrigger(for: "muse", in: body, isDot: false) {
                        if !phrase.isEmpty {
                            self.log("检测到语音回复口令「\(phrase)」· 本轮将语音回传")
                        }
                        museReplyContext = (nonce, MuseSurface.latestAssistantRow(in: target.window)?.0)
                    }
                    let removeCount = max(self.directEndPhrase.count,
                                          observed.count - (spoken.count - self.directEndPhrase.count))
                    for _ in 0..<removeCount {
                        _ = target.pressHID(CGKeyCode(kVK_Delete))
                        try? await Task.sleep(for: .milliseconds(30))
                    }
                    try? await Task.sleep(for: .milliseconds(60))
                    if target.pressHID(CGKeyCode(kVK_Return)) {
                        if let muse = museReplyContext {
                            self.replyDigest = "muse:\(muse.nonce)"
                            self.watchMuseReply(nonce: muse.nonce, window: target.window, anchor: muse.anchor)
                        }
                        self.status = "已清除结束词并按回车（兼容模式）"
                        self.log(self.status)
                        self.playFeedbackSound("Tink")
                    } else {
                        self.status = "兼容模式未能按回车"
                        self.log(self.status)
                        self.playFeedbackSound("Basso")
                    }
                } else if spoken.hasSuffix("清空草稿") || spoken.hasSuffix("全部删除") {
                    _ = target.pressHID(CGKeyCode(kVK_ANSI_A), flags: .maskCommand)
                    try? await Task.sleep(for: .milliseconds(35))
                    _ = target.pressHID(CGKeyCode(kVK_Delete))
                    self.status = "已清空草稿（兼容模式）"
                    self.log(self.status)
                } else if let match = Self.parseCompatDeleteCommand(String(spoken), rawObserved: observed) {
                    let totalBackspaces = match.commandChars + match.deleteCount
                    for _ in 0..<totalBackspaces {
                        _ = target.pressHID(CGKeyCode(kVK_Delete))
                        try? await Task.sleep(for: .milliseconds(25))
                    }
                    self.status = "已删除 \(match.deleteCount) 个字（兼容模式）"
                    self.log(self.status)
                } else {
                    self.status = "豆包已写入草稿（兼容模式）· 等待结束词"
                    self.log(self.status)
                }
                return
            }
            var previous = ""
            var stableSamples = 0
            var sawText = false
            var sawChange = false
            var sawDotRange = false
            let started = ProcessInfo.processInfo.systemUptime
            var readableUnchangedSince = started
            let unchangedLimit: TimeInterval = fastEmptyExit ? 0.35 : 1.0
            for _ in 0..<120 {
                try? await Task.sleep(for: .milliseconds(100))
                guard !Task.isCancelled, !self.stopping, target.isFocused else {
                    self.status = "输入框已变化 · 未按回车"
                    return
                }
                guard let sample = target.draftSample(readOrdinaryCaret: false) else {
                    if before.dot != nil { stableSamples = 0; previous = "" }
                    readableUnchangedSince = ProcessInfo.processInfo.systemUptime
                    continue
                }
                let text = sample.text
                sawText = true
                if !before.matchesBaseline(text) { sawChange = true }
                if wasHandsFree, !sawChange,
                   ProcessInfo.processInfo.systemUptime - readableUnchangedSince >= unchangedLimit {
                    if fastEmptyExit {
                        self.status = "本轮无有效语音 · 已退出免按"
                    } else {
                        self.handsFreeRetryText = text
                        self.needsComposerForceClick = true
                        unchanged = true
                        self.status = "本轮未写入文字 · 已退出免按（下轮自动点击激活输入框）"
                    }
                    self.log(self.status)
                    return
                }
                let caret = before.dot != nil ? sample.caret : target.selection
                guard let range = before.addedRange(in: text, caret: caret) else {
                    if before.dot != nil { stableSamples = 0; previous = "" }
                    continue
                }
                let added = (text as NSString).substring(with: range)
                if before.dot != nil { sawDotRange = true }
                self.logFirstText(added)
                let stable = before.dot == nil ? added == previous : ManualDotEditorSnapshot.sameText(added, previous)
                if added.isEmpty || !stable {
                    previous = added
                    stableSamples = 0
                    continue
                }
                stableSamples += 1
                let requiredSamples = (allowEnding && !self.withoutTrailingPunctuation(added).hasSuffix(self.directEndPhrase)) ? 7 : 4
                if stableSamples < requiredSamples { continue }
                if self.manualDotRunning { self.manualDotConfirmedDraft = text }
                self.log(self.manualDotRunning ? "豆包已写入草稿" : "豆包已写入：\(added)")
                textReceived = true
                if allowEnding {
                    let edited = await self.handleNativeShortcut(added, range: range, original: text, target: target)
                    if !edited {
                        if self.withoutTrailingPunctuation(added).hasSuffix(self.directEndPhrase) {
                            await self.handleNativeEnding(added, at: range.location, original: text, target: target)
                        } else {
                            self.rememberNativeSegment(added, at: range)
                            self.status = "豆包已写入草稿 · 等待结束词"
                        }
                    }
                    self.log(self.status)
                } else {
                    self.rememberNativeSegment(added, at: range)
                    self.status = "已写入草稿 · 继续转写长段"
                }
                return
            }
            if !sawText {
                self.status = "无法从输入框回读草稿 · 未按回车"
            } else if sawChange {
                self.status = self.manualDotRunning && sawDotRange
                    ? "已看到新增文字，但范围或光标未持续稳定 · 草稿保留，未按回车"
                    : "无法确认新写入的范围 · 未按回车"
            } else {
                if wasHandsFree, target.isFocused, let text = target.text, before.matchesBaseline(text) {
                    self.handsFreeRetryText = text
                    unchanged = true
                }
                self.status = "等待超时 · 没读到草稿变化"
            }
            self.log(self.status)
        }
    }

    private func rememberNativeSegment(_ text: String, at range: NSRange) {
        lastNativeEdit = nil
        nativeSegments.removeAll { NSMaxRange($0.range) > range.location }
        nativeSegments.append(NativeSegment(range: range, text: text))
    }

    private static func normalizeShortcutPhrase(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let stripped = trimmed.unicodeScalars.filter { scalar in
            !CharacterSet.whitespacesAndNewlines.contains(scalar)
                && !CharacterSet.punctuationCharacters.contains(scalar)
        }
        return String(String.UnicodeScalarView(stripped))
    }

    private func matchesSwitchDotShortcut(_ spoken: String) -> Bool {
        let enabled = UserDefaults.standard.object(forKey: "voiceShortcutsEnabled") as? Bool ?? true
        guard enabled else { return false }
        let raw = UserDefaults.standard.string(forKey: "switchDotPhrase") ?? "切换到Dot，切换到Doc"
        let needle = Self.normalizeShortcutPhrase(spoken)
        guard !needle.isEmpty else { return false }
        let separators = CharacterSet(charactersIn: ",，、;；")
        let candidates = raw.components(separatedBy: separators)
            .map(Self.normalizeShortcutPhrase)
            .filter { !$0.isEmpty }
        return candidates.contains(needle)
    }

    private func handleNativeShortcut(_ text: String, range: NSRange, original: String,
                                      target: TypingTarget) async -> Bool {
        if !manualDotRunning,
           target.targetApp?.id == TypingApp.codex.id,
           target.app.bundleIdentifier == TypingApp.codex.bundleIdentifier,
           matchesSwitchDotShortcut(text) {
            guard !stopping, !Task.isCancelled, target.isFocused, target.text == original else { return true }
            _ = await removeNativeText(range, from: original, target: target, clear: false)
            guard !stopping, !Task.isCancelled else { return true }
            if let dotTarget = await TypingTarget.switchToDotChat() {
                typingTarget = dotTarget
                desiredTargetApp = .codex
                staleAntigravityDraft = nil
                nativeSegments.removeAll()
                lastNativeEdit = nil
                handsFreeRetryText = nil
                status = "已切换到 Dot 聊天界面"
                playFeedbackSound("Tink")
            } else {
                status = "未找到 Codex 侧边栏 Dot 入口（请确认侧边栏已展开）"
                playFeedbackSound("Basso")
            }
            return true
        }
        guard !nativeShortcutOptions.isEmpty else { return false }
        let root = Bundle.main.bundleURL.deletingLastPathComponent()
        let options = nativeShortcutOptions
        guard let action = await Task.detached(priority: .userInitiated, operation: {
            NativeVoiceShortcut.classify(text, options: options, root: root)
        }).value else { return false }
        guard !stopping, !Task.isCancelled, target.isFocused,
              target.pinnedManualDotEditor
                ? target.readPinnedDotEditor()?.equals(original) == true : target.text == original else { return true }

        let value = original as NSString
        let body = value.substring(to: range.location)
        let deletionStart: Int
        let message: String
        switch action.kind {
        case .undo:
            deletionStart = range.location
            message = "没有可撤销的语音编辑"
        case .clear:
            deletionStart = 0
            message = "已清空草稿"
        case .delete:
            let count = min(action.count, body.count)
            deletionStart = body.dropLast(count).utf16.count
            message = count == 0 ? "草稿为空" : "已删除 \(count) 个字"
        case .removeLast:
            if let last = nativeSegments.last, NSMaxRange(last.range) == range.location,
               value.substring(with: last.range) == last.text {
                deletionStart = last.range.location
                message = "已删除上一段"
            } else {
                deletionStart = range.location
                message = "没有可确认的上一段"
            }
        }

        let end = NSMaxRange(range)
        let removal = NSRange(location: deletionStart, length: end - deletionStart)
        guard let caret = target.selection, caret.length == 0, caret.location == end,
              value.substring(from: end).trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            status = "检测到快捷指令，但光标不在草稿末尾"
            return true
        }
        let draftBeforeEdit = value.replacingCharacters(in: range, with: "")
        let draftAfterEdit = action.kind == .clear ? "" : value.replacingCharacters(in: removal, with: "")
        savedDraft = draftBeforeEdit
        let removed = await removeNativeText(removal, from: original, target: target, clear: action.kind == .clear)
        let shortcutVerified: Bool = {
            if editorTextMatches(target.liveText, expected: draftAfterEdit, target: target) { return true }
            if target.targetApp?.usesElectronCompat == true,
               let caret = target.selection, caret.length == 0,
               caret.location == (draftAfterEdit as NSString).length,
               target.text == original {
                return true
            }
            return false
        }()
        guard removed, !stopping, !Task.isCancelled, target.isFocused, shortcutVerified else {
            lastNativeEdit = nil
            status = "快捷指令未完成 · 草稿已备份"
            playFeedbackSound("Basso")
            return true
        }
        if target.targetApp?.usesElectronCompat == true, target.text == original, original != draftAfterEdit {
            staleAntigravityDraft = (staleAX: original, actual: draftAfterEdit)
        } else {
            staleAntigravityDraft = nil
        }
        if manualDotRunning { manualDotConfirmedDraft = draftAfterEdit }
        savedDraft = nil
        status = message
        if action.kind == .undo {
            let edit = lastNativeEdit
            lastNativeEdit = nil
            if let edit, edit.after == draftBeforeEdit {
                savedDraft = edit.before
                if await target.restoreDraft(edit.before, replacing: draftAfterEdit) {
                    nativeSegments = edit.segments
                    if manualDotRunning, target.readPinnedDotEditor()?.equals(edit.before) == true {
                        manualDotConfirmedDraft = edit.before
                    }
                    savedDraft = nil
                    status = "已撤销上一次语音编辑"
                } else {
                    status = "未能恢复原草稿 · 草稿已备份"
                }
            } else if edit != nil {
                status = "草稿已变化 · 未撤销"
            }
        } else {
            if draftBeforeEdit != draftAfterEdit {
                lastNativeEdit = NativeEdit(before: draftBeforeEdit, after: draftAfterEdit, segments: nativeSegments)
            }
            nativeSegments.removeAll { NSMaxRange($0.range) > deletionStart }
        }
        return true
    }

    private func removeNativeText(_ range: NSRange, from original: String, target: TypingTarget,
                                  clear: Bool) async -> Bool {
        if clear || range.length > 30 {
            let selectAll = clear && range.location == 0
            let selected = selectAll ? target.press(CGKeyCode(kVK_ANSI_A), flags: .maskCommand) : target.select(range)
            if selected {
                for _ in 0..<10 {
                    guard !Task.isCancelled, !stopping, target.isFocused, target.text == original else { return false }
                    if let selection = target.selection, selection.location == range.location,
                       selection.length == range.length || (selectAll && selection.length == original.utf16.count) {
                        let expected = selectAll ? "" : (original as NSString).replacingCharacters(in: range, with: "")
                        guard target.press(CGKeyCode(kVK_Delete)) else { return false }
                        return await waitForEditorText(expected, target: target)
                    }
                    try? await Task.sleep(for: .milliseconds(80))
                }
            }
        }
        return await removeEnding(range, from: original, target: target)
    }

    private func withoutTrailingPunctuation(_ text: String) -> Substring {
        var spoken = text[...]
        while let last = spoken.last, last.isWhitespace || last.isPunctuation { spoken.removeLast() }
        return spoken
    }

    private static func parseCompatDeleteCommand(_ spoken: String, rawObserved: String) -> (commandChars: Int, deleteCount: Int)? {
        let pattern = #"(?:删除|删掉)([0-9一二两三四五六七八九十]{1,3})个?字$"#
        guard let regex = try? NSRegularExpression(pattern: pattern),
              let match = regex.firstMatch(in: spoken, range: NSRange(spoken.startIndex..., in: spoken)),
              let fullRange = Range(match.range, in: spoken),
              let numRange = Range(match.range(at: 1), in: spoken) else { return nil }
        let numText = String(spoken[numRange])
        let count: Int?
        if let arabic = Int(numText) {
            count = arabic
        } else {
            let digits: [Character: Int] = ["一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9]
            if numText == "十" {
                count = 10
            } else if numText.count == 1, let d = digits[numText.first!] {
                count = d
            } else if numText.hasPrefix("十"), numText.count == 2, let d = digits[numText.last!] {
                count = 10 + d
            } else if numText.hasSuffix("十"), numText.count == 2, let d = digits[numText.first!] {
                count = d * 10
            } else if numText.count == 3, numText[numText.index(after: numText.startIndex)] == "十",
                      let a = digits[numText.first!], let b = digits[numText.last!] {
                count = a * 10 + b
            } else {
                count = nil
            }
        }
        guard let deleteCount = count, (1...50).contains(deleteCount) else { return nil }
        let cmdLen = spoken[fullRange].count
        let trailingPunct = max(0, rawObserved.count - spoken.count)
        return (cmdLen + trailingPunct, deleteCount)
    }

    private func editorTextMatches(_ observed: String?, expected: String, target: TypingTarget) -> Bool {
        guard let observed else { return false }
        if target.pinnedManualDotEditor { return ManualDotEditorSnapshot.sameText(observed, expected) }
        if observed == expected { return true }
        guard observed.hasPrefix(expected) else { return false }
        let trailing = observed.dropFirst(expected.count)
        return !trailing.isEmpty && trailing.allSatisfy { $0 == "\n" || $0 == "\u{200B}" }
    }

    private func verifyCurrentCodexChat(_ nonce: String, draft: String,
                                        target: TypingTarget) async -> (armed: Bool, moved: Bool) {
        func current() -> Bool {
            !Task.isCancelled && !stopping && captureCodexReply == nonce && target.isFocused &&
                editorTextMatches(target.liveText, expected: draft, target: target)
        }
        func copyThread() async -> CodexReplyClipboard.Identity? {
            // The documented "Copy chat deep link" action targets this window.
            // It does not open, share, or send anything to the linked chat.
            await CodexReplyClipboard.current(stillInTarget: current) {
                target.press(CGKeyCode(kVK_ANSI_L), flags: [.maskCommand, .maskAlternate])
            }
        }
        let initial = await copyThread()
        if initial == .notLocal {
            log("不是本地 Codex 聊天 · 草稿保留，未按回车")
            return (false, true)
        }
        guard case .local(let thread) = initial, current(), let directInput else {
            log("回传未启用 · 未取到当前本地 Codex 聊天链接；请检查默认的 ⌘⌥L 和剪贴板")
            return (false, false)
        }
        preparedCodexReply = nil
        do {
            try directInput.write(contentsOf: Data("REPLY_PREPARE:\(nonce):\(thread)\n".utf8))
        } catch { return (false, false) }
        let limit = ProcessInfo.processInfo.systemUptime + 0.9
        while current() && preparedCodexReply == nil && ProcessInfo.processInfo.systemUptime < limit {
            try? await Task.sleep(for: .milliseconds(20))
        }
        guard current(), preparedCodexReply == true else {
            log("回传未启用 · 当前聊天不存在于本地、未绑定或本轮已取消")
            return (false, false)
        }
        // Do not hold a UI identity across an async backend check. Retake the
        // link, then verify window/focus/draft again immediately before Enter.
        let beforeReturn = await copyThread()
        if let beforeReturn, beforeReturn != .local(thread) {
            log("回传中止 · 提交前切换了 Codex 聊天，未按回车")
            return (false, true)
        }
        if beforeReturn == nil { log("回传未启用 · 未能复核提交前的聊天链接") }
        return (beforeReturn == .local(thread) && current(), false)
    }

    private func handleNativeEnding(_ added: String, at offset: Int, original: String,
                                    target: TypingTarget) async {
        let spoken = withoutTrailingPunctuation(added)
        guard spoken.hasSuffix(directEndPhrase) else {
            status = "豆包已写入草稿 · 等待结束词"
            return
        }
        let content = spoken.dropLast(directEndPhrase.count)
        let range = NSRange(location: offset + content.utf16.count,
                            length: added.utf16.count - content.utf16.count)
        let expected = (original as NSString).replacingCharacters(in: range, with: "")
        let bodyExists = !expected.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        let dotSource = captureDotNonce
        if manualDotRunning, !matchesDotList(target) || !target.pinnedManualDotEditor || dotSource == nil {
            status = "已识别结束词，但原 Dot 输入框或来源群未确认 · 草稿保留，未按回车"
            return
        }
        if manualDotRunning, !target.dotComposerAttachmentsClear(expectedDraft: original) {
            status = TypingTarget.DotPickFailure.attachments.message
            return
        }
        savedDraft = bodyExists ? expected : nil
        guard await removeEnding(range, from: original, target: target) else {
            guard !Task.isCancelled, !stopping else { return }
            // A web editor can expose the literal backspace as its entire value.
            // Restore only this exact failed edit; never retry Enter or Backspace.
            if bodyExists, !manualDotRunning, target.targetApp?.isCodex == true,
               target.isFocused, target.liveText == "\u{08}",
               let caret = target.selection, caret.location == 1, caret.length == 0,
               await target.restoreDraft(expected, replacing: "\u{08}"),
               target.isFocused, target.liveText == expected {
                status = "退格异常 · 已恢复正文，未发送"
            } else if bodyExists, target.isFocused,
               target.text?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty == true,
               await target.restoreEmptyDraft(expected) {
                status = "已恢复正文 · 未发送"
            } else {
                status = "结束词未清除 · 未按回车"
            }
            log(status)
            playFeedbackSound("Basso")
            return
        }
        let verifiedAfterRemoval: Bool = {
            if editorTextMatches(target.liveText, expected: expected, target: target) { return true }
            if target.targetApp?.usesElectronCompat == true,
               let caret = target.selection, caret.length == 0, caret.location == (expected as NSString).length,
               target.text == original {
                return true
            }
            return false
        }()
        guard !Task.isCancelled, !stopping, target.isFocused, verifiedAfterRemoval else { return }
        if manualDotRunning { manualDotConfirmedDraft = expected }
        if bodyExists {
            let normalClientId = target.targetApp?.replyClientId
            let isInlineCodexDot = !manualDotRunning
                && target.targetApp?.id == TypingApp.codex.id
                && target.app.bundleIdentifier == TypingApp.codex.bundleIdentifier
                && DotSurface.dotList(target.field) != nil
            let voiceTriggerMatch: String? = (!manualDotRunning && armReplies && normalClientId != nil)
                ? savedReplyPlan.matchedVoiceTrigger(for: normalClientId!, in: expected, isDot: isInlineCodexDot)
                : nil
            let shouldReplyThisTurn = voiceTriggerMatch != nil
            if let phrase = voiceTriggerMatch, !phrase.isEmpty {
                log("检测到语音回复口令「\(phrase)」· 本轮将语音回传")
            }
            var codexNonce: String?
            var codexAutoNonce: String?
            var inlineDotContext: (nonce: String, surface: DotSurface)?
            var museContext: (nonce: String, anchor: AXUIElement?)?
            if !manualDotRunning, armReplies, shouldReplyThisTurn, let nonce = captureCodexReply,
               normalClientId == "muse" {
                museContext = (nonce, MuseSurface.latestAssistantRow(in: target.window)?.0)
            }
            if !manualDotRunning, armReplies, shouldReplyThisTurn, let nonce = captureCodexReply,
               target.targetApp?.id == TypingApp.codex.id,
               target.app.bundleIdentifier == TypingApp.codex.bundleIdentifier {
                if isInlineCodexDot {
                    do {
                        let surface = try DotSurface.capture(target.field)
                        inlineDotContext = (nonce, surface)
                    } catch {
                        let reason = (error as? DotSurface.CaptureFailure)?.rawValue ?? "定位失败"
                        log("Codex Dot 动态提取不可用 · " + reason)
                    }
                } else {
                    let proof = await verifyCurrentCodexChat(nonce, draft: expected, target: target)
                    guard !proof.moved, !Task.isCancelled, !stopping, target.isFocused,
                          editorTextMatches(target.liveText, expected: expected, target: target) else {
                        status = "聊天或草稿已变化 · 未按回车"
                        return
                    }
                    if proof.armed {
                        codexNonce = nonce
                    } else {
                        codexAutoNonce = nonce
                        log("自动按消息摘要匹配当前 Codex 聊天（免剪贴板）")
                    }
                }
            }
            if manualDotRunning, !matchesDotList(target) || dotSource == nil || captureDotNonce != dotSource
                || !target.dotComposerAttachmentsClear(expectedDraft: expected)
                || target.readPinnedDotEditor()?.equals(expected, caretAt: range.location) != true {
                status = "Dot 来源、附件、文字或光标未通过末次复核 · 未按回车"
                return
            }
            if manualDotRunning, effectiveDotMode != .manual, let nonce = dotSource {
                dotBaseline = nil
                do {
                    let surface = try DotSurface.capture(target.field)
                    dotBaseline = (nonce, surface, expected)
                } catch {
                    let reason = (error as? DotSurface.CaptureFailure)?.rawValue ?? "定位失败"
                    log("Dot 自动提取不可用 · " + reason)
                }
                guard target.isFocused, captureDotNonce == nonce,
                      target.readPinnedDotEditor()?.equals(expected, caretAt: range.location) == true else { return }
            }
            let sentAt = Date()
            let pressed = target.press(36)
            if pressed, manualDotRunning, let nonce = dotSource,
               await waitForEditorText("", caretLocation: 0, target: target, maxAttempts: 30),
               !Task.isCancelled, !stopping, captureDotNonce == nonce {
                // The existing Return was issued, and the same focused editor
                // then cleared. This does NOT read or certify a Dot message.
                manualDotConfirmedDraft = ""
                if dotList == nil || savedDotReplies {
                    awaitingDotNonce = nonce
                    replyDigest = "dot-manual:" + nonce
                }
            } else if pressed && armReplies && !manualDotRunning && shouldReplyThisTurn {
                let message = expected.trimmingCharacters(in: .whitespacesAndNewlines)
                if let inlineDot = inlineDotContext {
                    replyDigest = "codex-dot:" + inlineDot.nonce
                    watchInlineDotReply(nonce: inlineDot.nonce, surface: inlineDot.surface, question: message, target: target)
                } else if let muse = museContext {
                    replyDigest = "muse:" + muse.nonce
                    watchMuseReply(nonce: muse.nonce, window: target.window, anchor: muse.anchor)
                } else if let codexNonce {
                    replyDigest = CodexReplyWire.answerTag(nonce: codexNonce, at: sentAt, message: message)
                } else if let codexAutoNonce {
                    let ms = Int64((sentAt.timeIntervalSince1970 * 1000).rounded())
                    let hash = SHA256.hash(data: Data(message.utf8)).map { String(format: "%02x", $0) }.joined()
                    replyDigest = "codex-auto:\(codexAutoNonce):\(ms):\(hash)"
                } else if target.targetApp?.id == TypingApp.antigravity.id,
                          target.app.bundleIdentifier == TypingApp.antigravity.bundleIdentifier {
                    let hash = SHA256.hash(data: Data(message.utf8)).map { String(format: "%02x", $0) }.joined()
                    replyDigest = "antigravity:" + hash
                }
            }
            status = pressed ? "已清除结束词并按回车" : "未能按回车"
            if pressed {
                savedDraft = nil
                staleAntigravityDraft = nil
                nativeSegments.removeAll()
                lastNativeEdit = nil
                playFeedbackSound("Tink")
            } else {
                playFeedbackSound("Basso")
            }
        } else {
            if target.targetApp?.usesElectronCompat == true, target.text == original, original != expected {
                staleAntigravityDraft = (staleAX: original, actual: expected)
            }
            status = "没有草稿 · 未按回车"
        }
    }

    private func removeEnding(_ range: NSRange, from original: String, target: TypingTarget) async -> Bool {
        guard !Task.isCancelled, !stopping, target.isFocused,
              let sample = target.draftSample(), let caret = sample.caret,
              target.pinnedManualDotEditor
                ? ManualDotEditorSnapshot.sameText(sample.text, original) : sample.text == original
        else { return false }
        let expected = (original as NSString).replacingCharacters(in: range, with: "")

        if caret.length == 0 && caret.location == NSMaxRange(range) {
            // Web editors can expose a readable caret while rejecting AX selection writes.
            // Backspace only the verified suffix and check both text and caret after every key.
            let ending = (original as NSString).substring(with: range)
            var current = original
            var location = caret.location
            var allowStaleAXValue = false
            for character in ending.reversed() {
                let textMatchesBefore: Bool
                let verifiedCaret: CFRange?
                if target.pinnedManualDotEditor {
                    let sample = target.readPinnedDotEditor()
                    textMatchesBefore = sample?.equals(current) == true
                    verifiedCaret = sample.map { CFRange(location: $0.caret.location, length: $0.caret.length) }
                } else {
                    textMatchesBefore = editorTextMatches(target.liveText, expected: current, target: target)
                        || (allowStaleAXValue && target.targetApp?.usesElectronCompat == true && target.text == original)
                    verifiedCaret = target.selection
                }
                guard target.isFocused, textMatchesBefore,
                      let caret = verifiedCaret,
                      caret.length == 0, caret.location == location, !stopping, !Task.isCancelled else {
                    log("退格校验中断 · 草稿未通过核对")
                    return false
                }
                let length = character.utf16.count
                location -= length
                let deletion = NSRange(location: location, length: length)
                current = (current as NSString).replacingCharacters(in: deletion, with: "")
                guard target.press(51) else { return false }
                let synced: Bool
                if target.targetApp?.usesElectronCompat == true {
                    synced = await waitForAntigravityBackspace(
                        expected: current, original: original, caretLocation: location,
                        target: target, alreadyStale: allowStaleAXValue
                    )
                    if synced && !editorTextMatches(target.liveText, expected: current, target: target) {
                        allowStaleAXValue = true
                    }
                } else {
                    synced = await waitForEditorText(current, caretLocation: location, target: target)
                }
                if !synced {
                    log(target.liveText == "\u{08}" ? "退格异常 · 输入框仅含控制字符" : "退格后未同步 · 草稿未通过核对")
                    return false
                }
            }
            return current == expected
        }

        // A failed selection write can leave the entire editor selected. Never delete in that state.
        return false
    }

    private func waitForAntigravityBackspace(expected: String, original: String, caretLocation: Int,
                                             target: TypingTarget, alreadyStale: Bool) async -> Bool {
        var caretMatchedTicks = 0
        for _ in 0..<25 {
            guard !Task.isCancelled, !stopping, target.isFocused else { return false }
            let caret = target.selection
            let caretOk = caret.map { $0.length == 0 && $0.location == caretLocation } ?? false
            if editorTextMatches(target.liveText, expected: expected, target: target), caretOk {
                return true
            }
            if caretOk, target.text == original {
                caretMatchedTicks += 1
                if alreadyStale || caretMatchedTicks >= 2 {
                    return true
                }
            }
            try? await Task.sleep(for: .milliseconds(20))
        }
        return false
    }

    private func waitForEditorText(_ expected: String, caretLocation: Int? = nil, target: TypingTarget,
                                   maxAttempts: Int = 25) async -> Bool {
        var consistentDotReads = 0
        for _ in 0..<maxAttempts {
            guard !Task.isCancelled, !stopping, target.isFocused else { return false }
            if target.pinnedManualDotEditor {
                if target.readPinnedDotEditor()?.equals(expected, caretAt: caretLocation) == true {
                    consistentDotReads += 1
                    if consistentDotReads >= 2 { return true }
                } else {
                    consistentDotReads = 0
                }
                try? await Task.sleep(for: .milliseconds(30))
                continue
            }
            if editorTextMatches(target.liveText, expected: expected, target: target) {
                if let caretLocation {
                    if let caret = target.selection, caret.length == 0, caret.location == caretLocation {
                        return true
                    }
                } else {
                    return true
                }
            }
            try? await Task.sleep(for: .milliseconds(30))
        }
        return false
    }

}

struct AudioRoute {
    var output = "无法读取"
    var input = "无法读取"
    var alerts = "无法读取"
    var blackHoleInstalled = false
    var telemicInstalled = false

    static func read() -> Self {
        let system = AudioObjectID(kAudioObjectSystemObject)
        var route = Self()
        route.output = defaultDeviceName(kAudioHardwarePropertyDefaultOutputDevice)
        route.input = defaultDeviceName(kAudioHardwarePropertyDefaultInputDevice)
        route.alerts = defaultDeviceName(kAudioHardwarePropertyDefaultSystemOutputDevice)
        var address = property(kAudioHardwarePropertyDevices)
        var size: UInt32 = 0
        if AudioObjectGetPropertyDataSize(system, &address, 0, nil, &size) == noErr, size > 0 {
            var devices = [AudioDeviceID](repeating: 0, count: Int(size) / MemoryLayout<AudioDeviceID>.stride)
            let status = devices.withUnsafeMutableBytes { buffer in
                AudioObjectGetPropertyData(system, &address, 0, nil, &size, buffer.baseAddress!)
            }
            if status == noErr {
                let names = devices.map { name(of: $0) }
                route.blackHoleInstalled = names.contains("BlackHole 2ch")
                route.telemicInstalled = names.contains("Telemic")
            }
        }
        return route
    }

    func ready(requiresInput: Bool) -> Bool {
        blackHoleInstalled && output == "BlackHole 2ch" && alerts == "BlackHole 2ch"
            && (!requiresInput || input == "BlackHole 2ch")
    }

    static var safeLocalPreview: Bool {
        var address = property(kAudioHardwarePropertyDefaultOutputDevice)
        var device = AudioDeviceID(0)
        var size = UInt32(MemoryLayout<AudioDeviceID>.size)
        guard AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &address, 0, nil,
                                         &size, &device) == noErr, device != 0 else { return false }
        var kind: UInt32 = 0
        address = property(kAudioDevicePropertyTransportType)
        size = UInt32(MemoryLayout<UInt32>.size)
        guard AudioObjectGetPropertyData(device, &address, 0, nil, &size, &kind) == noErr else { return false }
        return [kAudioDeviceTransportTypeBuiltIn, kAudioDeviceTransportTypeUSB,
                kAudioDeviceTransportTypeBluetooth, kAudioDeviceTransportTypeBluetoothLE,
                kAudioDeviceTransportTypeHDMI, kAudioDeviceTransportTypeThunderbolt].contains(kind)
    }

    private static func defaultDeviceName(_ selector: AudioObjectPropertySelector) -> String {
        var address = property(selector)
        var device = AudioDeviceID(0)
        var size = UInt32(MemoryLayout<AudioDeviceID>.size)
        let result = AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject),
                                                &address, 0, nil, &size, &device)
        guard result == noErr else { return "无法读取" }
        return name(of: device) ?? "无法读取"
    }

    private static func name(of device: AudioDeviceID) -> String? {
        var address = property(kAudioObjectPropertyName)
        var name: Unmanaged<CFString>?
        var size = UInt32(MemoryLayout.size(ofValue: name))
        let result = AudioObjectGetPropertyData(device, &address, 0, nil, &size, &name)
        guard result == noErr else { return nil }
        return name?.takeRetainedValue() as String?
    }

    private static func property(_ selector: AudioObjectPropertySelector) -> AudioObjectPropertyAddress {
        AudioObjectPropertyAddress(mSelector: selector, mScope: kAudioObjectPropertyScopeGlobal,
                                   mElement: kAudioObjectPropertyElementMain)
    }
}

struct GroupChannel: Decodable {
    var name: String?
    var detail: String?

    static func read(from root: URL) -> Self {
        let task = Process()
        task.executableURL = root.appendingPathComponent(".ptt-runtime/venv/bin/python")
        task.arguments = [root.appendingPathComponent("tools/ptt_group_channel.py").path]
        let output = Pipe()
        task.standardOutput = output
        task.standardError = FileHandle.nullDevice
        do {
            try task.run()
            let data = output.fileHandleForReading.readDataToEndOfFile()
            task.waitUntilExit()
            if task.terminationStatus == 0 {
                return try JSONDecoder().decode(Self.self, from: data)
            }
        } catch {}
        return Self(detail: "无法读取模拟器通道")
    }
}

struct SettingsView: View {
    enum Page: String, CaseIterable {
        case connection = "连接与音频"
        case parameters = "转写参数"
        case shortcuts = "语音快捷指令"
        case replies = "双向语音"
        case manualDot = "Dot 手动测试"
        case log = "测试日志"

        var icon: String {
            switch self {
            case .connection: return "link"
            case .parameters: return "slider.horizontal.3"
            case .shortcuts: return "bolt"
            case .replies: return "waveform.and.mic"
            case .manualDot: return "waveform.badge.plus"
            case .log: return "text.alignleft"
            }
        }
    }

    enum Engine: String {
        case local = "本地 Faster Whisper"
        case doubaoAuto = "豆包输入法"
        case doubao = "豆包手动听写"
    }

    @AppStorage("pttRecognitionEngine") private var engine = Engine.local
    @AppStorage("pttTargetSelection") private var targetSelectionID = "auto"
    @AppStorage("pttFeedbackSoundsEnabled") private var feedbackSoundsEnabled = true
    @AppStorage("pttMuseAutoRestartEnabled") private var museAutoRestartEnabled = true
    @AppStorage("pttMuseRestartThresholdMB") private var museRestartThresholdMB = 1228
    @State private var targets: [TypingApp] = TypingApp.loadAll()
    @State private var showTargetManager = false
    @State private var newTargetName = ""
    @State private var newTargetBundleID = ""
    @State private var newTargetKeyword = ""
    @State private var dictation = ""
    @State private var showFormalSetup = false
    @State private var lastRunWasFormal = false
    @AppStorage("pttTargetChat") private var targetChat = ""
    @FocusState private var dictationFocused: Bool
    @ObservedObject var session: TestSession
    @AppStorage("endPhrase") private var phrase = "完毕"
    @AppStorage("testSeconds") private var seconds = 60
    @AppStorage("speechThreshold") private var threshold = 0.003
    @AppStorage("speechSilenceMS") private var silenceMS = 840
    @AppStorage("doubaoSilenceMS") private var doubaoSilenceMS = 1800
    @AppStorage("doubaoLongCapture") private var doubaoLongCapture = false
    @AppStorage("minimumVoiceMS") private var minimumVoiceMS = 160
    @AppStorage("mergeSeconds") private var mergeSeconds = 45
    @AppStorage("beamSize") private var beamSize = 5
    @AppStorage("voiceShortcutsEnabled") private var shortcutsEnabled = true
    @AppStorage("deletePhrase") private var deletePhrase = "删除{数字}个字"
    @AppStorage("removeLastPhrase") private var removeLastPhrase = "删除上一段"
    @AppStorage("clearPhrase") private var clearPhrase = "清空草稿"
    @AppStorage("undoPhrase") private var undoPhrase = "撤销上一次"
    @AppStorage("switchDotPhrase") private var switchDotPhrase = "切换到Dot，切换到Doc"
    @State private var page = Page.connection
    @State private var route = AudioRoute.read()
    @State private var blueStacksRunning = Self.isBlueStacksRunning
    @State private var androidLiveEnabled = Self.isAndroidLiveEnabled
    @State private var launchingEmulator = false
    @State private var groupChannel = GroupChannel()
    @State private var checkingChannel = false

    private nonisolated static var projectRoot: URL {
        Bundle.main.bundleURL.deletingLastPathComponent()
    }

    private static var androidLiveFlagURL: URL {
        projectRoot.appendingPathComponent(".ptt-runtime/avd-lab/use-live")
    }

    private static var isAndroidLiveEnabled: Bool {
        FileManager.default.fileExists(atPath: androidLiveFlagURL.path)
    }

    private func setAndroidLiveMode(_ enabled: Bool) {
        let fm = FileManager.default
        let flag = Self.androidLiveFlagURL
        if enabled {
            try? fm.createDirectory(at: flag.deletingLastPathComponent(), withIntermediateDirectories: true)
            _ = fm.createFile(atPath: flag.path, contents: Data())
        } else {
            try? fm.removeItem(at: flag)
        }
        androidLiveEnabled = Self.isAndroidLiveEnabled
        Task { await refreshChannel() }
    }

    private nonisolated static func resolveAndroidSDK() -> (sdk: URL, avdHome: URL, userHome: URL?)? {
        let fm = FileManager.default
        let lab = projectRoot.appendingPathComponent(".ptt-runtime/voice-lab")
        let profile = lab.appendingPathComponent("tx-profile").resolvingSymlinksInPath()
        let sdk = profile.deletingLastPathComponent().appendingPathComponent("api35/sdk")
        guard fm.isExecutableFile(atPath: sdk.appendingPathComponent("platform-tools/adb").path),
              fm.fileExists(atPath: profile.appendingPathComponent("CommVM.ini").path) else { return nil }
        return (sdk, profile, nil)
    }

    private nonisolated static func runLabADB(_ args: [String]) -> String? {
        guard let resolved = resolveAndroidSDK() else { return nil }
        let adb = resolved.sdk.appendingPathComponent("platform-tools/adb")
        guard FileManager.default.isExecutableFile(atPath: adb.path) else { return nil }
        let task = Process()
        task.executableURL = adb
        task.arguments = ["-P", "5059", "-s", "emulator-5588"] + args
        let output = Pipe()
        task.standardOutput = output
        task.standardError = FileHandle.nullDevice
        do {
            try task.run()
            let data = output.fileHandleForReading.readDataToEndOfFile()
            task.waitUntilExit()
            return task.terminationStatus == 0 ? String(data: data, encoding: .utf8) : nil
        } catch {
            return nil
        }
    }

    private nonisolated static func openLabIntercomAndGroup(keyword: String?) -> GroupChannel {
        let root = projectRoot
        let task = Process()
        task.executableURL = root.appendingPathComponent(".ptt-runtime/venv/bin/python")
        var args = [root.appendingPathComponent("tools/ptt_group_channel.py").path, "--open-group"]
        if let keyword, !keyword.isEmpty { args.append(keyword) }
        task.arguments = args
        let output = Pipe()
        task.standardOutput = output
        task.standardError = FileHandle.nullDevice
        do {
            try task.run()
            let data = output.fileHandleForReading.readDataToEndOfFile()
            task.waitUntilExit()
            if task.terminationStatus == 0 {
                return try JSONDecoder().decode(GroupChannel.self, from: data)
            }
        } catch {}
        return GroupChannel(detail: "未能打开小米对讲机群聊")
    }

    private var preferredGroupKeyword: String? {
        guard targetSelectionID != "auto",
              let app = targets.first(where: { $0.id == targetSelectionID }) else { return nil }
        return app.channelKeyword
    }

    private func openXiaomiIntercomInLab() {
        guard !checkingChannel else { return }
        let keyword = preferredGroupKeyword
        checkingChannel = true
        Task {
            let result = await Task.detached(priority: .utility) {
                Self.openLabIntercomAndGroup(keyword: keyword)
            }.value
            checkingChannel = false
            groupChannel = result
        }
    }

    private func stopAndroidEmulator() {
        Task {
            _ = await Task.detached(priority: .utility) {
                Self.runLabADB(["emu", "kill"])
            }.value
            try? await Task.sleep(for: .seconds(1))
            await refreshChannel()
        }
    }

    private func launchAndroidEmulator() {
        guard !launchingEmulator else { return }
        guard let resolved = Self.resolveAndroidSDK() else {
            groupChannel = GroupChannel(detail: "未找到 CommVM 配置，请检查 voice-lab/tx-profile 和 API 35 SDK")
            return
        }
        let emulator = resolved.sdk.appendingPathComponent("emulator/emulator")
        guard FileManager.default.isExecutableFile(atPath: emulator.path) else {
            groupChannel = GroupChannel(detail: "未找到 Android 模拟器二进制（\(emulator.path)）")
            return
        }
        let profile = resolved.avdHome
        let key = profile.appendingPathComponent("key").path
        let cert = profile.appendingPathComponent("cert").path
        let liteCandidates = [
            Self.projectRoot.appendingPathComponent(".ptt-runtime/commvm-lite-mult2/images").path,
            Self.projectRoot.deletingLastPathComponent().appendingPathComponent("hal-fix/.ptt-runtime/commvm-lite-mult2/images").path,
        ]
        let images = liteCandidates.first(where: { FileManager.default.isReadableFile(atPath: $0 + "/system.img") })
            ?? profile.appendingPathComponent("images").path
        guard [key, cert, images].allSatisfy({ FileManager.default.isReadableFile(atPath: $0) }) else {
            groupChannel = GroupChannel(detail: "缺少 CommVM 镜像或证书")
            return
        }
        launchingEmulator = true
        let task = Process()
        task.executableURL = emulator
        task.arguments = [
            "-avd", "CommVM", "-port", "5588", "-no-window", "-no-snapshot", "-no-audio",
            "-no-boot-anim", "-no-sim", "-no-metrics", "-gpu", "host", "-cores", "4",
            "-memory", "1536", "-lowram", "-sysdir", images, "-grpc", "8568",
            "-grpc-tls-key", key, "-grpc-tls-cer", cert, "-grpc-tls-ca", cert
        ]
        var env = ProcessInfo.processInfo.environment
        env["ANDROID_HOME"] = resolved.sdk.path
        env["ANDROID_SDK_ROOT"] = resolved.sdk.path
        env["ANDROID_AVD_HOME"] = resolved.avdHome.path
        if let userHome = resolved.userHome {
            env["ANDROID_USER_HOME"] = userHome.path
        }
        env["ANDROID_ADB_SERVER_PORT"] = "5059"
        env["ADB_SERVER_SOCKET"] = "tcp:127.0.0.1:5059"
        task.environment = env
        task.standardInput = FileHandle.nullDevice
        task.standardOutput = FileHandle.nullDevice
        task.standardError = FileHandle.nullDevice
        do {
            try task.run()
        } catch {
            launchingEmulator = false
            groupChannel = GroupChannel(detail: "未能启动 Android 35 模拟器：\(error.localizedDescription)")
            return
        }
        Task {
            var booted = false
            for _ in 0..<45 {
                try? await Task.sleep(for: .seconds(2))
                if !task.isRunning {
                    groupChannel = GroupChannel(detail: "CommVM 启动退出，请检查 5588 端口和证书")
                    launchingEmulator = false
                    return
                }
                let boot = await Task.detached(priority: .utility) {
                    Self.runLabADB(["shell", "getprop", "sys.boot_completed"])?
                        .trimmingCharacters(in: .whitespacesAndNewlines)
                }.value
                if boot == "1" {
                    booted = true
                    break
                }
            }
            if booted {
                let keyword = preferredGroupKeyword
                let result = await Task.detached(priority: .utility) {
                    Self.openLabIntercomAndGroup(keyword: keyword)
                }.value
                groupChannel = result
            } else {
                await refreshChannel()
            }
            launchingEmulator = false
        }
    }

    private static var isBlueStacksRunning: Bool {
        NSRunningApplication.runningApplications(withBundleIdentifier: "com.now.gg.BlueStacks")
            .contains { !$0.isTerminated }
    }

    private func refreshConnection() {
        blueStacksRunning = Self.isBlueStacksRunning
        androidLiveEnabled = Self.isAndroidLiveEnabled
        route = AudioRoute.read()
    }

    private func refreshChannel() async {
        guard !checkingChannel else { return }
        androidLiveEnabled = Self.isAndroidLiveEnabled
        if !androidLiveEnabled && !Self.isBlueStacksRunning {
            groupChannel = GroupChannel(detail: "BlueStacks 尚未运行")
            return
        }
        checkingChannel = true
        defer { checkingChannel = false }
        let root = Self.projectRoot
        let result = await Task.detached(priority: .utility) { GroupChannel.read(from: root) }.value
        guard !Task.isCancelled else { return }
        if !androidLiveEnabled && !Self.isBlueStacksRunning {
            groupChannel = GroupChannel(detail: "BlueStacks 尚未运行")
        } else {
            groupChannel = result
        }
    }

    var body: some View {
        HStack(spacing: 0) {
            VStack(alignment: .leading, spacing: 8) {
                Label("CommAgent", systemImage: "waveform")
                    .font(.headline)
                    .padding(.bottom, 18)
                ForEach(Page.allCases, id: \.self) { item in
                    Button {
                        page = item
                        if item == .connection { refreshConnection() }
                    } label: {
                        Label(item == .log ? logTitle : item.rawValue, systemImage: item.icon)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(10)
                            .foregroundStyle(page == item ? Color.accentColor : .primary)
                            .background(page == item ? Color.accentColor.opacity(0.13) : .clear,
                                        in: RoundedRectangle(cornerRadius: 8))
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                }
                Spacer()
                Label("本地测试", systemImage: "desktopcomputer")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            .padding(16)
            .frame(width: 168)
            .background(.regularMaterial)
            Divider()
            VStack(alignment: .leading, spacing: 0) {
                HStack {
                    Text(page == .log ? logTitle : page.rawValue).font(.title2.bold())
                    Spacer()
                    Label(session.status, systemImage: session.running ? "waveform" : "circle")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                        .accessibilityIdentifier("testStatus")
                }
                .padding(22)
                Divider()
                if let missing = session.missingTargetApp {
                    HStack(spacing: 12) {
                        Image(systemName: "exclamationmark.triangle.fill")
                            .foregroundStyle(.orange)
                            .font(.title3)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(session.missingTargetClosedMidSession
                                 ? "\(missing.label) 已被关闭（未运行）"
                                 : "\(missing.label) 尚未运行")
                                .font(.callout.weight(.semibold))
                            Text(session.missingTargetClosedMidSession
                                 ? "使用过程中检测到目标应用已退出，请重新打开目标聊天窗口（打开后下次按键会自动重连）。"
                                 : "请先打开 \(missing.label) 并进入目标聊天窗口，然后再点「启动」。")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                        Spacer(minLength: 8)
                        Button("打开 \(missing.label)") {
                            session.openTargetApp(missing)
                        }
                        .buttonStyle(.borderedProminent)
                        .tint(.orange)
                        Button("知道了") {
                            session.dismissMissingTargetAlert()
                        }
                        .buttonStyle(.bordered)
                    }
                    .padding(.horizontal, 16)
                    .padding(.vertical, 10)
                    .background(Color.orange.opacity(0.12), in: RoundedRectangle(cornerRadius: 10))
                    .overlay(RoundedRectangle(cornerRadius: 10).stroke(Color.orange.opacity(0.35), lineWidth: 1))
                    .padding(.horizontal, 22)
                    .padding(.top, 12)
                }
                if page == .log {
                    VStack(spacing: 0) {
                        if session.needsAccessibility {
                            HStack {
                                Text("首次使用请授权「CommAgent」。如果更新后开关仍开启却无法使用，请重新添加新版 App。")
                                    .foregroundStyle(.secondary)
                                Spacer()
                                Button("打开辅助功能设置") { session.openAccessibilitySettings() }
                            }
                            .padding(.horizontal, 22)
                            .padding(.top, 16)
                        }
                        if session.offerManualTypingTarget && !session.running && session.missingTargetApp == nil {
                            HStack {
                                Text("未能自动定位当前聊天的输入框。").foregroundStyle(.secondary)
                                Spacer()
                                Button("手动选择输入框") {
                                    session.selectTypingTarget { target in startSession(typing: target) }
                                }
                                .disabled(session.inputMode != nil || engine != .doubaoAuto || repliesChanged)
                            }
                            .padding(.horizontal, 22)
                            .padding(.top, 12)
                        }
                        if session.savedDraft != nil {
                            HStack {
                                Text("草稿已备份").foregroundStyle(.secondary)
                                Spacer()
                                Button("复制草稿") { session.copySavedDraft() }
                            }
                            .padding(.horizontal, 22)
                            .padding(.top, 12)
                        }
                        if !lastRunWasFormal && !session.typingMode && !session.offerManualTypingTarget
                            && !session.selectingTypingTarget { testInstructions }
                        if engine == .doubao { doubaoEditor }
                        if session.preparingDoubao {
                            VStack(alignment: .leading, spacing: 6) {
                                Text("豆包听写框 · 自动填入").font(.caption).foregroundStyle(.secondary)
                                AutomaticDictationField()
                                    .id(session.doubaoFocusRequest)
                                    .frame(height: 38)
                            }
                            .padding(.horizontal, 22)
                            .padding(.top, 12)
                        }
                        logs
                    }
                } else {
                    ScrollView {
                        VStack(spacing: 14) {
                            switch page {
                            case .connection: connection
                            case .parameters: parameters
                            case .shortcuts: shortcuts
                            case .replies: replySettings
                            case .manualDot: manualDotSettings
                            case .log: EmptyView()
                            }
                        }
                        .padding(22)
                        .frame(maxWidth: .infinity, alignment: .topLeading)
                    }
                }
                Divider()
                HStack(spacing: 8) {
                    Text(session.inputMode.map { "已选\($0.label) · 切换前先停止" }
                         ?? (session.running ? "测试进行中" : "输入方式二选一"))
                        .font(.callout)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                    Spacer(minLength: 8)
                    if session.running {
                        Button("停止监听") { session.stop() }
                            .buttonStyle(.bordered)
                            .disabled(session.stopping)
                    } else {
                        Button("开始测试") { startSession() }
                            .buttonStyle(.bordered)
                            .disabled(session.inputMode != nil)
                    }
                    Divider().frame(height: 18).padding(.horizontal, 4)
                    Text(session.manualDotEnabled ? session.dotMode.rawValue
                         : repliesChanged ? "请保存双向语音设置"
                         : savedPlan.dotGroup != nil && (targetSelectionID == "codex" || (targetSelectionID == "auto" && groupChannel.name == savedPlan.dotGroup))
                            ? (savedPlan.dotReplies ? "Dot 双向语音" : "Dot 单向听写")
                            : session.armReplies ? "自动回传已开启" : "自动回传已关闭")
                        .font(.caption).foregroundStyle(.secondary)
                    Button(session.manualDotEnabled ? "选择 Dot 输入框" : "启动") {
                        page = .log
                        let root = Self.projectRoot
                        session.selectTypingTarget(forSelectionID: targetSelectionID, root: root,
                                                   onChannelResolved: { channel in
                                                       if Self.isAndroidLiveEnabled || Self.isBlueStacksRunning {
                                                           groupChannel = channel
                                                       }
                                                   }) { target in
                            startSession(typing: target)
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(session.running || session.inputMode != nil || engine != .doubaoAuto || repliesChanged)
                    .help(directStartHelp)
                    Button("软件辅助输入") {
                        if session.reserve(.assisted) { showFormalSetup = true }
                    }
                    .buttonStyle(.bordered)
                    .disabled(session.running || session.inputMode != nil)
                }
                .padding(.horizontal, 22)
                .padding(.vertical, 12)
            }
        }
        .frame(minWidth: 720, minHeight: 470)
        .onAppear {
            loadPlan()
            session.startMuseMemoryMonitor()
        }
        .task(id: page) { if page == .connection { await refreshChannel() } }
        .sheet(isPresented: $showFormalSetup, onDismiss: { session.release(.assisted) }) {
            formalSetup
        }
        .sheet(isPresented: $showTargetManager) {
            targetManagerSheet
        }
        .onReceive(NSWorkspace.shared.notificationCenter.publisher(for: NSWorkspace.didLaunchApplicationNotification)) { notification in
            let wasRunning = blueStacksRunning
            blueStacksRunning = Self.isBlueStacksRunning
            if !wasRunning && blueStacksRunning && page == .connection {
                Task { await refreshChannel() }
            }
            if let app = notification.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication {
                session.handleWorkspaceAppLaunched(app)
            }
        }
        .onReceive(NSWorkspace.shared.notificationCenter.publisher(for: NSWorkspace.didTerminateApplicationNotification)) { notification in
            blueStacksRunning = Self.isBlueStacksRunning
            if !androidLiveEnabled && !blueStacksRunning {
                groupChannel = GroupChannel(detail: "BlueStacks 尚未运行")
            }
            if let app = notification.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication {
                session.handleWorkspaceAppTerminated(app)
            }
        }
        .onChange(of: session.doubaoFocusRequest) { _ in page = .log }
        .onChange(of: session.activeChannelName) { name in
            if let name { groupChannel = GroupChannel(name: name) }
        }
        // The new verified token usually arrives while the log tab is visible.
        // Watch at the root, not in the conditionally-mounted Dot panel.
        .onChange(of: session.extractedDotReply) { text in
            if let text, dotReplyText.isEmpty { dotReplyText = text }
        }
        .onChange(of: session.manualDotEnabled) { enabled in
            if !enabled { session.dotMode = .manual }
        }
        .onChange(of: session.manualDotTurn?.nonce) { nonce in
            dotApproval = nil
            if nonce != nil { dotReplyText = "" }
        }
    }

    private var directStartHelp: String {
        if session.manualDotEnabled { return "只选择并锁定原 Dot 输入框，不会自动启动监听" }
        if targetSelectionID == "auto" {
            if let matched = TypingApp.matching(channelName: groupChannel.name) {
                return "使用豆包自动听写，按当前群名定位 \(matched.label) 聊天的输入框"
            }
            return "使用豆包自动听写，按当前群名自动匹配已配置的目标客户端"
        }
        let label = TypingApp.selectionLabel(for: targetSelectionID, in: targets)
        return "使用豆包自动听写，定位当前 \(label) 聊天的输入框"
    }

    private var museMemoryCaption: String {
        let current: String
        if let mb = session.museMemoryMB {
            if mb >= 1024 {
                current = String(format: "当前 Muse 物理内存约 %.2f GB", mb / 1024.0)
            } else {
                current = String(format: "当前 Muse 物理内存约 %.0f MB", mb)
            }
        } else {
            current = "Muse 未运行"
        }
        return "\(current) · 仅在后台空闲超过 90 秒、无听写/回复任务且超阈值时静默重启（最短间隔 15 分钟）。"
    }

    private var resolvedTargetSummary: String {
        if targetSelectionID == "auto" {
            if let matched = TypingApp.matching(channelName: groupChannel.name) {
                return "当前群匹配：\(matched.label)（关键词「\(matched.channelKeyword)」）"
            }
            let keywords = targets.map(\.channelKeyword).joined(separator: " / ")
            return "等待匹配群名（已配置关键词：\(keywords)）"
        }
        return "固定目标：\(TypingApp.selectionLabel(for: targetSelectionID, in: targets))"
    }

    private var runningDesktopApps: [(name: String, bundleID: String)] {
        let selfPID = ProcessInfo.processInfo.processIdentifier
        var seen = Set<String>()
        return NSWorkspace.shared.runningApplications
            .filter { $0.activationPolicy == .regular && !$0.isTerminated && $0.processIdentifier != selfPID }
            .compactMap { app -> (String, String)? in
                guard let bundleID = app.bundleIdentifier, !bundleID.isEmpty, seen.insert(bundleID).inserted else {
                    return nil
                }
                return (app.localizedName ?? bundleID, bundleID)
            }
            .sorted { $0.0.localizedCaseInsensitiveCompare($1.0) == .orderedAscending }
    }

    private var targetManagerSheet: some View {
        let running = runningDesktopApps
        return VStack(alignment: .leading, spacing: 14) {
            HStack {
                Label("管理目标客户端与群名映射", systemImage: "square.stack.3d.up").font(.title3.bold())
                Spacer()
                Button("完成") { showTargetManager = false }.keyboardShortcut(.defaultAction)
            }
            Text("在小米对讲机新建对应群后，把群名关键词与桌面应用绑定即可自动切群跟随。网页版 Agent 建议先用 Chrome「安装为应用」生成独立 App。")
                .font(.caption)
                .foregroundStyle(.secondary)
            Divider()
            ScrollView {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(targets) { item in
                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("\(item.name)  ←  群名含「\(item.channelKeyword)」").font(.callout.bold())
                                Text(item.bundleIdentifier).font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                            if item.builtIn {
                                Text("内置").font(.caption).foregroundStyle(.secondary)
                            } else {
                                Button("删除", role: .destructive) {
                                    targets.removeAll { $0.id == item.id }
                                    TypingApp.saveAll(targets)
                                    if targetSelectionID == item.id { targetSelectionID = "auto" }
                                }
                                .buttonStyle(.borderless)
                            }
                        }
                        .padding(8)
                        .background(.quaternary.opacity(0.35), in: RoundedRectangle(cornerRadius: 8))
                    }
                }
            }
            .frame(maxHeight: 160)
            Divider()
            Text("添加新目标").font(.headline)
            if !running.isEmpty {
                Menu("从正在运行的应用快速填入…") {
                    ForEach(running, id: \.bundleID) { app in
                        Button("\(app.name) (\(app.bundleID))") {
                            newTargetName = app.name
                            newTargetBundleID = app.bundleID
                            if newTargetKeyword.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                                newTargetKeyword = app.name
                            }
                        }
                    }
                }
            }
            LabeledContent("目标名称") {
                TextField("例如：Workbuddy / 千问办公", text: $newTargetName)
                    .labelsHidden()
                    .textFieldStyle(.roundedBorder)
            }
            LabeledContent("Bundle ID") {
                TextField("自动填入或手动输入，如 com.example.app", text: $newTargetBundleID)
                    .labelsHidden()
                    .textFieldStyle(.roundedBorder)
            }
            LabeledContent("群名关键词") {
                TextField("对应小米对讲机群名，例如：workbuddy / 千问", text: $newTargetKeyword)
                    .labelsHidden()
                    .textFieldStyle(.roundedBorder)
            }
            HStack {
                Spacer()
                Button("添加并保存") {
                    let name = newTargetName.trimmingCharacters(in: .whitespacesAndNewlines)
                    let bid = newTargetBundleID.trimmingCharacters(in: .whitespacesAndNewlines)
                    let kw = newTargetKeyword.trimmingCharacters(in: .whitespacesAndNewlines)
                    guard !name.isEmpty, !bid.isEmpty, !kw.isEmpty else { return }
                    let profile = TypingApp(id: UUID().uuidString.lowercased(),
                                            name: name, bundleIdentifier: bid,
                                            channelKeyword: kw, builtIn: false)
                    targets.append(profile)
                    TypingApp.saveAll(targets)
                    newTargetName = ""
                    newTargetBundleID = ""
                    newTargetKeyword = ""
                }
                .buttonStyle(.borderedProminent)
                .disabled(newTargetName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                          || newTargetBundleID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                          || newTargetKeyword.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .padding(22)
        .frame(width: 520)
    }

    private var logTitle: String {
        session.typingMode ? "实时打字日志" : (lastRunWasFormal ? "正式监听日志" : "测试日志")
    }

    private var formalSetup: some View {
        VStack(alignment: .leading, spacing: 16) {
            Label("软件辅助输入", systemImage: "paperplane").font(.title2.bold())
            if engine == .doubao {
                Text("请先选择本地识别或豆包自动听写。手动听写用于测试。")
                Button("打开转写参数") {
                    showFormalSetup = false
                    page = .parameters
                }
            } else {
                Text("识别到结束词后，App 会把草稿发送到下面的 Codex 聊天。")
                LabeledContent("识别引擎", value: engine == .doubaoAuto ? "豆包输入法（自动）" : engine.rawValue)
                LabeledContent("结束词", value: phrase)
                LabeledContent("目标聊天 ID") {
                    TextField("Codex 聊天 UUID", text: $targetChat)
                        .labelsHidden()
                        .textFieldStyle(.roundedBorder)
                }
                if formalTarget == nil {
                    Text("请输入有效的 Codex 聊天 UUID。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                HStack {
                    Spacer()
                    Button("取消") { showFormalSetup = false }.keyboardShortcut(.cancelAction)
                    Button("确认并启动") {
                        guard let thread = formalTarget else { return }
                        showFormalSetup = false
                        startSession(thread: thread)
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(formalTarget == nil)
                }
            }
        }
        .padding(24)
        .frame(width: 480)
    }

    private var formalTarget: String? {
        UUID(uuidString: targetChat.trimmingCharacters(in: .whitespacesAndNewlines))?
            .uuidString.lowercased()
    }

    private func startSession(thread: String? = nil, typing: TypingTarget? = nil) {
        page = .log
        lastRunWasFormal = thread != nil
        let options = testOptions + (typing == nil ? [] : ["--telemic"])
        session.start(phrase: phrase, seconds: seconds, options: options,
                      manualDictation: engine == .doubao, automaticDictation: engine == .doubaoAuto,
                      thread: thread, typing: typing, handsFree: typing != nil)
        if engine == .doubao { dictationFocused = true }
    }

    private var connection: some View {
        let requiresInput = engine != .local
        let ready = route.ready(requiresInput: requiresInput)
        return VStack(spacing: 14) {
            card("连接状态", icon: "link") {
                Toggle("使用 CommVM 实时取音（无外放）", isOn: Binding(
                    get: { androidLiveEnabled },
                    set: { setAndroidLiveMode($0) }
                ))
                .disabled(session.running || session.selectingTypingTarget)
                Divider()
                if androidLiveEnabled {
                    let emulatorConnected = groupChannel.name != nil
                        || (groupChannel.detail?.contains("打开小米对讲机群聊") == true)
                    let emulatorStatus = launchingEmulator
                        ? "正在启动并打开对讲机…"
                        : (checkingChannel ? "检查中…" : (emulatorConnected ? "已连接 · emulator-5588" : "未连接"))
                    VStack(alignment: .leading, spacing: 8) {
                        HStack {
                            Text("CommVM 收发模拟器")
                            Spacer()
                            Label(emulatorStatus, systemImage: emulatorConnected ? "checkmark.circle.fill" : "circle")
                                .foregroundStyle(emulatorConnected ? Color.green : .secondary)
                                .lineLimit(1)
                                .fixedSize(horizontal: true, vertical: false)
                        }
                        HStack(spacing: 8) {
                            if !emulatorConnected {
                                Button(launchingEmulator ? "启动中…" : "启动模拟器") { launchAndroidEmulator() }
                                    .disabled(launchingEmulator)
                            } else {
                                Button("打开对讲机") { openXiaomiIntercomInLab() }
                                    .disabled(checkingChannel)
                                Button("关闭模拟器") { stopAndroidEmulator() }
                                    .disabled(session.running || session.selectingTypingTarget)
                            }
                        }
                    }
                } else {
                    LabeledContent("BlueStacks Air") {
                        Label(blueStacksRunning ? "正在运行" : "未运行",
                              systemImage: blueStacksRunning ? "checkmark.circle.fill" : "circle")
                            .foregroundStyle(blueStacksRunning ? Color.green : .secondary)
                    }
                }
                Divider()
                HStack {
                    Text("当前通道")
                    Text(checkingChannel ? "读取中…" : (groupChannel.name ?? "未确认"))
                        .foregroundStyle(groupChannel.name == nil ? .secondary : .primary)
                        .lineLimit(1)
                    Spacer()
                    Button("刷新通道") { Task { await refreshChannel() } }
                        .disabled((!androidLiveEnabled && !blueStacksRunning) || checkingChannel)
                }
                .help("显示模拟器当前打开的群聊，用于选择上屏目标")
                if !checkingChannel, groupChannel.name == nil, let detail = groupChannel.detail {
                    Text(detail).font(.caption).foregroundStyle(.secondary)
                }
                Divider()
                HStack {
                    Picker("目标客户端", selection: $targetSelectionID) {
                        Text("自动（按当前群名）").tag("auto")
                        ForEach(targets) { item in
                            Text(item.label).tag(item.id)
                        }
                    }
                    .disabled(session.running || session.selectingTypingTarget)
                    Button("管理目标…") {
                        targets = TypingApp.loadAll()
                        showTargetManager = true
                    }
                    .disabled(session.running || session.selectingTypingTarget)
                }
                Text(resolvedTargetSummary)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Divider()
                HStack {
                    Toggle("播放发送与异常提示音", isOn: $feedbackSoundsEnabled)
                    Button("试听") {
                        if let sound = NSSound(named: NSSound.Name("Tink")) {
                            sound.volume = 0.45
                            sound.play()
                        }
                    }
                    .disabled(!feedbackSoundsEnabled)
                }
                Text("成功按回车发送时播放轻音 Tink，未识别或跳过时播放 Basso，方便盲操作确认。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Divider()
                HStack {
                    Toggle("Muse 空闲内存过高时自动重启", isOn: $museAutoRestartEnabled)
                    Picker("", selection: $museRestartThresholdMB) {
                        Text("1.0 GB").tag(1024)
                        Text("1.2 GB").tag(1228)
                        Text("1.5 GB").tag(1536)
                        Text("2.0 GB").tag(2048)
                    }
                    .labelsHidden()
                    .frame(width: 92)
                    .disabled(!museAutoRestartEnabled)
                    Button(session.restartingMuse ? "重启中…" : "立即重启") {
                        session.restartMuseNow()
                    }
                    .disabled(session.restartingMuse || session.museMemoryMB == nil)
                }
                Text(museMemoryCaption)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Divider()
                LabeledContent("豆包麦克风（唯一必需）") {
                    Label(route.telemicInstalled ? "Telemic 已就绪" : "未检测到 Telemic",
                          systemImage: route.telemicInstalled ? "checkmark.circle.fill" : "exclamationmark.triangle.fill")
                        .foregroundStyle(route.telemicInstalled ? Color.green : Color.orange)
                        .lineLimit(1)
                }
                Text(androidLiveEnabled
                     ? "仅需在豆包输入法语音设置里将麦克风选为 Telemic。Mac 默认输入/输出可按平时习惯自由设置（耳机、音响、UU 远程等），与对讲机音频完全隔离。"
                     : "豆包麦克风选 Telemic。启动会静音 BlueStacks 并读取小米对讲机语音缓存，停止时恢复音量。")
                    .font(.caption).foregroundStyle(.secondary)
                if androidLiveEnabled {
                    DisclosureGroup("Mac 系统音频状态（不影响 Android 35 实时取音）") {
                        VStack(alignment: .leading, spacing: 6) {
                            LabeledContent("默认音频输入", value: route.input)
                            LabeledContent("媒体输出", value: route.output)
                            LabeledContent("系统提示音输出", value: route.alerts)
                            LabeledContent("BlackHole 2ch（旧版备用）", value: route.blackHoleInstalled ? "已检测到" : "未检测到")
                            HStack {
                                Button("检查音频") { refreshConnection() }
                                Button("打开声音设置") {
                                    if let url = URL(string: "x-apple.systempreferences:com.apple.Sound-Settings.extension") {
                                        NSWorkspace.shared.open(url)
                                    }
                                }
                            }
                            .padding(.top, 4)
                        }
                        .padding(.top, 6)
                    }
                    .font(.callout)
                } else {
                    Divider()
                    LabeledContent("默认音频输入", value: route.input)
                    LabeledContent("媒体输出", value: route.output)
                    LabeledContent("系统提示音输出", value: route.alerts)
                    Divider()
                    LabeledContent("BlackHole 2ch", value: route.blackHoleInstalled ? "已检测到" : "未检测到")
                    if !ready {
                        Text(requiresInput ? "传统测试和辅助输入使用 BlackHole 2ch 输入与输出。"
                                           : "传统测试和辅助输入使用 BlackHole 2ch 输出。")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    HStack {
                        Button("检查音频") { refreshConnection() }
                        Button("打开声音设置") {
                            if let url = URL(string: "x-apple.systempreferences:com.apple.Sound-Settings.extension") {
                                NSWorkspace.shared.open(url)
                            }
                        }
                    }
                }
            }
            card("对讲机测试", icon: "waveform") {
                Text(androidLiveEnabled
                     ? "在 Android 35 模拟器打开小米对讲机群聊，点击底部「启动」后按住对讲键说话，再单独说结束词即可发送。"
                     : "在 BlueStacks 打开小米对讲机群并确认语音可自动播放。开始测试后按住对讲键说话，再单独说结束词。")
                    .foregroundStyle(.secondary)
                LabeledContent("结束词", value: phrase)
                if engine != .doubao {
                    LabeledContent("测试时长", value: "\(seconds) 秒")
                }
                Button("调整参数") { page = .parameters }
            }
        }
    }

    private var testOptions: [String] {
        var tuning = [
            "--threshold", String(threshold),
            "--silence-ms", String(engine == .doubaoAuto ? doubaoSilenceMS : silenceMS),
            "--minimum-voice-ms", String(minimumVoiceMS),
            "--merge-seconds", String(mergeSeconds),
            "--beam-size", String(beamSize)
        ]
        if engine == .doubaoAuto && doubaoLongCapture { tuning.append("--long-capture") }
        guard shortcutsEnabled else { return tuning }
        return tuning + ["--delete-phrase", deletePhrase,
                         "--remove-last-phrase", removeLastPhrase, "--clear-phrase", clearPhrase,
                         "--undo-phrase", undoPhrase]
    }

    private var parameters: some View {
        VStack(spacing: 14) {
            card("语音识别", icon: "mic") {
                Picker("识别引擎", selection: $engine) {
                    Text(Engine.local.rawValue).tag(Engine.local)
                    Text("豆包输入法（自动）").tag(Engine.doubaoAuto)
                    Text(Engine.doubao.rawValue).tag(Engine.doubao)
                }
                if engine == .local {
                    LabeledContent("识别模型", value: "Faster Whisper small")
                    LabeledContent("转写语言", value: "普通话 · 简体中文")
                } else if engine == .doubaoAuto {
                    Text("App 在停顿后自动触发豆包听写，结果留在 App 内。默认等 1.8 秒停顿，每段最多 12 秒。等日志出字再说下一段，音频可能由豆包在线处理。")
                        .foregroundStyle(.secondary)
                } else {
                    Text("使用已安装的豆包输入法手动听写。听写音频可能由豆包在线处理。")
                        .foregroundStyle(.secondary)
                }
                Divider()
                VStack(alignment: .leading, spacing: 12) {
                    LabeledContent("结束词") {
                        TextField("结束词", text: $phrase)
                            .labelsHidden()
                            .frame(width: 145)
                    }
                    Text("输入 2–12 个汉字。单独说出结束词可验证指令分段。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    if engine != .doubao {
                        LabeledContent("测试时长") {
                            Stepper("\(seconds) 秒", value: $seconds, in: 15...300, step: 5).fixedSize()
                        }
                    }
                }
                .disabled(session.running)
            }
            if engine != .doubao {
                card("收音与分段", icon: "waveform.path") {
                    if engine == .doubaoAuto {
                        LabeledContent("免按快捷键", value: TypingTarget.handsFreeShortcutLabel)
                        Text("「启动」在收到完整语音缓存后自动听写。请在豆包选 Telemic 并设置相同的免按快捷键。下方调校适用于传统测试和软件辅助输入。")
                            .font(.caption).foregroundStyle(.secondary)
                        Divider()
                        Toggle("60 秒长段录音", isOn: $doubaoLongCapture)
                        Text("从第一声起连续收满 60 秒，中途不回放。录完后依次转写，录音内可以停顿。")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        Divider()
                    }
                    LabeledContent("收音阈值") {
                        Stepper(threshold.formatted(.number.precision(.fractionLength(4))),
                                value: $threshold, in: 0.0005...0.020, step: 0.0005).fixedSize()
                    }
                    Text("阈值越低，越容易收进轻声和背景声。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    Divider()
                    LabeledContent("停顿分段时间") {
                        if engine == .doubaoAuto {
                            Stepper("\(doubaoSilenceMS) 毫秒", value: $doubaoSilenceMS,
                                    in: 1200...4000, step: 100).fixedSize().disabled(doubaoLongCapture)
                        } else {
                            Stepper("\(silenceMS) 毫秒", value: $silenceMS,
                                    in: 200...2500, step: 20).fixedSize()
                        }
                    }
                    LabeledContent("最少有效语音") {
                        Stepper("\(minimumVoiceMS) 毫秒", value: $minimumVoiceMS, in: 60...500, step: 20).fixedSize()
                    }
                    if engine == .local {
                        LabeledContent("转写搜索宽度") {
                            Stepper("\(beamSize)", value: $beamSize, in: 1...10).fixedSize()
                        }
                    }
                    Button("恢复调校默认值") {
                        threshold = 0.003
                        silenceMS = 840
                        doubaoSilenceMS = 1800
                        doubaoLongCapture = false
                        minimumVoiceMS = 160
                        mergeSeconds = 45
                        beamSize = 5
                    }
                }
            }
            card("指令拼接", icon: "text.alignleft") {
                LabeledContent("拼接间隔") {
                    Stepper("\(mergeSeconds) 秒", value: $mergeSeconds, in: 5...180, step: 5).fixedSize()
                }
            }
        }
        .disabled(session.running)
    }

    @State private var plan = ReplyPlan()
    @State private var planStatus = ""
    @State private var loadedPlan = false
    @State private var savedPlan = ReplyPlan()
    @State private var volcengineKeyInput = ""
    @State private var volcengineKeyConfigured = false
    @State private var volcengineKeyStatus = ""
    private var repliesChanged: Bool { plan != savedPlan }
    private static var volcengineKeyURL: URL {
        projectRoot.appendingPathComponent(".ptt-runtime/volcengine-api-key.private.txt")
    }
    private func refreshVolcengineKeyStatus() {
        let envKey = ProcessInfo.processInfo.environment["VOLCENGINE_TTS_API_KEY"]?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        if !envKey.isEmpty {
            volcengineKeyConfigured = true
            return
        }
        if let raw = try? String(contentsOf: Self.volcengineKeyURL, encoding: .utf8),
           !raw.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            volcengineKeyConfigured = true
        } else {
            volcengineKeyConfigured = false
        }
    }
    private func saveVolcengineKey() {
        let trimmed = volcengineKeyInput.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            volcengineKeyStatus = "请先粘贴有效的火山 X-Api-Key"
            return
        }
        do {
            let url = Self.volcengineKeyURL
            try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data((trimmed + "\n").utf8).write(to: url, options: .atomic)
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
            volcengineKeyInput = ""
            volcengineKeyConfigured = true
            volcengineKeyStatus = "已保存本机 Key（仅留本机，不写入配置或仓库）"
        } catch {
            volcengineKeyStatus = "保存 Key 失败，请检查目录权限"
        }
    }
    private func clearVolcengineKey() {
        try? FileManager.default.removeItem(at: Self.volcengineKeyURL)
        volcengineKeyInput = ""
        refreshVolcengineKeyStatus()
        volcengineKeyStatus = volcengineKeyConfigured ? "检测到环境变量 Key，仍可用火山语音" : "已清除本机 Key，将自动回退本地婷婷"
    }
    private func loadPlan() {
        refreshVolcengineKeyStatus()
        guard !loadedPlan else { return }
        do {
            if FileManager.default.fileExists(atPath: Self.planURL.path) {
                let data = try Data(contentsOf: Self.planURL)
                var saved = try ReplyPlan.load(data)
                for item in targets where item.replyClientId != item.id {
                    if let legacy = saved.groups[item.id], !legacy.isEmpty,
                       (saved.groups[item.replyClientId] ?? "").isEmpty {
                        saved.groups[item.replyClientId] = legacy
                    }
                }
                savedPlan = saved
                plan = saved
                session.savedDotGroup = saved.dotGroup
                session.savedDotReplies = saved.dotReplies
                session.savedDotProactive = saved.dotProactive
                session.savedDotLimit = saved.limit
                session.savedReplyPlan = saved
                session.armReplies = saved.armed
                session.savedReplyHash = session.armReplies ? SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined() : nil
            }
            loadedPlan = true
        } catch { planStatus = "无法读取原设置，已禁止覆盖" }
    }
    private static var planURL: URL {
        projectRoot.appendingPathComponent(".ptt-runtime/reply-plan.json")
    }
    private var validatedPlan: ReplyPlan { plan.forSaving(targets: Set(targets.map(\.replyClientId))) }
    private func savePlan() {
        do {
            let saved = validatedPlan
            guard loadedPlan, !session.running, saved.error == nil else { return }
            let url = Self.planURL
            try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
            let data = try JSONEncoder().encode(saved)
            try data.write(to: url, options: .atomic)
            session.manualDotEnabled = false
            session.savedDotGroup = saved.dotGroup
            session.savedDotReplies = saved.dotReplies
            session.savedDotProactive = saved.dotProactive
            session.savedDotLimit = saved.limit
            session.savedReplyPlan = saved
            session.armReplies = saved.armed
            session.savedReplyHash = session.armReplies ? SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined() : nil
            plan = saved
            savedPlan = saved
            planStatus = "已保存到本机"
        } catch { planStatus = "保存失败，请检查目录权限" }
    }
    @State private var dotReplyText = ""
    @State private var dotApproval: String?

    private func dotProof(_ turn: ManualDotTicket) -> String? {
        turn.approvalKey(for: dotReplyText)
    }

    private var manualDotSettings: some View {
        VStack(spacing: 14) {
            card("同一个 Dot 聊天", icon: "mic") {
                Toggle("手动测试（仅本次监听）", isOn: $session.manualDotEnabled)
                    .disabled(session.running || session.selectingTypingTarget || savedPlan.dotGroup != nil)
                Text("日常使用请在「双向语音 → Codex」勾选 Dot 模式。手动测试需要先关闭已保存的 Dot 模式。")
                    .font(.caption).foregroundStyle(.secondary)
                Toggle("仅允许首轮提问，下一轮开始前停止", isOn: $session.dotSingleTurn)
                    .disabled(!session.manualDotEnabled || session.running || session.selectingTypingTarget)
                Picker("本次回复方式", selection: $session.dotMode) {
                    ForEach(DotReplyMode.allCases, id: \.self) { mode in Text(mode.rawValue).tag(mode) }
                }.disabled(!session.manualDotEnabled || session.running || session.selectingTypingTarget)
                if session.dotMode != .manual {
                    Text(session.dotMode == .automatic
                         ? "本次监听会把匹配的短回复直接发到下方群，群成员都可听到。请勿提问私密内容。"
                         : "只提取当前窗口本轮的短回复。请保持输入框聚焦，提取后核对并手动确认。")
                        .font(.caption).foregroundStyle(.orange)
                }
                TextField("已获准测试的对讲群全名", text: $session.manualDotGroup)
                    .disabled(session.running || session.selectingTypingTarget || !session.manualDotEnabled)
                Text("填入已获准的测试群全名。点「选择 Dot 输入框」，再点原 Dot 的空输入框，然后点小窗中的「锁定输入框」。锁定和启动监听是两件事，随时可取消。本次不使用 Codex 或 Antigravity 的回传设置。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            card("粘贴本轮完整的最终回复", icon: "text.bubble") {
                Text("从当前 Dot 对话手动复制已完成的一条，粘贴到这里。不读取剪贴板或私有日志；请不要贴过程消息或私密内容。最多 \(ManualDotText.limit) 字。")
                    .font(.caption).foregroundStyle(.secondary)
                TextEditor(text: $dotReplyText)
                    .font(.body).frame(minHeight: 118)
                    .overlay(RoundedRectangle(cornerRadius: 6).strokeBorder(.quaternary))
                    .accessibilityLabel("本轮 Dot 最终回复全文")
                HStack {
                    Button("仅本机试听") { session.previewDotReply(dotReplyText) }
                        .disabled(ManualDotText.selected(dotReplyText) == nil)
                    Spacer()
                    Button("清空文字") { dotReplyText = "" }
                        .disabled(dotReplyText.isEmpty)
                }
                if let turn = session.manualDotTurn {
                    Text("本轮 \(turn.shortCode) · 来源群：\(turn.group)")
                        .font(.headline).textSelection(.enabled)
                    Text("90 秒内有效。切群、再提问或停止监听都会取消。确认后，该群里的其他人也能听见这段话。")
                        .font(.caption).foregroundStyle(.secondary)
                    let confirmed = dotApproval != nil && dotApproval == dotProof(turn)
                    Toggle("这段全文是本轮已完成的 Dot 回复，我确认发回上述群", isOn: Binding(
                        get: { dotApproval != nil && dotApproval == dotProof(turn) },
                        set: { dotApproval = $0 ? dotProof(turn) : nil }))
                    HStack {
                        Button("放弃本轮") { session.cancelDotReply() }
                        Spacer()
                        Button("回传本条") {
                            session.returnDotReply(dotReplyText, confirmed: dotApproval != nil && dotApproval == dotProof(turn))
                            dotApproval = nil
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(!confirmed || turn.command(dotReplyText, confirmed: true) == nil)
                    }
                } else {
                    Text("当前没有可验证的提问轮次，只能试听。").foregroundStyle(.secondary)
                }
                if !session.manualDotStatus.isEmpty {
                    Text(session.manualDotStatus).font(.caption)
                }
            }
        }
        .onChange(of: dotReplyText) { _ in dotApproval = nil }
    }

    private var replySettings: some View {
        VStack(spacing: 14) {
            card("自动回复", icon: "arrow.left.arrow.right") {
                HStack {
                    Toggle("语音回传总开关", isOn: $plan.enabled).toggleStyle(.switch)
                    Spacer()
                    Label("−3 dB", systemImage: "waveform").foregroundStyle(.secondary)
                }
                Text("总开关和对应客户端都开启后才会回传。只读本次提交的聊天和最终回复，等待期间切对讲群即取消。")
                    .font(.caption).foregroundStyle(.secondary)
                if plan.enabled {
                    Toggle("轻柔降低停顿底噪（实验）", isOn: Binding(
                        get: { plan.soften ?? false }, set: { plan.soften = $0 }))
                }
                Divider()
                Picker("中文音色", selection: $plan.voice) {
                    Text("火山 · 小何 2.0（断网回退婷婷）").tag("zh_female_xiaohe_uranus_bigtts")
                    Text("火山 · vv 弯弯（断网回退婷婷）").tag("zh_female_vv_uranus_bigtts")
                    Text("本地 · 婷婷（离线）").tag("Tingting")
                    Text("本地 · Eddy（离线）").tag("Eddy (中文（中国大陆）)")
                }
                if plan.voice.hasPrefix("zh_") {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(volcengineKeyConfigured
                             ? "已配置本机火山 Key · 合成异常或断网时自动回退本地婷婷。"
                             : "未配置本机火山 Key · 保存后启用，未配置时自动回退本地婷婷。")
                            .font(.caption)
                            .foregroundStyle(volcengineKeyConfigured ? Color.secondary : Color.orange)
                        HStack(spacing: 8) {
                            SecureField(volcengineKeyConfigured ? "输入新 Key 以更新（留空保持当前）" : "粘贴火山引擎 X-Api-Key", text: $volcengineKeyInput)
                                .textFieldStyle(.roundedBorder)
                            Button("保存 Key") { saveVolcengineKey() }
                                .buttonStyle(.bordered)
                                .disabled(volcengineKeyInput.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                            if volcengineKeyConfigured {
                                Button("清除") { clearVolcengineKey() }
                                    .buttonStyle(.bordered)
                            }
                        }
                        if !volcengineKeyStatus.isEmpty {
                            Text(volcengineKeyStatus).font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
                HStack {
                    Text("语速")
                    Slider(value: Binding(get: { Double(plan.rate) }, set: { plan.rate = Int($0) }),
                           in: 120...240, step: 10)
                    Text("\(plan.rate) 词/分").monospacedDigit()
                }
                HStack(spacing: 8) {
                    Text("回复上限")
                    TextField("300", value: Binding(
                        get: { plan.limit },
                        set: { plan.limit = min(1000, max(20, $0)) }
                    ), format: .number)
                    .textFieldStyle(.roundedBorder)
                    .frame(width: 68)
                    Text("字")
                    Stepper("", value: $plan.limit, in: 20...1000, step: 20).labelsHidden()
                    Spacer()
                    ForEach([160, 300, 500, 1000], id: \.self) { preset in
                        Button("\(preset)") { plan.limit = preset }
                            .buttonStyle(.bordered)
                            .controlSize(.small)
                    }
                }
                Text("默认 300 字，可自定义 20～1000 字；超过单次对讲时长时自动按句分段连续播报。")
                    .font(.caption).foregroundStyle(.secondary)
            }
            card("按来源群回传", icon: "person.2") {
                Text("群名须与对讲机完全一致。勾选 Dot 模式使用 Dot，取消后使用普通 Codex 聊天。")
                    .font(.caption).foregroundStyle(.secondary)
                ForEach(targets) { item in
                    let clientKey = item.replyClientId
                    VStack(alignment: .leading, spacing: 6) {
                        HStack {
                            Text(item.label).frame(width: 110, alignment: .leading)
                            TextField("完整群名", text: Binding(get: { plan.groups[clientKey] ?? "" },
                                set: { plan.groups[clientKey] = $0 }))
                            if clientKey == TypingApp.codex.id {
                                Toggle("Dot 模式", isOn: Binding(get: { plan[clientKey].dotMode == true },
                                    set: { plan[clientKey].dotMode = $0 ? true : nil }))
                                    .disabled(session.running || session.selectingTypingTarget)
                            }
                            if ReplyPlan.supported.contains(clientKey) {
                                Toggle("回传", isOn: Binding(get: { plan[clientKey].enabled },
                                    set: { newVal in
                                        plan[clientKey].enabled = newVal
                                        if newVal && !(clientKey == TypingApp.codex.id && plan[clientKey].dotMode == true) {
                                            plan[clientKey].followActive = true
                                            if plan[clientKey].voiceTriggerOnly == nil {
                                                plan[clientKey].voiceTriggerOnly = true
                                            }
                                        }
                                    }))
                            } else {
                                Text("仅听写").foregroundStyle(.secondary)
                            }
                        }
                        if clientKey == TypingApp.codex.id && plan.enabled && plan[clientKey].enabled {
                            Toggle("播报 Dot 主动提醒（定时/推送）", isOn: Binding(
                                get: { plan[clientKey].dotProactive == true },
                                set: { plan[clientKey].dotProactive = $0 ? true : nil }))
                        }
                        if clientKey == TypingApp.codex.id && plan[clientKey].dotMode == true {
                            Text(plan.enabled && plan[clientKey].enabled
                                 ? "启动时打开 Dot，全双工连续语音回复；取消勾选可切回普通 Codex 动态双通道。"
                                 : "启动时打开 Dot，只提交听写。开启总开关和 Codex 回传后可双向对讲。")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                        if ReplyPlan.supported.contains(clientKey)
                            && plan.enabled && plan[clientKey].enabled
                            && !(clientKey == TypingApp.codex.id && plan[clientKey].dotMode == true) {
                            Picker("回传方式", selection: Binding(
                                get: { plan[clientKey].voiceTriggerOnly == true },
                                set: { plan[clientKey].voiceTriggerOnly = $0 })) {
                                Text("按语音口令触发（推荐 · Vibe Coding）").tag(true)
                                Text("每轮自动语音回复").tag(false)
                            }
                            Text(plan[clientKey].voiceTriggerOnly == true
                                 ? "自动跟随当前聊天，平时保持单向听写；仅在话里说出触发词（见「语音快捷指令」）时语音播报本轮回复。"
                                 : "自动跟随当前聊天，每轮最终回复都会自动语音播报。")
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
                if let reason = validatedPlan.error {
                    Text(reason).foregroundStyle(.orange)
                }
                HStack {
                    Button("管理客户端…") { showTargetManager = true }
                        .disabled(session.running || session.selectingTypingTarget)
                    Spacer()
                    Text(repliesChanged && planStatus != "保存失败，请检查目录权限" ? "请保存更改" : planStatus).font(.caption)
                    Button("保存设置") { savePlan() }.buttonStyle(.borderedProminent)
                        .disabled(validatedPlan.error != nil || !loadedPlan || session.running)
                }
            }
        }
        .disabled(session.running)
    }

    private var shortcuts: some View {
        VStack(spacing: 14) {
            card("编辑待发送文字", icon: "bolt") {
                Toggle("启用语音快捷指令", isOn: $shortcutsEnabled)
                Text("口令适用于实时打字和软件辅助输入。请把每条口令单独说一遍，编辑结果会显示在日志中。")
                    .foregroundStyle(.secondary)
                Divider()
                VStack(alignment: .leading, spacing: 12) {
                    shortcutField("从末尾删除指定字数", text: $deletePhrase)
                    Text("用 {数字} 表示 1–999，例如「删除5个字」或「删除十个字」。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    shortcutField("删除上一段语音", text: $removeLastPhrase)
                    shortcutField("清空待发送文字", text: $clearPhrase)
                    shortcutField("撤销上一次语音编辑", text: $undoPhrase)
                    shortcutField("在 Codex 中切换到 Dot 聊天", text: $switchDotPhrase)
                    Text("留空可停用单项。标点和空格也计入删除字数；「切换到 Dot」仅在 Codex 窗口生效，多个口令可用逗号或顿号分隔。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                .disabled(!shortcutsEnabled)
            }
            card("触发语音回复（Vibe Coding）", icon: "waveform") {
                Text("Codex / Antigravity / Muse 选择「按语音口令触发」时，平时保持单向听写；仅在话里包含对应触发词时，本轮才会把回复语音播报到对讲机。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
                Divider()
                VStack(alignment: .leading, spacing: 6) {
                    Toggle("启用全局默认触发词", isOn: Binding(
                        get: { plan.useDefaultVoiceTriggers != false },
                        set: { plan.useDefaultVoiceTriggers = $0 ? nil : false }))
                    Text("默认：\(ReplyPlan.defaultVoiceTriggers.joined(separator: "、"))")
                        .font(.caption)
                        .foregroundStyle(plan.useDefaultVoiceTriggers == false ? .tertiary : .secondary)
                }
                Divider()
                VStack(alignment: .leading, spacing: 10) {
                    Text("按窗口专属自定义触发词（逗号或顿号分隔，互不串扰）")
                        .font(.subheadline.weight(.medium))
                    LabeledContent("Dot 专属") {
                        TextField("仅在 Dot 窗口生效，如：一休哥", text: Binding(
                            get: { plan.dotVoiceTriggers ?? "" },
                            set: { plan.dotVoiceTriggers = $0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : $0 }))
                            .textFieldStyle(.roundedBorder)
                    }
                    LabeledContent("Muse 专属") {
                        TextField("仅在 Muse 窗口生效，如：缪斯、木头", text: Binding(
                            get: { plan.museVoiceTriggers ?? "" },
                            set: { plan.museVoiceTriggers = $0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : $0 }))
                            .textFieldStyle(.roundedBorder)
                    }
                    LabeledContent("普通聊天") {
                        TextField("Codex / Antigravity 额外词，留空仅用默认", text: Binding(
                            get: { plan.generalVoiceTriggers ?? "" },
                            set: { plan.generalVoiceTriggers = $0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : $0 }))
                            .textFieldStyle(.roundedBorder)
                    }
                }
                HStack {
                    Button("恢复默认") {
                        plan.useDefaultVoiceTriggers = nil
                        plan.dotVoiceTriggers = nil
                        plan.museVoiceTriggers = nil
                        plan.generalVoiceTriggers = nil
                    }
                    .buttonStyle(.bordered)
                    .disabled(plan.useDefaultVoiceTriggers == nil && plan.dotVoiceTriggers == nil
                              && plan.museVoiceTriggers == nil && plan.generalVoiceTriggers == nil)
                    Spacer()
                    Text(repliesChanged && planStatus != "保存失败，请检查目录权限" ? "请保存更改" : planStatus)
                        .font(.caption)
                    Button("保存触发词") { savePlan() }
                        .buttonStyle(.borderedProminent)
                        .disabled(validatedPlan.error != nil || !loadedPlan || session.running)
                }
            }
        }
        .disabled(session.running)
    }

    private func shortcutField(_ title: String, text: Binding<String>) -> some View {
        LabeledContent(title) {
            TextField(title, text: text).labelsHidden().frame(width: 185)
        }
    }


    private var testInstructions: some View {
        let sample = deleteExample == nil ? "改标题" : "改标题一二三四五"
        return card("怎么测试", icon: "questionmark.circle") {
            if engine == .doubao {
                Text("1. 点「开始测试」，用豆包听写「\(sample)」，然后点「加入这一段」。")
            } else {
                Text("1. 点「开始测试」。看到「正在监听」后，按对讲键说「\(sample)」，松开并等日志出字。")
            }
            if let example = deleteExample {
                let prefix = engine == .doubao ? "单独听写" : "再按一次对讲键，单独说"
                Text("2. \(prefix)「\(example)」\(engine == .doubao ? "并加入这一段" : "")，检查日志里的「待发送文字」是否少了末尾 5 个字符。标点也计数。")
            }
            let step = deleteExample == nil ? 2 : 3
            let ending = phrase.isEmpty ? "完毕" : phrase
            if engine == .doubao {
                Text("\(step). 单独听写「\(ending)」，点「加入这一段」。看到 DRY RUN 后，核对日志中的最终草稿。")
            } else {
                Text("\(step). 等上一段出字后，再按一次对讲键单独说「\(ending)」。看到 DRY RUN 后，核对日志中的最终草稿。")
            }
        }
        .font(.callout)
        .fixedSize(horizontal: false, vertical: true)
        .padding(.horizontal, 22)
        .padding(.top, 16)
    }

    private var deleteExample: String? {
        let parts = deletePhrase.trimmingCharacters(in: .whitespacesAndNewlines).components(separatedBy: "{数字}")
        guard shortcutsEnabled, parts.count == 2, parts.allSatisfy({ !$0.isEmpty }) else { return nil }
        return parts.joined(separator: "五")
    }

    private var doubaoEditor: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("豆包听写").font(.headline)
            Text("在菜单栏切换到豆包输入法，把光标放在下方，用豆包的语音快捷键开始听写。要识别对讲机语音，请先将系统输入和输出都设为 BlackHole 2ch。")
                .font(.callout)
                .foregroundStyle(.secondary)
            TextField("听写结果", text: $dictation)
                .focused($dictationFocused)
                .disabled(!session.running)
            Button("加入这一段") {
                if session.submitDictation(dictation) {
                    dictation = ""
                    dictationFocused = true
                }
            }
            .disabled(!session.running || dictation.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        }
        .padding(.horizontal, 22)
        .padding(.top, 16)
    }

    private var logs: some View {
        VStack(alignment: .trailing, spacing: 6) {
            if !session.logEntries.isEmpty {
                Button("复制日志") { session.copyLogs() }
                    .buttonStyle(.borderless)
                    .font(.caption)
                    .padding(.horizontal, 22)
                    .padding(.top, 8)
            }
            ScrollViewReader { scroll in
                ScrollView {
                    if session.logEntries.isEmpty {
                        Text("测试开始后，这里会显示转写和结束词识别结果。")
                            .font(.system(.callout, design: .monospaced))
                            .frame(maxWidth: .infinity, alignment: .leading)
                    } else {
                        LazyVStack(alignment: .leading, spacing: 2) {
                            ForEach(session.logEntries) { entry in
                                Text(entry.text)
                                    .font(.system(.callout, design: .monospaced))
                                    .textSelection(.enabled)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                            }
                            Color.clear.frame(height: 1).id("latest")
                        }
                    }
                }
                .padding(16)
                .background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 12))
                .padding(.horizontal, 22)
                .padding(.bottom, 22)
                .padding(.top, session.logEntries.isEmpty ? 22 : 4)
                .onChange(of: session.logEntries.last?.id) { _ in
                    scroll.scrollTo("latest", anchor: .bottom)
                }
            }
        }
    }

    private func card<Content: View>(_ title: String, icon: String,
                                    @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Label(title, systemImage: icon).font(.headline)
            content()
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(.quaternary.opacity(0.4), in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).strokeBorder(.quaternary))
    }
}

final class AutomaticDictationScrollView: NSScrollView {
    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        guard let window, let editor = documentView as? NSTextView else { return }
        DispatchQueue.main.async { [weak self, weak window, weak editor] in
            guard let self, let window, let editor, self.window === window else { return }
            NSApp.activate(ignoringOtherApps: true)
            window.makeKeyAndOrderFront(nil)
            window.makeFirstResponder(editor)
        }
    }
}

struct AutomaticDictationField: NSViewRepresentable {
    func makeNSView(context: Context) -> AutomaticDictationScrollView {
        let editor = NSTextView(frame: NSRect(x: 0, y: 0, width: 200, height: 36))
        editor.isRichText = false
        editor.font = .systemFont(ofSize: NSFont.systemFontSize)
        editor.setAccessibilityIdentifier("pttDoubaoInput")
        editor.setAccessibilityLabel("豆包自动听写框")
        editor.autoresizingMask = [.width]
        let scroll = AutomaticDictationScrollView()
        scroll.borderType = .bezelBorder
        scroll.documentView = editor
        return scroll
    }

    func updateNSView(_ nsView: AutomaticDictationScrollView, context: Context) {}
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    let session = TestSession()

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        true
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard session.running else { return .terminateNow }
        session.stop()
        Task { @MainActor in
            while session.running {
                try? await Task.sleep(for: .milliseconds(100))
            }
            sender.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
    }
}

@main
@MainActor
struct PTTSettingsApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate

    var body: some Scene {
        Window("CommAgent", id: "ptt-test") {
            SettingsView(session: delegate.session)
        }
        .defaultSize(width: 720, height: 510)
    }
}
