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
            Operation::Pointer | Operation::PerformUiAction => {
                self.presses.fetch_add(1, Ordering::Relaxed);
                Value::Null
            }
            Operation::ReadUi => {
                assert_eq!(options["windowId"], 7);
                let read = self.reads.fetch_add(1, Ordering::Relaxed) + 1;
                let changed = self.presses.load(Ordering::Relaxed) != 0 && read >= 3;
                self.sampled.notify_one();
                if options["fields"] == json!(["title"]) {
                    json!({"read":read,"window":{"title": if changed { "2/5" } else { "1/5" }}})
                } else {
                    json!({"pid":1,"truncated":false,"windowInput":{"status":"ready","windowId":7},
                        "window":{"role":"AXWindow","children":[{"role":"AXButton","target":"ax-1",
                            "title":"Next","actions":["AXPress"]}]}})
                }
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
        Value::Null,
        Default::default(),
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
        Value::Null,
        Default::default(),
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
async fn flow_posts_once_and_returns_the_last_view_when_the_app_does_not_advance() {
    let desktop = Arc::new(DelayedUi::default());
    let script = r#"
        const step = until => () => ({target:"ax-1",action:"AXPress",until});
        const options = {windowId:7,timeoutMs:70,intervalMs:20};
        const alreadyTrue = await ui.flow(options, step(()=>true)).catch(e=>e.message);
        const {status,sent,view} = await ui.flow(options, step(()=>false));
        return [alreadyTrue,status,sent,view.rows.at(-1).name];
    "#;
    let result = execute(
        Arc::clone(&desktop),
        script.into(),
        Value::Null,
        Default::default(),
        CancellationToken::new(),
    )
    .await
    .result
    .unwrap();
    assert_eq!(
        result,
        json!([
            "until must be false on the pre-action observation",
            "timedOut",
            1,
            "Next"
        ])
    );
    assert_eq!(desktop.presses.load(Ordering::Relaxed), 1);
}

#[tokio::test]
async fn cancelling_wait_for_ui_does_not_start_another_read() {
    let desktop = Arc::new(DelayedUi::default());
    let cancel = CancellationToken::new();
    let script = r#"
        return await waitForUI({windowId:7,fields:["title"],intervalMs:1000}, () => false);
    "#;
    let (result, ()) = tokio::join!(
        execute(
            Arc::clone(&desktop),
            script.into(),
            Value::Null,
            Default::default(),
            cancel.clone()
        ),
        async {
            desktop.sampled.notified().await;
            cancel.cancel();
        }
    );
    assert_eq!(result.result.unwrap_err().message, "Script was cancelled");
    assert_eq!(desktop.reads.load(Ordering::Relaxed), 1);
}

#[tokio::test]
async fn row_diff_preserves_order_and_multiplicity_across_new_ax_references() {
    let source = include_str!("../ui-diff.js");
    let align = selvedge_rules::observation::row_alignment_step;
    let flags = [false, true];
    let table: Vec<_> = (0..16)
        .map(|n| {
            align(
                flags[n >> 3],
                flags[(n >> 2) & 1],
                flags[(n >> 1) & 1],
                flags[n & 1],
            )
        })
        .collect();
    let table = json!(table);
    let test = format!(
        r#"
        const diff = ({source})((a,b,c,d)=>{table}[a*8+b*4+c*2+Number(d)]);
        const sequences = [[]];
        for (let len = 1; len <= 3; len++)
            for (const prefix of sequences.filter(v => v.length === len - 1))
                for (const name of ["A","B"]) sequences.push([...prefix, name]);
        for (const before of sequences) for (const after of sequences) {{
            const rows = (names, epoch) => names.map((name, i) => ({{name,target:epoch+i}}));
            const edits = diff(rows(before, "old"), rows(after, "new"));
            const restored = before.slice();
            for (const [,i] of edits.filter(([s])=>s==="before").reverse()) restored.splice(i,1);
            for (const [,j] of edits.filter(([s])=>s==="after")) restored.splice(j,0,after[j]);
            if (JSON.stringify(restored)!==JSON.stringify(after)) return false;
            if (JSON.stringify(before)===JSON.stringify(after) && edits.length) return false;
        }}
        return true;
    "#
    );
    let output = execute(
        Arc::new(DelayedUi::default()),
        test,
        Value::Null,
        Default::default(),
        CancellationToken::new(),
    )
    .await;
    assert_eq!(output.result.unwrap(), true);
}
