use std::sync::atomic::{AtomicUsize, Ordering};

use tokio::sync::Notify;

use super::*;

#[derive(Default)]
struct DelayedUi {
    dispatches: AtomicUsize,
    reads: AtomicUsize,
    sampled: Notify,
    truncated: bool,
    press_error: bool,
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
                self.dispatches.fetch_add(1, Ordering::Relaxed);
                Value::Null
            }
            Operation::PerformUiAction => {
                self.dispatches.fetch_add(1, Ordering::Relaxed);
                if self.truncated {
                    assert_eq!(
                        options,
                        json!({"target":"ax-filter","action":"AXSetValue","value":"Game Performance"})
                    );
                } else if self.press_error {
                    return Err("AXPress returned an error".into());
                }
                Value::Null
            }
            Operation::ReadUi => {
                assert_eq!(options["windowId"], 7);
                let read = self.reads.fetch_add(1, Ordering::Relaxed) + 1;
                let dispatched = self.dispatches.load(Ordering::Relaxed) != 0;
                let changed = dispatched && read >= 3;
                self.sampled.notify_one();
                if options["fields"] == json!(["title"]) {
                    json!({"read":read,"window":{"title": if changed { "2/5" } else { "1/5" }}})
                } else {
                    let mut children = vec![
                        json!({"role":"AXStaticText","title":if changed { "Ready" } else { "Start" }}),
                        json!({"role":"AXButton","target":"ax-1","title":"Next","actions":["AXPress"]}),
                    ];
                    if self.truncated {
                        let value = if dispatched { "Game Performance" } else { "" };
                        children.push(
                            json!({"role":"AXTextField","target":"ax-filter","title":"Filter",
                            "value":value,"actions":["AXSetValue"]}),
                        );
                    }
                    json!({"pid":1,"truncated":self.truncated,"windowInput":{"status":"ready","windowId":7},
                        "window":{"role":"AXWindow","childCount":children.len(),"children":children}})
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
async fn a_control_on_a_truncated_page_can_be_used_directly() {
    let script = r#"
        const page = await ui.page(7);
        const filter = page.controls.find(control => control.name === "Filter");
        await performUIAction({target:filter.target,action:"AXSetValue",value:"Game Performance"});
        const [overview] = await ui.pages(7);
        return [page.truncated, filter, overview.controls.find(control => control.name === "Filter")];
    "#;
    let result = execute(
        Arc::new(DelayedUi {
            truncated: true,
            ..Default::default()
        }),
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
            true,
            {"name":"Filter","role":"AXTextField","target":"ax-filter","value":""},
            {"name":"Filter","role":"AXTextField","value":"Game Performance"}
        ])
    );
}

#[tokio::test]
async fn press_without_expectation_ends_batch_after_dispatch() {
    for press_error in [false, true] {
        let desktop = Arc::new(DelayedUi {
            press_error,
            ..Default::default()
        });
        let result = execute(
            Arc::clone(&desktop),
            r#"return await ui.act(7,[{press:"Next"},{press:"Next"}]);"#.into(),
            Value::Null,
            Default::default(),
            CancellationToken::new(),
        )
        .await
        .result
        .unwrap();
        if press_error {
            assert_eq!(result["status"], "dispatchError");
            assert_eq!(result["step"], 0);
            assert_eq!(result["sent"], 1);
            assert!(
                result["dispatchErrors"][0]["error"]
                    .as_str()
                    .unwrap()
                    .contains("AXPress returned an error")
            );
            assert!(result.get("page").is_none());
        } else {
            assert_eq!(result, json!({"status":"dispatched","step":0,"sent":1}));
        }
        assert_eq!(desktop.reads.load(Ordering::Relaxed), 1);
        assert_eq!(desktop.dispatches.load(Ordering::Relaxed), 1);
    }
}

#[tokio::test]
async fn press_with_expectation_observes_the_result_before_continuing() {
    let desktop = Arc::new(DelayedUi::default());
    let result = execute(
        Arc::clone(&desktop),
        r#"return await ui.act(7,[{press:"Next",expect:"Ready"},{press:"Next"}],{intervalMs:20});"#
            .into(),
        Value::Null,
        Default::default(),
        CancellationToken::new(),
    )
    .await
    .result
    .unwrap();
    assert_eq!(result, json!({"status":"dispatched","step":1,"sent":2}));
    assert_eq!(desktop.reads.load(Ordering::Relaxed), 3);
    assert_eq!(desktop.dispatches.load(Ordering::Relaxed), 2);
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
    assert_eq!(desktop.dispatches.load(Ordering::Relaxed), 1);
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
    assert_eq!(desktop.dispatches.load(Ordering::Relaxed), 1);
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
