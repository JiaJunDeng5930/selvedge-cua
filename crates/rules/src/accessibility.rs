use crate::{
    accessibility_rules::{self, Insertion},
    convert::{boolean, n, number},
    corelib::init::datatypes::Bool,
};

pub enum WindowMatch {
    Unmatched,
    Ambiguous,
    Geometry,
    Title,
}

pub fn choose_window(geometry: usize, title: usize) -> WindowMatch {
    use accessibility_rules::WindowMatch as Rule;
    match accessibility_rules::choose_window(n(geometry as u64), n(title as u64)) {
        Rule::Unmatched => WindowMatch::Unmatched,
        Rule::Ambiguous => WindowMatch::Ambiguous,
        Rule::Geometry => WindowMatch::Geometry,
        Rule::Title => WindowMatch::Title,
    }
}

pub fn request_window_restore(original_owner: bool, ready: bool) -> bool {
    matches!(
        accessibility_rules::request_window_restore(boolean(original_owner), boolean(ready)),
        Bool::True
    )
}

pub enum UiWaitDecision {
    Matched,
    TimedOut,
    ReadAgain,
}

pub fn ui_wait_decision(matched: bool, expired: bool) -> UiWaitDecision {
    use accessibility_rules::UiWaitDecision as Rule;
    match accessibility_rules::ui_wait_decision_for(boolean(matched), boolean(expired)) {
        Rule::UiMatched => UiWaitDecision::Matched,
        Rule::UiTimedOut => UiWaitDecision::TimedOut,
        Rule::UiReadAgain => UiWaitDecision::ReadAgain,
    }
}

pub fn retained_read(age: usize) -> bool {
    matches!(
        accessibility_rules::retained_read(n(age as u64)),
        Bool::True
    )
}

pub fn reference_live(age: usize, terminated: bool) -> bool {
    matches!(
        accessibility_rules::reference_live(n(age as u64), boolean(terminated)),
        Bool::True
    )
}

/// An affirmative decision is valid for the supplied native observations.
pub fn authorize_background_insertion(
    text_role: bool,
    writable: bool,
    disabled: bool,
    same_element: bool,
) -> Result<(), &'static str> {
    match accessibility_rules::authorize_insertion(
        boolean(text_role),
        boolean(writable),
        boolean(disabled),
        boolean(same_element),
    ) {
        Insertion::Insert => Ok(()),
        Insertion::NotEditable => Err("the target is not an enabled editable text control"),
        Insertion::NotFocused => Err("the target does not have keyboard focus"),
    }
}

pub fn flow_dispatch(
    ready: bool,
    visible: bool,
    enabled: bool,
    advertised: bool,
    sent: u32,
    budget: u32,
) -> bool {
    matches!(
        accessibility_rules::flow_dispatch(
            boolean(ready),
            boolean(visible),
            boolean(enabled),
            boolean(advertised),
            n(sent.into()),
            n(budget.into())
        ),
        Bool::True
    )
}

pub fn child_page_end(total: usize, offset: usize, limit: usize) -> usize {
    number(&accessibility_rules::child_page_end(
        n(total as u64),
        n(offset as u64),
        n(limit as u64),
    )) as usize
}

pub fn named_action_for(
    complete: bool,
    matches: u32,
    enabled: bool,
    supported: bool,
    satisfied: bool,
) -> &'static str {
    use accessibility_rules::NamedAction;
    match accessibility_rules::named_action_for(
        boolean(complete),
        n(matches.into()),
        boolean(enabled),
        boolean(supported),
        boolean(satisfied),
    ) {
        NamedAction::IncompleteView => "incomplete or unavailable window",
        NamedAction::MissingControl => "missing control",
        NamedAction::AmbiguousControl => "ambiguous control",
        NamedAction::DisabledControl => "disabled control",
        NamedAction::UnsupportedAction => "unsupported action",
        NamedAction::AlreadySatisfied => "skip",
        NamedAction::SendNamedAction => "send",
    }
}

pub fn named_action_requires_observation(press: bool, has_expectation: bool) -> bool {
    matches!(
        accessibility_rules::named_action_requires_observation(
            boolean(press),
            boolean(has_expectation),
        ),
        Bool::True
    )
}

pub fn editor_value_dispatch(web: bool, focused: bool, cancelled: bool) -> bool {
    matches!(
        accessibility_rules::editor_value_dispatch(
            boolean(web),
            boolean(focused),
            boolean(cancelled)
        ),
        Bool::True
    )
}

pub fn file_open_dispatch(same_file: bool, cancelled: bool) -> bool {
    matches!(
        accessibility_rules::file_open_dispatch(boolean(same_file), boolean(cancelled)),
        Bool::True
    )
}

pub fn detached_menu_for(clear_before: bool, unique: bool, anchored: bool) -> bool {
    matches!(
        accessibility_rules::detached_menu_for(
            boolean(clear_before),
            boolean(unique),
            boolean(anchored)
        ),
        Bool::True
    )
}

pub fn panel_confirm_for(same_panel: bool, selected: bool, path: bool, cancelled: bool) -> bool {
    matches!(
        accessibility_rules::panel_confirm_for(
            boolean(same_panel),
            boolean(selected),
            boolean(path),
            boolean(cancelled)
        ),
        Bool::True
    )
}

pub fn wayland_window_pair(
    same_owner: bool,
    conflicting_titles: bool,
    windows: usize,
    roots: usize,
) -> bool {
    matches!(
        accessibility_rules::wayland_window_pair(
            boolean(same_owner),
            boolean(conflicting_titles),
            n(windows as u64),
            n(roots as u64),
        ),
        Bool::True
    )
}
