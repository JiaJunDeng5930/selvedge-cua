import AppKit
import ApplicationServices
import AVFoundation
import PDFKit
import WebKit

func writeJSON(_ object: Any, to path: String) {
    do {
        let data = try JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])
        try data.write(to: URL(fileURLWithPath: path), options: .atomic)
    } catch {
        FileHandle.standardError.write(Data("\(error)\n".utf8))
        exit(1)
    }
}

func screenAvailable() -> Bool {
    let session = CGSessionCopyCurrentDictionary() as? [String: Any]
    return session?["kCGSSessionOnConsoleKey"] as? Bool == true
        && session?["CGSSessionScreenIsLocked"] as? Bool != true
        && CGDisplayIsAsleep(CGMainDisplayID()) == 0
}

func windowRect(width: CGFloat, height: CGFloat, offset: CGFloat = 0) -> NSRect {
    let screen = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1280, height: 800)
    return NSRect(x: screen.minX + 35 + offset, y: screen.minY + 34 + offset,
                  width: min(width, screen.width - 100), height: min(height, screen.height - 125))
}

final class WebDesk: NSObject, WKScriptMessageHandler, WKNavigationDelegate {
    let path: String
    let files: URL
    var windows: [NSWindow] = []
    var views: [WKWebView] = []
    var titles: [String] = []
    var ready: Set<Int> = []
    var events: [[String: Any]] = []

    init(path: String, files: URL) {
        self.path = path
        self.files = files
    }

    func open(_ file: URL, title: String) {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.userContentController.add(self, name: "record")
        let window = NSWindow(contentRect: windowRect(width: 745, height: 550, offset: CGFloat(windows.count * 28)),
                              styleMask: [.titled, .resizable, .closable], backing: .buffered, defer: false)
        let view = WKWebView(frame: window.contentView!.bounds, configuration: config)
        view.autoresizingMask = [.width, .height]
        view.navigationDelegate = self
        window.title = title
        window.isReleasedWhenClosed = false
        window.contentView!.addSubview(view)
        windows.append(window)
        views.append(view)
        titles.append(title)
        window.orderBack(nil)
        view.loadFileURL(file, allowingReadAccessTo: file.deletingLastPathComponent())
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard var body = message.body as? [String: Any] else { return }
        if body["destination"] as? String == "move-file" {
            var moved = false
            if let values = body["values"] as? [String: String],
               let name = values["name"], !name.isEmpty, name != ".", name != "..",
               !name.contains("/"), let folder = values["folder"], ["Reviewed", "Inbox"].contains(folder) {
                do {
                    try FileManager.default.moveItem(at: files.appendingPathComponent(name),
                        to: files.appendingPathComponent(folder).appendingPathComponent(name))
                    moved = true
                } catch {
                    body["error"] = error.localizedDescription
                }
            }
            body["moved"] = moved
        }
        if let image = body.removeValue(forKey: "png") as? String,
           let data = Data(base64Encoded: image), data.count <= 2 * 1024 * 1024 {
            let destination = body["destination"] as? String
            if destination == "crop" || destination == "annotation" {
                do {
                    try data.write(to: files.appendingPathComponent("Edited image.png"), options: .atomic)
                } catch {
                    body["error"] = error.localizedDescription
                }
            }
        }
        events.append(body)
        save()
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard let index = views.firstIndex(of: webView) else { return }
        ready.insert(index)
        save()
    }

    func save() {
        writeJSON(["pid": getpid(), "ready": ready.sorted().map { titles[$0] }, "events": events], to: path)
    }
}

final class AudioDesk: NSObject {
    let player: AVAudioPlayer

    init(_ url: URL) throws {
        player = try AVAudioPlayer(contentsOf: url)
        super.init()
        player.numberOfLoops = -1
        player.prepareToPlay()
    }

    @objc func play() {
        player.currentTime = 0
        player.play()
    }
}

final class Witness: NSObject, NSWindowDelegate {
    let control: URL
    let state: String
    let editing: Bool
    let app = NSApplication.shared
    var window: NSWindow!
    var editor: NSTextView!
    var expected = ""
    var timer: Timer?
    var armedAt: TimeInterval?
    var stoppedAt: TimeInterval?
    var activationDeadline: TimeInterval?
    var nextProbe: TimeInterval = 0
    var lastClipboardCheck: String?
    var lastScriptedClipboardChange: Int?
    var initialClipboard: [[(NSPasteboard.PasteboardType, Data)]] = []
    var pointer: CGPoint?
    var deviations: [String] = []
    var violationEvents: [[String: Any]] = []
    var error: String?
    var tick = 0
    var samples = 0
    var settling = false
    var activationObservers: [NSObjectProtocol] = []

    init(control: URL, state: String, editing: Bool) {
        self.control = control
        self.state = state
        self.editing = editing
    }

    func start() {
        let menu = NSMenu()
        let appMenu = NSMenuItem()
        appMenu.submenu = NSMenu()
        menu.addItem(appMenu)
        let edit = NSMenuItem()
        let actions = NSMenu(title: "Edit")
        actions.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.submenu = actions
        menu.addItem(edit)
        app.mainMenu = menu
        let screen = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1280, height: 800)
        let rect = NSRect(x: max(screen.minX + 260, screen.maxX - 470),
                          y: screen.minY + 160, width: 420, height: 265)
        window = NSWindow(contentRect: rect, styleMask: [.titled, .resizable], backing: .buffered, defer: false)
        window.title = "Benchmark user editor"
        window.delegate = self
        editor = NSTextView(frame: window.contentView!.bounds.insetBy(dx: 18, dy: 18))
        editor.isRichText = false
        editor.isAutomaticSpellingCorrectionEnabled = false
        editor.isAutomaticTextCompletionEnabled = false
        editor.isAutomaticQuoteSubstitutionEnabled = false
        editor.isAutomaticDashSubstitutionEnabled = false
        window.contentView!.addSubview(editor)
        activationObservers.append(NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main
        ) { [weak self] _ in self?.checkFocus() })
        activationObservers.append(NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.sessionDidResignActiveNotification, object: nil, queue: .main
        ) { [weak self] _ in
            guard let self, self.armedAt != nil, self.stoppedAt == nil else { return }
            self.finish(error: "The desktop session became inactive")
        })
        timer = Timer(timeInterval: 0.05, repeats: true) { [weak self] _ in self?.update() }
        RunLoop.main.add(timer!, forMode: .common)
        save()
    }

    func windowDidResignKey(_ notification: Notification) {
        if armedAt != nil && stoppedAt == nil,
           let old = notification.object as? NSWindow, old === window {
            record("The user editor lost keyboard focus")
        }
    }

    private func record(_ issue: String) {
        guard !deviations.contains(issue) else { return }
        deviations.append(issue)
        let foreground = NSWorkspace.shared.frontmostApplication
        violationEvents.append([
            "issue": issue,
            "at": Date().timeIntervalSince1970,
            "frontmost_pid": foreground?.processIdentifier ?? 0,
            "frontmost_bundle": foreground?.bundleIdentifier ?? "",
            "expected_window": window.windowNumber,
            "witness_active": app.isActive,
            "expected_window_is_key": window.isKeyWindow,
        ])
        save()
    }

    private func checkFocus() {
        guard armedAt != nil, stoppedAt == nil else { return }
        if !app.isActive || !window.isKeyWindow {
            record("The user editor was not the active key window")
        }
        let rows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements],
                                             kCGNullWindowID) as? [[String: Any]] ?? []
        for row in rows {
            if (row[kCGWindowNumber as String] as? Int) == window.windowNumber { break }
            guard (row[kCGWindowLayer as String] as? Int) == 0,
                  (row[kCGWindowOwnerPID as String] as? Int32) != getpid(),
                  let bounds = row[kCGWindowBounds as String] as? [String: Any],
                  let rect = CGRect(dictionaryRepresentation: bounds as CFDictionary),
                  let primary = rows.first(where: {
                    ($0[kCGWindowNumber as String] as? Int) == window.windowNumber
                  }),
                  let ownBounds = primary[kCGWindowBounds as String] as? [String: Any],
                  let own = CGRect(dictionaryRepresentation: ownBounds as CFDictionary)
            else { continue }
            if rect.intersects(own) {
                record("Another application covered the user editor")
                break
            }
        }
    }

    private func post(_ key: CGKeyCode, text: String? = nil, command: Bool = false) {
        let source = CGEventSource(stateID: .privateState)
        guard let down = CGEvent(keyboardEventSource: source, virtualKey: key, keyDown: true),
              let up = CGEvent(keyboardEventSource: source, virtualKey: key, keyDown: false)
        else { finish(error: "Could not create a synthetic keyboard event"); return }
        if let text {
            let units = Array(text.utf16)
            units.withUnsafeBufferPointer {
                down.keyboardSetUnicodeString(stringLength: $0.count, unicodeString: $0.baseAddress)
            }
        }
        if command {
            down.flags = .maskCommand
            up.flags = .maskCommand
        }
        // Route through the logged-in session, after hardware input filters.
        // macOS still chooses the recipient from the real foreground focus.
        down.post(tap: .cgSessionEventTap)
        up.post(tap: .cgSessionEventTap)
    }

    private func update() {
        let now = Date().timeIntervalSince1970
        if let command = try? String(contentsOf: control, encoding: .utf8) {
            if command == "stop" {
                if !settling {
                    settling = true
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.20) { [weak self] in
                        self?.finish()
                    }
                }
            } else if command == "arm", activationDeadline == nil, armedAt == nil {
                guard screenAvailable(), CGPreflightPostEventAccess() else {
                    finish(error: "An unlocked console and permission to post keyboard events are required")
                    return
                }
                app.setActivationPolicy(.regular)
                window.makeKeyAndOrderFront(nil)
                app.activate(ignoringOtherApps: true)
                activationDeadline = now + 4
            }
        }
        if let deadline = activationDeadline, armedAt == nil {
            if app.isActive && window.isKeyWindow {
                if !editor.string.isEmpty && editor.string.allSatisfy({ $0 == "x" }) {
                    // Key-window status can become true before the first real
                    // event will route to it. Arm only after seeing delivery.
                    expected = editor.string
                    armedAt = now
                    pointer = CGEvent(source: nil)?.location
                    if editing {
                        initialClipboard = (NSPasteboard.general.pasteboardItems ?? []).map { item in
                            item.types.compactMap { type in item.data(forType: type).map { (type, $0) } }
                        }
                    }
                    save()
                } else if !editor.string.isEmpty {
                    finish(error: "Unexpected input arrived during the witness startup probe")
                } else if now >= nextProbe {
                    if window.makeFirstResponder(editor) { post(7, text: "x") }  // ANSI X
                    nextProbe = now + 0.45
                }
            }
            if armedAt == nil && now > deadline {
                finish(error: "The front editor did not receive the startup keyboard probe")
            }
        }
        guard let armedAt, stoppedAt == nil else { return }
        guard screenAvailable() else { finish(error: "The display became unavailable"); return }
        checkFocus()
        if let pointer, let currentPointer = CGEvent(source: nil)?.location,
           hypot(pointer.x - currentPointer.x, pointer.y - currentPointer.y) > 2 {
            record("The system pointer moved during a keyboard-only user script")
        }
        tick += 1
        // Let events posted on the previous beat reach the editor before comparing its text.
        if tick % 14 == 6 { compareText() }
        guard !settling, now - armedAt >= 0.55, tick % 14 == 1, deviations.isEmpty else { return }
        if editing && samples % 7 == 2 {
            let value = "copy\(samples)"
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(value, forType: .string)
            lastClipboardCheck = value
            lastScriptedClipboardChange = NSPasteboard.general.changeCount
        }
        if editing && samples % 7 == 3, let clipboard = lastClipboardCheck {
            expected += clipboard
            post(9, command: true)  // ANSI V
        } else {
            let letter = String(UnicodeScalar(97 + samples % 26)!)
            expected += letter
            post(0, text: letter)
        }
        samples += 1
    }

    private func compareText() {
        if editor.string != expected {
            record("The user editor received different text from the scripted input")
        }
    }

    private func finish(error: String? = nil) {
        guard stoppedAt == nil else { return }
        self.error = error
        if armedAt != nil { compareText() }
        let clipboard = NSPasteboard.general
        if let lastScriptedClipboardChange, clipboard.changeCount == lastScriptedClipboardChange {
            let original = initialClipboard.map { values in
                let item = NSPasteboardItem()
                for (type, data) in values { item.setData(data, forType: type) }
                return item
            }
            clipboard.clearContents()
            if !original.isEmpty { clipboard.writeObjects(original) }
        }
        stoppedAt = Date().timeIntervalSince1970
        timer?.invalidate()
        save()
        app.stop(nil)
        // Wake the run loop so NSApplication.run returns even without further input.
        if let wake = NSEvent.otherEvent(with: .applicationDefined, location: .zero, modifierFlags: [],
                                         timestamp: 0, windowNumber: 0, context: nil,
                                         subtype: 0, data1: 0, data2: 0) {
            app.postEvent(wake, atStart: true)
        }
    }

    private func save() {
        var result: [String: Any] = [
            "pid": getpid(), "ready": true, "samples": samples, "violations": deviations,
            "violation_events": violationEvents,
            "expected": [expected], "received": [editor.string]
        ]
        if let armedAt { result["armed_at"] = armedAt }
        if let stoppedAt { result["stopped_at"] = stoppedAt }
        if let error { result["error"] = error }
        writeJSON(result, to: state)
    }
}

let args = Array(CommandLine.arguments.dropFirst())
guard let mode = args.first else { exit(2) }
switch mode {
case "preflight":
    guard screenAvailable(), NSScreen.main != nil else {
        FileHandle.standardError.write(Data("The benchmark requires a lit, unlocked macOS console.\n".utf8))
        exit(1)
    }
    guard CGPreflightPostEventAccess() else {
        FileHandle.standardError.write(Data("The witness cannot post keyboard events from this host. Use a local control terminal with macOS event permissions.\n".utf8))
        exit(1)
    }
    let display = CGDisplayBounds(CGMainDisplayID())
    writeJSON(["width": display.width, "height": display.height, "locale": Locale.current.identifier,
               "scale": NSScreen.main?.backingScaleFactor ?? 1] as [String: Any], to: args[1])
case "web":
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let data = try Data(contentsOf: URL(fileURLWithPath: args[2]))
    let windows = try JSONDecoder().decode([[String: String]].self, from: data)
    let desk = WebDesk(path: args[1], files: URL(fileURLWithPath: args[3]))
    for window in windows {
        desk.open(URL(fileURLWithPath: window["path"]!), title: window["title"]!)
    }
    desk.save()
    withExtendedLifetime(desk) { app.run() }
case "witness":
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let witness = Witness(control: URL(fileURLWithPath: args[1]), state: args[2], editing: args[3] == "editing")
    witness.start()
    withExtendedLifetime(witness) { app.run() }
case "audio":
    let app = NSApplication.shared
    app.setActivationPolicy(.accessory)
    let desk = try AudioDesk(URL(fileURLWithPath: args[2]))
    let window = NSWindow(contentRect: windowRect(width: 420, height: 210),
                          styleMask: [.titled, .resizable], backing: .buffered, defer: false)
    window.title = args[3]
    let button = NSButton(title: "Play from beginning", target: desk, action: #selector(AudioDesk.play))
    button.frame = NSRect(x: 20, y: 140, width: 180, height: 34)
    window.contentView!.addSubview(button)
    window.orderBack(nil)
    desk.play()
    writeJSON(["pid": getpid(), "ready": [args[3]]], to: args[1])
    withExtendedLifetime((desk, window)) { app.run() }
case "pdf":
    let url = URL(fileURLWithPath: args[1])
    guard let pdf = PDFDocument(url: url) else { exit(1) }
    let pages = (0..<pdf.pageCount).map { pdf.page(at: $0)?.string ?? "" }
    let data = try JSONEncoder().encode(pages)
    FileHandle.standardOutput.write(data)
case "visible":
    let pid = Int32(args[1])!
    let until = Date().addingTimeInterval(8)
    while Date() < until {
        let rows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements],
                                             kCGNullWindowID) as? [[String: Any]] ?? []
        if rows.contains(where: {
            ($0[kCGWindowOwnerPID as String] as? Int32) == pid
                && ($0[kCGWindowLayer as String] as? Int) == 0
        }) {
            writeJSON(["pid": pid, "ready": true], to: args[2])
            exit(0)
        }
        Thread.sleep(forTimeInterval: 0.15)
    }
    FileHandle.standardError.write(Data("The launched application showed no on-screen window.\n".utf8))
    exit(1)
case "launch":
    let workspace = NSWorkspace.shared
    let bundleIDs = args[2].split(separator: ",").map(String.init)
    let options = bundleIDs.compactMap { id in
        workspace.urlForApplication(withBundleIdentifier: id).map { (id, $0) }
    }
    guard let (bundleID, appURL) = options.first else {
        writeJSON(["error": "Application \(args[2]) is unavailable"], to: args[1])
        exit(1)
    }
    guard bundleIDs.allSatisfy({ NSRunningApplication.runningApplications(withBundleIdentifier: $0).isEmpty }) else {
        writeJSON(["error": "Close existing instances of \(bundleID) in the test login"], to: args[1])
        exit(1)
    }
    let launch = NSWorkspace.OpenConfiguration()
    launch.activates = false
    launch.createsNewApplicationInstance = true
    workspace.open([URL(fileURLWithPath: args[3])], withApplicationAt: appURL, configuration: launch) { app, error in
        if let app {
            let version = Bundle(url: appURL)?.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String
            writeJSON(["pid": app.processIdentifier, "ready": [bundleID],
                       "native_app": [bundleID, version ?? "unknown"]] as [String: Any], to: args[1])
            exit(0)
        }
        writeJSON(["error": error?.localizedDescription ?? "Application launch failed"], to: args[1])
        exit(1)
    }
    RunLoop.main.run()
default:
    exit(2)
}
