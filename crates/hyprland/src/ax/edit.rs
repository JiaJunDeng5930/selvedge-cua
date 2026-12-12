use super::{
    bus::{Element, Role},
    tree,
};
use selvedge_rules::accessibility;
use serde::Deserialize;
use serde_json::{Value, json};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Action {
    target: String,
    action: String,
    value: Option<Value>,
}

fn confirm((success,): (bool,)) -> Result<(), String> {
    success
        .then_some(())
        .ok_or_else(|| "Application refused the AT-SPI operation".into())
}

pub fn perform_ui_action_cancellable(
    options: &Value,
    cancelled: impl Fn() -> bool,
) -> Result<Value, String> {
    let a: Action =
        serde_json::from_value(options.clone()).map_err(|e| format!("performUIAction: {e}"))?;
    let (t, w) = tree::resolve(&a.target)?;
    let e = &t.element;
    let state = e.state()?;
    let role = e.role()?;
    if !state.enabled() || role == Role::Password {
        return Err("Disabled or protected control".into());
    }
    match a.action.as_str() {
        "AXSetValue" if role == Role::Slider => {
            let value = a
                .value
                .as_ref()
                .and_then(Value::as_f64)
                .ok_or("A slider requires a numeric value")?;
            let min = e.property::<f64>("Value", "MinimumValue")?;
            let max = e.property::<f64>("Value", "MaximumValue")?;
            if !(min..=max).contains(&value) {
                return Err("Slider value is outside the available range".into());
            }
            w.check_edit()?;
            if cancelled() {
                return Err("Action was cancelled".into());
            }
            e.set_value(value)?;
        }
        "AXSetValue" if state.editable() => {
            let value = a
                .value
                .as_ref()
                .and_then(Value::as_str)
                .ok_or("AXSetValue requires a string")?;
            if value.contains('\0') {
                return Err("AT-SPI text cannot contain NUL".into());
            }
            w.check_edit()?;
            if cancelled() {
                return Err("Action was cancelled".into());
            }
            confirm(e.call("EditableText", "SetTextContents", (value,))?)?;
        }
        "AXPress" => {
            let index =
                tree::action_index(&e.actions()?).ok_or("Control does not advertise AXPress")?;
            w.check_edit()?;
            if cancelled() {
                return Err("Action was cancelled".into());
            }
            confirm(e.call("Action", "DoAction", (index,))?)?;
        }
        _ => return Err("Unsupported AT-SPI action for this control".into()),
    }
    Ok(json!({"pid":w.pid,"target":a.target,"action":a.action}))
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Selection {
    target: String,
    text: String,
    #[serde(default)]
    prefix: String,
    #[serde(default)]
    suffix: String,
    selection_type: Option<String>,
}

impl Selection {
    fn range(&self, value: &str) -> Result<(usize, usize), String> {
        if self.text.is_empty() {
            return Err("desktop.selectText requires nonempty text".into());
        }
        let mut matches = value.char_indices().filter_map(|(i, _)| {
            let after = value[i..].strip_prefix(&self.text)?;
            (value[..i].ends_with(&self.prefix) && after.starts_with(&self.suffix)).then_some(i)
        });
        let start = matches
            .next()
            .ok_or("Text selection did not match the target's accessibility text")?;
        if matches.next().is_some() {
            return Err("Text selection matches more than once; specify prefix or suffix".into());
        }
        let end = start + self.text.len();
        match self.selection_type.as_deref().unwrap_or("range") {
            "range" => Ok((start, end)),
            "cursorBefore" => Ok((start, start)),
            "cursorAfter" => Ok((end, end)),
            _ => Err("Unknown selectionType".into()),
        }
    }
}

fn count(e: &Element) -> Result<i32, String> {
    e.call::<(i32,)>("Text", "GetNSelections", ()).map(|s| s.0)
}

pub fn select_text(options: &Value) -> Result<Value, String> {
    let selection: Selection =
        serde_json::from_value(options.clone()).map_err(|e| e.to_string())?;
    let (t, w) = tree::resolve(&selection.target)?;
    let e = &t.element;
    if e.role()? == Role::Password || !e.state()?.enabled() {
        return Err("Protected text control".into());
    }
    let text = e.text()?;
    let (start, end) = selection.range(&text)?;
    let (a, b) = (
        text[..start].chars().count() as i32,
        text[..end].chars().count() as i32,
    );
    w.check_edit()?;
    let selections = count(e)?;
    let reply = match (selections, a == b) {
        (0 | 1, true) => {
            if selections == 1 {
                confirm(e.call("Text", "RemoveSelection", (0i32,))?)?;
            }
            e.call("Text", "SetCaretOffset", (a,))?
        }
        (1, false) => e.call("Text", "SetSelection", (0i32, a, b))?,
        (0, false) => e.call("Text", "AddSelection", (a, b))?,
        _ => return Err("Cannot replace multiple text selections".into()),
    };
    confirm(reply)?;
    Ok(json!({"pid":w.pid,"target":selection.target,
        "range":{"location":text[..start].encode_utf16().count(),"length":text[start..end].encode_utf16().count()}}))
}

pub fn insert_text(
    key: &str,
    text: &str,
    cancelled: impl Fn() -> bool,
) -> Result<(i32, &'static str), String> {
    let (t, w) = tree::resolve(key)?;
    let e = &t.element;
    let role = e.role()?;
    let state = e.state()?;
    accessibility::authorize_background_insertion(
        matches!(role, Role::Text | Role::Entry),
        state.editable()
            && e.interfaces()?
                .iter()
                .any(|i| i == "org.a11y.atspi.EditableText"),
        !state.enabled(),
        state.focused(),
    )?;
    if text.is_empty() {
        return Ok((w.pid, "noOp"));
    }
    if text.contains('\0') {
        return Err("AT-SPI text cannot contain NUL".into());
    }
    let (a, b) = match count(e)? {
        0 => {
            let caret = e.property::<i32>("Text", "CaretOffset")?;
            (caret, caret)
        }
        1 => e.call::<(i32, i32)>("Text", "GetSelection", (0i32,))?,
        _ => return Err("Expected at most one text selection".into()),
    };
    w.check_edit()?;
    if a < 0 || b < a || !e.state()?.focused() || cancelled() {
        return Err("Insertion cancelled or text selection changed".into());
    }
    if b > a {
        confirm(e.call("EditableText", "DeleteText", (a, b))?)?;
    }
    confirm(e.call("EditableText", "InsertText", (a, text, text.len() as i32))?)?;
    Ok((w.pid, "accessibilitySelection"))
}
