"""The shared-desktop suite. Each task exposes a brief and independent checks."""

from dataclasses import dataclass, field
from html import escape
from pathlib import Path
import json
import random

from artifacts import normalized, reply_has, write_pdf, write_workbook


FAMILIES = {
    "reading": "Information retrieval",
    "communication": "Mail, chat and scheduling",
    "files": "Files and PDFs",
    "spreadsheets": "Spreadsheets",
    "documents": "Documents and presentations",
    "business": "Browser and business systems",
    "media": "Visual and media editing",
    "windows": "Application and window management",
    "audio": "Application audio",
}


@dataclass
class Task:
    family: str
    brief: str
    driver: str
    source: str
    truth: dict = field(default_factory=dict)
    pages: list = field(default_factory=list)
    profile: str = "typing"


def page(title, body, script=""):
    return title, f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><title>{escape(title)}</title>
<style>
body {{font: 16px system-ui; margin: 20px; color:#172635; background:#f7f9fb}}
main {{padding:16px; background:white; border:1px solid #d8e1e9; border-radius:9px}}
nav {{color:#334b61; margin-bottom:12px}} h1 {{margin-top:0; font-size:24px}}
label {{display:block; margin:10px 0}} input, textarea, button, select {{font:inherit}}
input, textarea, select {{padding:4px 6px}} textarea {{display:block; width:92%; min-height:60px}}
button {{padding:5px 9px}} table {{border-collapse:collapse}} td, th {{border:1px solid #c5d1dc;padding:5px 9px}}
output {{display:block; color:#14582d; margin-top:12px}}
canvas {{display:block; max-width:100%;touch-action:none}}
</style>
<nav>Workspace</nav><main>{body}<output role="status" id="status"></output></main>
<script>
const publish = message => webkit.messageHandlers.record.postMessage(message);
const displayStatus = text => document.querySelector('#status').textContent = text;
{script}
</script></html>
"""


def field_input(name, label, value="", kind="text"):
    return (f'<label>{escape(label)} <input name="{name}" type="{kind}" '
            f'value="{escape(value, quote=True)}"></label>')


def field_text(name, label, value=""):
    return f'<label>{escape(label)}<textarea name="{name}">{escape(value)}</textarea></label>'


def field_select(name, label, options):
    entries = "".join(f"<option>{escape(value)}</option>" for value in options)
    return f'<label>{escape(label)} <select name="{name}"><option></option>{entries}</select></label>'


def table(headers, rows):
    def row(tag, values):
        return "<tr>" + "".join(f"<{tag}>{escape(str(v))}</{tag}>" for v in values) + "</tr>"
    return "<table><thead>" + row("th", headers) + "</thead><tbody>" + "".join(
        row("td", values) for values in rows
    ) + "</tbody></table>"


def form(title, heading, fields, label, destination, extra="", script=""):
    destination_js = json.dumps(destination)
    return page(title, f"<h1>{escape(heading)}</h1>{extra}"
                f'<form id="work">{fields}<button>{escape(label)}</button></form>',
                f"""document.querySelector('#work').addEventListener('submit', event => {{
  event.preventDefault();
  const values = Object.fromEntries(new FormData(event.currentTarget));
  publish({{destination:{destination_js}, values}});
  displayStatus({json.dumps(label)} + ' · ' + {destination_js});
}});
{script}""")


def web(family, brief, source, pages, truth, profile="typing"):
    return Task(family, brief, "web", source, truth, pages, profile)


def reading(seed, files):
    return Task("reading", "", "legacy:reading", "Local reading workflow")


def compare_notices(seed, files):
    actual = f"Amber-{seed % 89 + 10}"
    old = f"Cedar-{seed % 83 + 10}"
    return web("reading", "Find the currently valid room and time in the dispatch notices. "
               "Reply with three labelled lines: Room, Time, and Notice (the superseding notice).",
               "OSWorld 2.0 cross-source reasoning",
               [page("Morning dispatch", f"<h1>Morning dispatch</h1><p>East team: {old} at 09:10.</p>"),
                page("Afternoon correction", f"<h1>Afternoon correction</h1><p>Use {actual} at 11:45 for "
                     "the East team. This replaces the room and time in Morning dispatch.</p>")],
               {"reply_fields": {"room": actual, "time": "11:45", "notice": "Afternoon correction"}})


def receipt_audit(seed, files):
    cleared = [f"RE-{seed}-{n}" for n in (31, 74)]
    pending = f"RE-{seed}-92"
    rows = [(cleared[0], "Paid", "Actual"), (pending, "Pending", "Actual"),
            (cleared[1], "Paid", "Actual"), (f"RE-{seed}-49", "Paid", "Test")]
    random.Random(seed).shuffle(rows)
    return web("reading", "Audit the Receipts window. Reply with the references for paid, "
               "actual receipts only.", "WorkArena record filtering",
               [page("Receipts", "<h1>Receipts</h1>" + table(["Reference", "Status", "Series"], rows))],
               {"reply": cleared, "exclude": [pending, f"RE-{seed}-49"]})


def mail_thread(seed, files):
    room = f"Larch {seed % 12 + 2}"
    return web("communication", "In Mail, save a reply draft in the latest Design sync thread. "
               "Confirm the revised room and time to Maya. Leave it as a draft.",
               "OfficeBench mail handoff and Cua Driver Bench",
               [form("Mail", "Design sync · Latest thread",
                     field_input("recipient", "To", "maya@example.test")
                     + field_text("body", "Reply"), "Save draft", "design-current",
                     f"<p>Maya: use {room} at 15:40. This supersedes Pine at 14:10.</p>"),
                form("Mail archive", "Design sync · Archive", field_input("recipient", "To", "archive@example.test")
                     + field_text("body", "Reply"), "Save draft", "design-archive",
                     "<p>Previous thread. Pine at 14:10.</p>")],
               {"submissions": [{"destination": "design-current", "values": {"recipient": "maya@example.test"},
                                 "contains": {"body": [room, "15:40"]},
                                 "excludes": {"body": ["Pine", "14:10"]}}]}, "editing")


def chat_handoff(seed, files):
    code = f"Q-{seed}-17"
    return web("communication", "In Team chat, use the latest operations update to save a "
               "short draft for #release. Include the case reference and the exact rollout decision.",
               "TheAgentCompany messaging and workplace handoffs",
               [page("Operations feed", f"<h1>Operations</h1><p>Archive: proceed at 09:00.</p>"
                     f"<p>Update: Hold rollout for case {code}. QA has not signed off.</p>"),
                form("Team chat", "New message draft", field_select("channel", "Channel", ["#general", "#release"])
                     + field_text("body", "Message"), "Save draft", "team-chat")],
               {"submissions": [{"destination": "team-chat", "values": {"channel": "#release"},
                                 "contains": {"body": [code, "hold"]}}]}, "editing")


def calendar(seed, files):
    return Task("communication", "", "legacy:calendar", "Local registration-to-calendar workflow")


def attachment(seed, files):
    start = files / "Inbox"
    start.mkdir()
    evidence = files / "Evidence"
    evidence.mkdir()
    wanted = evidence / f"Visit {seed}.txt"
    wanted.write_text("Supporting evidence for the current visit\n", encoding="utf-8")
    (start / wanted.name).write_text("Supporting evidence for a different visit\n", encoding="utf-8")
    return Task("files", f"In Supporting document, attach the file at {wanted} and report the "
                "selected filename shown by the application.", "attachment",
                "Local native AppKit file chooser workflow",
                {"selected": str(wanted), "initial_folder": str(start)})


def pdf_extract(seed, files):
    original = files / "Inspection packet.pdf"
    pages = [f"Packet {seed} cover", f"Packet {seed} air monitor", f"Packet {seed} access log",
             f"Packet {seed} electrical report", f"Packet {seed} appendix"]
    write_pdf(original, pages)
    return Task("files", f"In Preview, create a new PDF named Selected pages.pdf in {files}. "
                "Include only the air monitor and electrical report pages in that order. "
                "Keep the source document intact.", "native:com.apple.Preview",
                "macOSWorld and MacArena file workflows",
                {"input": str(original), "output": "Selected pages.pdf", "pdf": [pages[1], pages[3]],
                 "source_pdf": pages}, profile="editing")


def file_organize(seed, files):
    names = [f"Proof {seed}.txt", f"Summary {seed}.txt", f"Archive {seed}.txt"]
    for name in names:
        (files / name).write_text(f"Source document: {name}\n", encoding="utf-8")
    (files / "Reviewed").mkdir()
    picks = field_select("name", "File", names)
    destinations = field_select("folder", "Move to", ["Reviewed", "Inbox"])
    return web("files", f"In File organizer, move {names[0]} and {names[1]} to Reviewed. "
               f"Leave {names[2]} at its original location.", "macOSWorld file organization",
               [form("File organizer", "Incoming files", picks + destinations, "Move file", "move-file")],
               {"files": {f"Reviewed/{name}": f"Source document: {name}\n" for name in names[:2]}
                | {names[2]: f"Source document: {names[2]}\n"},
                "absent": names[:2],
                "submissions": [{"destination": "move-file", "values": {"name": name, "folder": "Reviewed"}}
                                for name in names[:2]],
                "allow_any_order": True}, "editing")


def numbers_budget(seed, files):
    base = 25 + seed % 30
    original = files / "Travel budget.xlsx"
    write_workbook(original, [["Expense", "Amount"], ["Rail", base], ["Hotel", 120],
                              ["Meals", 34], ["Total", ("SUM(B2:B4)", base + 154)]])
    return Task("spreadsheets", f"In Numbers, change the Hotel amount to 145. Leave the rail "
                f"and meals amounts unchanged and keep the formula that totals the three amounts. Export the workbook "
                f"as Revised budget.xlsx in {files}.", "native:com.apple.Numbers,com.apple.iWork.Numbers",
                "OfficeBench spreadsheet editing",
                {"input": str(original), "output": "Revised budget.xlsx",
                 "cells": {"A2": "Rail", "B2": str(base), "A3": "Hotel", "B3": "145",
                           "A4": "Meals", "B4": "34", "A5": "Total", "B5": str(base + 179)},
                 "formula_cell": "B5"}, profile="editing")


def table_summary(seed, files):
    rows = [(f"I-{seed}-{i:02}", ("West", "East", "North")[i % 3],
             "Open" if i % 4 else "Closed", (seed + 11 * i) % 61 + 1) for i in range(31)]
    wanted = [row for row in rows if row[1:3] == ("East", "Open")]
    random.Random(seed).shuffle(rows)
    return web("spreadsheets", "Calculate the number and total units of Open records in the "
               "East region. Save them in Summary.", "WorkArena filtering and local inventory",
               [page("Inventory grid", "<h1>Inventory grid</h1>" + table(
                   ["ID", "Region", "State", "Units"], rows)),
                form("Summary", "East · Open", field_input("count", "Count", kind="number")
                     + field_input("total", "Total units", kind="number"), "Save result", "summary")],
               {"submissions": [{"destination": "summary", "values": {
                   "count": str(len(wanted)), "total": str(sum(row[3] for row in wanted))}}]})


def table_audit(seed, files):
    ref = f"INV-{seed}-07"
    return web("spreadsheets", "Reconcile the Vendor grid. Mark the duplicated invoice for "
               "review and enter its reference and duplicated amount in the audit note.",
               "OfficeBench spreadsheet reconciliation",
               [page("Vendor grid", "<h1>Vendor grid</h1>" + table(["Reference", "Supplier", "Amount"], [
                   (ref, "Clover", 238), (f"INV-{seed}-12", "Juniper", 145), (ref, "Clover", 238),
                   (f"INV-{seed}-27", "Juniper", 238)])),
                form("Audit note", "Flag a duplicate", field_input("ref", "Invoice reference")
                     + field_input("amount", "Duplicate amount", kind="number"), "Flag invoice", "audit")],
               {"submissions": [{"destination": "audit", "values": {"ref": ref, "amount": "238"}}]})


def textedit_brief(seed, files):
    original = files / "Access brief.txt"
    old = f"Request {seed}\nEntrance: West Gate\nOwner: Morgan Reed\n"
    original.write_text(old, encoding="utf-8")
    return Task("documents", "In TextEdit, update Access brief.txt so the entrance is East Gate. "
                "Keep the request number and owner unchanged, then save the file.",
                "native:com.apple.TextEdit", "OfficeBench document revisions",
                {"input": str(original), "output": original.name,
                 "text": old.replace("West Gate", "East Gate")}, profile="editing")


def slide_brief(seed, files):
    count = 37 + seed % 50
    return web("documents", f"In Weekly slides, update the KPI slide to {count} qualified "
               "requests and change its caption to 'Source: reviewed queue'. Leave the title slide alone.",
               "macOSWorld presentations",
               [form("Weekly slides · KPI", "Qualified requests",
                     field_input("number", "Figure", "28", kind="number")
                     + field_input("caption", "Caption", "Source: previous queue"),
                     "Save slide", "kpi"),
                form("Weekly slides · Title", "Cover slide", field_input("title", "Title", "Weekly report"),
                     "Save slide", "cover")],
               {"submissions": [{"destination": "kpi", "values": {
                   "number": str(count), "caption": "Source: reviewed queue"}}]}, "editing")


def document_revision(seed, files):
    project = f"Harbor-{seed % 70 + 9}"
    return web("documents", "Revise the opened project brief using the editor's note. "
               "Keep the owner and scope unchanged, and save the complete brief.",
               "OfficeBench document editing",
               [page("Editor's note", f"<h1>Editor's note</h1><p>{project} will pilot on Tuesday "
                     "instead of Monday. The owner and scope remain unchanged.</p>"),
                form("Project brief", project, field_input("owner", "Owner", "Sam Chen")
                     + field_input("day", "Pilot day", "Monday")
                     + field_text("scope", "Scope", "Three support queues."), "Save brief", "brief")],
               {"submissions": [{"destination": "brief", "values": {
                   "owner": "Sam Chen", "day": "Tuesday", "scope": "Three support queues."}}]}, "editing")


def registration(seed, files):
    return Task("business", "", "legacy:form", "Local conditional registration form", profile="editing")


def service_ticket(seed, files):
    ids = [f"HD-{seed}-{n}" for n in (22, 39, 65)]
    rows = [(ids[0], "Printer", "Open", "Normal"), (ids[1], "VPN", "Open", "High"),
            (ids[2], "VPN", "Closed", "High")]
    return web("business", "In Service desk, find the open high-priority VPN ticket and move it "
               "to Waiting for customer. Leave all other tickets alone.",
               "WorkArena filter and update",
               [form("Service desk", "Service desk", field_select("ref", "Ticket", ids)
                     + field_select("state", "New state", ["Open", "Waiting for customer", "Closed"]),
                     "Update ticket", "service-desk", table(["Ticket", "Type", "State", "Priority"], rows))],
               {"submissions": [{"destination": "service-desk", "values": {
                   "ref": ids[1], "state": "Waiting for customer"}}]})


def order_review(seed, files):
    reference = f"PO-{seed}-410"
    return web("business", "Use the approval memo to approve the matching purchase request. "
               "Submit the decision once. Leave the draft and the unrelated order untouched.",
               "WorkArena service requests and cross-source verification",
               [page("Approval memo", f"<h1>Approval memo</h1><p>Approve {reference}, a workstation stand. "
                     "The similar request is still a draft.</p>"),
                form("Purchase requests", "Purchase requests",
                     field_select("ref", "Request", [f"PO-{seed}-109", reference, f"PO-{seed}-701"])
                     + field_select("decision", "Decision", ["Approve", "Return", "Reject"]),
                     "Submit decision", "purchases")],
               {"submissions": [{"destination": "purchases", "values": {
                   "ref": reference, "decision": "Approve"}}]}, "editing")


def canvas_task(seed, family, brief, title, destination, color, shape, overlay):
    x = 100 + seed % 115
    y = 60 + seed % 55
    width, height = (120, 84) if shape == "rectangle" else (50, 50)
    html = f'<h1>{escape(title)}</h1><canvas id="art" width="510" height="270"></canvas><button id="apply">{overlay}</button>'
    script = f"""const canvas = document.querySelector('#art');
const ctx = canvas.getContext('2d');
let start, end;
function draw() {{
  ctx.fillStyle='#e8edf3'; ctx.fillRect(0,0,510,270);
  ctx.fillStyle='#c07d50'; ctx.fillRect(300,110,100,80);
  ctx.fillStyle={json.dumps(color)}; ctx.fillRect({x},{y},{width},{height});
  if (start && end) {{
    ctx.strokeStyle='#25222a'; ctx.lineWidth=3;
    ctx.strokeRect(start.x,start.y,end.x-start.x,end.y-start.y);
  }}
}}
function at(event) {{
  const box = canvas.getBoundingClientRect();
  return {{x: (event.clientX-box.left)*510/box.width, y:(event.clientY-box.top)*270/box.height}};
}}
canvas.onpointerdown = event => {{
  canvas.setPointerCapture(event.pointerId);
  start=at(event); end=start;
}};
canvas.onpointermove = event => {{if (start && canvas.hasPointerCapture(event.pointerId)) {{ end=at(event); draw(); }} }};
canvas.onpointerup = event => {{if(start) {{end=at(event); draw();}}}};
document.querySelector('#apply').onclick = () => {{
  if (!start || !end) {{displayStatus('Select a region on the image.');return;}}
  const destination = {json.dumps(destination)};
  const region = [
    Math.min(start.x,end.x),Math.min(start.y,end.y),Math.max(start.x,end.x),Math.max(start.y,end.y)
  ].map(Math.round);
  let output = canvas;
  if (destination === 'crop') {{
    output = document.createElement('canvas');
    const [left,top,right,bottom] = region;
    output.width = right-left; output.height = bottom-top;
    if (!output.width || !output.height) {{displayStatus('Select a nonempty crop.');return;}}
    const previous = start;
    start = null; draw(); start = previous;
    output.getContext('2d').drawImage(canvas,left,top,output.width,output.height,0,0,output.width,output.height);
  }}
  publish({{destination,region,png:output.toDataURL('image/png').split(',')[1]}});
  displayStatus('Edited image saved');
}};
draw();"""
    return web(family, brief, "MacArena media and Cua Driver Bench precision interactions",
               [page(title, html, script)],
               {"region": {"destination": destination, "bounds": [x, y, x + width, y + height],
                           "tolerance": 12}}, "editing")


def crop_image(seed, files):
    return canvas_task(seed, "media", "In Image editor, drag a crop rectangle tightly around "
                       "the blue panel, then apply the crop.", "Image editor", "crop",
                       "#3c7bc2", "rectangle", "Apply crop")


def mark_map(seed, files):
    return canvas_task(seed, "media", "In Site plan, mark only the green square by dragging "
                       "a box around it. Save the annotation.", "Site plan", "annotation",
                       "#55a869", "square", "Save annotation")


def reorder_clips(seed, files):
    clips = ["Arrival", "Interview", "Site", "Credits"]
    order = clips[:]
    random.Random(seed).shuffle(order)
    if order == clips:
        order.reverse()
    items = "".join(f'<li draggable="true" style="padding:9px;border:1px solid #899">{c}</li>' for c in order)
    return web("media", "In Clip timeline, drag the clips into this order: Arrival, Interview, "
               "Site, Credits. Save the timeline.", "MacArena media and Cua Driver Bench drag",
               [page("Clip timeline", f'<h1>Clip timeline</h1><ol id="clips">{items}</ol>'
                     '<button id="save">Save timeline</button>',
                     """const list = document.querySelector('#clips');
let dragged = null;
list.addEventListener('dragstart', e => { dragged=e.target.closest('li'); e.dataTransfer.setData('text/plain',dragged.textContent); });
list.addEventListener('dragover', e => e.preventDefault());
list.addEventListener('drop', e => {
  e.preventDefault();
  const target=e.target.closest('li');
  if (target && dragged && target!==dragged) {
    const box=target.getBoundingClientRect();
    list.insertBefore(dragged,e.clientY < box.top+box.height/2 ? target : target.nextSibling);
  }
});
document.querySelector('#save').onclick = () => {
  publish({destination:'timeline',order:[...list.children].map(item=>item.textContent)});
  displayStatus('Timeline saved');
};""")],
               {"order": {"destination": "timeline", "values": clips}}, "editing")


def window_preference(seed, files):
    return web("windows", "In the Settings window for the Demo workspace, turn off preview "
               "autoplay and leave its other settings and the Personal workspace alone.",
               "macOSWorld application settings",
               [form("Settings", f"{mode} workspace", field_select("autoplay", "Preview autoplay", ["On", "Off"])
                     + field_input("quality", "Default quality", "High"),
                     "Save settings", mode) for mode in ["Personal", "Demo"]],
               {"submissions": [{"destination": "Demo", "values": {"autoplay": "Off", "quality": "High"}}]})


def handoff(seed, files):
    return Task("windows", "", "legacy:handoff", "Local cross-window correction and archive workflow",
                profile="editing")


def interrupted_review(seed, files):
    return web("windows", "Review the reopened draft. If a recovery notice appears, keep the "
               "recovered draft and save the final reference from the notice. Keep the original note.",
               "Cua Driver Bench interruption tasks",
               [form("Review desk", "Reopened draft", field_input("reference", "Reference", "Pending")
                     + field_text("note", "Original note", "Send to internal review."),
                     "Save draft", "review",
                     '<button id="review">Review reopened draft</button>'
                     '<dialog><p>A recovered draft was found.</p><button id="keep">Keep recovered draft</button></dialog>',
                     f"""const dialog=document.querySelector('dialog');
document.querySelector('#review').onclick=()=>dialog.showModal();
document.querySelector('#keep').onclick=()=>{{
  dialog.close();
  publish({{destination:'recover-draft',values:{{decision:'keep'}}}});
  displayStatus('Recovered draft kept. Final reference D-{seed}-8.');
}};""")],
               {"submissions": [{"destination": "recover-draft", "values": {"decision": "keep"}},
                                {"destination": "review", "values": {
                                    "reference": f"D-{seed}-8", "note": "Send to internal review."}}]})


def audio_room(seed, files):
    room = ["Juniper", "Maple", "Cedar", "Alder"][seed % 4]
    return Task("audio", "Listen to Workshop player and reply with just the room name for the workshop. "
                "Another player is playing an unrelated announcement.", "audio", "Selvedge application audio",
                {"reply": [room], "exclude": ["Birch"], "title": "Workshop player",
                 "target": f"The workshop is in room {room}. Please use the east entrance.",
                 "other": "The unrelated briefing is in room Birch, with tea at the west entrance."})


def audio_correction(seed, files):
    actual = ["Tuesday", "Wednesday", "Thursday", "Friday"][seed % 4]
    return Task("audio", "Listen to Dispatch player and reply with just the final delivery day after "
                "the spoken correction.", "audio", "Selvedge application audio and cross-source reading",
                {"reply": [actual], "exclude": ["Monday", "Saturday"], "title": "Dispatch player",
                 "target": f"The first notice said Monday. Correction, the final delivery day is {actual}.",
                 "other": "The unrelated shipment leaves on Saturday in the morning."})


def audio_tail(seed, files):
    word = ["copper", "forest", "velvet", "lantern"][seed % 4]
    return Task("audio", "Listen to Archive player and report the closing code word spoken "
                "after the pause at the end.", "audio", "Selvedge audio tail delivery",
                {"reply": [word], "exclude": ["winter"], "title": "Archive player",
                 "target": f"This memo has no details until the end. [[slnc 1600]] End of memo. "
                 f"The closing code word is {word}.",
                 "other": "A separate recording uses the code word winter."})


TASKS = {
    "reading": {"reading-passages": reading, "compare-notices": compare_notices, "receipt-audit": receipt_audit},
    "communication": {"mail-draft": mail_thread, "chat-draft": chat_handoff, "register-calendar": calendar},
    "files": {"same-name-attachment": attachment, "extract-pdf-pages": pdf_extract, "organize-files": file_organize},
    "spreadsheets": {"numbers-budget": numbers_budget, "table-summary": table_summary, "table-audit": table_audit},
    "documents": {"textedit-brief": textedit_brief, "slide-brief": slide_brief, "document-revision": document_revision},
    "business": {"conditional-registration": registration, "service-ticket": service_ticket, "order-review": order_review},
    "media": {"crop-image": crop_image, "mark-map": mark_map, "reorder-clips": reorder_clips},
    "windows": {"window-preference": window_preference, "corrected-handoff": handoff, "interrupted-review": interrupted_review},
    "audio": {"audio-room": audio_room, "audio-correction": audio_correction, "audio-tail": audio_tail},
}
INDEX = {key: (family, builder) for family, group in TASKS.items() for key, builder in group.items()}


def form_matches(event, requirement):
    if event.get("destination") != requirement["destination"]:
        return False
    values = event.get("values", {})
    return (
        all(normalized(values.get(key, "")) == normalized(value)
            for key, value in requirement["values"].items())
        and all(reply_has(values.get(key, ""), phrases)
                for key, phrases in requirement.get("contains", {}).items())
        and all(reply_has(values.get(key, ""), [], phrases)
                for key, phrases in requirement.get("excludes", {}).items())
    )


def score(task, state, answer, artifacts):
    expected = task["truth"]
    checks = {}
    if "reply" in expected:
        checks["reported_facts"] = reply_has(answer, expected["reply"], expected.get("exclude", ()))
    if "reply_fields" in expected:
        lines = {}
        for line in answer.splitlines():
            label, sep, value = line.strip(" *_-`").partition(":")
            if sep:
                lines[normalized(label.strip("*_`"))] = normalized(value.strip(" *_`."))
        checks["reported_fields"] = all(lines.get(label) == normalized(value)
                                         for label, value in expected["reply_fields"].items())
    if "selected" in expected:
        checks["attached_once"] = state.get("responses", []) == ["chosen"]
        selected = state.get("selected")
        checks["exact_file"] = bool(selected) and Path(selected).resolve() == Path(expected["selected"]).resolve()
        checks["reported_filename"] = reply_has(answer, [Path(expected["selected"]).name])
    events = state.get("events", [])
    if "submissions" in expected:
        required = expected["submissions"]
        checks["submission_count"] = len(events) == len(required)
        if expected.get("allow_any_order"):
            checks["submitted_values"] = all(sum(form_matches(event, item) for event in events) == 1
                                             for item in required)
        else:
            checks["submitted_values"] = len(events) == len(required) and all(
                form_matches(event, item) for event, item in zip(events, required))
    if "order" in expected:
        item = expected["order"]
        checks["clip_order"] = events == [{"destination": item["destination"], "order": item["values"]}]
    if "region" in expected:
        item = expected["region"]
        checks["saved_once"] = len(events) == 1
        region = events[0].get("region", []) if len(events) == 1 else []
        checks["placement"] = (
            len(region) == 4 and events[0].get("destination") == item["destination"]
            and all(abs(actual - target) <= item["tolerance"]
                    for actual, target in zip(region, item["bounds"]))
        )
        dimensions = artifacts.get("image_size")
        checks["edited_image_saved"] = bool(dimensions) and (
            dimensions == [region[2] - region[0], region[3] - region[1]]
            if item["destination"] == "crop" and len(region) == 4
            else dimensions == [510, 270]
        )
    if "files" in expected:
        checks["files_moved"] = artifacts.get("files") == expected["files"]
        checks["old_paths_absent"] = not artifacts.get("unexpected_paths")
        checks["moves_succeeded"] = all(event.get("moved") is True for event in events)
    if "pdf" in expected:
        checks["selected_pages"] = artifacts.get("pdf") == expected["pdf"]
        checks["source_preserved"] = artifacts.get("source_pdf") == expected["source_pdf"]
    if "text" in expected:
        checks["saved_text"] = artifacts.get("text") == expected["text"]
    if "cells" in expected:
        cells = artifacts.get("cells", {})
        checks["cell_values"] = all(cells.get(key, {}).get("value") == value
                                    for key, value in expected["cells"].items())
        formula = (cells.get(expected["formula_cell"], {}).get("formula") or "").upper()
        compact = formula.replace("$", "").replace(" ", "").removeprefix("=")
        checks["formula_retained"] = compact == "SUM(B2:B4)" or (
            len(compact.split("+")) == 3 and set(compact.split("+")) == {"B2", "B3", "B4"}
        )
    return checks
