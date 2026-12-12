#![deny(unsafe_code)]

#[cfg(target_os = "macos")]
mod background_display;
mod desktop;
mod input;
mod locked_use;

use std::{io, path::PathBuf};
#[cfg(target_os = "macos")]
use std::{sync::mpsc, thread, time::Duration};

#[cfg(target_os = "linux")]
#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let options = options()?;
    selvedge_script_server::serve(desktop::Desktop::new(
        options.helper,
        options.background_display,
    ))
    .await
}

#[cfg(target_os = "macos")]
fn main() -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let options = options()?;
    let (finish, finished) = mpsc::sync_channel(1);
    let server = thread::spawn(move || {
        let result = tokio::runtime::Builder::new_multi_thread()
            .enable_all()
            .build()
            .map_err(Into::into)
            .and_then(|runtime| {
                runtime.block_on(async {
                    selvedge_script_server::serve(desktop::Desktop::new(
                        options.helper,
                        options.background_display,
                    ))
                    .await
                })
            });
        let _ = finish.send(result);
    });

    // ScreenCaptureKit can schedule WindowServer callbacks on the main run
    // loop while the MCP server and native calls wait on worker threads.
    loop {
        selvedge_screen::pump_main_run_loop();
        match finished.recv_timeout(Duration::from_millis(5)) {
            Ok(result) => return result,
            Err(mpsc::RecvTimeoutError::Timeout) => {}
            Err(mpsc::RecvTimeoutError::Disconnected) => {
                server.join().expect("MCP server thread panicked");
                unreachable!("MCP server sends its result before exiting");
            }
        }
    }
}

struct Options {
    helper: Option<PathBuf>,
    background_display: bool,
}

fn options() -> io::Result<Options> {
    let mut args = std::env::args_os().skip(1);
    let mut options = Options {
        helper: None,
        background_display: true,
    };
    while let Some(option) = args.next() {
        if option == "--locked-use-helper" && options.helper.is_none() {
            if let Some(path) = args
                .next()
                .map(PathBuf::from)
                .filter(|path| path.is_absolute())
            {
                options.helper = Some(path);
                continue;
            }
        } else if option == "--no-background-display" && options.background_display {
            options.background_display = false;
            continue;
        }
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "Usage: selvedge-cua-mcp [--no-background-display] [--locked-use-helper /absolute/path]",
        ));
    }
    Ok(options)
}
