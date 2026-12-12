use std::{num::NonZeroU32, time::Instant};

use image::{DynamicImage, RgbaImage, imageops::FilterType};
use serde::{Deserialize, Serialize};

mod capture;
#[cfg(target_os = "linux")]
mod linux;
mod observation;
mod scroll;

pub use capture::{CaptureTarget, capture, pump_main_run_loop};
pub use observation::{Observation, TimedFrame, summarize};

#[derive(Clone, Copy, Debug, PartialEq, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct DesktopRect {
    pub x: f64,
    pub y: f64,
    pub width: f64,
    pub height: f64,
}

pub struct Frame {
    pixels: RgbaImage,
    desktop: DesktopRect,
    captured_at: Instant,
}

impl Frame {
    pub fn new(
        pixels: RgbaImage,
        desktop: DesktopRect,
        captured_at: Instant,
    ) -> Result<Self, String> {
        desktop.validate()?;
        if pixels.width() == 0 || pixels.height() == 0 {
            return Err("A frame must have pixels".into());
        }
        Ok(Self {
            pixels,
            desktop,
            captured_at,
        })
    }

    /// Monotonic time at which the platform delivered the captured image.
    pub fn captured_at(&self) -> Instant {
        self.captured_at
    }

    pub fn desktop_rect(&self) -> DesktopRect {
        self.desktop
    }

    pub fn recognize_text(&self) -> Result<String, String> {
        #[cfg(target_os = "macos")]
        {
            use std::ffi::{CStr, c_char};
            unsafe extern "C" {
                fn selvedge_window_text(
                    pixels: *const u8,
                    width: u32,
                    height: u32,
                    error: *mut c_char,
                    capacity: usize,
                ) -> *mut c_char;
                fn selvedge_free_window_text(text: *mut c_char);
            }
            let mut error = [0; 1024];
            let (width, height) = self.dimensions();
            // SAFETY: the native reader borrows this frame synchronously and writes
            // at most capacity bytes to error. A non-null result is owned UTF-8.
            unsafe {
                let text = selvedge_window_text(
                    self.pixels.as_raw().as_ptr(),
                    width,
                    height,
                    error.as_mut_ptr(),
                    error.len(),
                );
                if text.is_null() {
                    return Err(CStr::from_ptr(error.as_ptr())
                        .to_string_lossy()
                        .into_owned());
                }
                let value = CStr::from_ptr(text).to_string_lossy().into_owned();
                selvedge_free_window_text(text);
                Ok(value)
            }
        }
        #[cfg(target_os = "linux")]
        {
            linux::recognize(self)
        }
        #[cfg(not(any(target_os = "linux", target_os = "macos")))]
        Err("Window text recognition requires macOS".into())
    }

    pub fn dimensions(&self) -> (u32, u32) {
        self.pixels.dimensions()
    }

    /// Isolate a region of this window in local logical points. Round outwards
    /// to captured pixels and derive the output geometry from those same pixels.
    pub fn crop_window(self, region: DesktopRect) -> Result<Self, String> {
        region.validate()?;
        if region.x < 0.0
            || region.y < 0.0
            || region.x + region.width > self.desktop.width
            || region.y + region.height > self.desktop.height
        {
            return Err("crop must fit inside the captured window in window-local points".into());
        }
        let (width, height) = self.dimensions();
        let sx = f64::from(width) / self.desktop.width;
        let sy = f64::from(height) / self.desktop.height;
        let x = (region.x * sx).floor() as u32;
        let y = (region.y * sy).floor() as u32;
        let right = (((region.x + region.width) * sx).ceil() as u32).min(width);
        let bottom = (((region.y + region.height) * sy).ceil() as u32).min(height);
        if x >= right || y >= bottom {
            return Err("crop contains no captured pixels".into());
        }
        let area = PixelRect {
            x,
            y,
            width: right - x,
            height: bottom - y,
        };
        let desktop = self.desktop_area(area);
        let pixels =
            image::imageops::crop_imm(&self.pixels, x, y, area.width, area.height).to_image();
        Self::new(pixels, desktop, self.captured_at)
    }

    pub fn limit_resolution(mut self, maximum: NonZeroU32) -> Self {
        let (width, height) = self.dimensions();
        let maximum = maximum.get();
        if width.max(height) > maximum {
            self.pixels = DynamicImage::ImageRgba8(self.pixels)
                .resize(maximum, maximum, FilterType::Triangle)
                .into_rgba8();
        }
        self
    }

    fn same_viewport(&self, other: &Self) -> bool {
        self.desktop == other.desktop && self.dimensions() == other.dimensions()
    }

    fn desktop_area(&self, area: PixelRect) -> DesktopRect {
        let (width, height) = self.dimensions();
        let scale_x = self.desktop.width / f64::from(width);
        let scale_y = self.desktop.height / f64::from(height);
        DesktopRect {
            x: self.desktop.x + f64::from(area.x) * scale_x,
            y: self.desktop.y + f64::from(area.y) * scale_y,
            width: f64::from(area.width) * scale_x,
            height: f64::from(area.height) * scale_y,
        }
    }

    fn full_area(&self) -> PixelRect {
        let (width, height) = self.dimensions();
        PixelRect {
            x: 0,
            y: 0,
            width,
            height,
        }
    }
}

impl DesktopRect {
    fn validate(self) -> Result<(), String> {
        if ![
            self.x,
            self.y,
            self.width,
            self.height,
            self.x + self.width,
            self.y + self.height,
        ]
        .into_iter()
        .all(f64::is_finite)
            || self.width <= 0.0
            || self.height <= 0.0
        {
            return Err(
                "Desktop rectangle requires finite coordinates and positive dimensions".into(),
            );
        }
        Ok(())
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize)]
struct PixelRect {
    x: u32,
    y: u32,
    width: u32,
    height: u32,
}

impl PixelRect {
    fn area(self) -> u64 {
        u64::from(self.width) * u64::from(self.height)
    }

    fn union(self, other: Self) -> Self {
        let x = self.x.min(other.x);
        let y = self.y.min(other.y);
        let right = (self.x + self.width).max(other.x + other.width);
        let bottom = (self.y + self.height).max(other.y + other.height);
        Self {
            x,
            y,
            width: right - x,
            height: bottom - y,
        }
    }
}
