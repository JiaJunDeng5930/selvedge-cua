//! No global virtual input device. The compositor validates the final
//! destination on its own event loop before delivering each pointer event.
use crate::{Window, ipc, windows};

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct InputProcess {
    pid: i32,
    start: u64,
}
impl InputProcess {
    pub fn pid(self) -> i32 {
        self.pid
    }
    pub fn is_live(self) -> bool {
        input_process(self.pid) == Ok(self)
    }
}
pub fn input_process(pid: i32) -> Result<InputProcess, String> {
    if pid <= 0 {
        return Err("Input requires a positive PID".into());
    }
    let stat = std::fs::read(format!("/proc/{pid}/stat"))
        .map_err(|_| format!("No live process with PID {pid}"))?;
    // comm (field 2) can contain spaces and ')' and need not be UTF-8.
    let start = stat
        .rsplitn(2, |b| *b == b')')
        .next()
        .and_then(|s| std::str::from_utf8(s).ok())
        .and_then(|s| s.split_ascii_whitespace().nth(19))
        .and_then(|s| s.parse().ok())
        .ok_or("Missing process start time")?;
    Ok(InputProcess { pid, start })
}

#[derive(Debug)]
pub enum InputWindowError {
    Unavailable(u32),
    OwnerChanged(u32),
    GeometryChanged(u32),
    Session(String),
}
impl InputWindowError {
    pub fn code(&self) -> &'static str {
        match self {
            Self::Unavailable(_) | Self::Session(_) => "windowUnavailable",
            Self::OwnerChanged(_) => "windowOwnerChanged",
            Self::GeometryChanged(_) => "windowGeometryChanged",
        }
    }
}
impl std::fmt::Display for InputWindowError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Unavailable(id) => write!(f, "Window {id} is unavailable for input"),
            Self::OwnerChanged(id) => write!(f, "Window {id} changed owner"),
            Self::GeometryChanged(id) => write!(f, "Window {id} moved or resized"),
            Self::Session(message) => f.write_str(message),
        }
    }
}

#[derive(Clone, Copy, Debug)]
pub struct InputWindow {
    id: u32,
    process: InputProcess,
    bounds: [i32; 4],
    isolated: bool,
}
impl InputWindow {
    pub fn process(self) -> InputProcess {
        self.process
    }
    pub fn id(self) -> u32 {
        self.id
    }
    pub fn pid(self) -> i32 {
        self.process.pid
    }
    pub fn bounds(self) -> (f64, f64, f64, f64) {
        self.bounds.map(f64::from).into()
    }
    pub fn revalidate(self) -> Result<(), InputWindowError> {
        let current = input_window(self.id)?;
        if self.isolated != current.isolated {
            return Err(InputWindowError::Unavailable(self.id));
        }
        if current.process != self.process {
            return Err(InputWindowError::OwnerChanged(self.id));
        }
        if current.bounds != self.bounds {
            return Err(InputWindowError::GeometryChanged(self.id));
        }
        Ok(())
    }
}
pub fn input_window(id: u32) -> Result<InputWindow, InputWindowError> {
    let w = windows::clients()
        .map_err(InputWindowError::Session)?
        .into_iter()
        .find(|w| w.id() == id && w.available() && w.accepts_input)
        .ok_or(InputWindowError::Unavailable(id))?;
    if w.under_user_control() {
        return Err(InputWindowError::Session(
            "The Selvedge workspace is under user control".into(),
        ));
    }
    Ok(InputWindow {
        id,
        isolated: w.isolated(),
        process: input_process(w.pid).map_err(|_| InputWindowError::Unavailable(id))?,
        bounds: w.bounds(),
    })
}

#[derive(Debug, Clone, Copy)]
pub struct Point {
    pub x: f64,
    pub y: f64,
}

/// The plugin also releases controls independently on lock, compositor
/// takeover and window close. A later run must not resume a stale chord.
pub fn gesture_held() -> Result<Option<bool>, String> {
    match ipc::request("/selvedge-input status")?.as_str() {
        "held" => Ok(Some(true)),
        "idle" => Ok(Some(false)),
        _ => Ok(None),
    }
}

pub type WindowRoute = InputWindow;
fn dispatch(w: WindowRoute, p: Point, kind: &str, a: i32, b: i32) -> Result<(), String> {
    let [x, y, width, height] = w.bounds;
    let reply = ipc::request(&format!(
        "/selvedge-input {} {} {x} {y} {width} {height} {kind} {} {} {a} {b}",
        w.id,
        w.pid(),
        p.x - x as f64,
        p.y - y as f64
    ))?;
    match reply.as_str() {
        "ok" => Ok(()),
        "unknown request" | "unknown request." => {
            Err("Directed input requires the Selvedge Hyprland plugin. See help('omarchy')".into())
        }
        _ => Err(format!("Hyprland input dispatch: {reply}")),
    }
}

pub fn move_pointer_in_window(
    w: WindowRoute,
    p: Point,
    button: Option<u8>,
    _: i64,
    _: &[&str],
) -> Result<(), String> {
    dispatch(w, p, if button.is_some() { "drag" } else { "move" }, 0, 0)
}
pub fn mouse_button_in_window(
    w: WindowRoute,
    p: Point,
    button: u8,
    down: bool,
    _: i64,
    _: &[&str],
) -> Result<(), String> {
    dispatch(w, p, if down { "down" } else { "up" }, button.into(), 0)
}
pub fn scroll_in_window(
    w: WindowRoute,
    p: Point,
    dx: i32,
    dy: i32,
    _: &[&str],
) -> Result<(), String> {
    dispatch(w, p, "scroll", dx, dy)
}

pub fn keyboard_window(pid: i32) -> Result<u32, String> {
    let candidates: Vec<_> = windows::clients()?
        .into_iter()
        .filter(|w| w.pid == pid && w.available() && w.accepts_input)
        .collect();
    match candidates.as_slice() {
        [w] => Ok(w.id()),
        [] => Err(format!("No available Hyprland window with PID {pid}")),
        _ => candidates
            .iter()
            .find(|w| w.focus == 0)
            .map(Window::id)
            .ok_or_else(|| {
                "Multiple background windows for this PID. Supply keyboard windowId".into()
            }),
    }
}

pub fn keyboard(window: WindowRoute, key: &str, down: bool, _: &[&str]) -> Result<(), String> {
    let [x, y, ..] = window.bounds;
    dispatch(
        window,
        Point {
            x: x.into(),
            y: y.into(),
        },
        if down { "key-down" } else { "key-up" },
        key_code(key)?.into(),
        0,
    )
}

// Physical Linux evdev positions from linux/input-event-codes.h.
const KEYS: &[(&str, u16)] = &[
    ("Escape", 1),
    ("KeyA", 30),
    ("KeyB", 48),
    ("KeyC", 46),
    ("KeyD", 32),
    ("KeyE", 18),
    ("KeyF", 33),
    ("KeyG", 34),
    ("KeyH", 35),
    ("KeyI", 23),
    ("KeyJ", 36),
    ("KeyK", 37),
    ("KeyL", 38),
    ("KeyM", 50),
    ("KeyN", 49),
    ("KeyO", 24),
    ("KeyP", 25),
    ("KeyQ", 16),
    ("KeyR", 19),
    ("KeyS", 31),
    ("KeyT", 20),
    ("KeyU", 22),
    ("KeyV", 47),
    ("KeyW", 17),
    ("KeyX", 45),
    ("KeyY", 21),
    ("KeyZ", 44),
    ("Digit0", 11),
    ("Digit1", 2),
    ("Digit2", 3),
    ("Digit3", 4),
    ("Digit4", 5),
    ("Digit5", 6),
    ("Digit6", 7),
    ("Digit7", 8),
    ("Digit8", 9),
    ("Digit9", 10),
    ("Backquote", 41),
    ("Backslash", 43),
    ("BracketLeft", 26),
    ("BracketRight", 27),
    ("Comma", 51),
    ("Equal", 13),
    ("Minus", 12),
    ("Period", 52),
    ("Quote", 40),
    ("Semicolon", 39),
    ("Slash", 53),
    ("Enter", 28),
    ("Tab", 15),
    ("Space", 57),
    ("Backspace", 14),
    ("Insert", 110),
    ("Home", 102),
    ("PageUp", 104),
    ("Delete", 111),
    ("End", 107),
    ("PageDown", 109),
    ("ArrowLeft", 105),
    ("ArrowRight", 106),
    ("ArrowDown", 108),
    ("ArrowUp", 103),
    ("F1", 59),
    ("F2", 60),
    ("F3", 61),
    ("F4", 62),
    ("F5", 63),
    ("F6", 64),
    ("F7", 65),
    ("F8", 66),
    ("F9", 67),
    ("F10", 68),
    ("F11", 87),
    ("F12", 88),
    ("F13", 183),
    ("F14", 184),
    ("F15", 185),
    ("F16", 186),
    ("F17", 187),
    ("F18", 188),
    ("F19", 189),
    ("F20", 190),
    ("NumLock", 69),
    ("Numpad0", 82),
    ("Numpad1", 79),
    ("Numpad2", 80),
    ("Numpad3", 81),
    ("Numpad4", 75),
    ("Numpad5", 76),
    ("Numpad6", 77),
    ("Numpad7", 71),
    ("Numpad8", 72),
    ("Numpad9", 73),
    ("NumpadAdd", 78),
    ("NumpadDecimal", 83),
    ("NumpadDivide", 98),
    ("NumpadEnter", 96),
    ("NumpadEqual", 117),
    ("NumpadMultiply", 55),
    ("NumpadSubtract", 74),
    ("NumpadComma", 121),
    ("IntlBackslash", 86),
    ("IntlYen", 124),
    ("IntlRo", 89),
    ("Lang1", 122),
    ("Lang2", 123),
    ("ControlLeft", 29),
    ("ShiftLeft", 42),
    ("ShiftRight", 54),
    ("MetaLeft", 125),
    ("MetaRight", 126),
    ("AltLeft", 56),
    ("AltRight", 100),
    ("ControlRight", 97),
    ("CapsLock", 58),
];
pub fn key_code(name: &str) -> Result<u16, String> {
    KEYS.iter()
        .find(|(k, _)| *k == name)
        .map(|(_, n)| *n)
        .ok_or_else(|| format!("Unsupported Linux physical key {name:?}"))
}
pub fn key_name(code: u16) -> Option<&'static str> {
    KEYS.iter().find(|(_, n)| *n == code).map(|(k, _)| *k)
}
