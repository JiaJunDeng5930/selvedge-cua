use objc2_app_kit::NSApplicationActivationOptions;
use selvedge_rules::accessibility;
use serde_json::{Value, json};

use crate::{
    ExactWindow, InputProcess, WindowInfo, WindowInput, exact_window, input_process, native,
    running_application, submit,
};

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
        let (status, mut result) = match self {
            Self::Ready(result) => ("ready", result),
            Self::Unavailable(result) => ("unavailable", result),
            Self::Pending(result) => ("timedOut", result),
        };
        result["status"] = json!(status);
        result
    }
}

/// A restore can only succeed for this window ID in this process generation.
#[derive(Clone, Copy)]
pub struct WindowRestoration {
    window_id: u32,
    owner: InputProcess,
}

pub fn request_window_restore(
    window_id: u32,
    cancelled: impl Fn() -> bool + Send + 'static,
) -> Result<WindowRestoreAttempt, String> {
    submit(move |_| {
        let cancelled_error = "Window restoration was cancelled before dispatch";
        if cancelled() {
            return Err(cancelled_error.into());
        }
        let Some(window) = WindowInfo::lookup(window_id) else {
            return Ok(WindowRestoreAttempt::Done(unavailable(window_id)));
        };
        let owner = input_process(window.pid)?;
        let restoration = WindowRestoration { window_id, owner };
        let observed = restoration.inspect()?;
        let ready = observed
            .as_ref()
            .is_some_and(|window| matches!(window.input, WindowInput::Ready { .. }));
        if !accessibility::request_window_restore(observed.is_some(), ready) {
            return Ok(WindowRestoreAttempt::Done(observation(window_id, observed)));
        }

        let application = running_application(owner.pid())?;
        if cancelled() {
            return Err(cancelled_error.into());
        }
        if !restoration.same_owner() {
            return Ok(WindowRestoreAttempt::Done(unavailable(window_id)));
        }
        // Geometry may disagree while Stage Manager shows a thumbnail. In
        // that case activate the verified owner without choosing an AX sibling.
        let unminimized = observed
            .as_ref()
            .and_then(|window| window.element.as_deref())
            .map(native::unminimize_window)
            .transpose()
            .map_err(|error| error.to_string())?
            .unwrap_or(false);
        if cancelled() {
            return Err(cancelled_error.into());
        }
        if !restoration.same_owner() {
            return Ok(WindowRestoreAttempt::Done(unavailable(window_id)));
        }
        if !application.activateWithOptions(NSApplicationActivationOptions::empty()) && !unminimized
        {
            return Err("macOS rejected window restoration activation".into());
        }
        Ok(WindowRestoreAttempt::Requested(restoration))
    })
}

impl WindowRestoration {
    pub fn observe(
        self,
        cancelled: impl FnOnce() -> bool + Send + 'static,
    ) -> Result<WindowRestoreObservation, String> {
        submit(move |_| {
            if cancelled() {
                return Err("Window restoration wait was cancelled".into());
            }
            Ok(observation(self.window_id, self.inspect()?))
        })
    }

    fn inspect(self) -> Result<Option<ExactWindow>, String> {
        let windows = WindowInfo::list().ok_or("macOS did not provide a window list")?;
        let pid = self.owner.pid();
        if !self.owner.is_live()
            || !windows
                .iter()
                .any(|window| window.window_id == self.window_id && window.pid == pid)
        {
            return Ok(None);
        }
        let observed = exact_window(&native::application(pid), &windows, pid, self.window_id)?;
        // An activation or a user action can change the native frame during
        // the AX query. Require that the compositor record is still current.
        let after = WindowInfo::lookup(self.window_id);
        if !self.owner.is_live() || after.as_ref().is_none_or(|window| window.pid != pid) {
            return Ok(None);
        }
        let before = windows
            .iter()
            .find(|window| window.window_id == self.window_id);
        if before
            .zip(after.as_ref())
            .is_none_or(|(before, after)| !before.same_frame(after))
        {
            return Ok(Some(ExactWindow {
                element: None,
                input: WindowInput::Unavailable {
                    window_id: self.window_id,
                },
                diagnostics: None,
            }));
        }
        Ok(Some(observed))
    }

    fn same_owner(self) -> bool {
        self.owner.is_live()
            && WindowInfo::lookup(self.window_id)
                .is_some_and(|window| window.pid == self.owner.pid())
    }
}

fn observation(window_id: u32, observed: Option<ExactWindow>) -> WindowRestoreObservation {
    let Some(observed) = observed else {
        return unavailable(window_id);
    };
    let mut result = json!({ "windowId": window_id, "windowInput": observed.input });
    if let Some(diagnostics) = observed.diagnostics {
        result["windowDiagnostics"] = diagnostics;
    }
    if matches!(observed.input, WindowInput::Ready { .. }) {
        WindowRestoreObservation::Ready(result)
    } else {
        WindowRestoreObservation::Pending(result)
    }
}

fn unavailable(window_id: u32) -> WindowRestoreObservation {
    WindowRestoreObservation::Unavailable(json!({
        "windowId": window_id,
        "windowInput": WindowInput::Unavailable { window_id },
    }))
}
