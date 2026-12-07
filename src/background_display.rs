//! Owns the temporary display, window placement and process bindings. The
//! desktop calls it at input boundaries, independently of screenshot sampling.
use std::{
    collections::{HashMap, HashSet},
    sync::{Arc, Mutex, OnceLock},
    thread,
    time::{Duration, Instant},
};

use selvedge_macos_ax::{InputProcess, InputWindow, input_window};
use selvedge_macos_desktop::background_display::{self as native, WindowVisibility};
use selvedge_rules::background_display::{self as rules, Access};
use tokio::{sync::mpsc, task::spawn_blocking};
use tokio_util::sync::CancellationToken;

use crate::input::Input;

static EVENTS: OnceLock<mpsc::UnboundedSender<i32>> = OnceLock::new();
const SETTLE: Duration = Duration::from_millis(350);

extern "C" fn background_event(pid: i32) {
    if let Some(sender) = EVENTS.get() {
        let _ = sender.send(pid);
    }
}

#[derive(Clone, Copy)]
pub struct Placement {
    original: (f64, f64, f64, f64),
    actual: (f64, f64, f64, f64),
}

impl Placement {
    pub fn offset_from(self, x: f64, y: f64) -> (f64, f64) {
        let (left, top, width, height) = self.original;
        if (left..left + width).contains(&x) && (top..top + height).contains(&y) {
            (self.actual.0 - left, self.actual.1 - top)
        } else {
            (0.0, 0.0)
        }
    }
}

struct Binding {
    owner: InputProcess,
    run: Option<CancellationToken>,
}

#[derive(Default)]
struct State {
    display: Option<native::BackgroundDisplay>,
    parked: Vec<InputWindow>,
    bindings: HashMap<i32, Binding>,
    ordinary: HashSet<i32>,
    takeover: bool,
    display_unavailable: bool,
}

pub struct BackgroundDisplay(Mutex<State>);

impl BackgroundDisplay {
    pub fn new(input: Arc<Input>, clock: tokio::time::Instant) -> Arc<Self> {
        let background = Arc::new(Self(Mutex::new(State::default())));
        let (events, mut receiver) = mpsc::unbounded_channel();
        if EVENTS.set(events).is_ok() {
            let background = Arc::clone(&background);
            tokio::spawn(async move {
                while let Some(pid) = receiver.recv().await {
                    if pid > 0 {
                        let display = Arc::clone(&background);
                        let was_bound = spawn_blocking(move || {
                            let mut state = display.0.lock().expect("background display state");
                            let Some(binding) = state.bindings.get(&pid) else {
                                return false;
                            };
                            if let Some(run) = &binding.run {
                                run.cancel();
                            }
                            state.clear_binding(pid);
                            true
                        })
                        .await
                        .unwrap_or(false);
                        if was_bound
                            && let Err(error) = input
                                .release_for_takeover(Some(pid), clock, &Default::default())
                                .await
                        {
                            eprintln!("Selvedge could not release background input: {error}");
                        }
                    } else {
                        {
                            let mut state = background.0.lock().expect("background display state");
                            state.takeover = true;
                            for run in state
                                .bindings
                                .values()
                                .filter_map(|binding| binding.run.as_ref())
                            {
                                run.cancel();
                            }
                        }
                        // Wait for the current sequence and settle held buttons
                        // before changing the destination's geometry.
                        let release = input
                            .release_for_takeover(None, clock, &Default::default())
                            .await;
                        let result = if release.is_ok() {
                            let display = Arc::clone(&background);
                            input
                                .exclusive(async move {
                                    spawn_blocking(move || display.return_windows(None)).await
                                })
                                .await
                                .map_err(|error| error.to_string())
                                .and_then(|result| result.map(|_| ()))
                        } else {
                            release
                        };
                        if let Err(error) = result {
                            eprintln!("Selvedge could not return background windows: {error}");
                        }
                        background
                            .0
                            .lock()
                            .expect("background display state")
                            .takeover = false;
                    }
                }
            });
        }
        background
    }

    /// Interactive input may use the position observed before an automatic
    /// placement. New desktop coordinates remain valid as well.
    pub fn prepare(
        &self,
        destination: (InputProcess, Option<u32>),
        anchor: Option<(f64, f64)>,
        held: bool,
        capture_active: bool,
        cancel: CancellationToken,
    ) -> Result<Option<Placement>, String> {
        let mut state = self.0.lock().expect("background display state");
        let (owner, window_id) = destination;
        let pid = owner.pid();
        let bound = state
            .bindings
            .get(&pid)
            .is_some_and(|lease| lease.owner == owner);
        match rules::access(bound, bound && native::foreground() == pid, state.takeover) {
            Access::YieldToUser => {
                return Err("Background input paused because the user has control".into());
            }
            Access::Isolated => {
                state.bindings.get_mut(&pid).expect("bound process").run = Some(cancel.clone());
            }
            Access::Ordinary => {}
        }
        if cancel.is_cancelled() {
            return Err("Input was cancelled before background placement".into());
        }
        let Some(window_id) = window_id else {
            return Ok(None);
        };
        if let Some(original) = state
            .parked
            .iter()
            .find(|w| w.id() == window_id && w.process() == owner)
            .copied()
        {
            let current = input_window(window_id)
                .ok()
                .filter(|w| w.process() == owner);
            if let Some(current) = current
                && let Some(display) = state.display.as_ref()
                && within_display(current, display)
            {
                if !bound
                    && !held
                    && !capture_active
                    && native::visibility(pid, window_id, current.bounds(), Some(display), false)
                        == WindowVisibility::OnBackgroundDisplay
                {
                    let Some(space) = display.space() else {
                        return Ok(None);
                    };
                    if native::assign(pid, Some(space)) {
                        state.bindings.insert(
                            pid,
                            Binding {
                                owner,
                                run: Some(cancel),
                            },
                        );
                    }
                }
                return Ok(Some(Placement {
                    original: original.bounds(),
                    actual: current.bounds(),
                }));
            }
            // The app or user already moved or closed this window.
            state.parked.retain(|w| w.id() != window_id);
        }
        if state.ordinary.contains(&pid) || state.display_unavailable || held || capture_active {
            return Ok(None);
        }
        let Ok(window) = input_window(window_id) else {
            return Ok(None);
        };
        if let Some((x, y)) = anchor {
            let (left, top, width, height) = window.bounds();
            if !(left..left + width).contains(&x) || !(top..top + height).contains(&y) {
                return Ok(None);
            }
        }
        let visibility = native::visibility(
            pid,
            window_id,
            window.bounds(),
            state.display.as_ref(),
            true,
        );
        if !rules::start_placement(
            window.process() == owner,
            visibility == WindowVisibility::Protected,
            held,
            capture_active,
        ) {
            state.ordinary.insert(pid);
            return Ok(None);
        }

        let opened = state.display.is_none();
        if opened {
            state.display = native::BackgroundDisplay::open(background_event);
        }
        let Some(display) = state.display.as_ref() else {
            state.display_unavailable = true;
            if settle(&cancel, || window.revalidate().ok()).is_none() {
                return Err("Desktop layout changed during background display setup. Read the target again.".into());
            }
            return Ok(None);
        };
        // AppKit can transiently report a different desktop origin even
        // after Core Graphics accepts the new display arrangement. A click
        // must never use a frame from this transition.
        let stable = !opened
            || settled_window(&cancel, || {
                let observed = input_window(window_id).ok()?;
                (observed.process() == owner && observed.bounds() == window.bounds())
                    .then_some(observed)
            })
            .is_some();
        let space = settle(&cancel, || display.space());
        if !stable || space.is_none() {
            if opened {
                state.display = None;
            }
            if settle(&cancel, || window.revalidate().ok()).is_none() {
                return Err("Desktop layout changed during background display setup. Read the target again.".into());
            }
            state.ordinary.insert(pid);
            return Ok(None);
        }
        let space = space.expect("verified background Space");
        if window.revalidate().is_err()
            || cancel.is_cancelled()
            || native::visibility(pid, window_id, window.bounds(), Some(display), false)
                == WindowVisibility::Protected
        {
            state.ordinary.insert(pid);
            return Ok(None);
        }
        let [x, y, width, height] = display.bounds;
        let (_, _, window_width, window_height) = window.bounds();
        if window_width > width || window_height > height {
            state.ordinary.insert(pid);
            return Ok(None);
        }
        let origin = (
            x + (width - window_width) * 0.5,
            y + (height - window_height) * 0.5,
        );
        if !native::assign(pid, Some(space)) {
            return Ok(None);
        }
        state.bindings.insert(
            pid,
            Binding {
                owner,
                run: Some(cancel.clone()),
            },
        );
        if visibility != WindowVisibility::OnBackgroundDisplay {
            // Record recovery before sending AXPosition. A timeout can mean
            // the application received the request and moved the window.
            state.parked.push(window);
            state
                .display
                .as_ref()
                .expect("display opened")
                .show_return_menu();
            native::move_window(pid, window_id, window.bounds(), origin.0, origin.1, true);
        }
        let display = state.display.as_ref().expect("display opened");
        // The Space assignment and the AX position update are separately
        // scheduled by macOS. A first matching frame can precede a second
        // relocation, including between the move and down in one click.
        let current = settled_window(&cancel, || {
            let observed = input_window(window_id).ok()?;
            let bounds = observed.bounds();
            let same_size =
                anchor.is_none() || (window_width == bounds.2 && window_height == bounds.3);
            (observed.process() == owner
                && within_display(observed, display)
                && native::in_space(window_id, space)
                && same_size)
                .then_some(observed)
        });
        let Some(current) = current else {
            state.clear_binding(pid);
            return Err("Could not confirm background window placement before dispatch".into());
        };
        if native::foreground() == pid || cancel.is_cancelled() {
            return Err("Background input paused because the application became active".into());
        }
        Ok(Some(Placement {
            original: window.bounds(),
            actual: current.bounds(),
        }))
    }

    pub fn finish_ordinary_run(&self) -> bool {
        let mut state = self.0.lock().expect("background display state");
        if state.bindings.values().any(|binding| binding.run.is_some()) {
            return false;
        }
        state.ordinary.clear();
        state.display_unavailable = false;
        true
    }

    pub fn finish_run(&self) {
        let mut state = self.0.lock().expect("background display state");
        let used: Vec<_> = state
            .bindings
            .iter_mut()
            .filter_map(|(&pid, binding)| binding.run.take().map(|_| pid))
            .collect();
        for pid in &used {
            if !state
                .display
                .as_ref()
                .is_some_and(|display| display.has_windows(Some(*pid)))
            {
                state.clear_binding(*pid);
            }
        }
        state.ordinary.clear();
        state.display_unavailable = false;
        // New windows can arrive after the script receives its AX receipt.
        // Keep the process placement while its windows are still parked.
        if !used.is_empty()
            && let Some(display) = &state.display
            && !display.has_windows(None)
        {
            state.parked.clear();
            state.display = None;
        }
    }

    pub fn shutdown(&self) {
        let mut state = self.0.lock().expect("background display state");
        let bindings = std::mem::take(&mut state.bindings);
        for (pid, binding) in bindings {
            if binding.owner.is_live() {
                native::assign(pid, None);
            }
        }
        state.display = None;
        state.parked.clear();
    }

    pub fn parked_owner(&self, window: u32) -> Option<i32> {
        let state = self.0.lock().expect("background display state");
        state
            .parked
            .iter()
            .find(|parked| parked.id() == window)
            .map(InputWindow::pid)
    }

    pub fn return_windows(&self, selected: Option<u32>) -> Result<bool, String> {
        let mut state = self.0.lock().expect("background display state");
        let owner = match selected {
            None => None,
            Some(id) => match state.parked.iter().find(|w| w.id() == id) {
                Some(window) => Some(window.process()),
                None => return Ok(false),
            },
        };
        let mut returned = false;
        let mut failure = false;
        let windows = std::mem::take(&mut state.parked);
        for original in windows {
            if owner.is_some_and(|owner| original.process() != owner) {
                state.parked.push(original);
                continue;
            }
            let pid = original.pid();
            state.clear_binding(pid);
            state.ordinary.insert(pid);
            let Ok(current) = input_window(original.id()) else {
                continue;
            };
            if current.process() != original.process()
                || !state_display_contains(current, state.display.as_ref())
            {
                continue;
            }
            let (x, y, _, _) = original.bounds();
            native::move_window(pid, original.id(), current.bounds(), x, y, false);
            let restored = settle(&CancellationToken::new(), || {
                let window = input_window(original.id()).ok()?;
                (window.process() == original.process()
                    && !state_display_contains(window, state.display.as_ref()))
                .then_some(())
            })
            .is_some();
            if restored {
                returned = true;
            } else {
                state.parked.push(original);
                failure = true;
            }
        }
        if state.parked.is_empty()
            && state.bindings.is_empty()
            && (selected.is_none()
                || state
                    .display
                    .as_ref()
                    .is_some_and(|display| !display.has_windows(None)))
        {
            state.display = None;
        }
        if failure {
            Err("Some background windows could not be returned. Use Take Back Background Windows to retry.".into())
        } else {
            Ok(returned)
        }
    }
}

impl State {
    fn clear_binding(&mut self, pid: i32) {
        if let Some(lease) = self.bindings.remove(&pid)
            && lease.owner.is_live()
        {
            native::assign(pid, None);
        }
    }
}

fn settled_window(
    cancel: &CancellationToken,
    mut read: impl FnMut() -> Option<InputWindow>,
) -> Option<InputWindow> {
    let mut previous: Option<(InputWindow, Instant)> = None;
    settle(cancel, || {
        let Some(observed) = read() else {
            previous = None;
            return None;
        };
        if let Some((last, since)) = previous
            && last.process() == observed.process()
            && last.bounds() == observed.bounds()
        {
            return (since.elapsed() >= Duration::from_millis(38)).then_some(observed);
        }
        previous = Some((observed, Instant::now()));
        None
    })
}

fn settle<T>(cancel: &CancellationToken, mut read: impl FnMut() -> Option<T>) -> Option<T> {
    let deadline = Instant::now() + SETTLE;
    while !cancel.is_cancelled() {
        if let Some(value) = read() {
            return Some(value);
        }
        if Instant::now() >= deadline {
            break;
        }
        thread::sleep(Duration::from_millis(15));
    }
    None
}

fn state_display_contains(
    window: InputWindow,
    display: Option<&native::BackgroundDisplay>,
) -> bool {
    display.is_some_and(|display| within_display(window, display))
}

fn within_display(window: InputWindow, display: &native::BackgroundDisplay) -> bool {
    let [left, top, width, height] = display.bounds;
    let (x, y, w, h) = window.bounds();
    x >= left && y >= top && x + w <= left + width && y + h <= top + height
}
