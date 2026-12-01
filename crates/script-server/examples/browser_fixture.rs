//! Test transport for the isolated browser fixtures. The ordinary MCP server
//! and QuickJS bindings run unchanged. Only the macOS desktop adapter differs.
use std::{
    io::{BufRead, BufReader, Write},
    os::unix::net::UnixStream,
    path::PathBuf,
};

use selvedge_script_server::{Desktop, Operation, OperationError, Response};
use serde_json::{Value, json};
use tokio::sync::oneshot;
use tokio_util::sync::CancellationToken;

struct BrowserFixture(PathBuf);

impl Desktop for BrowserFixture {
    fn pointer_offsets(&self, duration_ms: f64, _: f64) -> Result<Vec<f64>, String> {
        Ok(vec![duration_ms])
    }

    async fn call(
        &self,
        op: Operation,
        options: Value,
        started: Option<oneshot::Sender<Result<Value, String>>>,
        cancel: CancellationToken,
    ) -> Result<Response, OperationError> {
        let path = self.0.clone();
        let response = tokio::task::spawn_blocking(move || -> Result<Value, String> {
            if cancel.is_cancelled() {
                return Err("Cancelled".into());
            }
            let mut socket = UnixStream::connect(path).map_err(|e| e.to_string())?;
            let request = json!({"op":format!("{op:?}"), "options":options});
            writeln!(socket, "{request}").map_err(|e| e.to_string())?;
            let mut line = String::new();
            BufReader::new(socket)
                .read_line(&mut line)
                .map_err(|e| e.to_string())?;
            serde_json::from_str(&line).map_err(|e| e.to_string())
        })
        .await
        .map_err(|e| e.to_string())??;
        if let Some(error) = response["error"].as_str() {
            return Err(error.into());
        }
        if let Some(started) = started {
            let _ = started.send(Ok(json!({"atMs":0})));
        }
        use base64::Engine;
        let images = response
            .get("image")
            .and_then(Value::as_str)
            .map(|png| base64::engine::general_purpose::STANDARD.decode(png))
            .transpose()
            .map_err(|e| e.to_string())?
            .into_iter()
            .collect();
        Ok(Response {
            value: response["value"].clone(),
            images,
        })
    }

    async fn finish_run(&self, _: bool) -> Result<(), String> {
        Ok(())
    }
}

#[tokio::main(flavor = "current_thread")]
async fn main() -> Result<(), Box<dyn std::error::Error + Send + Sync>> {
    let path = std::env::var_os("SELVEDGE_FIXTURE_SOCKET").ok_or("missing test socket")?;
    selvedge_script_server::serve(BrowserFixture(path.into())).await
}
