//! The desktop owns the session clock and the native adapters. A screenshot
//! observer can wait independently of the input dispatcher so a script can
//! begin input after the first captured frame and while later frames arrive.
use crate::{
    input::{Input, Keyboard, Pointer, Scroll},
    locked_use::{DesktopPermission, LockedUse},
};
use ax::{WindowRestoreAttempt, WindowRestoreObservation};
use selvedge_audio::AudioObserver;
#[cfg(target_os = "linux")]
use selvedge_hyprland::{self as apps, ax};
use selvedge_screen::{self as screen, TimedFrame};
use selvedge_script_server::{Operation, OperationError, Response};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{future::Future, num::NonZeroU32, path::PathBuf, sync::Arc, time::Duration};
use tokio::{
    sync::{Mutex, oneshot},
    task::spawn_blocking,
    time::{Instant, sleep_until},
};
#[cfg(target_os = "macos")]
use {
    crate::{background_display::BackgroundDisplay, input::Placement},
    selvedge_macos_ax as ax, selvedge_macos_desktop as apps,
};

use tokio_util::sync::CancellationToken;

const MAX_FRAMES: u32 = 24;
const WINDOW_RESTORE_TIMEOUT: Duration = Duration::from_secs(3);
const WINDOW_RESTORE_INTERVAL: Duration = Duration::from_millis(100);

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct RestoreWindowOptions {
    window_id: u32,
}

#[cfg(target_os = "macos")]
enum BackgroundTarget {
    Pointing(u32, (f64, f64)),
    Keyboard(i32),
    Element(String),
}

pub struct Desktop {
    clock: Instant,
    input: Arc<Input>,
    #[cfg(target_os = "macos")]
    background: Option<Arc<BackgroundDisplay>>,
    #[cfg(target_os = "linux")]
    launch_in_background: bool,
    locked_use: LockedUse,
    capture: Mutex<()>,
    audio: Option<AudioObserver>,
}

impl Desktop {
    async fn restore_window(
        &self,
        options: RestoreWindowOptions,
        permission: &DesktopPermission,
        cancel: CancellationToken,
    ) -> Result<Value, String> {
        #[cfg(target_os = "macos")]
        let parked = self
            .background
            .as_ref()
            .and_then(|background| background.parked_owner(options.window_id));
        #[cfg(target_os = "linux")]
        let parked = self.input.held_owner(options.window_id);
        if let Some(pid) = parked {
            self.input
                .release_for_takeover(Some(pid), self.clock, permission)
                .await?;
        }
        self.input
            .exclusive(async {
                permission.check().await?;
                #[cfg(target_os = "macos")]
                if let Some(background) = self.background.clone()
                    && !permission.managed()
                {
                    blocking(move || background.return_windows(Some(options.window_id))).await?;
                }
                let cancellation = cancel.clone();
                let request = blocking(move || {
                    ax::request_window_restore(options.window_id, move || {
                        cancellation.is_cancelled()
                    })
                })
                .await?;
                let restoration = match request {
                    WindowRestoreAttempt::Done(observed) => return Ok(observed.into_result()),
                    WindowRestoreAttempt::Requested(restoration) => restoration,
                };
                wait_for_window_restore(&cancel, || {
                    let cancellation = cancel.clone();
                    async move {
                        permission.check().await?;
                        blocking(move || restoration.observe(move || cancellation.is_cancelled()))
                            .await
                    }
                })
                .await
            })
            .await
    }

    pub fn new(helper: Option<PathBuf>, background_display: bool) -> Self {
        let clock = Instant::now();
        let input = Arc::new(Input::new(helper.is_some()));
        #[cfg(target_os = "macos")]
        let background = (background_display && helper.is_none())
            .then(|| BackgroundDisplay::new(Arc::clone(&input), clock));
        Self {
            clock,
            input,
            #[cfg(target_os = "macos")]
            background,
            #[cfg(target_os = "linux")]
            launch_in_background: background_display && helper.is_none(),
            audio: selvedge_rules::audio::audio_available(helper.is_some())
                .then(AudioObserver::default),
            locked_use: LockedUse::new(helper),
            capture: Mutex::new(()),
        }
    }

    #[cfg(target_os = "macos")]
    async fn prepare_background(
        &self,
        target: BackgroundTarget,
        cancel: &CancellationToken,
    ) -> Result<Option<Placement>, String> {
        let Some(background) = self.background.clone() else {
            return Ok(None);
        };
        let capture = self.capture.try_lock().ok();
        let capturing = capture.is_none();
        let held = self.input.has_held_input();
        let cancel = cancel.clone();
        blocking(move || {
            let anchor = match &target {
                BackgroundTarget::Pointing(_, anchor) => Some(*anchor),
                _ => None,
            };
            let destination = match target {
                BackgroundTarget::Pointing(id, _) => ax::input_window(id)
                    .ok()
                    .map(|window| (window.process(), Some(id))),
                BackgroundTarget::Keyboard(pid) => ax::input_process(pid)
                    .ok()
                    .map(|owner| (owner, ax::keyboard_window(pid))),
                BackgroundTarget::Element(target) => ax::action_destination(&target).ok(),
            };
            if let Some(destination) = destination {
                background.prepare(destination, anchor, held, capturing, cancel)
            } else {
                Ok(None)
            }
        })
        .await
    }

    #[cfg(target_os = "macos")]
    async fn prepare_element(
        &self,
        options: &Value,
        cancel: &CancellationToken,
    ) -> Result<(), String> {
        if let Some(target) = options.get("target").and_then(Value::as_str) {
            self.prepare_background(BackgroundTarget::Element(target.to_owned()), cancel)
                .await?;
        }
        Ok(())
    }

    async fn observe(
        &self,
        options: Value,
        started: Option<oneshot::Sender<Result<Value, String>>>,
        cancel: CancellationToken,
        permission: &DesktopPermission,
    ) -> Result<Response, String> {
        let mut started = started;
        let result = self
            .observe_frames(options, &mut started, cancel, permission)
            .await;
        if let (Some(started), Err(error)) = (started, &result) {
            let _ = started.send(Err(error.clone()));
        }
        result
    }

    async fn observe_frames(
        &self,
        options: Value,
        started: &mut Option<oneshot::Sender<Result<Value, String>>>,
        cancel: CancellationToken,
        permission: &DesktopPermission,
    ) -> Result<Response, String> {
        let observation: Observation = options_as(options.clone())?;
        let duration = observation.duration()?;
        let interval = observation.interval(duration)?;
        let budget = observation.budget()?;
        let target = screen::CaptureTarget::from_options(&options)?;
        if observation.crop.is_some() && !target.is_window() {
            return Err("crop requires a window capture target".into());
        }
        if permission.protected() && !target.is_window() {
            return Err("Locked Use screenshots require a windowId".into());
        }

        let _capture = tokio::select! {
            biased;
            _ = cancel.cancelled() => return Err("Screen observation was cancelled".into()),
            lock = self.capture.lock() => lock,
        };
        let mut frames = Vec::new();
        let mut capture_at = Instant::now();
        let mut end = None;
        loop {
            tokio::select! {
                biased;
                _ = cancel.cancelled() => return Err("Screen observation was cancelled".into()),
                _ = sleep_until(capture_at) => {}
            }
            let before = if observation.preserve_input_boundaries {
                self.input.observation_epoch()
            } else {
                Some(0)
            };
            permission.check().await?;
            if cancel.is_cancelled() {
                return Err("Screen observation was cancelled".into());
            }
            let request = target;
            let crop = observation.crop;
            let frame = blocking(move || {
                let frame = request.capture()?;
                match crop {
                    Some(region) => frame.crop_window(region),
                    None => Ok(frame),
                }
            })
            .await?;
            let input_epoch = if observation.preserve_input_boundaries
                && before != self.input.observation_epoch()
            {
                None
            } else {
                before
            };
            let at = Instant::from_std(frame.captured_at());
            let at_ms = at.duration_since(self.clock).as_secs_f64() * 1000.0;
            frames.push(TimedFrame {
                frame,
                at_ms,
                input_epoch,
            });

            if let Some(started) = started.take() {
                let _ = started.send(Ok(json!({"atMs": at_ms})));
            }
            let end = *end.get_or_insert(at + duration);
            if at >= end || frames.len() >= MAX_FRAMES as usize {
                break;
            }
            capture_at = (at + interval).min(end);
        }
        let observation = blocking(move || {
            let frames = frames
                .into_iter()
                .map(|mut sample| {
                    if let Some(maximum) = observation.max_dimension {
                        sample.frame = sample.frame.limit_resolution(maximum);
                    }
                    sample
                })
                .collect();
            screen::summarize(frames, budget)
        })
        .await?;
        Ok(Response {
            value: observation.metadata,
            images: observation.images,
        })
    }
}

impl selvedge_script_server::Desktop for Desktop {
    fn pointer_offsets(&self, duration_ms: f64, interval_ms: f64) -> Result<Vec<f64>, String> {
        selvedge_rules::trajectory::pointer_offsets(duration_ms, interval_ms)
    }

    async fn call(
        &self,
        name: Operation,
        options: Value,
        started: Option<oneshot::Sender<Result<Value, String>>>,
        cancel: CancellationToken,
    ) -> Result<Response, OperationError> {
        let access = match name {
            Operation::StartListening | Operation::ReadTranscript => {
                Ok(DesktopPermission::default())
            }
            _ => self.locked_use.acquire(&cancel).await,
        };
        let permission = match access {
            Ok(permission) => permission,
            Err(error) => {
                if let Some(started) = started {
                    let _ = started.send(Err(error.clone()));
                }
                return Err(error.into());
            }
        };
        match name {
            Operation::ReadUi
            | Operation::ReadElement
            | Operation::ListWindows
            | Operation::ListApps
            | Operation::LaunchApp
            | Operation::ReadMenuBar
            | Operation::Pointer
            | Operation::Keyboard
            | Operation::Scroll => {
                permission.check().await?;
            }
            _ => {}
        }
        let value = match name {
            Operation::ObserveScreen => {
                return Ok(self.observe(options, started, cancel, &permission).await?);
            }
            Operation::StartListening | Operation::ReadTranscript => {
                let audio = self
                    .audio
                    .as_ref()
                    .ok_or("App audio observation is unavailable with Locked Use enabled")?;
                if name == Operation::StartListening {
                    json!(audio.start_listening(options_as(options)?, cancel).await?)
                } else {
                    json!(audio.read_transcript(options_as(options)?, cancel).await?)
                }
            }
            Operation::ReadWindowText => {
                #[derive(Deserialize)]
                #[serde(rename_all = "camelCase", deny_unknown_fields)]
                struct WindowText {
                    window_id: std::num::NonZeroU32,
                    crop: Option<screen::DesktopRect>,
                }
                let request: WindowText = options_as(options)?;
                let _capture = tokio::select! {
                    biased;
                    _ = cancel.cancelled() => return Err("Window text read was cancelled".into()),
                    guard = self.capture.lock() => guard,
                };
                permission.check().await?;
                let target = screen::CaptureTarget::Window(request.window_id.get());
                let text = blocking(move || {
                    if cancel.is_cancelled() {
                        return Err("Window text read was cancelled".into());
                    }
                    let frame = target.capture()?;
                    let frame = if let Some(region) = request.crop {
                        frame.crop_window(region)?
                    } else {
                        frame
                    };
                    frame.recognize_text()
                })
                .await?;
                permission.check().await?;
                json!({"windowId":request.window_id,"text":text})
            }
            Operation::ReadUi => {
                let mut ui = blocking(move || {
                    if cancel.is_cancelled() {
                        return Err("Reading the UI was cancelled".into());
                    }
                    ax::read_ui(&options)
                })
                .await?;
                ui["atMs"] = json!(self.clock.elapsed().as_secs_f64() * 1000.0);
                ui["input"] = self.input.snapshot();
                ui
            }
            Operation::ReadElement => {
                blocking(move || {
                    if cancel.is_cancelled() {
                        return Err("Reading the element was cancelled".into());
                    }
                    ax::read_element(&options)
                })
                .await?
            }
            Operation::ListWindows => {
                blocking(move || {
                    if cancel.is_cancelled() {
                        return Err("Listing windows was cancelled".into());
                    }
                    ax::list_windows(&options)
                })
                .await?
            }
            Operation::ListApps => {
                blocking(move || {
                    if cancel.is_cancelled() {
                        return Err("Listing applications was cancelled".into());
                    }
                    #[cfg(target_os = "macos")]
                    let apps = apps::list_apps();
                    #[cfg(target_os = "linux")]
                    let apps = apps::list_apps()?;
                    Ok(json!({"apps": apps}))
                })
                .await?
            }
            Operation::LaunchApp => {
                let app: apps::LaunchApp = options_as(options)?;
                let cancellation = cancel.clone();
                let bundle_id = blocking(move || {
                    if cancellation.is_cancelled() {
                        return Err("Application launch was cancelled before dispatch".into());
                    }
                    app.bundle_id()
                })
                .await?;
                if cancel.is_cancelled() {
                    return Err("Application launch was cancelled before dispatch".into());
                }
                #[cfg(target_os = "linux")]
                let launched = {
                    let background = self.launch_in_background;
                    blocking(move || {
                        apps::launch_app(bundle_id, background, || cancel.is_cancelled())
                    })
                    .await?
                };
                // Launch Services owns the request after dispatch. Cancelling
                // the wait cannot undo an app launch already in progress.
                #[cfg(target_os = "macos")]
                let launched = tokio::select! {
                    biased;
                    _ = cancel.cancelled() => return Err("Application launch wait was cancelled".into()),
                    result = apps::launch_app(bundle_id) => result?,
                };
                json!(launched)
            }
            Operation::RestoreWindow => {
                self.restore_window(options_as(options)?, &permission, cancel)
                    .await?
            }
            Operation::ReadMenuBar => {
                blocking(move || {
                    if cancel.is_cancelled() {
                        return Err("Reading the menu bar was cancelled".into());
                    }
                    ax::read_menu_bar(&options)
                })
                .await?
            }
            Operation::SelectText | Operation::Paste => {
                self.input
                    .exclusive(async {
                        permission.check().await?;
                        #[cfg(target_os = "macos")]
                        self.prepare_element(&options, &cancel).await?;
                        blocking(move || {
                            if cancel.is_cancelled() {
                                return Err(
                                    "Desktop text operation was cancelled before dispatch".into()
                                );
                            }
                            if name == Operation::SelectText {
                                return ax::select_text(&options);
                            }
                            paste_into_editor(options, cancel)
                        })
                        .await
                    })
                    .await?
            }
            Operation::Pointer => {
                let plan: Pointer = options_as(options)?;
                #[cfg(target_os = "macos")]
                let placement = if let Some((id, anchor)) = plan.placement_window() {
                    self.prepare_background(BackgroundTarget::Pointing(id, anchor), &cancel)
                        .await?
                } else {
                    None
                };
                #[cfg(target_os = "linux")]
                let placement = None;
                self.input
                    .pointer(plan, self.clock, cancel, &permission, placement)
                    .await?
            }
            Operation::Keyboard => {
                let plan: Keyboard = options_as(options)?;
                #[cfg(target_os = "macos")]
                if let Some(pid) = plan.placement_pid() {
                    self.prepare_background(BackgroundTarget::Keyboard(pid), &cancel)
                        .await?;
                }
                self.input
                    .keyboard(plan, self.clock, cancel, &permission)
                    .await?
            }
            Operation::Scroll => {
                let plan: Scroll = options_as(options)?;
                #[cfg(target_os = "macos")]
                let placement = if let Some((id, anchor)) = plan.placement_window() {
                    self.prepare_background(BackgroundTarget::Pointing(id, anchor), &cancel)
                        .await?
                } else {
                    None
                };
                #[cfg(target_os = "linux")]
                let placement = None;
                self.input
                    .scroll(plan, self.clock, cancel, &permission, placement)
                    .await?
            }
            Operation::InsertText => {
                let clock = self.clock;
                self.input
                    .exclusive(async {
                        permission.check().await?;
                        #[cfg(target_os = "macos")]
                        self.prepare_element(&options, &cancel).await?;
                        if cancel.is_cancelled() {
                            return Err("Input was cancelled before dispatch".into());
                        }
                        blocking(move || {
                            #[cfg(target_os = "macos")]
                            let (pid, delivery) =
                                ax::insert_text(&options, selvedge_macos_input::insert_text)?;
                            #[cfg(target_os = "linux")]
                            let (pid, delivery) = {
                                #[derive(Deserialize)]
                                #[serde(deny_unknown_fields)]
                                struct Insert {
                                    target: String,
                                    text: String,
                                }
                                let req: Insert = options_as(options)?;
                                ax::insert_text(&req.target, &req.text, || cancel.is_cancelled())?
                            };
                            Ok(json!({
                                "pid": pid,
                                "delivery": delivery,
                                "sentAtMs": clock.elapsed().as_secs_f64() * 1000.0,
                            }))
                        })
                        .await
                    })
                    .await?
            }
            Operation::PerformUiAction => {
                let clock = self.clock;
                self.input
                    .exclusive(async {
                        permission.check().await?;
                        #[cfg(target_os = "macos")]
                        self.prepare_element(&options, &cancel).await?;
                        if cancel.is_cancelled() {
                            return Err("Input was cancelled before dispatch".into());
                        }
                        blocking(move || {
                            let action = ax::perform_ui_action_cancellable(&options, move || {
                                cancel.is_cancelled()
                            })?;
                            Ok(json!({
                                "result": action,
                                "sentAtMs": clock.elapsed().as_secs_f64() * 1000.0,
                            }))
                        })
                        .await
                    })
                    .await?
            }
        };
        Ok(Response {
            value,
            images: Vec::new(),
        })
    }

    async fn finish_run(&self, successful: bool) -> Result<(), String> {
        let audio = match &self.audio {
            Some(audio) => audio.finish_run().await,
            None => Ok(()),
        };
        let permission = self.locked_use.permission().await;
        let input = self
            .input
            .finish_run(successful, self.clock, &permission)
            .await;
        #[cfg(target_os = "macos")]
        let background = if let Some(background) = self.background.clone()
            && !background.finish_ordinary_run()
        {
            blocking(move || {
                background.finish_run();
                Ok(())
            })
            .await
        } else {
            Ok(())
        };
        #[cfg(target_os = "linux")]
        let background = Ok(());
        let relock = self.locked_use.finish().await;
        let errors: Vec<_> = [input, background, relock, audio]
            .into_iter()
            .filter_map(Result::err)
            .collect();
        if errors.is_empty() {
            Ok(())
        } else {
            Err(errors.join("; "))
        }
    }

    async fn shutdown(&self) -> Result<(), String> {
        let result = self.finish_run(false).await;
        #[cfg(target_os = "macos")]
        if let Some(background) = self.background.clone() {
            blocking(move || {
                background.shutdown();
                Ok(())
            })
            .await?;
        }
        result
    }
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct PasteOptions {
    target: String,
    text: String,
    #[serde(default)]
    format: PasteFormat,
    plain_text: Option<String>,
}

#[derive(Default, Deserialize)]
#[serde(rename_all = "camelCase")]
enum PasteFormat {
    #[default]
    Text,
    Html,
}

#[cfg(target_os = "macos")]
fn paste_into_editor(options: Value, cancel: CancellationToken) -> Result<Value, String> {
    use apps::PasteContent;
    let PasteOptions {
        target,
        text,
        format,
        plain_text,
    } = options_as(options)?;
    let content = match format {
        PasteFormat::Text if plain_text.is_none() => PasteContent::Text(text),
        PasteFormat::Text => return Err("desktop.paste plainText requires format html".into()),
        PasteFormat::Html => PasteContent::Html { text, plain_text },
    };
    let (pid, restored) = apps::paste(content, move || {
        ax::paste_into_editor(target, move |pid| {
            if cancel.is_cancelled() {
                return Err("Paste was cancelled before dispatch".into());
            }
            selvedge_macos_input::keyboard(pid, "KeyV", true, &["MetaLeft"])?;
            selvedge_macos_input::keyboard(pid, "KeyV", false, &["MetaLeft"])
        })
    })?;
    Ok(json!({"pid": pid, "clipboardRestored": restored}))
}

#[cfg(target_os = "linux")]
fn paste_into_editor(options: Value, cancel: CancellationToken) -> Result<Value, String> {
    let req: PasteOptions = options_as(options)?;
    let text = match req.format {
        PasteFormat::Text if req.plain_text.is_none() => req.text,
        PasteFormat::Text => return Err("desktop.paste plainText requires format html".into()),
        PasteFormat::Html => req
            .plain_text
            .ok_or("Hyprland paste requires plainText for HTML")?,
    };
    let (pid, delivery) = ax::insert_text(&req.target, &text, || cancel.is_cancelled())?;
    Ok(json!({"pid":pid,"delivery":delivery,"clipboardRestored":true}))
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Observation {
    #[serde(default)]
    duration_ms: f64,
    interval_ms: Option<f64>,
    image_budget: Option<usize>,
    max_dimension: Option<NonZeroU32>,
    crop: Option<screen::DesktopRect>,
    #[serde(default)]
    preserve_input_boundaries: bool,
}

impl Observation {
    fn duration(&self) -> Result<Duration, String> {
        if !(0.0..=30_000.0).contains(&self.duration_ms) {
            return Err("Observation duration must be between 0 and 30000 ms".into());
        }
        Ok(Duration::from_secs_f64(self.duration_ms / 1000.0))
    }

    fn interval(&self, duration: Duration) -> Result<Duration, String> {
        let ms = self.interval_ms.unwrap_or(100.0);
        if !(16.0..=30_000.0).contains(&ms) {
            return Err("Observation interval must be between 16 and 30000 ms".into());
        }
        let spacing =
            Duration::from_nanos(duration.as_nanos().div_ceil(u128::from(MAX_FRAMES - 1)) as u64);
        Ok(Duration::from_secs_f64(ms / 1000.0).max(spacing))
    }

    fn budget(&self) -> Result<usize, String> {
        let budget = self.image_budget.unwrap_or(6);
        if !(1..=12).contains(&budget) {
            return Err("Observation image budget must be between 1 and 12".into());
        }
        Ok(budget)
    }
}

fn options_as<T: serde::de::DeserializeOwned>(options: Value) -> Result<T, String> {
    serde_json::from_value(options).map_err(|error| format!("Invalid operation options: {error}"))
}

async fn blocking<T: Send + 'static>(
    operation: impl FnOnce() -> Result<T, String> + Send + 'static,
) -> Result<T, String> {
    spawn_blocking(operation)
        .await
        .map_err(|error| format!("Desktop worker failed: {error}"))?
}

async fn wait_for_window_restore<F>(
    cancel: &CancellationToken,
    mut observe: impl FnMut() -> F,
) -> Result<Value, String>
where
    F: Future<Output = Result<WindowRestoreObservation, String>>,
{
    let deadline = Instant::now() + WINDOW_RESTORE_TIMEOUT;
    loop {
        let observed = observe().await?;
        let now = Instant::now();
        if !matches!(observed, WindowRestoreObservation::Pending(_)) || now >= deadline {
            return Ok(observed.into_result());
        }
        tokio::select! {
            biased;
            _ = cancel.cancelled() => return Err("Window restoration wait was cancelled".into()),
            _ = sleep_until((now + WINDOW_RESTORE_INTERVAL).min(deadline)) => {}
        }
    }
}

#[cfg(test)]
mod window_restore_tests;
