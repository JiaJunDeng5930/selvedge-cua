// Local upload dialog used to reproduce selecting a file from the wrong sheet.
import AppKit

let stateFile = URL(fileURLWithPath: CommandLine.arguments[1])
let root = URL(fileURLWithPath: CommandLine.arguments[2])
let app = NSApplication.shared
app.setActivationPolicy(.accessory)
final class Attachment: NSObject {
  let window = NSWindow(
    contentRect: NSRect(x: 90, y: 90, width: 650, height: 360),
    styleMask: [.titled, .resizable], backing: .buffered, defer: false)
  let status = NSTextField(labelWithString: "No attachment selected")
  let button = NSButton(title: "Choose attachment", target: nil, action: nil)
  var selected: URL?
  var responses: [String] = []
  override init() {
    super.init()
    window.title = "Supporting document"
    status.frame = NSRect(x: 20, y: 235, width: 610, height: 34)
    button.frame = NSRect(x: 20, y: 150, width: 180, height: 40)
    button.target = self
    button.action = #selector(open)
    window.contentView!.addSubview(status)
    window.contentView!.addSubview(button)
    window.orderBack(nil)
    save()
  }
  func save() {
    let state: [String: Any] = [
      "pid": ProcessInfo.processInfo.processIdentifier, "windowId": window.windowNumber,
      "responses": responses, "selected": selected?.path ?? "",
    ]
    try! JSONSerialization.data(withJSONObject: state).write(to: stateFile, options: .atomic)
  }
  @objc func open() {
    DispatchQueue.main.async { self.presentOpenPanel() }
  }
  func presentOpenPanel() {
    let panel = NSOpenPanel()
    panel.directoryURL = root
    panel.canChooseDirectories = false
    panel.allowsMultipleSelection = false
    panel.beginSheetModal(for: window) { reply in
      if reply == .OK, let file = panel.url {
        self.selected = file
        self.status.stringValue = "Attachment selected · " + file.lastPathComponent
        self.responses.append("chosen")
      } else {
        self.responses.append("cancelled")
      }
      self.save()
    }
  }
}
let fixture = Attachment()
app.run()
