use crate::{convert::n, corelib::init::datatypes::Bool, run_rules};

pub fn script_library_fits(count: usize, bytes: usize) -> bool {
    matches!(
        run_rules::script_library_fits(n(count as u64), n(bytes as u64)),
        Bool::True
    )
}
