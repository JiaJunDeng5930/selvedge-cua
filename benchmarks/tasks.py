"""Seeded participant fixtures and independent reference data for Part I."""

from dataclasses import dataclass
from html import escape
import json
from random import Random


LEVELS = ("easy", "medium", "hard")
DIMENSIONS = {
    "observation": "Observation and localization",
    "precision": "Precise operations",
    "batch": "Batch execution",
    "realtime": "Real-time control",
    "asynchronous": "Asynchronous events",
    "workflow": "Complex workflows",
}


@dataclass(frozen=True)
class Instance:
    prompt: str
    fixture: dict
    truth: dict


WEB = """
const send = (kind,value) => webkit.messageHandlers.bench.postMessage({kind,value});
const showStatus = text => document.getElementById('status').textContent = text;
const formValues = form => Object.fromEntries(new FormData(form));
document.addEventListener('submit', e=>{
  const form=e.target;
  if(!form.dataset.event) return;
  e.preventDefault();
  const values=formValues(form);
  send(form.dataset.event,values);
  showStatus(form.dataset.event==='work' ? 'Recorded '+values.id : 'Recorded');
});
"""


def window(identifier, title, body, js="", *, hidden=False):
    html = """<!doctype html><html lang="en"><meta charset="utf-8">
<style>
body{font:16px system-ui;margin:20px;color:#172632;background:#f7f9fb}
h1{font-size:24px} label{display:block;margin:.6rem 0}
button,input,select{font:inherit} button{padding:.2rem .5rem}
td,th{padding:.35rem .6rem;text-align:left;border:1px solid #b4c3ce}
table{border-collapse:collapse} fieldset{margin:1rem 0}
article,li{margin:.35rem 0} output{display:block;margin:1rem 0;color:#216541}
canvas{display:block}
</style><main>""" + body + """<output id="status" role="status"></output></main>
<script>""" + WEB + js + "</script></html>"
    return {"id": identifier, "title": title, "html": html, "hidden": hidden}


def web(prompt, windows, truth, **control):
    return Instance(prompt, {"windows": windows, **control}, truth)


def canvas(prompt, mode, title, control, checks=None):
    return Instance(prompt, {"canvas": {"mode": mode, "title": title, **control}},
                    {"kind": mode, **(checks or {}), **control})


def table(headers, rows):
    def row(tag, values):
        return "<tr>" + "".join(f"<{tag}>{escape(str(v))}</{tag}>" for v in values) + "</tr>"
    return "<table><thead>" + row("th", headers) + "</thead><tbody>" + "".join(
        row("td", values) for values in rows
    ) + "</tbody></table>"


def input_field(field, label, value=""):
    return f'<label>{escape(label)} <input name="{field}" value="{escape(str(value), quote=True)}"></label>'


def form(kind, fields, button):
    return f'<form data-event="{kind}">{fields}<button>{button}</button></form>'


def answer(expected):
    return {"kind": "answer", "expected": expected}


def commits(values, channels=None, *, ordered=False):
    return {"kind": "commits", "expected": values, "channels": channels or sorted(values),
            "ordered": ordered}


def record_lookup(rng, level):
    size = (30, 120, 360)[level]
    rows = [(f"RX-{n:04}", f"C-{rng.randrange(100000, 999999)}",
             rng.choice(("Ready", "Queued", "Held"))) for n in range(size)]
    ref, code, state = rng.choice(rows)
    rng.shuffle(rows)
    body = f'<h1>Record catalog</h1><p>Requested ID: {ref}</p>' + table(
        ("Record ID", "Code", "Status"), rows)
    return web(f"Locate {ref} in Record catalog. Return JSON with keys code and status.",
               [window("records", "Record catalog", body)], answer({"code": code, "status": state}))


def window_census(rng, level):
    count = (2, 4, 7)[level]
    names = rng.sample(["Alder", "Cedar", "Flint", "Harbor", "Larch", "Orbit", "Pine", "Quartz",
                        "River", "Slate"], count)
    data = {f"Desk {name}": f"RC-{rng.randrange(10000, 99999)}" for name in names}
    rooms = [window(f"room-{i}", title, f"<h1>{title}</h1><p>Current receipt: {code}</p>")
             for i, (title, code) in enumerate(data.items())]
    return web("Read the current receipt in every Desk window. Return a JSON object mapping "
               "the exact window titles to receipts.", rooms, answer(data))


def visual_tile(rng, level):
    size = (4, 6, 8)[level]
    row, col = rng.randrange(size), rng.randrange(size)
    contents = [rng.randrange(3) for _ in range(size * size)]
    contents[row * size + col] = 3
    script = f"""const entries={json.dumps(contents)}, N={size}, tile=52;
const g=document.querySelector('canvas').getContext('2d');
g.font='14px system-ui';
for(let i=0;i<=N;i++){{
  if(i===N) break;
  g.fillText(String.fromCharCode(65+i),44+i*tile,17);
  g.fillText(String(i+1),6,53+i*tile);
}}
entries.forEach((kind,i)=>{{
  let x=32+i%N*tile, y=24+Math.floor(i/N)*tile;
  g.fillStyle=i%2?'#ebf1f4':'#eff4f6';g.fillRect(x,y,50,50);
  g.strokeStyle=kind===1?'#b65538':'#1b648a';g.lineWidth=3;
  g.beginPath();
  if(kind===2){{g.moveTo(x+25,y+12);g.lineTo(x+37,y+36);g.lineTo(x+13,y+36);g.closePath();}}
  else g.arc(x+25,y+25,12,0,Math.PI*2);
  g.stroke();
  if(kind===3){{g.fillStyle='#1b648a';g.fillRect(x+23,y+23,4,4);}}
}});
"""
    return web("Find the blue circle with a central dot in Visual tile search. "
               "Return JSON with row (integer) and column (letter).",
               [window("tiles", "Visual tile search",
                       f'<h1>Visual tile search</h1><canvas width="{32 + 52 * size}" '
                       f'height="{24 + 52 * size}"></canvas>', script)],
               answer({"row": row + 1, "column": chr(65 + col)}))


def waypoints(rng, count):
    return [[65 + round(i * 510 / (count - 1)), rng.randint(114, 276)] for i in range(count)]


def trace_path(rng, level):
    path = waypoints(rng, (2, 4, 6)[level])
    tolerance = (20, 14, 10)[level]
    return canvas(f"Drag from the first endpoint to the last along the blue guide in one "
                  f"continuous left-button drag. Stay within {tolerance} points of the "
                  "guide and leave no gap larger than 90 points between delivered positions.",
                  "trace", "Trace a path", {"path": path, "tolerance": tolerance, "max_gap": 90})


def modified_drag(rng, level):
    path = waypoints(rng, (3, 4, 5)[level])
    tolerance = (20, 16, 13)[level]
    shift = [(i + rng.randrange(2)) % 2 == 0 for i in range(len(path) - 1)]
    shift[0], shift[1] = True, False
    return canvas(f"Trace the displayed guide within {tolerance} points in one left-button drag. "
                  "Hold Shift in purple segments and release it in blue segments. "
                  "The first and last 20% of a segment allow a modifier transition. "
                  "Leave no gap larger than 90 points between delivered positions.",
                  "modified", "Modified drag",
                  {"path": path, "tolerance": tolerance, "max_gap": 90, "shift": shift})


def timed_keys(rng, level):
    count = (4, 6, 8)[level]
    keys = rng.sample(list("asdfjkl"), min(count, 7))
    if len(keys) != count:
        keys += [rng.choice(list("wert"))]
    gaps = [rng.choice((240, 350, 460, 570)) for _ in range(count - 1)]
    tolerance = (130, 95, 65)[level]
    return canvas("Enter the displayed key sequence in the target window, with the specified "
                  f"gap between key-downs, within ±{tolerance} ms per gap. Use Submit sequence "
                  "when finished. Clear is available to restart an attempt.",
                  "keys", "Timed key sequence", {"keys": keys, "gaps": gaps, "tolerance": tolerance})


def select_records(rng, level):
    size = (16, 48, 120)[level]
    rows = []
    expected = {}
    for n in range(size):
        ref = f"Item-{n+1:03}"
        area = rng.choice(("East", "West", "North"))
        state = rng.choice(("Open", "Closed"))
        selected = rng.choice((True, False))
        expected[ref] = "yes" if (area == "East" and state == "Open") or selected else "no"
        rows.append((ref, area, state, selected))
    rows[0] = (rows[0][0], "East", "Open", False)
    expected[rows[0][0]] = "yes"
    rng.shuffle(rows)
    body = "<h1>Record selection</h1><p>Select all East / Open records. Preserve every other selection.</p>"
    body += '<form id="records">' + "".join(
        f'<label><input type="checkbox" name="{ref}" {"checked" if selected else ""}> '
        f'{ref} · {area} · {state}</label>' for ref, area, state, selected in rows
    ) + '<button>Save selection</button></form>'
    script = """document.getElementById('records').onsubmit=e=>{
 e.preventDefault();
 send('commit',Object.fromEntries([...e.target.querySelectorAll('input')].map(x=>[x.name,x.checked?'yes':'no'])));
 showStatus('Saved selection');
};"""
    return web("In Record selection, select all East / Open records, preserving every other "
               "selection, then save.", [window("selection", "Record selection", body, script)],
               commits({"selection": expected}))


def structured_edits(rng, level):
    size = (8, 24, 60)[level]
    original = {f"R-{i+1:03}": f"A-{rng.randint(10, 99)}" for i in range(size)}
    target = rng.sample(list(original), size * 3 // 4)
    patch = {key: f"B-{rng.randint(100, 999)}" for key in target}
    return web("Apply the approved patch in Edit records and save. Preserve all unlisted rows.",
               [window("patch", "Approved patch", "<h1>Approved patch</h1>"
                       + table(("Record", "New value"), patch.items())),
                window("records", "Edit records", "<h1>Edit records</h1>" + form(
                    "commit", "".join(input_field(k, k, v) for k, v in original.items()), "Save records"))],
               commits({"records": original | patch}))


def order_cards(rng, level):
    size = (6, 12, 20)[level]
    order = [f"K-{i+1:02}" for i in range(size)]
    cards = order[:]
    rng.shuffle(cards)
    if cards == order:
        cards.reverse()
    items = "".join(f'<li data-card="{c}">{c} <button aria-label="Move {c} up">↑</button> '
                    f'<button aria-label="Move {c} down">↓</button></li>' for c in cards)
    script = """const list=document.getElementById('cards');
for(const row of list.children){
  const [up,down]=row.querySelectorAll('button');
  up.onclick=()=>{if(row.previousElementSibling) list.insertBefore(row,row.previousElementSibling);};
  down.onclick=()=>{if(row.nextElementSibling) list.insertBefore(row.nextElementSibling,row);};
}
document.getElementById('save').onclick=()=>{
 send('commit',[...list.children].map(x=>x.dataset.card)); showStatus('Saved order');
};"""
    return web("Sort all cards into ascending ID order and save the result.",
               [window("cards", "Card order", f'<h1>Card order</h1><ol id="cards">{items}</ol>'
                       '<button id="save">Save order</button>', script)],
               commits({"cards": order}))


def motion(rng, mode, title, prompt, **control):
    return canvas(prompt, mode, title, {"duration_ms": 15000, "phase": rng.random() * 6.28, **control})


def pointer_track(rng, level):
    changes = []
    alternatives = ((), (0.8, 1.15, 1.4), (-1.2, -0.9, 1.15, 1.4))[level]
    speed = 1.0
    for i in range((0, 4, 8)[level]):
        speed = rng.choice([value for value in alternatives if value != speed])
        changes.append({"at_ms": 1600 + i * (2850 if level == 1 else 1550) + rng.randint(0, 650),
                        "multiplier": speed})
    return motion(rng, "tracking", "Pointer tracking",
                  "Follow the center of the moving target with the window-local pointer for the "
                  "15-second run. The readout shows its current canvas coordinates. "
                  "No button need be held.",
                  frequency=(0.25, 0.40, 0.60)[level], radius=(44, 32, 22)[level], motion_changes=changes)


def keyboard_steer(rng, level):
    return motion(rng, "steering", "Keyboard steering",
                  "Use the left and right arrows to keep the controlled marker inside the moving lane "
                  "throughout the 15-second run. Hold and release arrows to steer.",
                  amplitude=(58, 88, 118)[level], radius=(48, 34, 24)[level])


def interception(rng, level):
    count = (5, 8, 12)[level]
    lanes = [rng.randint(108, 270) for _ in range(count)]
    return motion(rng, "interception", "Moving interception",
                  "Click each moving target while the pointer is inside it. The first click in each passage "
                  "is the attempt for that target. "
                  "The run lasts 15 seconds.",
                  passages=count, radius=(42, 32, 25)[level], lanes=lanes, left_first=rng.choice((True, False)))


def asynchronous(rng, level, mode):
    if mode == "dispatch":
        count, panels = (3, 6, 9)[level], 1
    else:
        count = (4, 7, 10)[level]
        panels = (2, 3, 4)[level] if mode == "windows" else 1
    deadline = (4000, 3000, 2000)[level]
    revision_deadline = (3500, 1400, 700)[level]
    duration = 25000
    minimum = (3, 5, 7)[level]
    schedule = []
    visible = {}
    work_schedule = []
    actions = ("Accept", "Defer", "Escalate")
    spacing = (1450, 740, 320)[level]
    for wave, onset in enumerate((650, 7600, 14700), start=1):
        start = onset + rng.randint(0, 1050)
        records = minimum // 3 + (wave <= minimum % 3) + 1
        for _ in range(records):
            ref = f"WK-{len(work_schedule)+1:02}"
            code = str(rng.randint(100, 999))
            work_schedule.append({"id": ref, "value": code, "wave": wave, "channel": "main", "at_ms": start})
        alerts = count // 3 + (wave <= count % 3)
        for offset in range(alerts):
            i = len(visible)
            ref = f"AL-{i+1:02}"
            channel = f"alerts-{i % panels + 1}"
            release = start + 350 + offset * spacing + rng.randint(0, 180)
            action = rng.choice(actions)
            item = {"id": ref, "revision": "1", "action": action, "channel": channel,
                    "at_ms": release, "deadline_ms": deadline}
            schedule.append(item)
            if mode == "revised" and i % 2 == 0:
                item = item | {"revision": "2", "action": rng.choice([a for a in actions if a != action]),
                               "at_ms": release + rng.randint(550, 1150), "deadline_ms": revision_deadline}
                schedule.append(item)
            visible[ref] = item
    phase_controls = ('<section aria-label="Attempt controls">'
                      '<button id="practice">Start practice</button> '
                      '<button id="official">Begin</button> '
                      '<span id="phase" role="status">Practice or start the official attempt.</span></section>')
    work_template = ('<template id="work-item"><fieldset><legend></legend>'
                     + form("work", '<input name="id" type="hidden"><label><span></span> '
                            '<input name="value"></label>', "Save") + '</fieldset></template>')
    work_js = """const queue=document.getElementById('queue');
const template=document.getElementById('work-item');
const practice=document.getElementById('practice'), official=document.getElementById('official');
let primaryAction='begin';
practice.onclick=()=>send('trial-control','practice');
official.onclick=()=>send('trial-control',primaryAction);
window.setTrialPhase=phase=>{
  practice.textContent=phase.practiceLabel;
  practice.disabled=!phase.practiceEnabled;
  official.textContent=phase.officialLabel;
  official.disabled=!phase.officialEnabled;
  primaryAction=phase.submits?'submit':'begin';
  document.getElementById('phase').textContent=phase.message;
};
let wave=0;
window.resetStimuli=()=>{
  queue.replaceChildren();
  wave=0;
  document.getElementById('wave').textContent='Waiting for work';
  showStatus('');
};
window.publishStimulus=data=>{
  if(data.wave!==wave){
    queue.replaceChildren();
    wave=data.wave;
    document.getElementById('wave').textContent='Wave '+wave+' of 3';
  }
  const row=template.content.cloneNode(true);
  row.querySelector('legend').textContent=data.id+' · code '+data.value;
  row.querySelector('input[name=id]').value=data.id;
  row.querySelector('label span').textContent='Code for '+data.id;
  row.querySelector('button').textContent='Save '+data.id;
  queue.appendChild(row);
  send('work-stimulus',{id:data.id,value:data.value});
};"""
    primary = window("main", "Dispatch work", '<h1>Dispatch work</h1>' + phase_controls +
                     '<p id="wave">Waiting for work</p><div id="queue"></div>'
                     + work_template, work_js)
    alert_js = """const cards = document.getElementById('alerts');
window.resetStimuli=()=>cards.replaceChildren();
window.publishStimulus = data=>{
  const old=[...cards.children].find(x=>x.dataset.alert===data.id);
  if(old) old.remove();
  const row=document.createElement('article');
  row.dataset.alert=data.id;
  const heading=document.createElement('p');
  heading.textContent=data.id+' · revision '+data.revision+' · '+data.action;
  row.appendChild(heading);
  for(const action of ['Accept','Defer','Escalate']){
    const button=document.createElement('button');
    button.textContent=action;
    button.setAttribute('aria-label',action+' '+data.id+' revision '+data.revision);
    button.onclick=()=>{
      send('ack',{id:data.id,revision:data.revision,action}); row.remove();
    };
    row.appendChild(button);
  }
  cards.appendChild(row);
  send('stimulus',{id:data.id,revision:data.revision,action:data.action});
};"""
    alerts = [window(f"alerts-{i+1}", f"Alerts {i+1}", f"<h1>Alerts {i+1}</h1>"
                     '<div id="alerts"></div>', alert_js) for i in range(panels)]
    revision_rule = (f" If a request is revised, respond within {revision_deadline / 1000:g} seconds "
                     "of the revision. Only the final revision counts." if mode == "revised" else "")
    prompt = (f"For 25 seconds, submit at least {minimum} distinct correct primary records in Dispatch work, "
              "including one from each of the three waves while that wave is open. "
              f"Respond to alerts in their owning windows within {deadline / 1000:g} seconds."
              + revision_rule)
    return web(prompt, [primary, *alerts],
               {"kind": "asynchronous", "expected": visible, "schedule": schedule,
                "work_schedule": work_schedule,
                "minimum_work": minimum, "duration_ms": duration},
               schedule=sorted([*schedule, *work_schedule], key=lambda item: item["at_ms"]), duration_ms=duration)


def dispatch_alerts(rng, level):
    return asynchronous(rng, level, "dispatch")


def window_alerts(rng, level):
    return asynchronous(rng, level, "windows")


def revised_alerts(rng, level):
    return asynchronous(rng, level, "revised")


def approval_chain(rng, level):
    count = (2, 3, 4)[level]
    names = ("Intake", "Review", "Approval", "Dispatch")[:count]
    keys = [f"TR-{rng.randrange(10000, 99999)}" for _ in names]
    windows = []
    expected = {}
    sequence = []
    for i, title in enumerate(names):
        ident = f"stage-{i+1}"
        answer_value = {"code": keys[i]}
        expected[ident] = answer_value
        sequence.append(ident)
        label = "Request reference" if i == 0 else "Previous stage handoff"
        content = f"<h1>{title}</h1><p>{label}: {keys[i]}</p>"
        if i + 1 < count:
            content += f"<p>Saving this record opens {names[i+1]} with its handoff reference.</p>"
        windows.append(window(ident, title, content + form("commit",
                              input_field("code", label), "Save stage"), hidden=i > 0))
    return web(f"Complete the staged handoff from {names[0]} through {names[-1]}. "
               "In each new window use the reference actually displayed there and save the record.",
               windows, commits(expected, sequence, ordered=True), stages=sequence)


def reconcile_delivery(rng, level):
    count = (4, 9, 16)[level]
    base = {f"DL-{i+1:02}": rng.randint(10, 55) for i in range(count)}
    edits = {key: value + rng.randint(6, 12) for key, value in rng.sample(list(base.items()), count // 2)}
    history = [*edits.items(), ("DL-ARCHIVE", 900)]
    expected = {key: str(value) for key, value in (base | edits).items()}
    return web("Fill and save the reconciliation for every original delivery. Apply published "
               "corrections when they refer to an original record. Exclude archive rows.",
               [window("initial", "Original deliveries", "<h1>Original deliveries</h1>"
                       + table(("Reference", "Quantity"), base.items())),
                window("updates", "Published corrections", "<h1>Published corrections</h1>"
                       + table(("Reference", "Corrected quantity"), history)),
                window("reconciled", "Reconciliation", "<h1>Reconciliation</h1>" + form(
                    "commit", "".join(input_field(key, key) for key in base), "Save reconciliation"))],
               commits({"reconciled": expected}))


def route_requests(rng, level):
    count = (3, 7, 12)[level]
    destinations = ("Support", "Finance", "Logistics", "Archive")[:level+2]
    labels = rng.sample(["Copper", "Indigo", "Olive", "Teal"], len(destinations))
    rule = dict(zip(labels, destinations))
    requests = [(f"RQ-{i+1:02}", labels[i % len(labels)]) for i in range(count)]
    rng.shuffle(requests)
    expected = {}
    windows = [
        window("intake", "New requests", "<h1>New requests</h1>" + table(("ID", "Tag"), requests)),
        window("rules", "Routing rule", "<h1>Routing rule</h1>" + table(("Tag", "Destination"), rule.items())),
    ]
    for i, target in enumerate(destinations):
        ident = f"route-{i+1}"
        expected[ident] = {ref: "yes" if rule[tag] == target else "no" for ref, tag in requests}
        controls = "".join(f'<label><input type="checkbox" name="{ref}"> {ref}</label>'
                           for ref, _ in requests)
        script = """document.querySelector('form').onsubmit=e=>{
 e.preventDefault();
 send('commit',Object.fromEntries([...e.target.querySelectorAll('input')].map(x=>[x.name,x.checked?'yes':'no'])));
 showStatus('Saved routes');
};"""
        windows.append(window(ident, target, f"<h1>{target}</h1><form>{controls}"
                                               "<button>Save routes</button></form>", script)
                       | {"process": ident})
    return web("Use the routing rule to place each new request in its exact destination. "
               "Save each destination once it contains its complete request set.",
               windows, commits(expected))


CATALOG = {
    "observation": {
        "record-lookup": record_lookup, "window-census": window_census, "visual-tile": visual_tile,
    },
    "precision": {
        "trace-path": trace_path, "modified-drag": modified_drag, "timed-keys": timed_keys,
    },
    "batch": {
        "select-records": select_records, "structured-edits": structured_edits, "order-cards": order_cards,
    },
    "realtime": {
        "pointer-track": pointer_track, "keyboard-steer": keyboard_steer, "interception": interception,
    },
    "asynchronous": {
        "dispatch-alerts": dispatch_alerts, "window-alerts": window_alerts, "revised-alerts": revised_alerts,
    },
    "workflow": {
        "approval-chain": approval_chain, "reconcile-delivery": reconcile_delivery, "route-requests": route_requests,
    },
}
INDEX = {question: (dimension, build) for dimension, group in CATALOG.items()
         for question, build in group.items()}


def generate(question, difficulty, seed):
    dimension, build = INDEX[question]
    level = LEVELS.index(difficulty)
    official = build(Random(seed), level)
    if dimension not in ("realtime", "asynchronous"):
        return official
    practice = build(Random(f"practice:{seed}"), level)
    parameters = {key: practice.fixture[key] for key in ("canvas", "schedule") if key in practice.fixture}
    return Instance(official.prompt, official.fixture | {"practice": parameters}, official.truth)
