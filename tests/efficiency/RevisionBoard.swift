// A window with multiple real versions of a price list. The independent log
// contains the ground truth for every revision a client actually reached.
import AppKit

let output = URL(fileURLWithPath: CommandLine.arguments[1])
let seed = Int(CommandLine.arguments[2])!
let itemCount = CommandLine.arguments.count > 3 ? Int(CommandLine.arguments[3])! : 120
let app = NSApplication.shared
app.setActivationPolicy(.accessory)

final class Board: NSObject {
    let window = NSWindow(contentRect: NSRect(x: 100, y: 95, width: 610, height: 450),
                          styleMask: [.titled], backing: .buffered, defer: false)
    let status = NSTextField(labelWithString: "")
    let next = NSButton()
    var quantities: [Int] = {
        if itemCount <= 120 { return (0..<itemCount).map { (37 * $0 + seed) % 97 } }
        // A partial viewport cannot predict stock outside the observed rows.
        var state = UInt64(seed)
        return (0..<itemCount).map { _ in
            state &+= 0x9e3779b97f4a7c15
            var x = state
            x = (x ^ (x >> 30)) &* 0xbf58476d1ce4e5b9
            x = (x ^ (x >> 27)) &* 0x94d049bb133111eb
            return Int((x ^ (x >> 31)) % 97)
        }
    }()
    var labels: [NSTextField] = []
    var history: [[String: Int]] = []
    var revision = 0

    override init() {
        super.init()
        window.title = "Selvedge Revision Board"
        let root = window.contentView!
        status.frame = NSRect(x: 18, y: 400, width: 240, height: 25)
        root.addSubview(status)
        next.title = "Load next revision"
        next.frame = NSRect(x: 330, y: 396, width: 195, height: 36)
        next.target = self
        next.action = #selector(advance)
        root.addSubview(next)
        let scroll = NSScrollView(frame: NSRect(x: 12, y: 12, width: 580, height: 375))
        scroll.hasVerticalScroller = true
        let doc = NSView(frame: NSRect(x: 0, y: 0, width: 550, height: itemCount * 24))
        for i in quantities.indices {
            let field = NSTextField(labelWithString: "")
            field.frame = NSRect(x: 12, y: (itemCount - 1 - i) * 24, width: 520, height: 23)
            doc.addSubview(field)
            labels.append(field)
        }
        scroll.documentView = doc
        root.addSubview(scroll)
        window.orderBack(nil)
        render()
    }

    func render() {
        status.stringValue = "Revision \(revision) of 8"
        for i in quantities.indices {
            labels[i].stringValue = "SKU \(31000 + i) · available \(quantities[i])"
        }
        next.isEnabled = revision < 8
        let value: [String: Any] = ["pid": ProcessInfo.processInfo.processIdentifier,
                                    "windowId": window.windowNumber, "revision": revision, "changes": history,
                                    "count": quantities.count, "sum": quantities.reduce(0,+),
                                    "first": quantities.first!, "last": quantities.last!]
        try! JSONSerialization.data(withJSONObject: value).write(to: output, options: .atomic)
    }

    @objc func advance() {
        guard revision < 8 else { return }
        revision += 1
        for j in 0..<3 {
            let i = (revision * 17 + seed + j * 41) % quantities.count
            let old = quantities[i]
            quantities[i] = (old + revision + j + 1) % 99
            history.append(["revision": revision, "sku": 31000 + i, "before": old, "after": quantities[i]])
        }
        render()
    }
}

let board = Board()
app.run()
