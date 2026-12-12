//! Hyprland exposes the same stable ID to socket 1 and ext-foreign-toplevel.
//! A window request must never fall back to a region of the user's desktop.
use super::{CaptureTarget, DesktopRect, Frame};
use selvedge_hyprland as hypr;
use std::{
    io::Write,
    process::{Command, Stdio},
    time::{Duration, Instant},
};

fn output(command: &mut Command) -> Result<Vec<u8>, String> {
    let output = command
        .output()
        .map_err(|e| format!("Cannot run capture helper: {e}"))?;
    if !output.status.success() {
        return Err(format!(
            "Capture helper failed ({}): {}",
            output.status,
            String::from_utf8_lossy(&output.stderr).trim()
        ));
    }
    Ok(output.stdout)
}

pub(super) fn capture(target: CaptureTarget) -> Result<Frame, String> {
    let mut command = Command::new("timeout");
    // Keep the timestamp ahead of the shared PNG encoder.
    command
        .env_remove("WAYLAND_SOCKET")
        .env("WAYLAND_DISPLAY", hypr::wayland_display()?)
        .args(["-k", "1", "4", "grim", "-t", "ppm"]);
    let mut window = None;
    let [x, y, width, height] = match target {
        CaptureTarget::Window(id) => {
            let w = hypr::window(id)?;
            command.args(["-T", w.capture_id()]);
            let rect = w.bounds().map(f64::from);
            window = Some(w);
            rect
        }
        CaptureTarget::Region(r) => {
            hypr::ensure_unlocked()?;
            r.validate()?;
            let (x, y) = (r.x.floor(), r.y.floor());
            let (w, h) = ((r.x + r.width).ceil() - x, (r.y + r.height).ceil() - y);
            if x.abs() > i32::MAX as f64
                || y.abs() > i32::MAX as f64
                || w * h > 64_000_000.
                || w < 1.
                || h < 1.
            {
                return Err("Invalid or oversized desktop region".into());
            }
            command
                .arg("-g")
                .arg(format!("{x:.0},{y:.0} {w:.0}x{h:.0}"));
            [x, y, w, h]
        }
        CaptureTarget::Display(_) | CaptureTarget::MainDisplay => {
            let id = if let CaptureTarget::Display(id) = target {
                Some(id)
            } else {
                None
            };
            let (name, rect) = hypr::monitor(id)?;
            command.arg("-o").arg(name);
            rect
        }
    };
    command.arg("-");
    if let Some(w) = &window
        && !w.on_screen()
    {
        if !w.request_repaint()? {
            // Without the plugin, a discarded capture gives a throttled
            // client its frame callback. Allow time to submit new pixels.
            output(command.stdout(Stdio::null()))?;
            std::thread::sleep(Duration::from_millis(125));
        }
        if !w.same_frame(&hypr::window(w.id())?) {
            return Err("Window changed during repaint".into());
        }
    }
    let ppm = output(command.stdout(Stdio::piped()))?;
    let captured_at = Instant::now();
    if let Some(w) = window {
        if !w.same_frame(&hypr::window(w.id())?) {
            return Err("Window changed during capture".into());
        }
    } else {
        hypr::ensure_unlocked()?;
    }
    let pixels = image::load_from_memory_with_format(&ppm, image::ImageFormat::Pnm)
        .map_err(|e| format!("Invalid grim image: {e}"))?
        .into_rgba8();
    Frame::new(
        pixels,
        DesktopRect {
            x,
            y,
            width,
            height,
        },
        captured_at,
    )
}

pub(super) fn recognize(frame: &Frame) -> Result<String, String> {
    let langs = std::env::var("OMARCHY_OCR_LANGS").unwrap_or_else(|_| "eng".into());
    let mut child = Command::new("timeout")
        .args([
            "-k",
            "1",
            "15",
            "tesseract",
            "stdin",
            "stdout",
            "--psm",
            "6",
            "-l",
            &langs,
            "--dpi",
            "300",
            "-c",
            "preserve_interword_spaces=1",
        ])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("Cannot start Tesseract: {e}"))?;
    let stdin = child.stdin.take().expect("piped stdin");
    let (width, height) = frame.dimensions();
    let (result, data) = std::thread::scope(|scope| {
        let writer = scope.spawn(move || -> std::io::Result<()> {
            let mut buf = std::io::BufWriter::new(stdin);
            write!(buf, "P6\n{width} {height}\n255\n")?;
            let mut rgb = Vec::with_capacity(width as usize * 3);
            for row in frame.pixels.rows() {
                rgb.clear();
                for pixel in row {
                    rgb.extend_from_slice(&pixel.0[..3]);
                }
                buf.write_all(&rgb)?;
            }
            buf.flush()
        });
        let data = child.wait_with_output();
        (writer.join(), data)
    });
    let data = data.map_err(|e| e.to_string())?;
    if !data.status.success() {
        return Err(format!(
            "Tesseract failed: {}",
            String::from_utf8_lossy(&data.stderr)
        ));
    }
    result
        .map_err(|_| "OCR input worker failed")?
        .map_err(|e| e.to_string())?;
    Ok(String::from_utf8_lossy(&data.stdout).trim().to_owned())
}
