use serde::de::DeserializeOwned;
use std::{
    env,
    io::{Read, Write},
    os::unix::net::UnixStream,
    path::PathBuf,
    time::Duration,
};

fn session_dir() -> Result<PathBuf, String> {
    let runtime = env::var_os("XDG_RUNTIME_DIR").ok_or("Missing XDG_RUNTIME_DIR")?;
    let signature = env::var("HYPRLAND_INSTANCE_SIGNATURE")
        .ok()
        .filter(|s| !s.is_empty() && !s.contains('/') && s != "." && s != "..")
        .ok_or("Start Selvedge inside the Omarchy/Hyprland session (missing HYPRLAND_INSTANCE_SIGNATURE)")?;
    Ok(PathBuf::from(runtime).join("hypr").join(signature))
}

/// A stable ID is local to its compositor. Do not apply one instance's ID
/// to a different Wayland socket inherited from a nested desktop or client.
pub fn wayland_display() -> Result<String, String> {
    let instance = std::fs::read_to_string(session_dir()?.join("hyprland.lock"))
        .map_err(|e| format!("Cannot identify the Hyprland Wayland socket: {e}"))?;
    instance
        .lines()
        .nth(1)
        .filter(|display| !display.is_empty() && !display.contains('/'))
        .map(str::to_owned)
        .ok_or_else(|| "Missing Wayland socket name in hyprland.lock".into())
}

// Using socket 1 directly also gives the compositor the MCP process's PID
// for the lifetime of a gesture, rather than a new hyprctl PID per event.
pub(crate) fn request(command: &str) -> Result<String, String> {
    let path = session_dir()?.join(".socket.sock");
    let exchange = || -> std::io::Result<String> {
        let mut socket = UnixStream::connect(path)?;
        let timeout = Some(Duration::from_secs(3));
        socket.set_read_timeout(timeout)?;
        socket.set_write_timeout(timeout)?;
        socket.write_all(command.as_bytes())?;
        let mut reply = String::new();
        socket.take(16 << 20).read_to_string(&mut reply)?;
        Ok(reply.trim().to_owned())
    };
    exchange().map_err(|e| format!("Cannot reach the Hyprland session: {e}"))
}

pub(crate) fn get<T: DeserializeOwned>(query: &str) -> Result<T, String> {
    serde_json::from_str(&request(&format!("j/{query}"))?)
        .map_err(|e| format!("Invalid Hyprland {query} response: {e}"))
}

pub fn ensure_unlocked() -> Result<(), String> {
    #[derive(serde::Deserialize)]
    struct Status {
        locked: bool,
    }
    if get::<Status>("locked")?.locked {
        return Err("Hyprland session is locked".into());
    }
    Ok(())
}

pub(crate) fn eval(lua: &str) -> Result<(), String> {
    ensure_unlocked()?;
    let reply = request(&format!("/eval {lua}"))?;
    if reply == "ok" {
        Ok(())
    } else {
        Err(format!("Hyprland: {reply}"))
    }
}
