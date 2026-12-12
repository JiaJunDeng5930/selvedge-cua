mod bus;
mod edit;
mod tree;

pub use crate::input::{InputProcess, InputWindow, InputWindowError, input_process, input_window};
use crate::{Window, apps, ipc, windows};
pub use edit::{insert_text, perform_ui_action_cancellable, select_text};
use selvedge_rules::accessibility;
use serde::Deserialize;
use serde_json::{Value, json};
pub use tree::{read_element, read_menu_bar, read_ui};

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct List {
    pid: Option<i32>,
    bundle_id: Option<String>,
}

pub fn list_windows(options: &Value) -> Result<Value, String> {
    let list: List = serde_json::from_value(options.clone()).map_err(|e| e.to_string())?;
    let windows = windows::clients()?;
    let all = list.pid.is_none() && list.bundle_id.is_none();
    let selected: Vec<_> = match (list.pid, list.bundle_id) {
        (None, None) => windows.iter().collect(),
        (Some(pid), None) if pid > 0 => windows.iter().filter(|w| w.pid == pid).collect(),
        (None, Some(id)) if !id.is_empty() => {
            let ids = apps::window_ids(&windows, &id);
            windows.iter().filter(|w| ids.contains(&w.id())).collect()
        }
        _ => return Err("listWindows accepts a positive pid or a nonempty bundleId".into()),
    };
    let windows: Vec<_> = selected.into_iter().map(Window::describe).collect();
    let mut result = json!({ "windows": windows });
    if all {
        result["displays"] = json!(windows::displays()?);
        result["directedInput"] = json!(crate::input::gesture_held()?.is_some());
    }
    Ok(result)
}

pub enum WindowRestoreAttempt {
    Done(WindowRestoreObservation),
    Requested(WindowRestoration),
}
pub enum WindowRestoreObservation {
    Ready(Value),
    Unavailable(Value),
    Pending(Value),
}

impl WindowRestoreObservation {
    pub fn into_result(self) -> Value {
        let (status, mut value) = match self {
            Self::Ready(v) => ("ready", v),
            Self::Unavailable(v) => ("unavailable", v),
            Self::Pending(v) => ("timedOut", v),
        };
        value["status"] = json!(status);
        value
    }
}
#[derive(Clone, Copy)]
pub struct WindowRestoration {
    id: u32,
    owner: InputProcess,
}

fn unavailable(id: u32) -> WindowRestoreObservation {
    WindowRestoreObservation::Unavailable(
        json!({"windowId":id,"windowInput":{"status":"unavailable","windowId":id}}),
    )
}

impl WindowRestoration {
    pub fn observe(
        self,
        cancelled: impl FnOnce() -> bool,
    ) -> Result<WindowRestoreObservation, String> {
        if cancelled() {
            return Err("Window restoration was cancelled".into());
        }
        let Some(w) = windows::clients()?
            .into_iter()
            .find(|w| w.id() == self.id && w.pid == self.owner.pid() && self.owner.is_live())
        else {
            return Ok(unavailable(self.id));
        };
        Ok(if w.on_screen() {
            WindowRestoreObservation::Ready(
                json!({"windowId":self.id,"windowInput":{"status":"ready","windowId":self.id}}),
            )
        } else {
            WindowRestoreObservation::Pending(
                json!({"windowId":self.id,"windowInput":{"status":"unavailable","windowId":self.id}}),
            )
        })
    }
}

pub fn request_window_restore(
    id: u32,
    cancelled: impl Fn() -> bool,
) -> Result<WindowRestoreAttempt, String> {
    let Some(w) = windows::clients()?.into_iter().find(|w| w.id() == id) else {
        return Ok(WindowRestoreAttempt::Done(unavailable(id)));
    };
    let restore = WindowRestoration {
        id,
        owner: input_process(w.pid)?,
    };
    if !accessibility::request_window_restore(restore.owner.is_live(), w.on_screen()) {
        return restore.observe(cancelled).map(WindowRestoreAttempt::Done);
    }
    if cancelled() {
        return Err("Window restoration was cancelled before dispatch".into());
    }
    if w.minimized() {
        // Omarchy's dock stores the original numeric workspace in this tag.
        let workspace = w
            .tags
            .iter()
            .find_map(|t| {
                t.strip_prefix("omarchy-minimized-from-")?
                    .parse::<u32>()
                    .ok()
            })
            .filter(|n| *n > 0);
        let destination = workspace.map_or_else(
            || "hl.get_active_workspace().addressable_name".to_owned(),
            |n| format!(r#""{n}""#),
        );
        w.dispatch(&format!(r#"if w.workspace.name ~= "special:minimized" then error("workspace changed") end; hl.dispatch(hl.dsp.window.move({{window=w, workspace={destination}, follow=true}}))"#))?;
    } else if w.isolated() {
        w.dispatch(r#"if w.workspace.name ~= "special:selvedge" then error("workspace changed") end; hl.dispatch(hl.dsp.window.move({window=w, workspace=hl.get_active_workspace().addressable_name, follow=true}))"#)?;
    } else {
        w.dispatch("hl.dispatch(hl.dsp.focus({window=w}))")?;
    }
    Ok(WindowRestoreAttempt::Requested(restore))
}

fn active_id() -> Result<Option<u32>, String> {
    let active: Value = ipc::get("activewindow")?;
    Ok(active["stableId"]
        .as_str()
        .and_then(|s| u32::from_str_radix(s, 16).ok()))
}
