fn main() {
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("macos") {
        return;
    }
    println!("cargo:rerun-if-changed=src/background_display.m");
    cc::Build::new()
        .file("src/background_display.m")
        .flag("-fobjc-arc")
        .compile("selvedge_background_display");
    for framework in [
        "AppKit",
        "ApplicationServices",
        "ColorSync",
        "CoreGraphics",
        "ScreenCaptureKit",
    ] {
        println!("cargo:rustc-link-lib=framework={framework}");
    }
}
