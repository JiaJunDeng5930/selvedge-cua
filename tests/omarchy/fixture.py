"""GTK client with its own record of input and foreground focus changes."""

import json
import os
from pathlib import Path
import sys

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk

title = sys.argv[1]
GLib.set_prgname(f"org.selvedge.{title}")
log = Path(os.environ["XDG_RUNTIME_DIR"]) / f"{title}.jsonl"


def record(kind, *args):
    with log.open("a") as out:
        print(json.dumps([kind, *args]), file=out)


def pointer(_, event):
    kinds = {
        Gdk.EventType.BUTTON_PRESS: "down",
        Gdk.EventType.BUTTON_RELEASE: "up",
        Gdk.EventType.MOTION_NOTIFY: "motion",
        Gdk.EventType.SCROLL: "scroll",
    }
    if event.type in kinds:
        record(kinds[event.type], round(event.x), round(event.y))
        if event.state & Gdk.ModifierType.SHIFT_MASK:
            record("shift", kinds[event.type])


def build():
    window = Gtk.Window(title=title)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    window.add(box)
    menu = Gtk.MenuBar()
    menu.append(Gtk.MenuItem(label="File"))
    box.add(menu)
    entry = Gtk.Entry()
    entry.get_accessible().set_name("Name")
    entry.set_text("Hello 世界🙂")
    entry.connect("changed", lambda e: record("text", e.get_text()))
    box.add(entry)
    password = Gtk.Entry(visibility=False)
    password.get_accessible().set_name("Password")
    password.set_text("secret-never-export")
    box.add(password)
    check = Gtk.CheckButton(label="Visible")
    check.connect("toggled", lambda c: record("checked", c.get_active()))
    box.add(check)
    button = Gtk.Button(label="Submit")
    box.add(button)
    box.add(Gtk.Button(label="Disabled", sensitive=False))
    label = Gtk.Label()
    label.set_markup(f'<span size="xx-large" weight="bold">{title.upper()} TEST</span>')
    box.add(label)

    def clicked(_):
        record("submitted", entry.get_text())
        label.set_text("Submitted " + entry.get_text())

    button.connect("clicked", clicked)
    level = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 10, 1)
    level.get_accessible().set_name("Level")
    level.connect("value-changed", lambda slider: record("level", slider.get_value()))
    box.add(level)
    area = Gtk.DrawingArea()
    area.set_size_request(240, 110)
    area.get_accessible().set_name("Canvas")
    area.set_events(Gdk.EventMask.ALL_EVENTS_MASK)
    area.connect("event", pointer)
    box.add(area)
    window.connect("destroy", Gtk.main_quit)
    window.connect("focus-in-event", lambda *_: record("focus", True))
    window.connect("focus-out-event", lambda *_: record("focus", False))
    window.connect("key-press-event", lambda _, e: record("key", Gdk.keyval_name(e.keyval)))
    window.connect("key-release-event", lambda _, e: record("release", Gdk.keyval_name(e.keyval)))
    window.show_all()
    entry.grab_focus()
    return window


windows = [build() for _ in range(2 if title == "Twins" else 1)]
Gtk.main()
