//! Join XDG launchers (including Omarchy web apps) to current Wayland app IDs.
use crate::{Window, ipc, windows};
use gio::prelude::*;
use serde::{Deserialize, Serialize};
use std::{
    collections::BTreeMap,
    time::{Duration, Instant},
};

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct App {
    bundle_id: String,
    name: String,
    pids: Vec<i32>,
    #[serde(skip)]
    windows: Vec<u32>,
    #[serde(skip)]
    startup_class: Option<String>,
    #[serde(skip)]
    installed: bool,
}

fn inventory(windows: &[Window]) -> BTreeMap<String, App> {
    let mut apps = BTreeMap::new();
    for entry in gio::AppInfo::all() {
        if !entry.should_show() {
            continue;
        }
        let Some(id) = entry.id() else { continue };
        let Some(id) = id.strip_suffix(".desktop") else {
            continue;
        };
        let startup_class = entry
            .downcast_ref::<gio::DesktopAppInfo>()
            .and_then(|d| d.startup_wm_class())
            .map(|s| s.to_string());
        apps.insert(
            id.to_owned(),
            App {
                bundle_id: id.to_owned(),
                name: entry.name().to_string(),
                pids: vec![],
                windows: vec![],
                startup_class,
                installed: true,
            },
        );
    }
    for window in windows {
        let class = if window.class.is_empty() {
            &window.initial_class
        } else {
            &window.class
        };
        if class.is_empty() {
            continue;
        }
        let mut candidates = apps.values().filter(|app| {
            app.installed
                && (app.bundle_id.eq_ignore_ascii_case(class)
                    || app
                        .startup_class
                        .as_ref()
                        .is_some_and(|c| c.eq_ignore_ascii_case(class)))
        });
        let id = match (candidates.next(), candidates.next()) {
            (Some(app), None) => app.bundle_id.clone(),
            _ => class.clone(),
        };
        let app = apps.entry(id.clone()).or_insert_with(|| App {
            bundle_id: id,
            name: class.to_owned(),
            pids: vec![],
            windows: vec![],
            startup_class: None,
            installed: false,
        });
        app.windows.push(window.id());
        if !app.pids.contains(&window.pid) {
            app.pids.push(window.pid);
        }
    }
    apps
}

pub fn list_apps() -> Result<Vec<App>, String> {
    Ok(inventory(&windows::clients()?).into_values().collect())
}

// Chromium can host unrelated Omarchy web apps in the same process.
// Resolve a desktop ID to matching toplevels before projecting down to PIDs.
pub(crate) fn window_ids(windows: &[Window], id: &str) -> Vec<u32> {
    inventory(windows)
        .remove(id)
        .map(|app| app.windows)
        .unwrap_or_else(|| {
            windows
                .iter()
                .filter(|w| w.class == id)
                .map(Window::id)
                .collect()
        })
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct LaunchApp {
    bundle_id: Option<String>,
    name: Option<String>,
}

impl LaunchApp {
    pub fn bundle_id(self) -> Result<String, String> {
        match (self.bundle_id, self.name) {
            (Some(id), None) if !id.is_empty() => Ok(id),
            (None, Some(name)) if !name.is_empty() => {
                let mut apps = list_apps()?
                    .into_iter()
                    .filter(|app| app.name.eq_ignore_ascii_case(&name));
                match (apps.next(), apps.next()) {
                    (Some(app), None) => Ok(app.bundle_id),
                    _ => Err("Application name must match one entry in desktop.listApps()".into()),
                }
            }
            _ => Err("desktop.launchApp requires either bundleId or name".into()),
        }
    }
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Launched {
    bundle_id: String,
    pid: i32,
}

pub fn launch_app(
    bundle_id: String,
    background: bool,
    cancelled: impl Fn() -> bool,
) -> Result<Launched, String> {
    let app = inventory(&windows::clients()?)
        .remove(&bundle_id)
        .ok_or("Unknown desktop application")?;
    match app.pids.as_slice() {
        [pid] => {
            return Ok(Launched {
                pid: *pid,
                bundle_id,
            });
        }
        [] => {}
        _ => {
            return Err(
                "Multiple instances are running. Choose a PID from desktop.listApps()".into(),
            );
        }
    }
    if !app.installed
        || bundle_id.starts_with('-')
        || bundle_id.contains(['/', '\0'])
        || bundle_id.chars().any(char::is_control)
    {
        return Err("This desktop entry cannot be launched by ID".into());
    }
    if cancelled() {
        return Err("Application launch was cancelled before dispatch".into());
    }
    // Omarchy web app IDs can contain spaces. Quote each boundary separately.
    // GTK, not the server, processes the installed launcher's Exec line.
    let entry = gio::glib::shell_quote(format!("{bundle_id}.desktop"));
    let command = format!(
        "env -u NO_AT_BRIDGE GTK_A11Y=atspi QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1 gtk-launch {}",
        entry.to_string_lossy()
    );
    let lua_string = serde_json::to_string(&command).map_err(|e| e.to_string())?;
    let placement = if background {
        r#"workspace = "special:selvedge silent", "#
    } else {
        ""
    };
    ipc::eval(&format!(
        "hl.dispatch(hl.dsp.exec_cmd({lua_string}, {{ {placement}no_initial_focus = true }}))"
    ))?;
    let deadline = Instant::now() + Duration::from_secs(8);
    while Instant::now() < deadline && !cancelled() {
        let windows = windows::clients()?;
        let mut candidates = windows
            .iter()
            .filter(|w| {
                w.class.eq_ignore_ascii_case(&bundle_id)
                    || app
                        .startup_class
                        .as_ref()
                        .is_some_and(|c| c.eq_ignore_ascii_case(&w.class))
            })
            .map(|w| w.pid);
        if let Some(pid) = candidates.next() {
            if candidates.any(|other| other != pid) {
                return Err("Launched app has multiple possible PIDs".into());
            }
            return Ok(Launched { bundle_id, pid });
        }
        std::thread::sleep(Duration::from_millis(80));
    }
    Err("Launch requested but no unique matching Hyprland window was observed".into())
}
