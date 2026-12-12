"""A GTK 4 window whose checkbox exposes state without an AT-SPI Press action."""

import os

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("GdkWayland", "4.0")
from gi.repository import GdkWayland, Gtk


def activate(application):
    if os.getenv("SELVEDGE_WEB_APPS"):
        for name in ["Mail", "Notes"]:
            window = Gtk.ApplicationWindow(application=application, title=name)
            window.present()
            GdkWayland.WaylandToplevel.set_application_id(window.get_surface(), f"chrome-{name}-Default")
        return
    window = Gtk.ApplicationWindow(application=application, title="GTK Four")
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    name = Gtk.Entry(text="Hi")
    name.update_property([Gtk.AccessibleProperty.LABEL], ["Name"])
    box.append(name)
    box.append(Gtk.CheckButton(label="Visible"))
    submit = Gtk.Button(label="Submit")
    box.append(submit)
    response = Gtk.Label(label="Waiting")
    box.append(response)
    submit.connect("clicked", lambda *_: response.set_text("Submitted " + name.get_text()))
    window.set_child(box)
    window.present()


app = Gtk.Application(application_id="org.selvedge.Four")
app.connect("activate", activate)
app.run()
