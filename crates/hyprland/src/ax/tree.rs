use super::{
    InputProcess, active_id,
    bus::{self, Element, Role, State},
    input_process,
};
use crate::{Window, windows};
use gio::glib::Variant;
use selvedge_rules::accessibility;
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    collections::{HashMap, VecDeque},
    sync::{Mutex, MutexGuard},
    time::{Duration, Instant},
};

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct Read {
    pid: Option<i32>,
    window_id: Option<u32>,
    target: Option<String>,
    max_depth: Option<usize>,
    max_nodes: Option<usize>,
    fields: Option<Vec<String>>,
    page: Option<Page>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Page {
    offset: usize,
    limit: usize,
}

impl Read {
    fn parse(options: &Value, name: &str) -> Result<Self, String> {
        let r: Self =
            serde_json::from_value(options.clone()).map_err(|e| format!("{name}: {e}"))?;
        if r.max_depth.unwrap_or(6) > 32 || !(1..=500).contains(&r.max_nodes.unwrap_or(120)) {
            return Err(format!(
                "{name} requires maxDepth from 0 to 32 and maxNodes from 1 to 500"
            ));
        }
        for field in r.fields.iter().flatten() {
            if !matches!(
                field.as_str(),
                "role"
                    | "subrole"
                    | "title"
                    | "description"
                    | "value"
                    | "position"
                    | "size"
                    | "enabled"
                    | "identifier"
                    | "help"
                    | "placeholder"
                    | "actions"
                    | "settable"
                    | "childCount"
                    | "filePath"
                    | "filename"
            ) {
                return Err(format!("Unknown {name} field: {field}"));
            }
        }
        Ok(r)
    }
    fn wants(&self, field: &str) -> bool {
        self.fields
            .as_ref()
            .map_or(field != "childCount", |f| f.iter().any(|s| s == field))
    }
}

#[derive(Clone)]
pub(super) struct Target {
    pub element: Element,
    root: Element,
    pub owner: InputProcess,
    window_id: u32,
}
static READS: Mutex<VecDeque<HashMap<String, Target>>> = Mutex::new(VecDeque::new());
fn reads() -> MutexGuard<'static, VecDeque<HashMap<String, Target>>> {
    READS.lock().expect("accessibility reads")
}

fn retain(targets: HashMap<String, Target>) {
    let mut history = reads();
    history.push_back(targets);
    while !accessibility::retained_read(history.len() - 1) {
        history.pop_front();
    }
}

pub(super) fn resolve(key: &str) -> Result<(Target, Window), String> {
    let (age, t) = reads()
        .iter()
        .rev()
        .enumerate()
        .find_map(|(age, b)| Some((age, b.get(key)?.clone())))
        .ok_or("The accessibility reference expired or was never returned")?;
    if !accessibility::reference_live(age, !t.owner.is_live()) {
        return Err("The accessibility reference is no longer live".into());
    }
    let clients = windows::clients()?;
    let w = clients
        .iter()
        .find(|w| w.id() == t.window_id && w.pid == t.owner.pid() && w.available())
        .ok_or("The original window is unavailable")?;
    if match_root(w, &clients)?.as_ref() != Some(&t.root) || !t.element.under(&t.root)? {
        return Err("The element no longer belongs to the observed window".into());
    }
    Ok((t, w.clone()))
}

fn match_root(w: &Window, clients: &[Window]) -> Result<Option<Element>, String> {
    let roots = bus::roots(w.pid)?;
    let mut result = None;
    for (root, title) in &roots {
        let named = !title.is_empty() && !w.title.is_empty();
        let windows = clients
            .iter()
            .filter(|c| c.pid == w.pid && (!named || c.title == w.title))
            .count();
        let candidates = roots.iter().filter(|(_, t)| !named || t == title).count();
        if accessibility::wayland_window_pair(
            root.pid()? == w.pid,
            named && title != &w.title,
            windows,
            candidates,
        ) {
            if result.is_some() {
                return Err("Ambiguous accessible window".into());
            }
            result = Some(root.clone());
        }
    }
    Ok(result)
}

struct Tree<'a> {
    options: &'a Read,
    window: &'a Window,
    root: Element,
    owner: InputProcess,
    targets: HashMap<String, Target>,
    remaining: usize,
    truncated: bool,
    focused: Option<Value>,
    deadline: Instant,
}

impl<'a> Tree<'a> {
    fn new(options: &'a Read, window: &'a Window, root: Element) -> Result<Self, String> {
        Ok(Self {
            options,
            window,
            root,
            owner: input_process(window.pid)?,
            targets: HashMap::new(),
            remaining: options.max_nodes.unwrap_or(120),
            truncated: false,
            focused: None,
            deadline: Instant::now() + Duration::from_secs(8),
        })
    }

    fn describe(&mut self, element: &Element) -> Result<(Value, usize), String> {
        if Instant::now() > self.deadline {
            return Err("AT-SPI read timed out".into());
        }
        let props = element.properties()?;
        let count = props
            .get("ChildCount")
            .and_then(Variant::get::<i32>)
            .and_then(|n| usize::try_from(n).ok())
            .ok_or("Invalid AT-SPI child count")?;
        let state = element.state()?;
        let role = element.role()?;
        let interfaces = element.interfaces()?;
        let has = |interface: &str| {
            interfaces
                .iter()
                .any(|i| i.strip_prefix("org.a11y.atspi.") == Some(interface))
        };
        let wants = |field: &str| self.options.wants(field);
        let secure = role == Role::Password;
        let mut node = json!({"role":ax_role(role,state)});
        if secure {
            node["subrole"] = json!("AXSecureTextField");
        }
        for (field, key) in [
            ("title", "Name"),
            ("description", "Description"),
            ("identifier", "AccessibleId"),
            ("help", "HelpText"),
        ] {
            if wants(field)
                && let Some(s) = props
                    .get(key)
                    .and_then(Variant::str)
                    .filter(|s| !s.is_empty())
            {
                node[field] = json!(s);
            }
        }
        if wants("placeholder")
            && let Some(attrs) = props
                .get("Attributes")
                .and_then(Variant::get::<HashMap<String, String>>)
            && let Some(s) = attrs.get("placeholder-text")
        {
            node["placeholder"] = json!(s);
        }
        if wants("enabled") {
            node["enabled"] = json!(state.enabled());
        }
        if wants("childCount") {
            node["childCount"] = json!(count);
        }
        if (wants("size") || wants("position"))
            && has("Component")
            && let Ok(((x, y, width, height),)) =
                element.call::<((i32, i32, i32, i32),)>("Component", "GetExtents", (1u32,))
            && width > 0
            && height > 0
            && x != i32::MIN
            && y != i32::MIN
        {
            if wants("position") {
                node["position"] = json!({"x":i64::from(self.window.at[0])+i64::from(x),"y":i64::from(self.window.at[1])+i64::from(y)});
            }
            if wants("size") {
                node["size"] = json!({"width":width,"height":height});
            }
        }
        let writable = !secure
            && ((has("EditableText") && state.editable())
                || (role == Role::Slider && has("Value")));
        if wants("settable") {
            node["settable"] = json!(writable);
        }
        if wants("value") && !secure {
            if matches!(role, Role::Check | Role::Radio | Role::Switch) {
                node["value"] = json!(state.checked());
            } else if has("Text") {
                let text = element.text()?;
                if node["title"].as_str() != Some(&text) || state.editable() {
                    node["value"] = json!(text);
                }
            } else if has("Value")
                && let Ok(value) = element.property::<f64>("Value", "CurrentValue")
            {
                node["value"] = json!(value);
            }
        }
        if wants("actions") && !secure {
            let mut actions = vec![];
            if has("Action") && action_index(&element.actions()?).is_some() {
                actions.push("AXPress");
            }
            if writable {
                actions.push("AXSetValue");
            }
            node["actions"] = json!(actions);
        }
        static NEXT: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(1);
        let key = format!(
            "ax-{}",
            NEXT.fetch_add(1, std::sync::atomic::Ordering::Relaxed)
        );
        node["target"] = json!(key);
        self.targets.insert(
            key,
            Target {
                root: self.root.clone(),
                element: element.clone(),
                owner: self.owner,
                window_id: self.window.id(),
            },
        );
        if state.focused() {
            self.focused = Some(node.clone());
        }
        Ok((node, count))
    }

    fn tree(&mut self, element: &Element, depth: usize) -> Result<Value, String> {
        let (mut node, count) = self.describe(element)?;
        self.remaining -= 1;
        let mut children = vec![];
        for i in 0..count {
            if self.remaining == 0
                || depth >= self.options.max_depth.unwrap_or(6)
                || Instant::now() > self.deadline
            {
                self.truncated = true;
                break;
            }
            match element
                .child(i)
                .and_then(|child| self.tree(&child, depth + 1))
            {
                Ok(child) => children.push(child),
                Err(_) => {
                    self.truncated = true;
                    break;
                }
            }
        }
        node["children"] = Value::Array(children);
        Ok(node)
    }

    fn page(&mut self, element: &Element, page: &Page) -> Result<Value, String> {
        let (parent, count) = self.describe(element)?;
        if page.offset > count {
            return Err("Child offset exceeds the current list size".into());
        }
        let end = accessibility::child_page_end(count, page.offset, page.limit);
        let mut children = vec![];
        for i in page.offset..end {
            children.push(self.describe(&element.child(i)?)?.0);
        }
        if element
            .properties()?
            .get("ChildCount")
            .and_then(Variant::get::<i32>)
            != Some(count as i32)
        {
            return Err("The direct child list changed during the read".into());
        }
        Ok(
            json!({"pid":self.window.pid,"parent":parent["target"],"children":children,"total":count,"nextOffset":(end<count).then_some(end)}),
        )
    }

    fn finish(self) {
        retain(self.targets);
    }
}

pub(super) fn action_index(actions: &[String]) -> Option<i32> {
    actions
        .iter()
        .position(|s| {
            matches!(
                s.as_str(),
                "click" | "press" | "activate" | "toggle" | "jump" | "check" | "open"
            )
        })
        .map(|i| i as i32)
}

fn ax_role(role: Role, state: State) -> &'static str {
    match role {
        Role::Window => "AXWindow",
        Role::Dialog => "AXDialog",
        Role::Text if !state.editable() => "AXStaticText",
        Role::Text | Role::Password | Role::Entry => {
            if state.multiline() {
                "AXTextArea"
            } else {
                "AXTextField"
            }
        }
        Role::Static => "AXStaticText",
        Role::Button => "AXButton",
        Role::Check => "AXCheckBox",
        Role::Switch => "AXSwitch",
        Role::Radio | Role::Tab => "AXRadioButton",
        Role::Combo => "AXComboBox",
        Role::MenuBar => "AXMenuBar",
        Role::Menu => "AXMenu",
        Role::MenuItem => "AXMenuItem",
        Role::List => "AXList",
        Role::Row => "AXRow",
        Role::Table => "AXTable",
        Role::Cell => "AXCell",
        Role::Link => "AXLink",
        Role::Image => "AXImage",
        Role::Heading => "AXHeading",
        Role::Document => "AXWebArea",
        Role::Form => "AXForm",
        Role::Slider => "AXSlider",
        Role::ScrollArea => "AXScrollArea",
        Role::ScrollBar => "AXScrollBar",
        Role::Toolbar => "AXToolbar",
        Role::TabGroup => "AXTabGroup",
        Role::Separator => "AXSeparator",
        Role::Group => "AXGroup",
    }
}

fn find(
    root: &Element,
    deadline: Instant,
    predicate: impl Fn(&Element) -> bool,
) -> Option<Element> {
    let mut queue = VecDeque::from([root.clone()]);
    for _ in 0..500 {
        let current = queue.pop_front()?;
        if Instant::now() > deadline {
            break;
        }
        if predicate(&current) {
            return Some(current);
        }
        if let Ok(children) = current.children() {
            queue.extend(children.into_iter().take(500 - queue.len()));
        }
    }
    None
}

fn select<'a>(read: &Read, clients: &'a [Window]) -> Result<Option<&'a Window>, String> {
    if read.pid.is_some() && read.window_id.is_some() {
        return Err("readUI accepts either pid or windowId".into());
    }
    if let Some(pid) = read.pid {
        return clients
            .iter()
            .filter(|w| w.pid == pid)
            .min_by_key(|w| (w.minimized(), !w.visible, w.focus as u32))
            .map(Some)
            .ok_or_else(|| format!("no running application window with PID {pid}"));
    }
    let id = match read.window_id {
        Some(id) => id,
        None => active_id()?.ok_or("No active Hyprland window")?,
    };
    Ok(clients.iter().find(|w| w.id() == id))
}

pub fn read_ui(options: &Value) -> Result<Value, String> {
    let read = Read::parse(options, "readUI")?;
    let clients = windows::clients()?;
    let w = select(&read, &clients)?;
    let Some(w) = w.filter(|w| w.available()) else {
        retain(HashMap::new());
        return Ok(
            json!({"pid":w.map(|w|w.pid),"window":null,"focused":null,"truncated":false,
            "windowInput":{"status":"unavailable","windowId":w.map(Window::id).or(read.window_id)}}),
        );
    };
    let [x, y, width, height] = w.bounds();
    let mut result = json!({"pid":w.pid,"windowInput":{"status":"ready","windowId":w.id()},
        "window":{"role":"AXWindow","children":[]},"focused":null,"truncated":false});
    match match_root(w, &clients) {
        Ok(Some(root)) => {
            let mut tree = Tree::new(&read, w, root.clone())?;
            let mut node = tree.tree(&root, 0)?;
            if tree.focused.is_none()
                && tree.truncated
                && w.focus == 0
                && let Some(focus) = find(&root, tree.deadline, |e| {
                    e.state().is_ok_and(State::focused)
                })
            {
                tree.describe(&focus)?;
            }
            if node["role"] == "AXGroup" {
                node["role"] = json!("AXWindow");
            }
            result["window"] = node;
            result["focused"] = json!(tree.focused);
            result["truncated"] = json!(tree.truncated);
            tree.finish();
        }
        other => {
            // The compositor can still address and isolate this exact
            // window. A frame with no synthetic controls lets ui.page use OCR.
            result["windowDiagnostics"] = json!({"reason":"noAccessibilityWindow",
                "detail":other.err().unwrap_or_else(||"No unique AT-SPI match".into())});
            result["truncated"] = json!(true);
            retain(HashMap::new());
        }
    }
    crate::ensure_unlocked()?;
    let node = &mut result["window"];
    node["title"] = json!(w.title);
    node["windowId"] = json!(w.id());
    node["position"] = json!({"x":x,"y":y});
    node["size"] = json!({"width":width,"height":height});
    Ok(result)
}

pub fn read_element(options: &Value) -> Result<Value, String> {
    let r = Read::parse(options, "readElement")?;
    let (t, w) = resolve(r.target.as_deref().ok_or("readElement requires a target")?)?;
    let mut tree = Tree::new(&r, &w, t.root)?;
    let result = if let Some(page) = &r.page {
        if r.max_depth.is_some() || r.max_nodes.is_some() || !(1..=500).contains(&page.limit) {
            return Err(
                "A direct child page takes a limit from 1 to 500, without tree traversal limits"
                    .into(),
            );
        }
        tree.page(&t.element, page)?
    } else {
        let root = tree.tree(&t.element, 0)?;
        json!({"pid":w.pid,"root":root,"truncated":tree.truncated})
    };
    crate::ensure_unlocked()?;
    tree.finish();
    Ok(result)
}

pub fn read_menu_bar(options: &Value) -> Result<Value, String> {
    let r = Read::parse(options, "desktop.readMenuBar")?;
    let pid = r.pid.ok_or("desktop.readMenuBar requires pid")?;
    let clients = windows::clients()?;
    let w = select(&r, &clients)?.ok_or("No application window")?;
    let mut result = json!({"pid":pid,"menuBar":null,"truncated":false});
    if let Some(root) = match_root(w, &clients)? {
        let mut tree = Tree::new(&r, w, root.clone())?;
        if let Some(bar) = find(&root, tree.deadline, |e| {
            e.role().is_ok_and(|r| r == Role::MenuBar)
        }) {
            result["menuBar"] = tree.tree(&bar, 0)?;
            result["truncated"] = json!(tree.truncated);
        }
        tree.finish();
    } else {
        retain(HashMap::new());
    }
    Ok(result)
}
