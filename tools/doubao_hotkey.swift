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
if arguments.count == 2, arguments[0] == "--read" {
    guard AXIsProcessTrusted() else { fail("Accessibility permission is required.") }
    let editor = checkedEditor(arguments[1])
    print(attribute(editor, kAXValueAttribute) as? String ?? "")
    exit(0)
}
guard (3...4).contains(arguments.count), let count = Int(arguments[1]), (1...2).contains(count) else {
    fail("Usage: doubao_hotkey fn/right-option/left-option 1/2 scratch-document-title")
}
guard AXIsProcessTrusted() else { fail("Accessibility permission is required for synthetic keyboard input.") }
let title = arguments[2]
let hold = arguments.count == 4 ? Double(arguments[3]) ?? 0.04 : 0.04
guard (0.04...16).contains(hold) else { fail("Invalid key hold time.") }
_ = checkedEditor(title)
let current = TISCopyCurrentKeyboardInputSource().takeRetainedValue()
guard inputSourceProperty(current, kTISPropertyBundleID) as? String == doubao
else { fail("Doubao IME is not the active input source.") }

let keyCode: CGKeyCode
let flag: CGEventFlags
switch arguments[0] {
case "fn": (keyCode, flag) = (63, .maskSecondaryFn)
case "right-option": (keyCode, flag) = (61, [.maskAlternate, CGEventFlags(rawValue: 0x40)])
case "left-option": (keyCode, flag) = (58, [.maskAlternate, CGEventFlags(rawValue: 0x20)])
default: fail("Unrecognized configured hotkey.")
}
for _ in 0..<count {
    _ = checkedEditor(title)
    for pressed in [true, false] {
        guard let event = CGEvent(keyboardEventSource: nil, virtualKey: keyCode, keyDown: pressed) else {
            fail("Could not create the modifier event.")
        }
        event.type = .flagsChanged
        event.flags = pressed ? flag : []
        event.post(tap: .cghidEventTap)
        Thread.sleep(forTimeInterval: pressed ? hold : 0.06)
    }
}
