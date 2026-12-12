//! Capture an existing application's playback stream by PipeWire object
//! serial. Never select a microphone, default device or whole sink monitor.
use selvedge_hyprland::ensure_unlocked;
use selvedge_rules::audio::playback_route;
use serde_json::Value;
use std::{
    io::Read,
    num::NonZeroI32,
    process::{Child, Command, Stdio},
    sync::mpsc::{self, Receiver},
    thread::{self, JoinHandle},
    time::{Duration, Instant},
};

const RATE: u32 = 16_000;
pub(crate) fn resample(data: &[f32], rate: u32) -> Result<Vec<f32>, String> {
    debug_assert_eq!(rate, RATE);
    Ok(data.to_vec())
}

fn graph() -> Result<Vec<Value>, String> {
    let output = Command::new("timeout")
        .args(["2", "pw-dump", "-N"])
        .output()
        .map_err(|e| e.to_string())?;
    if !output.status.success() {
        return Err(format!(
            "Cannot query PipeWire: {}",
            String::from_utf8_lossy(&output.stderr)
        ));
    }
    serde_json::from_slice(&output.stdout).map_err(|e| e.to_string())
}

fn pid_of(graph: &[Value], node: &Value) -> Option<u32> {
    let props = &node["info"]["props"];
    let client_id = props["client.id"].as_u64()?;
    let client = graph
        .iter()
        .find(|c| c["type"] == "PipeWire:Interface:Client" && c["id"] == client_id)?;
    let client = &client["info"]["props"];
    // Native streams use credentials supplied by PipeWire. The Pulse
    // bridge owns the node on behalf of the application and exports its PID.
    let pid = if client["client.api"] == "pipewire-pulse" {
        client["application.process.id"].as_u64()?
    } else {
        client["pipewire.sec.pid"].as_u64()?
    };
    u32::try_from(pid).ok()
}

fn stream(graph: &[Value], pid: u32, class: &str) -> Result<Option<(u64, u64)>, String> {
    let mut candidates = graph.iter().filter(|n| {
        n["type"] == "PipeWire:Interface:Node"
            && n["info"]["props"]["media.class"] == class
            && pid_of(graph, n) == Some(pid)
    });
    let Some(node) = candidates.next() else {
        return Ok(None);
    };
    if candidates.next().is_some() {
        return Err(format!("Multiple PipeWire streams for PID {pid}"));
    }
    let serial = node["info"]["props"]["object.serial"]
        .as_u64()
        .filter(|s| *s > 0)
        .ok_or("Missing PipeWire serial")?;
    Ok(Some((
        node["id"].as_u64().ok_or("Missing PipeWire ID")?,
        serial,
    )))
}

pub(crate) struct Capture {
    child: Child,
    reader: Option<JoinHandle<std::io::Result<()>>>,
    pcm: Receiver<Vec<f32>>,
    pending: std::vec::IntoIter<f32>,
    next_lock_check: Instant,
}

impl Capture {
    pub(crate) fn open(pid: NonZeroI32, duration_ms: u32) -> Result<Self, String> {
        ensure_unlocked()?;
        let pid = pid.get() as u32;
        let source = stream(&graph()?, pid, "Stream/Output/Audio")?
            .ok_or_else(|| format!("No PipeWire playback stream for PID {pid}"))?;
        let frames = duration_ms * RATE / 1000;
        let mut child = Command::new("pw-record")
            .args([
                "--raw",
                "--rate=16000",
                "--channels=1",
                "--format=f32",
                "--latency=20ms",
                "-P",
                "{ node.dont-reconnect=true node.dont-fallback=true }",
                "--sample-count",
                &frames.to_string(),
                "--target",
                &source.1.to_string(),
                "-",
            ])
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .spawn()
            .map_err(|e| format!("Cannot start pw-record: {e}"))?;
        let mut stdout = child.stdout.take().expect("piped stdout");
        let (sender, pcm) = mpsc::channel();
        let reader = thread::spawn(move || {
            let mut bytes = [0u8; 1280];
            let mut filled = 0;
            let mut remaining = frames as usize;
            while remaining > 0 {
                let len = stdout.read(&mut bytes[filled..])?;
                if len == 0 {
                    break;
                }
                let end = filled + len;
                let n = (end / 4).min(remaining);
                let samples = bytes[..n * 4]
                    .chunks_exact(4)
                    .map(|b| f32::from_le_bytes(b.try_into().unwrap()))
                    .collect();
                if sender.send(samples).is_err() {
                    break;
                }
                remaining -= n;
                filled = end % 4;
                bytes.copy_within(end - filled..end, 0);
            }
            Ok(())
        });
        let mut capture = Self {
            child,
            reader: Some(reader),
            pcm,
            pending: Vec::new().into_iter(),
            next_lock_check: Instant::now(),
        };
        let deadline = Instant::now() + Duration::from_secs(2);
        loop {
            let current = graph()?;
            let same_stream = stream(&current, pid, "Stream/Output/Audio")? == Some(source);
            if let Some((node, _)) = stream(&current, capture.child.id(), "Stream/Input/Audio")? {
                let mut selected = 0;
                let mut other = 0;
                for link in current.iter().filter(|item| {
                    item["type"] == "PipeWire:Interface:Link"
                        && item["info"]["input-node-id"] == node
                }) {
                    if link["info"]["output-node-id"] == source.0 {
                        selected += 1;
                    } else {
                        other += 1;
                    }
                }
                if playback_route(same_stream, selected, other) {
                    ensure_unlocked()?;
                    return Ok(capture);
                }
                if other > 0 {
                    return Err("Unexpected PipeWire input source".into());
                }
            }
            if !same_stream {
                return Err("PipeWire playback changed during startup".into());
            }
            if Instant::now() >= deadline
                || capture
                    .child
                    .try_wait()
                    .map_err(|e| e.to_string())?
                    .is_some()
            {
                return Err("Could not confirm the process-specific PipeWire link".into());
            }
            thread::sleep(Duration::from_millis(15));
        }
    }

    pub(crate) fn sample_rate(&self) -> u32 {
        RATE
    }

    pub(crate) fn read(&mut self, out: &mut [f32]) -> Result<usize, String> {
        if Instant::now() >= self.next_lock_check {
            ensure_unlocked()?;
            self.next_lock_check = Instant::now() + Duration::from_millis(100);
        }
        let mut filled = 0;
        for sample in out {
            while self.pending.len() == 0 {
                match self.pcm.try_recv() {
                    Ok(block) => self.pending = block.into_iter(),
                    Err(_) => return Ok(filled),
                }
            }
            *sample = self.pending.next().unwrap();
            filled += 1;
        }
        Ok(filled)
    }

    pub(crate) fn stop(&mut self) -> Result<(), String> {
        if let Some(reader) = self.reader.take() {
            if self.child.try_wait().map_err(|e| e.to_string())?.is_none() {
                // SIGINT lets pw-record flush its final partial buffer before EOF.
                let _ = Command::new("kill")
                    .args(["-INT", &self.child.id().to_string()])
                    .status();
                let deadline = Instant::now() + Duration::from_millis(500);
                while self.child.try_wait().map_err(|e| e.to_string())?.is_none() {
                    if Instant::now() >= deadline {
                        let _ = self.child.kill();
                        break;
                    }
                    thread::sleep(Duration::from_millis(5));
                }
            }
            self.child.wait().map_err(|e| e.to_string())?;
            reader
                .join()
                .map_err(|_| "PipeWire reader panicked")?
                .map_err(|e| e.to_string())?;
        }
        Ok(())
    }
}

impl Drop for Capture {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
        if let Some(reader) = self.reader.take() {
            let _ = reader.join();
        }
    }
}
