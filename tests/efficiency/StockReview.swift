// Background AppKit workload for a fresh-agent comparison. Only the evaluator reads the log.
import AppKit

let logURL = URL(fileURLWithPath: CommandLine.arguments[1])
let app = NSApplication.shared
app.setActivationPolicy(.accessory)

final class Review: NSObject {
    let window = NSWindow(contentRect: NSRect(x: 80, y: 100, width: 560, height: 370),
                          styleMask: [.titled], backing: .buffered, defer: false)
    var records: [[String: Any]] = []
    let count = 16
    let seed: Int

    init(seed: Int) {
        self.seed = seed
        super.init()
        window.title = "Selvedge Stock Review"
        render()
        window.orderBack(nil)
        log()
    }

    func log() {
        let value: [String: Any] = ["pid": ProcessInfo.processInfo.processIdentifier,
                                    "windowId": window.windowNumber, "records": records]
        try! JSONSerialization.data(withJSONObject: value).write(to: logURL, options: .atomic)
    }

    func label(_ text: String, _ y: Int) {
        let field = NSTextField(labelWithString: text)
        field.frame = NSRect(x: 28, y: y, width: 508, height: 24)
        window.contentView!.addSubview(field)
    }

    var index: Int { records.count }
    var stock: Int { (index * 17 + seed) % 29 }
    var reserved: Int { (index * 7 + seed) % 9 }
    var minimum: Int { 5 + (index * 3 + seed) % 8 }
    var active: Bool { (index + seed) % 5 != 0 }
    var receipt: String { "SR-\(seed)-\(count)-\(records.filter { $0["choice"] as? String == "Restock" }.count)" }

    func render() {
        for view in window.contentView!.subviews { view.removeFromSuperview() }
        guard index < count else { label("Review complete · Receipt " + receipt, 284); return }
        label("Item \(index + 1) of \(count)", 307)
        label("SKU: S-\(2103 + index * 13 + seed)", 267)
        label("On hand: \(stock)", 232)
        label("Reserved: \(reserved)", 197)
        label("Reorder point: \(minimum)", 162)
        label("Listing: " + (active ? "Active" : "Retired"), 127)
        for (pos, name) in ["Restock", "Keep"].enumerated() {
            let button = NSButton(title: name, target: self, action: #selector(choose(_:)))
            button.frame = NSRect(x: 28 + 130 * pos, y: 54, width: 110, height: 32)
            window.contentView!.addSubview(button)
        }
    }

    @objc func choose(_ button: NSButton) {
        guard index < count else { return }
        records.append(["item": index + 1, "choice": button.title,
                        "correct": button.title == (active && stock - reserved < minimum ? "Restock" : "Keep")])
        render()
        log()
    }
}

let review = Review(seed: Int(CommandLine.arguments[2])!)
app.run()
