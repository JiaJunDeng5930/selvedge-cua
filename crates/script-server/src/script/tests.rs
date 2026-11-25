use std::sync::atomic::{AtomicUsize, Ordering};

use tokio::sync::Notify;

use super::*;

#[derive(Default)]
struct DelayedUi {
    presses: AtomicUsize,
    reads: AtomicUsize,
    sampled: Notify,
}

impl Desktop for DelayedUi {
    fn pointer_offsets(&self, _: f64, _: f64) -> Result<Vec<f64>, String> {
        Ok(vec![0.0])
    }

    async fn call(
        &self,
        operation: Operation,
        options: Value,
        _: Option<oneshot::Sender<Result<Value, String>>>,
        _: CancellationToken,
    ) -> Result<Response, OperationError> {
        let value = match operation {
            Operation::Pointer => {
                self.presses.fetch_add(1, Ordering::Relaxed);
                Value::Null
            }
            Operation::ReadUi => {
                assert_eq!(options, json!({"windowId":7,"fields":["title"]}));
                let read = self.reads.fetch_add(1, Ordering::Relaxed) + 1;
                let changed = self.presses.load(Ordering::Relaxed) != 0 && read >= 3;
                self.sampled.notify_one();
                json!({"read":read,"window":{"title": if changed { "2/5" } else { "1/5" }}})
            }
            unexpected => panic!("Unexpected desktop operation {unexpected:?}"),
        };
        Ok(Response {
            value,
            images: Vec::new(),
        })
    }

    async fn finish_run(&self, _: bool) -> Result<(), String> {
        Ok(())
    }
}

#[tokio::test]
async fn wait_for_ui_observes_delayed_change_without_posting_another_click() {
    let desktop = Arc::new(DelayedUi::default());
    let script = r#"
        await pointer({windowId:7,position:()=>({x:10,y:10}),buttons:[0]});
        return await waitForUI({windowId:7,fields:["title"],intervalMs:20},
            ui => ui.window.title === "2/5");
    "#;
    let result = execute(
        Arc::clone(&desktop),
        script.into(),
        CancellationToken::new(),
    )
    .await
    .result
    .unwrap();
    assert_eq!(
        result,
        json!({"status":"matched","ui":{"read":3,"window":{"title":"2/5"}}})
    );
    assert_eq!(desktop.presses.load(Ordering::Relaxed), 1);
}

#[tokio::test]
async fn wait_for_ui_times_out_with_last_read() {
    let desktop = Arc::new(DelayedUi::default());
    let script = r#"
        return await waitForUI({windowId:7,fields:["title"],timeoutMs:90,intervalMs:20},
            ui => ui.window.title === "2/5");
    "#;
    let result = execute(
        Arc::clone(&desktop),
        script.into(),
        CancellationToken::new(),
    )
    .await
    .result
    .unwrap();
    let reads = desktop.reads.load(Ordering::Relaxed);
    assert_eq!(
        result,
        json!({"status":"timedOut","ui":{"read":reads,"window":{"title":"1/5"}}})
    );
}

#[tokio::test]
async fn cancelling_wait_for_ui_does_not_start_another_read() {
    let desktop = Arc::new(DelayedUi::default());
    let cancel = CancellationToken::new();
    let script = r#"
        return await waitForUI({windowId:7,fields:["title"],intervalMs:1000}, () => false);
    "#;
    let (result, ()) = tokio::join!(
        execute(Arc::clone(&desktop), script.into(), cancel.clone()),
        async {
            desktop.sampled.notified().await;
            cancel.cancel();
        }
    );
    assert_eq!(result.result.unwrap_err().message, "Script was cancelled");
    assert_eq!(desktop.reads.load(Ordering::Relaxed), 1);
}
