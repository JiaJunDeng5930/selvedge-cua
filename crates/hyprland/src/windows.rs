use crate::ipc;
use selvedge_rules::background_display::{self, Access};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq)]
pub(crate) struct Workspace {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub id: Option<i64>,
    pub address: String,
    pub name: String,
}

#[derive(Clone, Debug, Deserialize, PartialEq)]
#[serde(try_from = "String")]
struct StableId {
    raw: String,
    value: u32,
}
impl TryFrom<String> for StableId {
    type Error = &'static str;

    fn try_from(raw: String) -> Result<Self, Self::Error> {
        let value = u32::from_str_radix(&raw, 16)
            .ok()
            .filter(|n| *n > 0 && raw.bytes().all(|b| b.is_ascii_hexdigit()))
            .ok_or("Expected a nonzero hexadecimal Hyprland stableId")?;
        Ok(Self { raw, value })
    }
}

#[derive(Clone, Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Window {
    stable_id: StableId,
    pub(crate) address: String,
    pub(crate) mapped: bool,
    pub(crate) hidden: bool,
    pub(crate) visible: bool,
    pinned: bool,
    pub(crate) accepts_input: bool,
    pub(crate) at: [i32; 2],
    pub(crate) size: [i32; 2],
    pub(crate) pid: i32,
    pub(crate) title: String,
    pub(crate) class: String,
    pub(crate) initial_class: String,
    pub(crate) monitor: i32,
    pub(crate) workspace: Workspace,
    pub(crate) xwayland: bool,
    pub(crate) tags: Vec<String>,
    #[serde(rename = "focusHistoryID")]
    pub(crate) focus: i32,
}

impl Window {
    pub fn id(&self) -> u32 {
        self.stable_id.value
    }
    pub fn capture_id(&self) -> &str {
        &self.stable_id.raw
    }
    pub fn bounds(&self) -> [i32; 4] {
        [self.at[0], self.at[1], self.size[0], self.size[1]]
    }
    /// Returns false if this session has no repaint helper. A client can
    /// skip a frame, so always bound the wait for wl_surface.commit.
    pub fn request_repaint(&self) -> Result<bool, String> {
        use std::time::{Duration, Instant};
        let query = |action: &str| {
            ipc::request(&format!(
                "/selvedge-input {action} {} {}",
                self.id(),
                self.pid
            ))
        };
        let deadline = Instant::now() + Duration::from_millis(250);
        let mut status = query("repaint")?;
        while status == "pending" && Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(8));
            status = query("check")?;
        }
        match status.as_str() {
            "ready" | "pending" => Ok(true),
            "locked" | "unavailable" => Err("The window is no longer available for repaint".into()),
            _ => Ok(false),
        }
    }
    pub fn same_frame(&self, other: &Self) -> bool {
        self.stable_id == other.stable_id
            && self.address == other.address
            && self.pid == other.pid
            && self.bounds() == other.bounds()
            && self.monitor == other.monitor
            && self.workspace == other.workspace
    }
    pub(crate) fn minimized(&self) -> bool {
        self.workspace.name == "special:minimized"
    }
    pub(crate) fn isolated(&self) -> bool {
        self.workspace.name == "special:selvedge"
    }
    pub(crate) fn under_user_control(&self) -> bool {
        background_display::access(self.isolated(), self.visible, false) == Access::YieldToUser
    }
    pub(crate) fn check_edit(&self) -> Result<(), String> {
        let current = window(self.id())?;
        if self.pid != current.pid
            || self.address != current.address
            || self.isolated() != current.isolated()
        {
            return Err("The target window changed before the edit".into());
        }
        if current.under_user_control() {
            return Err("The Selvedge workspace is under user control".into());
        }
        Ok(())
    }
    pub fn on_screen(&self) -> bool {
        self.available() && self.visible
    }
    pub fn available(&self) -> bool {
        self.mapped && !self.hidden && !self.minimized() && self.size.iter().all(|n| *n > 0)
    }
    pub(crate) fn describe(&self) -> Value {
        json!({"windowId":self.id(),"pid":self.pid,"title":self.title,"bounds":self.bounds(),
            "onScreen":self.on_screen(), "class":self.class,
            "workspace":self.workspace,"displayId":self.monitor,"minimized":self.minimized(),
            "xwayland":self.xwayland,"focused":self.focus==0,
            "underUserControl":self.under_user_control(),
            "background":self.available() && !self.visible})
    }

    // Never interpolate a caller's string into Lua. Verify the stable ID and
    // owner inside the same compositor callback as the action.
    pub(crate) fn dispatch(&self, body: &str) -> Result<(), String> {
        let address = self
            .address
            .strip_prefix("0x")
            .and_then(|s| u64::from_str_radix(s, 16).ok())
            .ok_or("Invalid Hyprland address")?;
        ipc::eval(&format!(
            r#"local w = hl.get_window("address:0x{address:x}"); if not w or w.pid ~= {} or w.stable_id ~= "{}" then error("window changed") end; {body}"#,
            self.pid, self.stable_id.raw
        ))
    }
}

pub(crate) fn clients() -> Result<Vec<Window>, String> {
    ipc::ensure_unlocked()?;
    let mut clients: Vec<Window> = ipc::get("clients")?;
    clients.retain(|w| w.mapped && w.pid > 0);
    let mut ids = std::collections::HashSet::new();
    // `visible` alone remains true for clients on inactive workspaces.
    let outputs = monitors()?;
    for w in &mut clients {
        w.visible &= outputs.iter().any(|m| {
            m.id as i32 == w.monitor
                && (w.pinned
                    || m.active.address == w.workspace.address
                    || m.special.address == w.workspace.address)
        });
        if !ids.insert(w.id()) {
            return Err("Invalid or duplicate Hyprland stableId".into());
        }
    }
    Ok(clients)
}

pub fn window(id: u32) -> Result<Window, String> {
    clients()?
        .into_iter()
        .find(|w| w.id() == id && w.available())
        .ok_or_else(|| format!("Hyprland window {id} is unavailable"))
}

#[derive(Deserialize)]
struct WorkspaceRef {
    address: String,
}
#[derive(Deserialize)]
struct Monitor {
    #[serde(rename = "activeWorkspace")]
    active: WorkspaceRef,
    #[serde(rename = "specialWorkspace")]
    special: WorkspaceRef,
    id: u32,
    name: String,
    focused: bool,
    width: u32,
    height: u32,
    x: i32,
    y: i32,
    scale: f64,
    transform: u8,
}
impl Monitor {
    fn bounds(&self) -> [f64; 4] {
        let (w, h) = if self.transform % 2 == 1 {
            (self.height, self.width)
        } else {
            (self.width, self.height)
        };
        [
            self.x.into(),
            self.y.into(),
            (f64::from(w) / self.scale).round(),
            (f64::from(h) / self.scale).round(),
        ]
    }
}
fn monitors() -> Result<Vec<Monitor>, String> {
    let mut outputs: Vec<Monitor> = ipc::get("monitors")?;
    outputs.retain(|m| m.width > 0 && m.height > 0 && m.scale > 0.);
    Ok(outputs)
}
pub fn monitor(id: Option<u32>) -> Result<(String, [f64; 4]), String> {
    ipc::ensure_unlocked()?;
    monitors()?
        .into_iter()
        .find(|m| id.map_or(m.focused, |id| m.id == id))
        .map(|m| (m.name.clone(), m.bounds()))
        .ok_or_else(|| "No matching Hyprland monitor".into())
}

pub(crate) fn displays() -> Result<Vec<Value>, String> {
    Ok(monitors()?.iter().map(|m|json!({"displayId":m.id,"name":m.name,"bounds":m.bounds(),"scale":m.scale,"focused":m.focused})).collect())
}
