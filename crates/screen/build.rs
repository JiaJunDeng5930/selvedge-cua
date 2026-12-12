fn main() {
    println!("cargo:rerun-if-changed=src/capture.m");
    println!("cargo:rerun-if-changed=src/window_text.m");
    #[cfg(target_os = "macos")]
    {
        cc::Build::new()
            .file("src/capture.m")
            .file("src/window_text.m")
            .flag("-fobjc-arc")
            .flag("-fblocks")
            .compile("selvedge_screen_capture");
        for framework in ["Foundation", "CoreGraphics", "ScreenCaptureKit", "Vision"] {
            println!("cargo:rustc-link-lib=framework={framework}");
        }
    }
}
