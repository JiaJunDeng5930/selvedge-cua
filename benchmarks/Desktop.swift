import AppKit
import ApplicationServices
import WebKit

func writeJSON(_ value: [String: Any], _ path: URL) {
    do {
        let data = try JSONSerialization.data(withJSONObject: value, options: [.sortedKeys])
        try data.write(to: path, options: .atomic)
    } catch {
        FileHandle.standardError.write(Data("\(error)\n".utf8))
        exit(1)
    }
}

func currentConsoleIsReady() -> Bool {
    let session = CGSessionCopyCurrentDictionary() as? [String: Any]
    return session?["kCGSSessionOnConsoleKey"] as? Bool == true
        && session?["CGSSessionScreenIsLocked"] as? Bool != true
        && CGDisplayIsAsleep(CGMainDisplayID()) == 0
}

struct WindowSpec: Decodable {
    let id: String
    let title: String
    let html: String
    let hidden: Bool
}

struct MotionChange: Decodable {
    let at_ms: Double
    let multiplier: Double
}

struct CanvasSpec: Decodable {
    let mode: String
    let title: String
    let path: [[Double]]?
    let tolerance: Double?
    let shift: [Bool]?
    let keys: [String]?
    let gaps: [Int]?
    let duration_ms: Double?
    let frequency: Double?
    let motion_changes: [MotionChange]?
    let phase: Double?
    let radius: Double?
    let amplitude: Double?
    let passages: Int?
    let lanes: [Double]?
    let left_first: Bool?
}

struct Stimulus: Codable {
    let id: String
    let revision: String?
    let action: String?
    let value: String?
    let wave: Int?
    let channel: String
    let at_ms: Double
}

struct Plan: Decodable {
    let windows: [WindowSpec]?
    let canvas: CanvasSpec?
    let duration_ms: Double?
    let schedule: [Stimulus]?
    let stages: [String]?
    let publish_clock: String?
    let follow_clock: String?

    var duration: Double? { duration_ms ?? canvas?.duration_ms }
}

struct StartClock: Decodable {
    let epoch: Double
    let origin: UInt64
}

final class Fixture: NSObject, WKNavigationDelegate, WKScriptMessageHandler {
    let plan: Plan
    let journal: URL
    let control: URL
    let screen: CGRect
    var status = "loading"
    var retired = false
    var error: String?
    var epoch: Double?
    var origin: UInt64?
    var windows: [String: NSWindow] = [:]
    var pages: [String: WKWebView] = [:]
    var readyPages = Set<String>()
    var reachable = Set<String>()
    var entry: (window: NSWindow, title: String, content: NSView)?
    var surface: Surface?
    var timer: Timer?
    var scheduled = 0
    var stage = 0
    var events: [[String: Any]] = []
    var samples: [[String: Any]] = []

    init(_ plan: Plan, journal: URL, control: URL, screen: CGRect) {
        self.plan = plan
        self.journal = journal
        self.control = control
        self.screen = screen
    }

    func makeWindow(_ title: String, index: Int, width: CGFloat, height: CGFloat) -> NSWindow {
        let offset = CGFloat(index * 17)
        let rect = NSRect(x: screen.minX + 35 + offset, y: screen.minY + 38 + offset,
                          width: width, height: height)
        let window = NSWindow(contentRect: rect, styleMask: [.titled, .closable],
                              backing: .buffered, defer: false)
        window.title = title
        window.isReleasedWhenClosed = false
        window.animationBehavior = .none
        return window
    }

    func prepare() {
        if let specification = plan.canvas {
            let window = makeWindow(specification.title, index: 0, width: 640, height: 380)
            let surface = Surface(specification, fixture: self)
            window.contentView = surface
            window.acceptsMouseMovedEvents = true
            window.initialFirstResponder = surface
            windows["canvas"] = window
            self.surface = surface
        }
        for (index, specification) in (plan.windows ?? []).enumerated() {
            let window = makeWindow(specification.title, index: index,
                                    width: min(740, screen.width - 170), height: min(570, screen.height - 165))
            let config = WKWebViewConfiguration()
            config.websiteDataStore = .nonPersistent()
            config.userContentController.add(self, name: "bench")
            let page = WKWebView(frame: window.contentView!.bounds, configuration: config)
            page.navigationDelegate = self
            page.autoresizingMask = [.width, .height]
            window.contentView?.addSubview(page)
            windows[specification.id] = window
            pages[specification.id] = page
            page.loadHTMLString(specification.html, baseURL: nil)
        }
        timer = Timer(timeInterval: 0.05, repeats: true) { [weak self] _ in self?.tick() }
        RunLoop.main.add(timer!, forMode: .common)
        if pages.isEmpty { showGate() }
        save()
    }

    func showGate() {
        guard status == "loading" else { return }
        if plan.follow_clock != nil {
            status = "ready"
            save()
            return
        }
        let firstPage = plan.windows?.first { !$0.hidden }
        let firstWindow = windows["canvas"] ?? firstPage.flatMap { windows[$0.id] }
        guard let window = firstWindow, let content = window.contentView else {
            error = "The benchmark has no initial task window."
            status = "error"
            save()
            return
        }
        entry = (window, window.title, content)
        let panel = NSView(frame: content.bounds)
        let label = NSTextField(labelWithString: "The task starts when you press Begin.")
        label.frame = NSRect(x: 24, y: panel.bounds.height - 52, width: 355, height: 26)
        panel.addSubview(label)
        let button = NSButton(title: "Begin", target: self, action: #selector(begin))
        button.frame = NSRect(x: 24, y: panel.bounds.height - 100, width: 118, height: 34)
        panel.addSubview(button)
        window.title = "CUA benchmark · Start"
        window.contentView = panel
        window.initialFirstResponder = button
        window.orderFrontRegardless()
        status = "ready"
        save()
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard let item = pages.first(where: { $0.value === webView }) else { return }
        readyPages.insert(item.key)
        if readyPages.count == pages.count { showGate() }
    }

    @objc func begin() {
        guard status == "ready", plan.follow_clock == nil else { return }
        revealTaskWindows()
        let clock = StartClock(epoch: Date().timeIntervalSince1970,
                               origin: DispatchTime.now().uptimeNanoseconds)
        if let path = plan.publish_clock {
            writeJSON(["epoch": clock.epoch, "origin": clock.origin], URL(fileURLWithPath: path))
        }
        start(clock)
    }

    func start(_ clock: StartClock) {
        epoch = clock.epoch
        origin = clock.origin
        status = "running"
        surface?.needsDisplay = true
        if let surface, plan.duration != nil { surface.sample(at: 0) }
        save()
    }

    func revealTaskWindows() {
        if let entry {
            // Replace Begin in the same window so the observer keeps its target.
            entry.window.contentView = entry.content
            entry.window.title = entry.title
            entry.window.initialFirstResponder = surface
        }
        for spec in plan.windows ?? [] where !spec.hidden { show(spec.id) }
        if surface != nil { show("canvas") }
        if let entry {
            entry.window.makeKeyAndOrderFront(nil)
            if let surface { entry.window.makeFirstResponder(surface) }
        }
    }

    func show(_ id: String) {
        reachable.insert(id)
        windows[id]?.orderFrontRegardless()
    }

    func elapsed() -> Double {
        guard let origin else { return 0 }
        return Double(DispatchTime.now().uptimeNanoseconds - origin) / 1_000_000
    }

    func receipt(_ kind: String, channel: String, value: Any) {
        let time = elapsed()
        guard status == "running", time <= (plan.duration ?? .infinity), reachable.contains(channel) else { return }
        events.append(["kind": kind, "channel": channel, "ms": time, "value": value])
        if kind == "commit", let stages = plan.stages, stage < stages.count, stages[stage] == channel {
            stage += 1
            if stage < stages.count { show(stages[stage]) }
        }
        save()
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let sender = message.webView,
              let item = pages.first(where: { $0.value === sender }),
              let body = message.body as? [String: Any],
              let kind = body["kind"] as? String, let value = body["value"]
        else { return }
        receipt(kind, channel: item.key, value: value)
    }

    func tick() {
        if FileManager.default.fileExists(atPath: control.path) {
            if status != "finished" && status != "error" { status = "closed" }
            retired = true
            save()
            exit(0)
        }
        if status == "ready", let path = plan.follow_clock,
           let data = try? Data(contentsOf: URL(fileURLWithPath: path)),
           let clock = try? JSONDecoder().decode(StartClock.self, from: data) {
            revealTaskWindows()
            start(clock)
        }
        guard status == "running" else { return }
        let time = elapsed()
        if let duration = plan.duration {
            surface?.sample(at: min(duration, time))
            if time >= duration {
                status = "finished"
                save()
                return
            }
        }
        let schedule = plan.schedule ?? []
        while scheduled < schedule.count && schedule[scheduled].at_ms <= time {
            let item = schedule[scheduled]
            if let data = try? JSONEncoder().encode(item), let json = String(data: data, encoding: .utf8) {
                pages[item.channel]?.evaluateJavaScript("window.publishStimulus(\(json))") { [weak self] _, failure in
                    if let failure {
                        self?.error = failure.localizedDescription
                        self?.status = "error"
                        self?.save()
                    }
                }
            }
            scheduled += 1
        }
        if surface != nil && plan.duration != nil { save() }
    }

    func save() {
        var result: [String: Any] = [
            "pid": getpid(), "status": status, "retired": retired, "events": events, "samples": samples,
            "windows": windows.mapValues { $0.windowNumber }, "elapsed_ms": elapsed(),
            "display_width": screen.width, "display_height": screen.height,
        ]
        if let entry { result["gate_window"] = entry.window.windowNumber }
        if let epoch { result["started_at"] = epoch }
        if let error { result["error"] = error }
        writeJSON(result, journal)
    }
}

final class Surface: NSView {
    let spec: CanvasSpec
    unowned let fixture: Fixture
    var pointer: CGPoint?
    var drag: [[String: Any]]?
    var keySequence: [[String: Any]] = []
    var held = Set<UInt16>()
    var position = 320.0
    var lastSample: Double?
    var sampleTime = 0.0
    var target = CGPoint(x: 320, y: 180)
    var passage = 0
    var summary = "Ready"
    var sequenceStatus: NSTextField?
    var targetReadout: NSTextField?

    init(_ spec: CanvasSpec, fixture: Fixture) {
        self.spec = spec
        self.fixture = fixture
        super.init(frame: CGRect(x: 0, y: 0, width: 640, height: 380))
        if spec.mode == "keys" {
            let instructions = NSTextField(labelWithString: keyGuide())
            instructions.frame = CGRect(x: 22, y: 54, width: 595, height: 32)
            instructions.font = .monospacedSystemFont(ofSize: 14, weight: .regular)
            addSubview(instructions)
            let status = NSTextField(labelWithString: summary)
            status.frame = CGRect(x: 24, y: 120, width: 580, height: 30)
            addSubview(status)
            sequenceStatus = status
            for (index, item) in [("Clear", #selector(clear)), ("Submit sequence", #selector(submit))].enumerated() {
                let button = NSButton(title: item.0, target: self, action: item.1)
                button.frame = CGRect(x: 24 + index * 128, y: 266, width: 123, height: 33)
                addSubview(button)
            }
        }
        if spec.mode == "tracking" {
            let readout = NSTextField(labelWithString: "Waiting for target")
            readout.frame = CGRect(x: 272, y: 340, width: 344, height: 32)
            readout.font = .monospacedDigitSystemFont(ofSize: 15, weight: .regular)
            addSubview(readout)
            targetReadout = readout
        }
    }

    required init?(coder: NSCoder) { fatalError("Programmatic fixture") }
    override var isFlipped: Bool { true }
    override var acceptsFirstResponder: Bool { true }

    override func acceptsFirstMouse(for event: NSEvent?) -> Bool {
        // A click or drag must count even when the challenge window is inactive.
        fixture.status == "running" && (spec.path != nil || spec.mode == "interception")
    }

    override func updateTrackingAreas() {
        for area in trackingAreas { removeTrackingArea(area) }
        addTrackingArea(NSTrackingArea(rect: .zero,
                         options: [.activeAlways, .inVisibleRect, .mouseMoved, .mouseEnteredAndExited],
                         owner: self, userInfo: nil))
        super.updateTrackingAreas()
    }

    func keyGuide() -> String {
        let keys = spec.keys ?? []
        let gaps = spec.gaps ?? []
        return keys.enumerated().map { idx, value in
            idx == 0 ? value.uppercased() : "— \(gaps[idx - 1]) ms — " + value.uppercased()
        }.joined(separator: " ")
    }

    @objc func clear() {
        keySequence.removeAll()
        summary = "Ready"
        sequenceStatus?.stringValue = summary
        window?.makeFirstResponder(self)
        needsDisplay = true
    }
    @objc func submit() {
        fixture.receipt("keys", channel: "canvas", value: keySequence)
        summary = "Sequence submitted"
        sequenceStatus?.stringValue = summary
        window?.makeFirstResponder(self)
        needsDisplay = true
    }

    func point(_ event: NSEvent) -> CGPoint { convert(event.locationInWindow, from: nil) }

    func dragPoint(_ event: NSEvent) -> [String: Any] {
        let p = point(event)
        return ["x": p.x, "y": p.y, "shift": event.modifierFlags.contains(.shift)]
    }

    override func mouseMoved(with event: NSEvent) {
        updatePointer(point(event))
    }

    override func mouseExited(with event: NSEvent) { updatePointer(nil) }

    func updatePointer(_ next: CGPoint?) {
        let previous = pointer
        pointer = next
        if spec.mode == "tracking", fixture.status == "running", let radius = spec.radius {
            func withinTarget(_ point: CGPoint?) -> Bool {
                guard let point else { return false }
                return hypot(point.x - target.x, point.y - target.y) <= radius
            }
            // The target changes on ticks, but a response can arrive between two ticks.
            let time = fixture.elapsed()
            if withinTarget(previous) != withinTarget(next), time < (spec.duration_ms ?? 0) {
                recordSample(at: time)
            }
        }
        needsDisplay = true
    }

    override func mouseDown(with event: NSEvent) {
        guard fixture.status == "running" else { return }
        updatePointer(point(event))
        if spec.path != nil {
            drag = [dragPoint(event)]
        } else if spec.mode == "interception" {
            let elapsed = fixture.elapsed()
            let (whereNow, identity) = movingTarget(elapsed)
            let p = point(event)
            fixture.receipt("click", channel: "canvas", value: [
                "x": p.x, "y": p.y, "target_x": whereNow.x, "target_y": whereNow.y, "passage": identity,
            ])
        }
    }

    override func mouseDragged(with event: NSEvent) {
        updatePointer(point(event))
        drag?.append(dragPoint(event))
    }

    override func mouseUp(with event: NSEvent) {
        if var points = drag {
            points.append(dragPoint(event))
            fixture.receipt("drag", channel: "canvas", value: points)
            drag = nil
        }
        summary = "Drag recorded"
        updatePointer(point(event))
    }

    override func keyDown(with event: NSEvent) {
        guard fixture.status == "running", !event.isARepeat else { return }
        if spec.mode == "steering" {
            held.insert(event.keyCode)
        } else if spec.mode == "keys", let key = event.charactersIgnoringModifiers?.lowercased() {
            keySequence.append(["key": key, "ms": fixture.elapsed()])
            summary = "Received " + keySequence.compactMap { $0["key"] as? String }.joined(separator: " ")
            sequenceStatus?.stringValue = summary
            needsDisplay = true
        }
    }

    override func keyUp(with event: NSEvent) { held.remove(event.keyCode) }

    func movingTarget(_ time: Double) -> (CGPoint, Int) {
        let seconds = time / 1000
        let phase = spec.phase ?? 0
        if spec.mode == "tracking" {
            var progress = 0.0
            var lastChange = 0.0
            var speed = 1.0
            for change in spec.motion_changes ?? [] where change.at_ms < time {
                progress += (change.at_ms - lastChange) * speed
                lastChange = change.at_ms
                speed = change.multiplier
            }
            progress += (time - lastChange) * speed
            let theta = 2 * .pi * (spec.frequency ?? 0.25) * progress / 1000 + phase
            return (CGPoint(x: 320 + 190 * sin(theta), y: 190 + 76 * cos(theta * 0.91)), 0)
        }
        if spec.mode == "steering" {
            return (CGPoint(x: 320 + (spec.amplitude ?? 60) * sin(seconds * 1.3 + phase), y: 234), 0)
        }
        let count = spec.passages ?? 1
        let progress = min(Double(count) - 0.000001, time * Double(count) / (spec.duration_ms ?? 15_000))
        let index = Int(progress)
        let step = progress - Double(index)
        let forward = (index % 2 == 0) == (spec.left_first ?? true)
        let x = 52 + 536 * (forward ? step : 1 - step)
        return (CGPoint(x: x, y: spec.lanes?[index] ?? 190), index)
    }

    func sample(at time: Double) {
        if let lastSample, time <= lastSample { return }
        if spec.mode == "steering" {
            let direction = (held.contains(124) ? 1.0 : 0) - (held.contains(123) ? 1.0 : 0)
            position = min(616, max(24, position + direction * 230 * (time - (lastSample ?? time)) / 1000))
        }
        sampleTime = time
        (target, passage) = movingTarget(time)
        if let targetReadout {
            targetReadout.stringValue = "Target x \(Int(target.x.rounded())), y \(Int(target.y.rounded()))"
        }
        recordSample(at: time)
        needsDisplay = true
    }

    func recordSample(at time: Double) {
        if let lastSample, time <= lastSample { return }
        lastSample = time
        var sample: [String: Any] = ["ms": time, "target_x": target.x, "target_y": target.y]
        if spec.mode == "steering" {
            sample["x"] = position
        } else if let pointer {
            sample["x"] = pointer.x
            sample["y"] = pointer.y
        }
        fixture.samples.append(sample)
    }

    func text(_ value: String, at point: CGPoint, size: CGFloat = 15) {
        (value as NSString).draw(at: point, withAttributes: [
            .font: NSFont.systemFont(ofSize: size), .foregroundColor: NSColor.labelColor,
        ])
    }

    private func drawGuide(_ path: [[Double]]) {
        for (index, pair) in zip(path, path.dropFirst()).enumerated() {
            let (from, to) = pair
            let line = NSBezierPath()
            line.move(to: CGPoint(x: from[0], y: from[1]))
            line.line(to: CGPoint(x: to[0], y: to[1]))
            let color = spec.shift?[index] == true ? NSColor.systemPurple : NSColor.systemBlue
            color.withAlphaComponent(0.17).setStroke()
            line.lineWidth = 2 * (spec.tolerance ?? 15)
            line.stroke()
            color.setStroke()
            line.lineWidth = 4
            line.stroke()
        }
        for (index, point) in path.enumerated() {
            let p = CGPoint(x: point[0], y: point[1])
            NSColor.labelColor.setFill()
            NSBezierPath(ovalIn: CGRect(x: p.x - 4, y: p.y - 4, width: 8, height: 8)).fill()
            text("\(index + 1)", at: CGPoint(x: p.x - 4, y: p.y + 8))
        }
    }

    override func draw(_ dirtyRect: NSRect) {
        NSColor.windowBackgroundColor.setFill()
        bounds.fill()
        text(spec.title, at: CGPoint(x: 20, y: 18), size: 21)
        if fixture.origin == nil {
            text("Waiting for Begin.", at: CGPoint(x: 20, y: 55))
            return
        }
        if let path = spec.path {
            drawGuide(path)
            if let drag, let first = drag.first,
               let x = first["x"] as? Double, let y = first["y"] as? Double {
                let line = NSBezierPath()
                line.move(to: CGPoint(x: x, y: y))
                for point in drag.dropFirst() {
                    if let x = point["x"] as? Double, let y = point["y"] as? Double {
                        line.line(to: CGPoint(x: x, y: y))
                    }
                }
                NSColor.systemOrange.setStroke()
                line.lineWidth = 3
                line.stroke()
            }
            text(summary, at: CGPoint(x: 20, y: 344))
        } else if spec.mode != "keys" {
            let radius = spec.radius ?? 30
            if spec.mode == "steering" {
                NSColor.systemBlue.withAlphaComponent(0.27).setFill()
                CGRect(x: target.x - radius, y: 92, width: radius * 2, height: 200).fill()
                NSColor.systemOrange.setFill()
                NSBezierPath(ovalIn: CGRect(x: position - 8, y: 224, width: 16, height: 16)).fill()
            } else {
                NSColor.systemBlue.setFill()
                NSBezierPath(ovalIn: CGRect(x: target.x - radius, y: target.y - radius,
                                           width: radius * 2, height: radius * 2)).fill()
                if let pointer, spec.mode == "tracking" {
                    NSColor.systemOrange.setFill()
                    NSBezierPath(ovalIn: CGRect(x: pointer.x - 4, y: pointer.y - 4, width: 8, height: 8)).fill()
                }
            }
            let remaining = max(0, (spec.duration_ms ?? 0) - sampleTime) / 1000
            text(String(format: "%.1f seconds remaining", remaining), at: CGPoint(x: 20, y: 344))
        }
    }
}

let arguments = Array(CommandLine.arguments.dropFirst())
guard arguments.count == 3 else { exit(2) }
let journal = URL(fileURLWithPath: arguments[1])
guard currentConsoleIsReady(), let screen = NSScreen.main?.visibleFrame else {
    writeJSON(["status": "error", "error": "Use a lit, unlocked macOS console."], journal)
    exit(1)
}
guard screen.width >= 790, screen.height >= 560 else {
    writeJSON(["status": "error", "error": "The fixture requires at least 790 × 560 desktop points."], journal)
    exit(1)
}
let data = try Data(contentsOf: URL(fileURLWithPath: arguments[0]))
let plan = try JSONDecoder().decode(Plan.self, from: data)
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let fixture = Fixture(plan, journal: journal, control: URL(fileURLWithPath: arguments[2]), screen: screen)
fixture.prepare()
withExtendedLifetime(fixture) { app.run() }
