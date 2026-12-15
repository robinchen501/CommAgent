import AppKit
import ApplicationServices
import Carbon

func fail(_ message: String) -> Never {
    fputs(message + "\n", stderr)
    exit(1)
}

let arguments = Array(CommandLine.arguments.dropFirst())
if arguments == ["--check"] {
    print("Accessibility trusted: \(AXIsProcessTrusted())")
    exit(AXIsProcessTrusted() ? 0 : 1)
}
if arguments == ["--request-access"] {
    let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
    print("Accessibility trusted: \(AXIsProcessTrustedWithOptions([key: true] as CFDictionary))")
    exit(0)
}
func attribute(_ target: AXUIElement, _ name: String) -> CFTypeRef? {
    var value: CFTypeRef?
    guard AXUIElementCopyAttributeValue(target, name as CFString, &value) == .success else { return nil }
    return value
}

func checkedEditor(_ title: String) -> AXUIElement {
    if title == "--ptt-editor" {
        guard let app = NSWorkspace.shared.frontmostApplication,
              app.bundleIdentifier == "local.ptt.test-settings" else {
            fail("The PTT settings app is not active.")
        }
        let element = AXUIElementCreateApplication(app.processIdentifier)
        guard let focus = attribute(element, kAXFocusedUIElementAttribute),
              CFGetTypeID(focus) == AXUIElementGetTypeID() else {
            fail("The PTT dictation field is not focused.")
        }
        let editor = focus as! AXUIElement
        guard attribute(editor, kAXIdentifierAttribute) as? String == "pttDoubaoInput",
              attribute(editor, kAXRoleAttribute) as? String == kAXTextAreaRole else {
            fail("The PTT dictation field is not focused.")
        }
        return editor
    }
    guard let app = NSWorkspace.shared.frontmostApplication,
          app.bundleIdentifier == "com.apple.TextEdit" else {
        fail("The scratch TextEdit document is not active.")
    }
    let element = AXUIElementCreateApplication(app.processIdentifier)
    guard let window = attribute(element, kAXFocusedWindowAttribute),
          CFGetTypeID(window) == AXUIElementGetTypeID(),
          let currentTitle = attribute(window as! AXUIElement, kAXTitleAttribute) as? String,
          currentTitle == title || currentTitle == title + ".txt",
          let focus = attribute(element, kAXFocusedUIElementAttribute),
          CFGetTypeID(focus) == AXUIElementGetTypeID(),
          attribute(focus as! AXUIElement, kAXRoleAttribute) as? String == kAXTextAreaRole else {
        fail("The expected scratch document and text cursor are not active.")
    }
    return focus as! AXUIElement
}

func inputSourceProperty(_ source: TISInputSource, _ key: CFString) -> CFTypeRef? {
    guard let pointer = TISGetInputSourceProperty(source, key) else { return nil }
    return Unmanaged<CFTypeRef>.fromOpaque(pointer).takeUnretainedValue()
}

let doubao = "com.bytedance.inputmethod.doubaoime"
if arguments == ["--sources"] {
    let sources = TISCreateInputSourceList(nil, false).takeRetainedValue() as! [TISInputSource]
    for source in sources where inputSourceProperty(source, kTISPropertyBundleID) as? String == doubao {
        print(inputSourceProperty(source, kTISPropertyInputSourceID) ?? "" as CFTypeRef)
    }
    let current = TISCopyCurrentKeyboardInputSource().takeRetainedValue()
    print("Current input source:", inputSourceProperty(current, kTISPropertyInputSourceID) ?? "" as CFTypeRef)
    exit(0)
}
if arguments == ["--select-doubao"] {
    let current = TISCopyCurrentKeyboardInputSource().takeRetainedValue()
    if inputSourceProperty(current, kTISPropertyBundleID) as? String == doubao {
        print("Already Doubao IME")
        exit(0)
    }
    let enabled = TISCreateInputSourceList(nil, false).takeRetainedValue() as! [TISInputSource]
    let candidates = enabled.filter { source in
        inputSourceProperty(source, kTISPropertyBundleID) as? String == doubao
            && (inputSourceProperty(source, kTISPropertyInputSourceIsSelectCapable) as? Bool == true)
    }
    let preferred = candidates.first(where: {
        inputSourceProperty($0, kTISPropertyInputSourceType) as? String == (kTISTypeKeyboardInputMode as String)
    }) ?? candidates.first
    if let target = preferred {
        let status = TISSelectInputSource(target)
        if status == noErr {
            for _ in 0..<10 {
                let now = TISCopyCurrentKeyboardInputSource().takeRetainedValue()
                if inputSourceProperty(now, kTISPropertyBundleID) as? String == doubao {
                    print("Switched to Doubao IME")
                    exit(0)
                }
                Thread.sleep(forTimeInterval: 0.05)
            }
            print("Switched to Doubao IME")
            exit(0)
        }
        fail("Failed to select Doubao IME (status=\(status)).")
    }
    let allInstalled = TISCreateInputSourceList(nil, true).takeRetainedValue() as! [TISInputSource]
    let installed = allInstalled.contains {
        inputSourceProperty($0, kTISPropertyBundleID) as? String == doubao
    }
    if installed {
        fputs("Doubao IME is installed but not enabled in macOS Keyboard settings.\n", stderr)
        exit(3)
    }
    fputs("Doubao IME is not installed.\n", stderr)
    exit(2)
}
if arguments.count == 2, arguments[0] == "--dump-ax" {
    guard AXIsProcessTrusted() else { fail("Accessibility permission is required.") }
    let bid = arguments[1]
    guard let app = NSRunningApplication.runningApplications(withBundleIdentifier: bid).first(where: { !$0.isTerminated }) else {
        fail("App not running: \(bid)")
    }
    let axApp = AXUIElementCreateApplication(app.processIdentifier)
    AXUIElementSetMessagingTimeout(axApp, 0.5)
    _ = AXUIElementSetAttributeValue(axApp, "AXManualAccessibility" as CFString, kCFBooleanTrue)
    _ = AXUIElementSetAttributeValue(axApp, "AXEnhancedUserInterface" as CFString, kCFBooleanTrue)
    let focused = attribute(axApp, kAXFocusedUIElementAttribute)
    if let f = focused, CFGetTypeID(f) == AXUIElementGetTypeID() {
        let el = f as! AXUIElement
        print("FOCUSED:", attribute(el, kAXRoleAttribute) ?? "nil", "subrole=", attribute(el, kAXSubroleAttribute) ?? "nil", "range=", attribute(el, kAXSelectedTextRangeAttribute) != nil)
    } else {
        print("FOCUSED: nil")
    }
    guard let wins = attribute(axApp, kAXWindowsAttribute) as? [AXUIElement], let win = wins.first else {
        fail("No AX windows for \(bid)")
    }
    var queue: [(AXUIElement, Int)] = [(win, 0)]
    var idx = 0
    var printed = 0
    while idx < queue.count && idx < 2000 {
        let (node, depth) = queue[idx]
        idx += 1
        let role = attribute(node, kAXRoleAttribute) as? String ?? "?"
        let subrole = attribute(node, kAXSubroleAttribute) as? String ?? ""
        let title = attribute(node, kAXTitleAttribute) as? String ?? ""
        let desc = attribute(node, kAXDescriptionAttribute) as? String ?? ""
        let placeholder = attribute(node, kAXPlaceholderValueAttribute) as? String ?? ""
        let hasRange = attribute(node, kAXSelectedTextRangeAttribute) != nil
        var settable: DarwinBoolean = false
        let valSettable = AXUIElementIsAttributeSettable(node, kAXValueAttribute as CFString, &settable) == .success && settable.boolValue
        let interesting = [kAXTextAreaRole, kAXTextFieldRole, "AXWebArea", "AXComboBox"].contains(role) || hasRange || valSettable
        if interesting {
            var posStr = ""
            if let p = attribute(node, kAXPositionAttribute), let s = attribute(node, kAXSizeAttribute),
               CFGetTypeID(p) == AXValueGetTypeID(), CFGetTypeID(s) == AXValueGetTypeID() {
                var pt = CGPoint.zero; var sz = CGSize.zero
                AXValueGetValue(p as! AXValue, .cgPoint, &pt); AXValueGetValue(s as! AXValue, .cgSize, &sz)
                posStr = "frame=(\(Int(pt.x)),\(Int(pt.y)),\(Int(sz.width))x\(Int(sz.height)))"
            }
            print("[\(depth)] \(role)/\(subrole) settable=\(valSettable) range=\(hasRange) \(posStr) ph=\(placeholder) title=\(title) desc=\(desc)")
            printed += 1
        }
        if let children = attribute(node, kAXChildrenAttribute) as? [AXUIElement] {
            for c in children where queue.count < 2000 { queue.append((c, depth + 1)) }
        }
    }
    print("Scanned \(idx) nodes, matched \(printed)")
    exit(0)
}
if arguments.count == 2, arguments[0] == "--read" {
    guard AXIsProcessTrusted() else { fail("Accessibility permission is required.") }
    let editor = checkedEditor(arguments[1])
    print(attribute(editor, kAXValueAttribute) as? String ?? "")
    exit(0)
}
guard (3...4).contains(arguments.count), arguments[0] == "fn", arguments[1] == "1" else {
    fail("Usage: doubao_hotkey fn 1 scratch-document-title [hold-seconds]")
}
guard AXIsProcessTrusted() else { fail("Accessibility permission is required for synthetic keyboard input.") }
let title = arguments[2]
let hold = arguments.count == 4 ? Double(arguments[3]) ?? 0.04 : 0.04
guard (0.04...16).contains(hold) else { fail("Invalid key hold time.") }
_ = checkedEditor(title)
let current = TISCopyCurrentKeyboardInputSource().takeRetainedValue()
guard inputSourceProperty(current, kTISPropertyBundleID) as? String == doubao
else { fail("Doubao IME is not the active input source.") }

for pressed in [true, false] {
    guard let event = CGEvent(keyboardEventSource: nil, virtualKey: 63, keyDown: pressed) else {
        fail("Could not create the Fn event.")
    }
    event.type = .flagsChanged
    event.flags = pressed ? .maskSecondaryFn : []
    event.post(tap: .cghidEventTap)
    Thread.sleep(forTimeInterval: pressed ? hold : 0.06)
}
