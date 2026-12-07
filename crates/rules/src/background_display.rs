use crate::{background_display_rules as rules, convert::boolean, corelib::init::datatypes::Bool};

pub fn start_placement(verified: bool, protected: bool, held: bool, capturing: bool) -> bool {
    matches!(
        rules::start_background_placement(
            boolean(verified),
            boolean(protected),
            boolean(held),
            boolean(capturing)
        ),
        Bool::True
    )
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Access {
    Ordinary,
    Isolated,
    YieldToUser,
}

pub fn access(bound: bool, foreground: bool, takeover: bool) -> Access {
    match rules::background_access(boolean(bound), boolean(foreground), boolean(takeover)) {
        rules::BackgroundAccess::Ordinary => Access::Ordinary,
        rules::BackgroundAccess::Isolated => Access::Isolated,
        rules::BackgroundAccess::YieldToUser => Access::YieldToUser,
    }
}
