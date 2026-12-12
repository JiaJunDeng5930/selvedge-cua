# Selvedge on Omarchy

Selvedge runs as a local MCP stdio process in your unlocked Hyprland session.
It can read a window on another workspace, fill an accessible form, and
capture that window without switching your desktop to it. New applications
launched through Selvedge go to a separate special workspace by default.
Existing windows stay where you put them.

This adapter was exercised with Omarchy 4.6.1, Hyprland 0.57.2, grim 1.5,
GTK 3 and 4, Qt Quick 6, and PipeWire 1.6. It relies on Hyprland's Lua
dispatchers, stable window IDs, lock state and toplevel capture support.
Other Wayland compositors require their own adapter.

## Build and connect

Use the [Rocq 9.2 and Rocq2Rust setup](../../README.md#build-and-run)
used by the rest of the project. On Arch, the build also uses Rust, CMake,
a C++23 compiler, pkgconf, GLib development files, and the headers from
your installed Hyprland package. Run from the repository root.

```sh
make -C platform/omarchy
```

The build produces `target/release/selvedge-cua-mcp` and
`target/selvedge-input.so`. To build only the server, use
`make -C platform/omarchy server`. The Makefile selects the Linux bindings
shipped with whisper-rs-sys. Set `WHISPER_DONT_GENERATE_BINDINGS=1` for
direct Cargo commands on machines without libclang.

Start your MCP client inside the graphical session so that it inherits
`XDG_RUNTIME_DIR`, `HYPRLAND_INSTANCE_SIGNATURE` and the session D-Bus
address. In a Codex MCP configuration, use the absolute executable path.

```toml
[mcp_servers.selvedge-cua-mcp]
command = "/absolute/path/to/selvedge-cua/target/release/selvedge-cua-mcp"
```

Alternatively, build the [local Codex marketplace](../../README.md#install-selvedge-in-the-codex-app)
using the Linux binary as the first argument.

```sh
python3 platform/codex/package-plugin.py target/release/selvedge-cua-mcp \
  target/release/selvedge-codex-marketplace
```

## Work without interrupting the foreground

Try this body in the MCP `run` tool. It reads window metadata only.

```js
const { windows, displays, directedInput } = await listWindows({});
return { displays, directedInput, windows: windows.map(w => ({
    windowId: w.windowId, title: w.title, workspace: w.workspace.name,
    background: w.background, minimized: w.minimized, underUserControl: w.underUserControl
})) };
```

Pass a returned ID in `args.windowId` to read that window and see its controls.

```js
const page = await ui.page(args.windowId);
if (page.controlsUnavailable) await observeScreen({target: {windowId: args.windowId}});
return page;
```

AT-SPI supplies the accessibility tree. Use `ui.act` for labeled controls
and check the observed result. In a Chrome web app, a field may be readable
without an advertised edit action. Inspect the available actions before
trying to fill it. A window with no accessible tree, or with
the same title as a sibling that cannot be distinguished, still supports
isolated capture. `grim -T` takes the window image. Tesseract reads it
locally with `OMARCHY_OCR_LANGS` (for example `eng+chi_sim` with both
language packs installed). Neither operation uses the clipboard.
The optional plugin asks a hidden client to repaint and waits up to 250 ms
for a surface commit. With just grim, a discarded capture lets the client
repaint. A slow or suspended app can still show an old image. Check the
result in the application before acting on it.

`desktop.launchApp` uses the installed XDG entry and `gtk-launch` from GTK 3.
For new processes it requests AT-SPI for GTK and Qt and asks Hyprland for
`special:selvedge silent`. A web app can share its browser's PID, so use
its desktop ID or the observed window ID. Apps can redirect launches to
existing processes or ignore placement requests. Launchers that use D-Bus
activation, including Ghostty, need a working session activation service. With
`--no-background-display`, the compositor chooses the workspace.

### Take control

Show or hide the workspace with the same Hyprland dispatcher that Omarchy
uses for its scratchpad.

```sh
hyprctl dispatch 'hl.dsp.workspace.toggle_special("selvedge")'
```

While the workspace is shown, the plugin releases held controls and Selvedge
pauses further edits there. Reads still work. Hiding it permits new input.
To keep an individual window in your layout, use `desktop.restoreWindow`
while the window is hidden. It can bring a window to the foreground.
For a window minimized to the Omarchy dock it reads the original workspace
from the `omarchy-minimized-from-N` tag. The special workspace belongs to
Hyprland and survives an MCP process exit.

For a keyboard shortcut, choose a free chord in your own
`~/.config/hypr/bindings.lua`. This example uses Omarchy's binding helper.

```lua
o.bind("SUPER + CTRL + Y", "Toggle Selvedge workspace", hl.dsp.workspace.toggle_special("selvedge"))
```

### Optional window-directed input

Reads, AT-SPI actions, text editing, launches and screenshots work with the
server alone. For pointer paths, scrolling and physical key events, load
the companion library into the current Hyprland session. This is a native
compositor plugin. Review and build it locally, and load it only on a
desktop where you trust processes with access to the Hyprland control socket.

```sh
hyprctl plugin load "$PWD/target/selvedge-input.so"
```

`(await listWindows({})).directedInput` is true after the plugin responds. The plugin
sends events directly to native Wayland client resources. It does not warp
the hardware cursor or dispatch global shortcuts. It rejects XWayland input,
another surface of the same client that already owns the relevant focus,
and concurrent gestures with different owners. Applications can choose
to activate themselves or ignore events. Always observe the effect.

Use `hyprctl plugin unload "$PWD/target/selvedge-input.so"` to remove it from
the running session. Rebuild with `make -C platform/omarchy input` after a
Hyprland update and load it in the matching compositor session. The plugin
checks the running compositor's build hash when loaded.

### Per-process transcription

Install PipeWire's `pw-dump` and `pw-record` utilities and make a local
whisper.cpp model available at
`${XDG_DATA_HOME:-$HOME/.local/share}/selvedge-cua/whisper-model.bin`
or set `SELVEDGE_WHISPER_MODEL` to its path. Use a multilingual model for
Chinese. Call `startListening` once the selected PID has one playback stream.
The adapter checks the PipeWire object serial and links, including streams
from pipewire-pulse. It rejects missing or ambiguous streams. It does not
record a microphone or the entire output mix.

Selvedge checks Hyprland's session lock. The macOS Locked Use bridge and
automatic login or unlock are outside this adapter. Use `help("omarchy")`
inside a script for API details and supported operations.

## Verify in isolation

The desktop test creates a temporary home, private D-Bus and AT-SPI bus,
headless Sway parent and nested Hyprland with a scaled test output. Only
this nested compositor loads the test plugin. The final lock test uses the
disposable Wayland socket. The harness needs a DRM render node, Sway,
Wayland development tools and protocols, xkbcommon, Python with PyGObject,
GTK 3 and 4, qml6, grim and English Tesseract data.

```sh
python3 tests/acceptance.py target/release/selvedge-cua-mcp
python3 tests/omarchy_acceptance.py target/release/selvedge-cua-mcp
```

Add `--model /path/to/ggml-tiny.en.bin` to the second command to exercise
both `pw-play` and `pacat` against a private null sink. This also needs
WirePlumber, pipewire-pulse, FFmpeg, and the ALSA utilities sample
`/usr/share/sounds/alsa/Front_Left.wav`.
