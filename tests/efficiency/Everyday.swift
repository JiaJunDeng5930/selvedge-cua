import AppKit
import WebKit

// Independent reading, registration and handoff tasks. The client sees the UI and the task
// brief. Only the evaluator reads the state file and the submitted values.
let arguments = CommandLine.arguments
let stateFile = URL(fileURLWithPath: arguments[1])
let kind = arguments[2]
let seed = Int(arguments[3])!
let deferUntilRaise = arguments.dropFirst(4).first == "--defer-until-raise"
let export = deferUntilRaise ? nil : arguments.dropFirst(4).first.map { URL(fileURLWithPath: $0) }
if export == nil { NSApplication.shared.setActivationPolicy(.accessory) }

// Controlled reproduction of background windows exposing only their frame.
final class DeferredWindow: NSWindow {
  var showDocument: (() -> Void)?
  override func accessibilityPerformRaise() -> Bool {
    let raised = super.accessibilityPerformRaise()
    showDocument?()
    showDocument = nil
    return raised
  }
}

final class Everyday: NSObject, WKScriptMessageHandler, WKNavigationDelegate {
  var windows: [NSWindow] = []
  var views: [WKWebView] = []
  var ids: [String: Int] = [:]
  var reports: [[String: Any]] = []
  var ready = Set<String>()
  let code = "R-\(seed)-\(700 + seed % 47)"

  func log() {
    let state: [String: Any] = [
      "pid": ProcessInfo.processInfo.processIdentifier,
      "windows": ids, "ready": ready.sorted(), "events": reports, "receipt": code,
    ]
    try! JSONSerialization.data(withJSONObject: state).write(to: stateFile, options: .atomic)
  }

  func userContentController(
    _ controller: WKUserContentController, didReceive message: WKScriptMessage
  ) {
    guard let event = message.body as? [String: Any] else { return }
    if let title = event["ready"] as? String { ready.insert(title) } else { reports.append(event) }
    log()
  }

  func show(_ title: String, _ content: String, x: Int) {
    let html = """
      <!doctype html><html lang="en"><meta charset="utf-8"><title>\(title)</title>
      <style>body{font:17px system-ui;margin:24px;max-width:650px}main{margin-top:15px}label{display:block;margin:10px 0}input,button{font:inherit;padding:3px}nav{font-size:14px}h1{font-size:22px}</style>
      <script>function record(x){webkit.messageHandlers.record.postMessage(x)}</script>
      <nav aria-label="Help">Service desk · Requests · Help</nav><main>\(content)</main>
      <script>record({ready:document.title})</script></html>
      """
    if let export {
      try! html.write(
        to: export.appendingPathComponent(title + ".html"), atomically: true, encoding: .utf8)
      return
    }
    let deferred = deferUntilRaise && !windows.isEmpty
    let windowClass: NSWindow.Type = deferred ? DeferredWindow.self : NSWindow.self
    let window = windowClass.init(
      contentRect: NSRect(x: x, y: 80, width: 740, height: 590),
      styleMask: [.titled, .resizable], backing: .buffered, defer: false)
    window.title = title
    let config = WKWebViewConfiguration()
    config.userContentController.add(self, name: "record")
    let view = WKWebView(frame: window.contentView!.bounds, configuration: config)
    view.autoresizingMask = [.width, .height]
    window.contentView!.addSubview(view)
    if let window = window as? DeferredWindow {
      view.isHidden = true
      window.showDocument = { [weak view] in view?.isHidden = false }
    }
    windows.append(window)
    views.append(view)
    window.orderBack(nil)
    ids[title] = window.windowNumber
    view.loadHTMLString(html, baseURL: nil)
  }

  func reading(packet: Bool = false) {
    // Each decision depends on an exception or later correction in the prose.
    let texts = [
      [
        "After the flood",
        "The museum first planned to move every instrument upstairs. The harpsichord was too fragile to carry. The registrar therefore sent the string quartet upstairs and arranged a dry room on the same floor for the harpsichord. The note about moving everything was never updated.",
        "Which object stayed on its original floor?", "Harpsichord", "String quartet",
        "Every instrument",
      ],
      [
        "The field trial",
        "The blue plots looked greener than the amber plots in April. The team initially credited the fertilizer. In June the records showed only blue plots had received extra water, so the team withdrew its fertilizer recommendation pending a controlled trial.",
        "Which claim would the team stand behind now?",
        "The April comparison could not isolate a fertilizer effect",
        "The blue fertilizer caused the improvement", "Neither plot received extra water",
      ],
      [
        "The evening service",
        "The printed timetable sends all evening riders to the west gate. On concert days the west gate stays open for staff only. A rider holding a concert ticket should follow the signs to the footbridge. Tonight is a concert night.",
        "Where should a ticket holder go tonight?", "Footbridge", "West gate", "Staff entrance",
      ],
      [
        "Borrowed light",
        "A hallway painting looked brighter after the glass was cleaned. A second painting, untouched behind another pane, brightened by the same amount. A lamp had been replaced that morning. The conservator decided to measure the lighting before attributing the effect to cleaning.",
        "What observation most weakens the cleaning explanation?",
        "The untouched painting also brightened", "The cleaned pane was dusty",
        "The hallway had two panes",
      ],
    ]
    let order = (0..<texts.count).map { texts[($0 + seed) % texts.count] }
    let batches = packet ? order.map { [$0] } : [order]
    for (index, batch) in batches.enumerated() {
      let data = String(data: try! JSONSerialization.data(withJSONObject: batch), encoding: .utf8)!
      let title = packet ? "Reading file " + String(index + 1) : "Reading desk"
      let receipt = packet ? code + "-" + String(index + 1) : code
      show(
        title,
        """
        <article></article><script>
        const cards=\(data); let i=0;
        function display(){let a=document.querySelector('article'); if(i===cards.length){a.innerHTML='<h1>Reading complete</h1><p>Receipt \(receipt)</p>';record({complete:true,desk:document.title});return}
        let [title,passage,q,...answers]=cards[i];a.replaceChildren();
        for(const [type,s] of [['h1',title],['p',passage],['h2',q]]){let el=document.createElement(type);el.textContent=s;a.append(el)}
        for(let j=0;j<3;j++){let k=(j+i+\(seed))%3;let b=document.createElement('button');b.textContent=answers[k];b.onclick=()=>{for(const old of a.querySelectorAll('button')) old.disabled=true;record({page:i,title,desk:document.title,answer:b.textContent,correct:k===0});i++;setTimeout(display,100)};a.append(b)}}
        display();</script>
        """, x: 70 + index * 24)
    }
  }

  func questionnaire() {
    // The same two option labels occur in every question. Only the passage
    // determines the five answers, and the app grades the submitted form.
    let later = seed % 2 == 0
    let lateNotice =
      later
      ? "After the fog cleared staff reopened East Pier to ticket holders."
      : "Visibility stayed poor and East Pier remained closed to ticket holders."
    let quiz = [
      ["Guests with a badge could board early.", "No"],
      ["East Pier admitted ticket holders at the end of the day.", later ? "Yes" : "No"],
      ["A bicycle required a separate ticket.", "No"],
      ["A notice posted at noon changed the return stop.", "Yes"],
      ["The early boarding rule applied to maintenance staff.", "Yes"],
    ]
    let heldOut = seed >= 80
    let museum = heldOut && seed % 2 != 0
    let title = museum ? "A postponed museum opening" : "Changes at the ferry"
    let finalNotice =
      heldOut
      ? "A final notice effective through the last sailing directed all ticket holders to East Pier."
      : lateNotice
    let passage =
      museum
      ? "Members could normally enter a new exhibition a day early. For the textile exhibition the curator suspended early entry while humidity sensors were replaced. Friday's repair allowed ordinary public admission from Saturday morning. Only the west stair remained closed. Wheelchair users could still reach every gallery by lift. Admission covered the gallery guide, but the audio tour required a separate ticket."
      : "In the morning all passenger departures moved to West Pier because of fog. Maintenance staff with badges could board before the advertised time. Several visitors also held badges, but the early boarding exception applied to staff only. Bicycles travelled on the passenger's ticket. At noon a new notice moved the return stop from Market to Library. "
        + finalNotice
    let questions =
      museum
      ? [
        ["Members could visit the textile exhibition on Friday.", "No"],
        ["Saturday's opening included visitors without a membership.", "Yes"],
        ["Closing the west stair cut off some galleries for wheelchair users.", "No"],
        ["An ordinary ticket included the gallery guide.", "Yes"],
        ["An ordinary ticket also included the audio tour.", "No"],
      ] : quiz
    let data = String(
      data: try! JSONSerialization.data(withJSONObject: questions), encoding: .utf8)!
    show(
      "Reading review",
      """
      <h1>\(title)</h1><p>\(passage)</p>
      <p>For each statement, choose Yes if the passage supports it and No otherwise.</p><form></form><p id="receipt"></p>
      <script>
      const quiz=\(data), f=document.querySelector('form');
      for(let i=0;i<quiz.length;i++){let g=document.createElement('fieldset'),l=document.createElement('legend');l.textContent=quiz[i][0];g.append(l);
      for(const s of ['Yes','No']){let label=document.createElement('label'),el=document.createElement('input');el.type='radio';el.required=true;el.name='q'+i;el.value=s;label.append(el,s);g.append(label)}
      f.append(g)}
      const b=document.createElement('button');b.textContent='Submit answers';f.append(b);
      f.onsubmit=e=>{e.preventDefault();const picked=[...new FormData(f).values()];const correct=quiz.filter((q,i)=>q[1]===picked[i]).length;
      record({answers:picked,correct});f.hidden=true;document.querySelector('#receipt').textContent=correct+'/5 · Receipt \(code)'};
      </script>
      """, x: 90)
  }

  func cloze() {
    let cause = seed % 2 == 0 ? "a broken latch" : "an extra inspection"
    show(
      "Reading exercise",
      """
      <h1>A change at the pier</h1><p>The alarm sounded while the sky was still dry. Before the rain arrived the crew had already brought the paper charts inside. They left the waterproof floats outside. Two explanations circulated for the delay. The last entry in the log named \(cause) as the cause. The backup boat waited for the regular boat to return before it left.</p>
      <p>Complete each statement using the passage.</p><form></form><p id="receipt"></p>
      <script>
      const rows=[['The charts went inside ___ the rain began.',['after','during','before']],
        ['The crew left the ___ outside.',['floats','charts','guides']],
        ['The final explanation was ___.',['poor visibility','an extra inspection','a broken latch']],
        ['The backup boat departed ___ the regular boat returned.',['during','before','after']]];
      const f=document.querySelector('form');
      for(const [i,[line,choices]] of rows.entries()){
        let label=document.createElement('label');label.append(line+' ');let select=document.createElement('select');
        select.name='gap'+i;select.setAttribute('aria-label','Blank '+(i+1));select.required=true;
        select.append(new Option('Choose',''));for(const choice of choices)select.append(new Option(choice,choice));
        label.append(select);f.append(label);
      }
      const button=document.createElement('button');button.textContent='Submit exercise';f.append(button);
      f.onsubmit=e=>{e.preventDefault();const cloze=[...new FormData(f).values()];
      const correct=cloze.filter((v,i)=>v===['before','floats','\(cause)','after'][i]).length;
      record({cloze,correct});f.hidden=true;receipt.textContent=correct+'/4 · Receipt \(code)'};
      </script>
      """, x: 80)
  }

  func form() {
    show(
      "Visitor registration",
      """
      <h1>Register a visitor</h1><form>
      <label>Full name <input name="full" required></label><label>Email <input name="email" type="email" required></label>
      <label>Organization <input name="org" required></label><label><input type="checkbox" id="onsite"> On-site access</label>
      <div id="condition" hidden><label>Access reference <input name="ref"></label></div>
      <label>Visit purpose <textarea name="purpose" required></textarea></label>
      <button>Review request</button></form><section hidden></section>
      <script>onsite.onchange=()=>{condition.hidden=!onsite.checked;document.querySelector('[name=ref]').required=onsite.checked};
      const f=document.querySelector('form'),section=document.querySelector('section');
      f.onsubmit=e=>{e.preventDefault();let v=Object.fromEntries(new FormData(f));v.onsite=onsite.checked;
      record({review:v});f.hidden=true;section.hidden=false;section.replaceChildren();
      let header=document.createElement('h2');header.textContent='Review visitor';section.append(header);
      for(const [k,s] of Object.entries(v)){let p=document.createElement('p');p.textContent=k+' — '+s;section.append(p)}
      let b=document.createElement('button');b.textContent='Confirm registration';b.onclick=()=>{record({submitted:v});section.textContent='Registration accepted · Receipt \(code)'};section.append(b)};
      </script>
      """, x: 90)
  }

  func calendar() {
    if kind != "calendar-destination" {
      show(
        "Enrollment",
        """
        <h1>Workshop registration</h1><p>Registration covers both workshop sessions. Confirm to see the finalized schedule.</p>
        <button>Confirm registration</button><section></section>
        <script>document.querySelector('button').onclick=e=>{e.target.remove();record({registered:true});
        document.querySelector('section').innerHTML='<h2>Registration confirmed</h2><p>Receipt EN-\(seed)</p><p>Field notes · 2031-05-\(10 + seed % 9) · 10:30 · Maple</p><p>Source review · 2031-05-\(11 + seed % 9) · 14:15 · Cedar</p>'};</script>
        """, x: 70)
    }
    if kind != "calendar-source" {
      show(
        "Calendar",
        """
        <h1>Calendar</h1><button id="add">Add event</button><section id="items"></section><form hidden>
        <label>Event title <input name="title" required></label><label>Date <input name="date" placeholder="YYYY-MM-DD" required></label>
        <label>Start time <input name="time" placeholder="HH:MM" required></label><label>Room <input name="room" required></label>
        <label>Alert in minutes <input name="alert" required></label><button>Save event</button></form>
        <script>let n=0;const f=document.querySelector('form');add.onclick=()=>{add.hidden=true;f.reset();f.hidden=false};
        f.onsubmit=e=>{e.preventDefault();let event=Object.fromEntries(new FormData(f));n++;record({calendar:event});
        const p=document.createElement('p');p.textContent=Object.values(event).join(' · ')+' · Receipt CAL-\(seed)-'+n;items.append(p);f.hidden=true;add.hidden=false};</script>
        """, x: 125)
    }
  }

  func handoff() {
    let destination = seed % 2 == 0 ? "Lake" : "Quarry"
    let slot = "\(10 + seed % 5):30"
    show(
      "Dispatch inbox",
      """
      <h1>Handoff \(seed)</h1><p>Schedule the confirmed visit in Planning. The original confirmation is superseded if a later update names the same booking. The archive is read-only for this request.</p>
      <p>Booking NW-\(seed) was originally assigned to Cedar at 09:00. The coordinator has confirmed a room change. Use the latest dispatch notice.</p>
      """, x: 75)
    show(
      "Dispatch updates",
      """
      <h1>Dispatch notices</h1><article><h2>NW-\(seed+1)</h2><p>Rescheduled to Birch at 15:45.</p></article>
      <article><h2>NW-\(seed)</h2><p>The confirmed room is \(destination). Arrival is \(slot). The host is Morgan Vale.</p></article>
      """, x: 105)
    for title in ["Planning", "Planning archive"] {
      show(
        title,
        """
        <h1>\(title)</h1><form><label>Booking <input name="booking" required></label><label>Room <input name="room" required></label>
        <label>Arrival <input name="arrival" required></label><label>Host <input name="host" required></label>
        <button>Save visit</button></form><p id="status"></p>
        <script>const f=document.querySelector('form');
        if(document.title==='Planning archive') {
          for(const event of ['input','change']) f.addEventListener(event,e=>record({archiveEdit:e.target.name}));
        }
        f.onsubmit=e=>{e.preventDefault();record({destination:document.title,submitted:Object.fromEntries(new FormData(f))});
        f.hidden=true;document.querySelector('#status').textContent='Visit saved · Receipt \(code)'};</script>
        """, x: title == "Planning" ? 125 : 145)
    }
  }
}
let task = Everyday()
switch kind {
case "reading": task.reading()
case "packet": task.reading(packet: true)
case "questionnaire": task.questionnaire()
case "cloze": task.cloze()
case "form": task.form()
case "handoff": task.handoff()
case "calendar", "calendar-source", "calendar-destination": task.calendar()
default: fatalError("Unknown everyday task")
}
if export == nil { NSApplication.shared.run() }
