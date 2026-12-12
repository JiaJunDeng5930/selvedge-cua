//! MCP transport and the lifetime of one JavaScript invocation.
#![forbid(unsafe_code)]

use std::{collections::BTreeMap, error::Error, future::Future, io, sync::Arc};

use base64::{Engine, engine::general_purpose::STANDARD};
use rmcp::{
    RoleServer, ServerHandler, ServiceExt,
    handler::server::{router::tool::ToolRouter, wrapper::Parameters},
    model::{CallToolResult, Icon, Implementation, ServerCapabilities, ServerConfig},
    schemars,
    service::{QuitReason, RequestContext},
    tool, tool_handler, tool_router,
};
use serde::Deserialize;
use serde_json::Value;
use tokio::sync::{Mutex, oneshot};
use tokio_util::sync::CancellationToken;

mod help;
mod script;
mod session;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Operation {
    ObserveScreen,
    ReadWindowText,
    StartListening,
    ReadTranscript,
    ReadUi,
    ReadElement,
    ListWindows,
    Pointer,
    Keyboard,
    Scroll,
    InsertText,
    PerformUiAction,
    ListApps,
    LaunchApp,
    RestoreWindow,
    ReadMenuBar,
    SelectText,
    Paste,
}

pub struct Response {
    pub value: Value,
    /// Images are PNGs. Observation indices address this vector.
    pub images: Vec<Vec<u8>>,
}

#[derive(Debug)]
pub struct OperationError {
    pub message: String,
    pub code: Option<String>,
}

impl OperationError {
    pub fn coded(code: &'static str, message: impl Into<String>) -> Self {
        Self {
            message: message.into(),
            code: Some(code.into()),
        }
    }
}

impl From<String> for OperationError {
    fn from(message: String) -> Self {
        Self {
            message,
            code: None,
        }
    }
}

impl From<&str> for OperationError {
    fn from(message: &str) -> Self {
        message.to_owned().into()
    }
}

/// Operations return after dispatch or observation. Only screen observations
/// receive a separate channel for announcing the first captured frame.
/// Once cancelled, the implementation stops scheduling new effects and settles
/// any dispatch already in progress before returning.
pub trait Desktop: Send + Sync + 'static {
    /// Return sample times, including the endpoint, before evaluating a trajectory.
    fn pointer_offsets(&self, duration_ms: f64, interval_ms: f64) -> Result<Vec<f64>, String>;

    fn call(
        &self,
        name: Operation,
        options: Value,
        started: Option<oneshot::Sender<Result<Value, String>>>,
        cancel: CancellationToken,
    ) -> impl Future<Output = Result<Response, OperationError>> + Send;

    /// Called once after every invocation whose native work has been drained.
    fn finish_run(&self, successful: bool) -> impl Future<Output = Result<(), String>> + Send;

    fn shutdown(&self) -> impl Future<Output = Result<(), String>> + Send {
        self.finish_run(false)
    }
}

struct Server<D> {
    desktop: Arc<D>,
    invocation: Arc<Mutex<session::Session>>,
    tools: ToolRouter<Self>,
}

#[derive(Deserialize, schemars::JsonSchema)]
#[serde(rename_all = "camelCase")]
struct Run {
    /// Body of an async JavaScript function. Use await and return.
    code: String,
    /// Optional JSON argument available as args.
    #[serde(default)]
    args: Value,
    /// Remember this body under this name after successful execution.
    save_as: Option<String>,
}

impl Run {
    fn validate_save(&self, library: &BTreeMap<String, String>) -> Result<(), &'static str> {
        let Some(name) = self.save_as.as_deref() else {
            return Ok(());
        };
        if name.is_empty()
            || name.len() > 64
            || !name
                .bytes()
                .all(|c| c.is_ascii_alphanumeric() || c == b'-' || c == b'_')
        {
            return Err("saveAs requires 1–64 ASCII letters, digits, underscores or hyphens");
        }
        let count = library.len() + usize::from(!library.contains_key(name));
        let bytes = library
            .iter()
            .filter(|(key, _)| key.as_str() != name)
            .map(|(_, body)| body.len())
            .sum::<usize>()
            + self.code.len();
        if !selvedge_rules::run::script_library_fits(count, bytes) {
            return Err("Saved scripts exceed 64 names or 256 KiB of source");
        }
        Ok(())
    }
}

fn selvedge_icons() -> Vec<Icon> {
    let png = include_bytes!("../../../assets/selvedge-cua.png");
    vec![
        Icon::new(format!("data:image/png;base64,{}", STANDARD.encode(png)))
            .with_mime_type("image/png")
            .with_sizes(vec!["512x512".into()]),
    ]
}

#[tool_router(router = tools)]
impl<D: Desktop> Server<D> {
    #[tool(description = include_str!("run-guide.md"), icons = selvedge_icons())]
    async fn run(
        &self,
        Parameters(run): Parameters<Run>,
        context: RequestContext<RoleServer>,
    ) -> CallToolResult {
        let desktop = Arc::clone(&self.desktop);
        let invocation = Arc::clone(&self.invocation);
        let cancel = context.ct;

        // The MCP request may disappear while native input is in flight. The
        // invocation keeps ownership of serialization and cleanup in that case.
        let execution = tokio::spawn(async move {
            let mut session = tokio::select! {
                biased;
                _ = cancel.cancelled() => return script::Output::failed("Script was cancelled"),
                lock = invocation.lock() => lock,
            };
            if let Err(error) = run.validate_save(&session.scripts) {
                return script::Output::failed(error);
            }
            let save = run.save_as.map(|name| (name, run.code.clone()));
            let pending = session.begin();
            let output =
                script::execute(desktop, run.code, run.args, pending.clone(), cancel).await;
            if output.successful() {
                session.snapshots = pending
                    .snapshots
                    .lock()
                    .expect("snapshot cache lock")
                    .clone();
                if let Some((name, body)) = save {
                    Arc::make_mut(&mut session.scripts).insert(name, body);
                }
            }
            output
        });
        match execution.await {
            Ok(output) => output.into_tool_result(),
            // DEFENSE: A platform adapter panic is reported as a tool failure.
            Err(error) => script::Output::failed(error.to_string()).into_tool_result(),
        }
    }
}

#[tool_handler(router = self.tools)]
impl<D: Desktop> ServerHandler for Server<D> {
    fn get_info(&self) -> ServerConfig {
        ServerConfig::new(ServerCapabilities::builder().enable_tools().build())
            .with_server_info(
                Implementation::new("selvedge-cua-mcp", env!("CARGO_PKG_VERSION"))
                    .with_icons(selvedge_icons()),
            )
            .with_instructions(
                "Use run({code}) to work in an application window. Read documents and forms with ui.pages({pid}). Use ui.inspect({windowId}) for lists and structure. Batch known steps and verify the app's result. Use help() for the API.",
            )
    }
}

pub async fn serve(desktop: impl Desktop) -> Result<(), Box<dyn Error + Send + Sync>> {
    let desktop = Arc::new(desktop);
    let invocation = Arc::new(Mutex::new(session::Session::default()));
    let server = Server {
        desktop: Arc::clone(&desktop),
        invocation: Arc::clone(&invocation),
        tools: Server::tools(),
    };
    let reason = server
        .serve(rmcp::transport::stdio())
        .await?
        .waiting()
        .await;
    let _invocation = invocation.lock().await;
    let cleanup = desktop.shutdown().await;
    if let QuitReason::JoinError(error) = reason? {
        return Err(error.into());
    }
    cleanup.map_err(|error| io::Error::other(error).into())
}
