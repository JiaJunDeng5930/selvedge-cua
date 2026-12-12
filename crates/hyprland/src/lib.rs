//! Desktop services for an unlocked Hyprland session. Window IDs are the
//! compositor's stable toplevel identifiers, never truncated pointers.
#![cfg(target_os = "linux")]
#![deny(unsafe_code)]

mod apps;
pub mod ax;
pub mod input;
mod ipc;
mod windows;

pub use apps::{LaunchApp, launch_app, list_apps};
pub use ipc::{ensure_unlocked, wayland_display};
pub use windows::{Window, monitor, window};
