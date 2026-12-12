#![cfg(target_os = "macos")]

//! macOS Accessibility access for UI reads, actions and insertion focus checks.
//!
//! The application owns its tree and can change it during a read. An AX read
//! returns the window and focus that were observed and indicates when limits
//! or a changing tree prevented traversal of all descendants.
//! References retain native element identities because tree paths can point
//! to different controls after a reordering. The platform owns the live
//! element and may invalidate the identity at any time.

mod menu_bar;
mod native;
mod text_selection;
mod window_id;
mod window_restore;

use std::collections::{HashMap, VecDeque};
use std::sync::{OnceLock, mpsc};
use std::thread;

use objc2::rc::{Retained, autoreleasepool};
use objc2_app_kit::{NSRunningApplication, NSWorkspace};
use objc2_core_foundation::{CFBoolean, CFNumber, CFString, CFType};
use objc2_foundation::NSString;
use selvedge_rules::accessibility;
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

pub use menu_bar::read_menu_bar;
use native::{Attributes, Element};
pub use text_selection::select_text;
pub use window_id::{InputProcess, InputWindow, InputWindowError, input_process, input_window};
use window_id::{WindowInfo, WindowInput};
pub use window_restore::{WindowRestoreAttempt, WindowRestoreObservation, request_window_restore};

type Job = Box<dyn FnOnce(&mut Accessibility) + Send>;

/// Return the app receiving keyboard events even if AX access is disabled.
pub fn frontmost_pid() -> Result<i32, String> {
    autoreleasepool(|_| {
        let application = frontmost_application()?;
        Ok(application.processIdentifier())
    })
}

/// Read the current window and focus. Bounds are per call. The root is at
/// depth zero, and the focused element is also returned independently of the
/// window traversal limits.
pub fn read_ui(options: &Value) -> Result<Value, String> {
    let options: ReadOptions = decode(options, "readUI")?;
    let (limits, fields) = options.tree.validate("readUI")?;
    submit(move |accessibility| {
        let selection = match (options.pid, options.window_id) {
            (None, None) => WindowSelection::Frontmost,
            (Some(pid), None) => WindowSelection::Application(pid),
            (None, Some(id)) => WindowSelection::Window(id),
            (Some(_), Some(_)) => return Err("readUI accepts either pid or windowId".into()),
        };
        accessibility.read(selection, limits, fields)
    })
}

/// Read a fresh subtree rooted at a previously observed native AX identity.
pub fn read_element(options: &Value) -> Result<Value, String> {
    #[derive(Deserialize)]
    struct Request {
        target: String,
        page: Option<ChildPage>,
        #[serde(flatten)]
        tree: TreeOptions,
    }
    let options: Request = decode(options, "readElement")?;
    let target = Target::parse(&options.target)?;
    if let Some(page) = &options.page
        && (!(1..=500).contains(&page.limit)
            || options.tree.max_depth.is_some()
            || options.tree.max_nodes.is_some())
    {
        return Err(
            "A direct child page takes a limit from 1 to 500, without tree traversal limits".into(),
        );
    }
    let (limits, fields) = options.tree.validate("readElement")?;
    submit(move |accessibility| {
        let retained = accessibility.target(target)?;
        let element = retained.element.clone();
        let application = retained.application.clone();
        let window_id = retained.window_id;
        let pid = application.processIdentifier();
        let mut read = TreeRead::new(
            application,
            &mut accessibility.next_target,
            &accessibility.attributes,
            limits,
            fields,
            None,
        );
        let result = if let Some(page) = options.page {
            read.child_page(element, pid, page)?
        } else {
            let root = read.tree(element, 0).map_err(|error| error.to_string())?;
            json!({ "pid": pid, "root": root, "truncated": read.truncated })
        };
        for target in read.targets.values_mut() {
            target.window_id = window_id;
        }
        let targets = read.targets;
        accessibility.retain_targets(targets);
        Ok(result)
    })
}

/// List normal compositor windows of an application without changing focus.
pub fn list_windows(options: &Value) -> Result<Value, String> {
    let options: ListOptions = decode(options, "listWindows")?;
    autoreleasepool(|_| {
        let pids = match (options.pid, options.bundle_id) {
            (Some(pid), None) => vec![pid],
            (None, Some(bundle_id)) if !bundle_id.is_empty() => {
                let bundle_id = NSString::from_str(&bundle_id);
                NSRunningApplication::runningApplicationsWithBundleIdentifier(&bundle_id)
                    .to_vec()
                    .into_iter()
                    .filter(|application| !application.isTerminated())
                    .map(|application| application.processIdentifier())
                    .collect()
            }
            _ => return Err("listWindows requires either pid or a nonempty bundleId".into()),
        };
        let windows: Vec<_> = WindowInfo::list()
            .ok_or("macOS did not provide a window list")?
            .into_iter()
            .filter(|window| pids.contains(&window.pid))
            .collect();
        Ok(json!({ "windows": windows }))
    })
}

/// Apply a native action or set a writable AXValue attribute. The target
/// must be a live reference returned by read_ui.
pub fn perform_ui_action(options: &Value) -> Result<Value, String> {
    perform_ui_action_cancellable(options, || false)
}

// NSOpenPanel's filename AXOpen can return an error and leave the directory
// unchanged. Its Open button operates on the list's actual selection.
fn open_selected_panel_row(
    file: &native::Element,
    button: &native::Element,
    path: &str,
    cancelled: &impl Fn() -> bool,
) -> Result<Option<native::Error>, String> {
    let native_error = |e: native::Error| e.to_string();
    let same_panel = || -> Result<bool, native::Error> {
        let Some(panel) = native::ancestor(file, "AXSheet")? else {
            return Ok(false);
        };
        Ok(native::identified(&panel, "open-panel")?
            && native::identified(button, "OKButton")?
            && native::ancestor(button, "AXSheet")?.as_ref() == Some(&panel))
    };
    let row = native::ancestor(file, "AXRow")
        .map_err(native_error)?
        .ok_or("File row no longer available")?;
    let table = native::element_attribute(&row, "AXParent")
        .map_err(native_error)?
        .ok_or("File list no longer available")?;
    if !same_panel().map_err(native_error)?
        || !native::matches_file_path(file, path).map_err(native_error)?
        || !native::settable(&row, "AXSelected").map_err(native_error)?
        || cancelled()
    {
        return Err("Cannot select the verified file in its open panel".into());
    }
    native::select_row(&row).map_err(native_error)?;
    let limit = std::time::Instant::now() + std::time::Duration::from_millis(600);
    loop {
        if cancelled() {
            return Err("File selection was cancelled before confirmation".into());
        }
        if native::sole_selected_row(&table, &row).map_err(native_error)?
            && native::enabled(button).map_err(native_error)? == Some(true)
        {
            break;
        }
        if std::time::Instant::now() >= limit {
            return Err("The file row was not the sole enabled selection".into());
        }
        thread::sleep(std::time::Duration::from_millis(15));
    }
    let selected = native::ancestor(file, "AXRow")
        .map_err(native_error)?
        .as_ref()
        == Some(&row)
        && native::element_attribute(&row, "AXParent")
            .map_err(native_error)?
            .as_ref()
            == Some(&table)
        && native::sole_selected_row(&table, &row).map_err(native_error)?;
    if !accessibility::panel_confirm_for(
        same_panel().map_err(native_error)?,
        selected,
        native::matches_file_path(file, path).map_err(native_error)?,
        cancelled(),
    ) {
        return Err("The panel selection changed before confirmation".into());
    }
    Ok(native::perform_action(button, "AXPress").err())
}

/// Destination of a retained reference, scoped to its observed window when known.
pub fn action_destination(target: &str) -> Result<(InputProcess, Option<u32>), String> {
    let target = Target::parse(target)?;
    submit(move |accessibility| {
        let retained = accessibility.target(target)?;
        Ok((
            input_process(retained.application.processIdentifier())?,
            retained.window_id,
        ))
    })
}

/// Resolve the same window that a new process-directed keyboard plan would use.
pub fn keyboard_window(pid: i32) -> Option<u32> {
    submit(move |_| {
        let app = native::application(pid);
        let Some(window) = current_window(&app).map_err(|error| error.to_string())? else {
            return Ok(None);
        };
        let attributes = Attributes::new(|name| matches!(name, "position" | "size" | "title"));
        let observed = attributes
            .read(&window)
            .map_err(|error| error.to_string())?;
        let matched =
            WindowInfo::list().and_then(|windows| window_id::find(&windows, pid, &observed).id());
        Ok(matched)
    })
    .ok()
    .flatten()
}

pub fn perform_ui_action_cancellable(
    options: &Value,
    cancelled: impl Fn() -> bool + Send + 'static,
) -> Result<Value, String> {
    let options: ActionOptions = decode(options, "performUIAction")?;
    if options.expected_file_path.is_some() && options.action != "AXOpen" {
        return Err("expectedFilePath requires AXOpen".into());
    }
    if options.open_panel_button.is_some() && options.expected_file_path.is_none() {
        return Err("openPanelButton requires expectedFilePath".into());
    }
    let target = Target::parse(&options.target)?;
    submit(move |accessibility| {
        let retained = accessibility.target(target)?;
        let pid = retained.application.processIdentifier();
        let element = &retained.element;
        if options.action == "AXSetValue" {
            let value = options
                .value
                .as_ref()
                .ok_or("AXSetValue requires a string, number, or boolean value")?;
            let value = SetValue::parse(value)?;
            if !native::settable(element, "AXValue").map_err(|error| error.to_string())? {
                return Err("the target does not expose a writable AXValue".into());
            }
            let web = native::is_web_editor(element).map_err(|e| e.to_string())?;
            if web && !native::editor_focused(element).map_err(|e| e.to_string())? {
                if !native::settable(element, "AXFocused").map_err(|e| e.to_string())? {
                    return Err("The web editor does not expose writable AXFocused".into());
                }
                if cancelled() {
                    return Err("Input was cancelled before focus".into());
                }
                native::focus_editor(element).map_err(|e| e.to_string())?;
                let limit = std::time::Instant::now() + std::time::Duration::from_millis(350);
                while !native::editor_focused(element).map_err(|e| e.to_string())? {
                    if cancelled() || std::time::Instant::now() >= limit {
                        return Err(
                            "Web editor focus was not confirmed before value dispatch".into()
                        );
                    }
                    thread::sleep(std::time::Duration::from_millis(10));
                }
            }
            let focused = web && native::editor_focused(element).map_err(|e| e.to_string())?;
            if !accessibility::editor_value_dispatch(web, focused, cancelled()) {
                return Err("Value dispatch cancelled or the web editor lost focus".into());
            }
            native::set_value(element, value.as_cf()).map_err(|error| error.to_string())?;
        } else {
            // DEFENSE: An action advertised during readUI can disappear as
            // the application changes, so check the live list before invoking it.
            if !native::actions(element)
                .map_err(|error| error.to_string())?
                .contains(&options.action)
            {
                return Err(format!("the target does not expose {}", options.action));
            }
            if let Some(expected) = options.expected_file_path {
                let same_file =
                    native::matches_file_path(element, &expected).map_err(|e| e.to_string())?;
                if !accessibility::file_open_dispatch(same_file, cancelled()) {
                    return Err(
                        "The action was cancelled or the file row changed before opening".into(),
                    );
                }
                let dispatch_error = if let Some(button_reference) = options.open_panel_button {
                    let button = accessibility.target(Target::parse(&button_reference)?)?;
                    if button.application.processIdentifier() != pid {
                        return Err("The file and confirmation button have different owners".into());
                    }
                    open_selected_panel_row(element, &button.element, &expected, &cancelled)?
                } else {
                    native::perform_action(element, &options.action).err()
                };
                if let Some(error) = dispatch_error {
                    return Ok(
                        json!({"pid":pid,"target":target.name(),"action":options.action,"nativeError":error.to_string()}),
                    );
                }
            } else {
                native::perform_action(element, &options.action)
                    .map_err(|error| error.to_string())?;
            }
        }
        Ok(json!({ "pid": pid, "target": options.target, "action": options.action }))
    })
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub enum TextDelivery {
    AccessibilitySelection,
    FocusedProcess,
    NoOp,
}

/// Verify that the requested editable control owns the application's keyboard
/// focus. Send the text to that element if it exposes a writable selection.
/// Standard AppKit fields can expose a writable value and no selection setter.
/// For those controls, the sender posts text to the checked process.
/// KNOWN LIMITATION: Focus is sampled in a separate native call. An
/// element-directed write retains its destination if focus changes, while a
/// process-directed event is routed by the application's focus on delivery.
pub fn insert_text(
    options: &Value,
    send: impl FnOnce(i32, &str) -> Result<(), String> + Send + 'static,
) -> Result<(i32, TextDelivery), String> {
    let options: TextOptions = decode(options, "insertText")?;
    let target = Target::parse(&options.target)?;
    submit(move |accessibility| {
        let retained = accessibility.target(target)?;
        let element = &retained.element;
        let (pid, selection_writable) = retained.focused_editor()?;
        let delivery = if options.text.is_empty() {
            TextDelivery::NoOp
        } else if selection_writable {
            native::replace_selected_text(element, &CFString::from_str(&options.text))
                .map_err(|error| error.to_string())?;
            TextDelivery::AccessibilitySelection
        } else {
            send(pid, &options.text)?;
            TextDelivery::FocusedProcess
        };
        Ok((pid, delivery))
    })
}

/// Runs a process-directed paste shortcut immediately after checking the live editor.
pub fn paste_into_editor(
    target: String,
    send: impl FnOnce(i32) -> Result<(), String> + Send + 'static,
) -> Result<i32, String> {
    let target = Target::parse(&target)?;
    submit(move |accessibility| {
        let (pid, _) = accessibility.target(target)?.focused_editor()?;
        send(pid)?;
        Ok(pid)
    })
}

fn decode<T: serde::de::DeserializeOwned>(options: &Value, function: &str) -> Result<T, String> {
    serde_json::from_value(options.clone()).map_err(|error| format!("{function}: {error}"))
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct ReadOptions {
    pid: Option<i32>,
    window_id: Option<u32>,
    #[serde(flatten)]
    tree: TreeOptions,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct TreeOptions {
    max_depth: Option<usize>,
    max_nodes: Option<usize>,
    fields: Option<Vec<String>>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct ListOptions {
    pid: Option<i32>,
    bundle_id: Option<String>,
}

enum WindowSelection {
    Frontmost,
    Application(i32),
    Window(u32),
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct ActionOptions {
    expected_file_path: Option<String>,
    open_panel_button: Option<String>,
    target: String,
    action: String,
    value: Option<Value>,
}

#[derive(Deserialize)]
struct TextOptions {
    target: String,
    text: String,
}

struct ReadLimits {
    depth: usize,
    nodes: usize,
}

struct ReadFields(Option<Vec<String>>);

impl ReadFields {
    fn new(function: &str, fields: Option<Vec<String>>) -> Result<Self, String> {
        if let Some(fields) = &fields {
            for field in fields {
                if !matches!(field.as_str(), "actions" | "settable" | "childCount")
                    && !native::is_attribute(field)
                {
                    return Err(format!("Unknown {function} field: {field}"));
                }
            }
        }
        Ok(Self(fields))
    }

    fn includes(&self, field: &str) -> bool {
        self.0
            .as_ref()
            .is_none_or(|fields| fields.iter().any(|selected| selected == field))
    }
}

impl TreeOptions {
    fn validate(self, function: &str) -> Result<(ReadLimits, ReadFields), String> {
        let depth = self.max_depth.unwrap_or(6);
        let nodes = self.max_nodes.unwrap_or(120);
        // DEFENSE: Callers set traversal limits through JSON. A depth bound
        // keeps recursion finite; a node bound limits IPC and response size.
        if depth > 32 || !(1..=500).contains(&nodes) {
            return Err(format!(
                "{function} requires maxDepth from 0 to 32 and maxNodes from 1 to 500"
            ));
        }
        Ok((
            ReadLimits { depth, nodes },
            ReadFields::new(function, self.fields)?,
        ))
    }
}

enum SetValue {
    String(objc2_core_foundation::CFRetained<CFString>),
    Number(objc2_core_foundation::CFRetained<CFNumber>),
    Bool(&'static CFBoolean),
}

impl SetValue {
    fn parse(value: &Value) -> Result<Self, String> {
        match value {
            Value::String(value) => Ok(Self::String(CFString::from_str(value))),
            Value::Bool(value) => Ok(Self::Bool(CFBoolean::new(*value))),
            Value::Number(value) => {
                let number = if let Some(integer) = value.as_i64() {
                    CFNumber::new_i64(integer)
                } else if value.is_f64() {
                    CFNumber::new_f64(value.as_f64().expect("finite JSON float"))
                } else {
                    // DEFENSE: JSON permits unsigned integers outside the
                    // signed Core Foundation range. Rounding would set a different value.
                    return Err("AXSetValue integer exceeds the signed 64-bit range".into());
                };
                Ok(Self::Number(number))
            }
            _ => Err("AXSetValue requires a string, number, or boolean value".into()),
        }
    }

    fn as_cf(&self) -> &CFType {
        match self {
            Self::String(value) => value.as_ref(),
            Self::Number(value) => value.as_ref(),
            Self::Bool(value) => (*value).as_ref(),
        }
    }
}

#[derive(Clone, Copy, Hash, PartialEq, Eq)]
struct Target(u64);

impl Target {
    fn parse(value: &str) -> Result<Self, String> {
        value
            .strip_prefix("ax-")
            .and_then(|value| value.parse().ok())
            .map(Self)
            .ok_or_else(|| {
                "target must be a reference returned by readUI or desktop.readMenuBar".into()
            })
    }

    fn name(self) -> String {
        format!("ax-{}", self.0)
    }
}

fn submit<T: Send + 'static>(
    operation: impl FnOnce(&mut Accessibility) -> Result<T, String> + Send + 'static,
) -> Result<T, String> {
    static WORKER: OnceLock<Result<mpsc::Sender<Job>, String>> = OnceLock::new();
    let worker = WORKER.get_or_init(|| {
        let (jobs, pending) = mpsc::channel::<Job>();
        thread::Builder::new()
            .name("macos-accessibility".into())
            .spawn(move || {
                let mut accessibility = Accessibility::new();
                for job in pending {
                    autoreleasepool(|_| job(&mut accessibility));
                }
            })
            .map_err(|error| format!("could not start macOS Accessibility worker: {error}"))?;
        Ok(jobs)
    });
    let worker = worker.as_ref().map_err(Clone::clone)?;
    let (reply, result) = mpsc::sync_channel(1);
    worker
        .send(Box::new(move |accessibility| {
            let result = accessibility
                .require_access()
                .and_then(|()| operation(accessibility));
            // A disconnected caller no longer needs this result.
            let _ = reply.send(result);
        }))
        .map_err(|_| "macOS Accessibility worker stopped")?;
    result
        .recv()
        .map_err(|_| "macOS Accessibility worker stopped")?
}

struct RetainedTarget {
    // Retain the process identity along with its element so that a PID
    // reused after app termination does not validate a stale target.
    application: Retained<NSRunningApplication>,
    element: Element,
    window_id: Option<u32>,
}

impl RetainedTarget {
    fn focused_editor(&self) -> Result<(i32, bool), String> {
        let pid = self.application.processIdentifier();
        let element = &self.element;
        let role = native::role(element).map_err(|error| error.to_string())?;
        let text_role = matches!(
            role.as_deref(),
            Some("AXTextField" | "AXTextArea" | "AXComboBox")
        );
        let selection_writable =
            native::settable(element, native::SELECTED_TEXT).map_err(|error| error.to_string())?;
        let writable = selection_writable
            || native::settable(element, "AXValue").map_err(|error| error.to_string())?;
        let enabled = native::enabled(element).map_err(|error| error.to_string())?;
        let focused = native::element_attribute(&native::application(pid), "AXFocusedUIElement")
            .map_err(|error| error.to_string())?;
        accessibility::authorize_background_insertion(
            text_role,
            writable,
            enabled == Some(false),
            focused.as_deref() == Some(&**element),
        )?;
        Ok((pid, selection_writable))
    }
}

struct Accessibility {
    next_target: u64,
    reads: VecDeque<HashMap<Target, RetainedTarget>>,
    attributes: Attributes,
    timeout_configured: bool,
}

impl Accessibility {
    fn new() -> Self {
        Self {
            next_target: 0,
            reads: VecDeque::new(),
            attributes: Attributes::new(|name| !matches!(name, "filePath" | "filename")),
            timeout_configured: false,
        }
    }

    fn require_access(&mut self) -> Result<(), String> {
        native::require_permission()?;
        if !self.timeout_configured {
            native::configure_timeout().map_err(|error| error.to_string())?;
            self.timeout_configured = true;
        }
        Ok(())
    }

    fn target(&self, target: Target) -> Result<&RetainedTarget, String> {
        let (age, target) = self
            .reads
            .iter()
            .rev()
            .enumerate()
            .find_map(|(age, read)| read.get(&target).map(|target| (age, target)))
            .ok_or("the accessibility reference expired or was never returned by readUI or desktop.readMenuBar")?;
        // DEFENSE: A retained AX handle does not keep the application running.
        if !accessibility::reference_live(age, target.application.isTerminated()) {
            return Err("the accessibility reference is no longer live".into());
        }
        Ok(target)
    }

    fn read(
        &mut self,
        selection: WindowSelection,
        limits: ReadLimits,
        fields: ReadFields,
    ) -> Result<Value, String> {
        let (requested, application) = match selection {
            WindowSelection::Frontmost => (None, frontmost_application()?),
            WindowSelection::Application(pid) => (None, running_application(pid)?),
            WindowSelection::Window(id) => {
                // DEFENSE: An app can quit after Core Graphics reports its window.
                let Some(application) =
                    WindowInfo::lookup(id).and_then(|window| running_application(window.pid).ok())
                else {
                    return Ok(json!({
                        "pid": null, "window": null, "focused": null, "truncated": false,
                        "windowInput": WindowInput::Unavailable { window_id: id },
                    }));
                };
                (Some(id), application)
            }
        };
        let pid = application.processIdentifier();
        let ax = native::application(pid);
        let (window, mut window_input, mut diagnostics) = match requested {
            Some(id) => {
                let windows = WindowInfo::list().ok_or("macOS did not provide a window list")?;
                let matched = exact_window(&ax, &windows, pid, id)?;
                (matched.element, matched.input, matched.diagnostics)
            }
            None => (
                current_window(&ax).map_err(|error| error.to_string())?,
                WindowInput::Unmatched,
                None,
            ),
        };
        let focused = native::element_attribute(&ax, "AXFocusedUIElement")
            .map_err(|error| error.to_string())?;
        let focused = match (&window, focused) {
            (_, focused) if requested.is_none() => focused,
            (Some(window), Some(focused)) => {
                let in_window = *focused == **window
                    || native::containing_window(&focused)
                        .map_err(|error| error.to_string())?
                        .as_ref()
                        .is_some_and(|owner| **owner == **window);
                in_window.then_some(focused)
            }
            _ => None,
        };
        let window_attributes = fields.0.as_ref().map(|_| {
            Attributes::new(|name| {
                matches!(name, "role" | "position" | "size" | "title") || fields.includes(name)
            })
        });
        let mut read = TreeRead::new(
            application,
            &mut self.next_target,
            &self.attributes,
            limits,
            fields,
            window_attributes.as_ref(),
        );
        let selected = window.is_some();
        let mut window = window
            .map(|window| read.tree(window, 0))
            .transpose()
            .map_err(|error| error.to_string())?
            .flatten();
        if let Some(Value::Object(window)) = &mut window {
            let windows = WindowInfo::list().ok_or("macOS did not provide a window list")?;
            window_input = window_id::find(&windows, pid, window);
            if matches!(window_input, WindowInput::Unmatched) {
                diagnostics = Some(window_id::unmatched_diagnostics(
                    &windows,
                    pid,
                    requested,
                    std::slice::from_ref(window),
                ));
            }
            if let WindowInput::Ready { window_id } = window_input {
                window.insert("windowId".into(), json!(window_id));
            }
            for field in ["position", "size", "title"] {
                if !read.fields.includes(field) {
                    window.remove(field);
                }
            }
        }
        for target in read.targets.values_mut() {
            target.window_id = window_input.id();
        }
        let mut focused = focused
            .map(|focused| read.describe(focused, false))
            .transpose()
            .map_err(|error| error.to_string())?
            .flatten();
        if let Some(id) = requested
            && let Some(name) = focused
                .as_ref()
                .and_then(|node| node.get("target"))
                .and_then(Value::as_str)
            && let Ok(target) = Target::parse(name)
            && let Some(target) = read.targets.get_mut(&target)
        {
            target.window_id = Some(id);
        }
        // DEFENSE: The selected AX window can move or disappear while its tree is read.
        if let Some(id) = requested
            && selected
            && window_input.id() != Some(id)
        {
            window = None;
            focused = None;
            read.targets.clear();
            if !matches!(window_input, WindowInput::Ambiguous) {
                window_input = WindowInput::Unavailable { window_id: id };
            }
        }
        if requested.is_none() && !selected {
            let windows = WindowInfo::list();
            diagnostics = Some(window_id::unmatched_diagnostics(
                windows.as_deref().unwrap_or_default(),
                pid,
                None,
                &[],
            ));
        }
        let mut result = json!({
            "pid": pid,
            "window": window,
            "focused": focused,
            "truncated": read.truncated,
            "windowInput": window_input,
        });
        if let Some(diagnostics) = diagnostics {
            result["windowDiagnostics"] = diagnostics;
        }
        let targets = read.targets;
        self.retain_targets(targets);
        Ok(result)
    }

    fn retain_targets(&mut self, targets: HashMap<Target, RetainedTarget>) {
        self.reads.push_back(targets);
        if !accessibility::retained_read(self.reads.len() - 1) {
            self.reads.pop_front();
        }
    }
}

fn current_window(application: &Element) -> Result<Option<Element>, native::Error> {
    // Inactive applications can lack a focused window. The main window
    // identifies their primary document without changing OS focus.
    for name in ["AXFocusedWindow", "AXMainWindow"] {
        if let Some(window) = native::element_attribute(application, name)? {
            return Ok(Some(window));
        }
    }
    // An application with no primary window can still expose one concrete
    // candidate, for example a single window belonging to a background app.
    native::only_window(application)
}

fn running_application(pid: i32) -> Result<Retained<NSRunningApplication>, String> {
    NSRunningApplication::runningApplicationWithProcessIdentifier(pid)
        .filter(|application| pid > 0 && !application.isTerminated())
        .ok_or_else(|| format!("no running application with PID {pid}"))
}

struct ExactWindow {
    element: Option<Element>,
    input: WindowInput,
    diagnostics: Option<Value>,
}

fn exact_window(
    application: &Element,
    windows: &[WindowInfo],
    pid: i32,
    id: u32,
) -> Result<ExactWindow, String> {
    let attributes = Attributes::new(|name| matches!(name, "position" | "size" | "title"));
    let mut selected = None;
    let mut status = WindowInput::Unmatched;
    let mut accessibility_windows = Vec::new();
    for element in native::windows(application).map_err(|error| error.to_string())? {
        let fields = match attributes.read(&element) {
            // DEFENSE: AXWindows can include an element closed before its attributes are read.
            Err(error) if error.is_invalid_element() => continue,
            result => result.map_err(|error| error.to_string())?,
        };
        let matched = window_id::find(windows, pid, &fields);
        if matched.id() == Some(id) {
            if selected.is_some() || matches!(status, WindowInput::Ambiguous) {
                status = WindowInput::Ambiguous;
                break;
            }
            status = matched;
            selected = Some(element);
        } else if matches!(matched, WindowInput::Ambiguous)
            && window_id::may_match(windows, pid, id, &fields)
        {
            status = WindowInput::Ambiguous;
        }
        accessibility_windows.push(fields);
    }
    if matches!(status, WindowInput::Ambiguous) {
        selected = None;
    }
    let diagnostics = matches!(status, WindowInput::Unmatched)
        .then(|| window_id::unmatched_diagnostics(windows, pid, Some(id), &accessibility_windows));
    Ok(ExactWindow {
        element: selected,
        input: status,
        diagnostics,
    })
}

fn frontmost_application() -> Result<Retained<NSRunningApplication>, String> {
    NSWorkspace::sharedWorkspace()
        .frontmostApplication()
        .filter(|application| !application.isTerminated() && application.processIdentifier() > 0)
        .ok_or_else(|| "no application currently receives keyboard events".into())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ChildPage {
    offset: usize,
    limit: usize,
}

struct TreeRead<'a> {
    application: Retained<NSRunningApplication>,
    next_target: &'a mut u64,
    all_attributes: &'a Attributes,
    selected_attributes: Option<Attributes>,
    window_attributes: Option<&'a Attributes>,
    fields: ReadFields,
    targets: HashMap<Target, RetainedTarget>,
    remaining: usize,
    max_depth: usize,
    truncated: bool,
}

impl<'a> TreeRead<'a> {
    fn new(
        application: Retained<NSRunningApplication>,
        next_target: &'a mut u64,
        all_attributes: &'a Attributes,
        limits: ReadLimits,
        fields: ReadFields,
        window_attributes: Option<&'a Attributes>,
    ) -> Self {
        let selected_attributes = fields
            .0
            .as_ref()
            .map(|_| Attributes::new(|name| name == "role" || fields.includes(name)));
        Self {
            application,
            next_target,
            all_attributes,
            selected_attributes,
            window_attributes,
            fields,
            targets: HashMap::new(),
            remaining: limits.nodes,
            max_depth: limits.depth,
            truncated: false,
        }
    }

    fn describe(
        &mut self,
        element: Element,
        window_root: bool,
    ) -> Result<Option<serde_json::Map<String, Value>>, native::Error> {
        match self.describe_live(element, window_root) {
            // DEFENSE: Applications can delete an element after its parent
            // was observed. Mark the result incomplete when that occurs.
            Err(error) if error.is_invalid_element() => {
                self.truncated = true;
                Ok(None)
            }
            result => result.map(Some),
        }
    }

    fn describe_live(
        &mut self,
        element: Element,
        window_root: bool,
    ) -> Result<serde_json::Map<String, Value>, native::Error> {
        let attributes = self
            .selected_attributes
            .as_ref()
            .unwrap_or(self.all_attributes);
        let attributes = if window_root {
            self.window_attributes.unwrap_or(attributes)
        } else {
            attributes
        };
        let mut node = attributes.read(&element)?;
        let include_actions = self.fields.includes("actions");
        let include_settable = self.fields.includes("settable");
        if include_actions || include_settable {
            let settable = native::optional_metadata(native::settable(&element, "AXValue"))?;
            if include_actions {
                let actions = native::optional_metadata(native::actions(&element))?;
                if let Some(mut actions) = actions {
                    if settable == Some(true) {
                        actions.push("AXSetValue".into());
                    }
                    node.insert("actions".into(), json!(actions));
                } else if settable == Some(true) {
                    node.insert("actions".into(), json!(["AXSetValue"]));
                }
            }
            if include_settable && let Some(settable) = settable {
                node.insert("settable".into(), json!(settable));
            }
        }
        let target = Target(*self.next_target);
        *self.next_target += 1;
        self.targets.insert(
            target,
            RetainedTarget {
                application: self.application.clone(),
                element,
                window_id: None,
            },
        );
        node.insert("target".into(), json!(target.name()));
        Ok(node)
    }

    fn child_page(&mut self, element: Element, pid: i32, page: ChildPage) -> Result<Value, String> {
        let count = native::child_count(&element).map_err(|e| e.to_string())?;
        if page.offset > count {
            return Err("Child offset exceeds the current list size".into());
        }
        let end = accessibility::child_page_end(count, page.offset, page.limit);
        let parent = self
            .describe_live(element.clone(), false)
            .map_err(|e| e.to_string())?;
        let mut children = Vec::with_capacity(end - page.offset);
        if end > page.offset {
            let elements = native::children(&element, page.offset, end - page.offset)
                .map_err(|e| e.to_string())?
                .ok_or("The direct child list changed during the read")?;
            for child in elements {
                let mut row = self
                    .describe_live(child.clone(), false)
                    .map_err(|e| e.to_string())?;
                if self.fields.0.is_some() && self.fields.includes("childCount") {
                    row.insert(
                        "childCount".into(),
                        json!(native::child_count(&child).map_err(|e| e.to_string())?),
                    );
                }
                children.push(row);
            }
        }
        if children.len() != end - page.offset
            || native::child_count(&element).map_err(|e| e.to_string())? != count
        {
            return Err("The direct child list changed during the read".into());
        }
        Ok(
            json!({"pid":pid, "parent":parent["target"], "children":children,
            "total":count, "nextOffset":(end < count).then_some(end)}),
        )
    }

    fn tree(&mut self, element: Element, depth: usize) -> Result<Option<Value>, native::Error> {
        let Some(mut node) = self.describe(element.clone(), depth == 0)? else {
            return Ok(None);
        };
        self.remaining -= 1;
        let count = native::child_count(&element);
        if let Ok(count) = count
            && self.fields.0.is_some()
            && self.fields.includes("childCount")
        {
            node.insert("childCount".into(), json!(count));
        }
        match count.and_then(|count| self.descendants(&element, depth, count)) {
            Ok(children) => node.insert("children".into(), Value::Array(children)),
            // DEFENSE: A node can vanish after its attributes were read and
            // before the descendant query reaches the application.
            Err(error) if error.is_invalid_element() => {
                self.truncated = true;
                node.insert("children".into(), json!([]))
            }
            Err(error) => return Err(error),
        };
        Ok(Some(Value::Object(node)))
    }

    fn descendants(
        &mut self,
        element: &Element,
        depth: usize,
        count: usize,
    ) -> Result<Vec<Value>, native::Error> {
        if count == 0 {
            return Ok(Vec::new());
        }
        if depth == self.max_depth || self.remaining == 0 {
            self.truncated = true;
            return Ok(Vec::new());
        }
        let Some(elements) = native::children(element, 0, self.remaining.min(count))? else {
            self.truncated = true;
            return Ok(Vec::new());
        };
        self.truncated |= elements.len() < count;
        let mut children = Vec::new();
        for child in elements {
            if self.remaining == 0 {
                self.truncated = true;
                break;
            }
            if let Some(child) = self.tree(child, depth + 1)? {
                children.push(child);
            }
        }
        Ok(children)
    }
}
