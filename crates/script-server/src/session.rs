//! Per-connection source and immutable AX observations. Pending runs share
//! the bytes of older captures, while changes to their index are staged.
use std::{
    collections::{BTreeMap, VecDeque},
    hash::{BuildHasher, RandomState},
    sync::{
        Arc, Mutex, OnceLock,
        atomic::{AtomicU64, Ordering},
    },
};

#[derive(Default)]
pub(crate) struct Session {
    pub scripts: Arc<BTreeMap<String, String>>,
    pub snapshots: Snapshots,
}

#[derive(Clone, Default)]
pub(crate) struct RunContext {
    pub scripts: Arc<BTreeMap<String, String>>,
    pub snapshots: Arc<Mutex<Snapshots>>,
}

impl Session {
    pub fn begin(&self) -> RunContext {
        RunContext {
            scripts: Arc::clone(&self.scripts),
            snapshots: Arc::new(Mutex::new(self.snapshots.clone())),
        }
    }
}

#[derive(Clone, Default)]
pub(crate) struct Snapshots {
    entries: VecDeque<(String, Arc<str>)>,
    bytes: usize,
}

impl Snapshots {
    pub fn insert(&mut self, json: String) -> Result<String, &'static str> {
        use selvedge_rules::observation::snapshot_cache_fits;
        if !snapshot_cache_fits(1, json.len()) {
            return Err("Snapshot exceeds 8 MiB; reduce maxNodes or capture a smaller scope");
        }
        while !snapshot_cache_fits(self.entries.len() + 1, self.bytes + json.len()) {
            let (_, expired) = self.entries.pop_front().expect("a single snapshot fits");
            self.bytes -= expired.len();
        }
        // Avoid aliasing a stale handle after reconnect or a discarded run.
        static PROCESS: OnceLock<u64> = OnceLock::new();
        static SEQUENCE: AtomicU64 = AtomicU64::new(0);
        let process = PROCESS.get_or_init(|| RandomState::new().hash_one("snapshot"));
        let sequence = SEQUENCE.fetch_add(1, Ordering::Relaxed);
        let id = format!("ui-{process:x}-{sequence:x}");
        self.bytes += json.len();
        self.entries.push_back((id.clone(), json.into()));
        Ok(id)
    }

    pub fn get(&self, id: &str) -> Result<Arc<str>, &'static str> {
        self.entries
            .iter()
            .find(|(key, _)| key == id)
            .map(|(_, json)| Arc::clone(json))
            .ok_or("Snapshot expired or unknown on this connection; capture a new baseline")
    }
}
