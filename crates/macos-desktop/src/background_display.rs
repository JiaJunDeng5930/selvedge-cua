//! The native virtual display and its WindowServer placement operations.
#![allow(unsafe_code)]

unsafe extern "C" {
    fn selvedge_background_foreground() -> i32;
    fn selvedge_background_visibility(
        pid: i32,
        window: u32,
        display: u32,
        bounds: *const f64,
        confirm_pixels: bool,
    ) -> i32;
    fn selvedge_background_open(bounds: *mut f64, event: extern "C" fn(i32)) -> u32;
    fn selvedge_background_close();
    fn selvedge_background_has_windows(display: u32, pid: i32) -> bool;
    fn selvedge_background_show_return();
    fn selvedge_background_space(display: u32) -> u64;
    fn selvedge_background_assign(pid: i32, space: u64) -> bool;
    fn selvedge_background_in_space(window: u32, space: u64) -> bool;
    fn selvedge_background_move(
        pid: i32,
        window: u32,
        expected: *const f64,
        x: f64,
        y: f64,
        require_inactive: bool,
    ) -> bool;
}

#[derive(PartialEq, Eq)]
pub enum WindowVisibility {
    Protected,
    Covered,
    OnBackgroundDisplay,
}

pub struct BackgroundDisplay {
    id: u32,
    pub bounds: [f64; 4],
}

impl BackgroundDisplay {
    pub fn open(event: extern "C" fn(i32)) -> Option<Self> {
        let mut bounds = [0.0; 4];
        // SAFETY: The native call writes four doubles synchronously and keeps
        // only the process-lifetime function pointer.
        let id = unsafe { selvedge_background_open(bounds.as_mut_ptr(), event) };
        (id != 0).then(|| Self { id, bounds })
    }

    pub fn space(&self) -> Option<u64> {
        let space = unsafe { selvedge_background_space(self.id) };
        (space != 0).then_some(space)
    }

    pub fn has_windows(&self, pid: Option<i32>) -> bool {
        unsafe { selvedge_background_has_windows(self.id, pid.unwrap_or(0)) }
    }

    pub fn show_return_menu(&self) {
        unsafe { selvedge_background_show_return() };
    }
}

impl Drop for BackgroundDisplay {
    fn drop(&mut self) {
        unsafe { selvedge_background_close() };
    }
}

pub fn foreground() -> i32 {
    unsafe { selvedge_background_foreground() }
}

pub fn visibility(
    pid: i32,
    window: u32,
    bounds: (f64, f64, f64, f64),
    display: Option<&BackgroundDisplay>,
    confirm_pixels: bool,
) -> WindowVisibility {
    let bounds = [bounds.0, bounds.1, bounds.2, bounds.3];
    // SAFETY: The window bounds are used only during the synchronous query.
    match unsafe {
        selvedge_background_visibility(
            pid,
            window,
            display.map_or(0, |d| d.id),
            bounds.as_ptr(),
            confirm_pixels,
        )
    } {
        1 => WindowVisibility::Covered,
        2 => WindowVisibility::OnBackgroundDisplay,
        _ => WindowVisibility::Protected,
    }
}

pub fn assign(pid: i32, space: Option<u64>) -> bool {
    unsafe { selvedge_background_assign(pid, space.unwrap_or(0)) }
}

pub fn in_space(window: u32, space: u64) -> bool {
    unsafe { selvedge_background_in_space(window, space) }
}

pub fn move_window(
    pid: i32,
    window: u32,
    expected: (f64, f64, f64, f64),
    x: f64,
    y: f64,
    require_inactive: bool,
) -> bool {
    let expected = [expected.0, expected.1, expected.2, expected.3];
    // SAFETY: The native operation reads the four expected coordinates
    // synchronously while checking the AX and compositor identities agree.
    unsafe { selvedge_background_move(pid, window, expected.as_ptr(), x, y, require_inactive) }
}
