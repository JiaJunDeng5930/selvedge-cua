use super::*;
use std::future;

fn pending(sample: u64) -> WindowRestoreObservation {
    WindowRestoreObservation::Pending(json!({
        "windowId": 7,
        "windowInput": {"status":"unmatched"},
        "windowDiagnostics": {
            "reason":"geometryMismatch",
            "compositorWindows":[{"windowId":7,"bounds":[31,196,85 + sample,157]}],
        },
    }))
}

#[tokio::test(start_paused = true)]
async fn restores_only_after_the_original_window_is_observed_ready() {
    let ready = json!({"windowId":7,"windowInput":{"status":"ready","windowId":7}});
    let mut observations = [pending(0), WindowRestoreObservation::Ready(ready)].into_iter();
    let result = wait_for_window_restore(&CancellationToken::new(), || {
        future::ready(Ok(observations
            .next()
            .expect("unexpected extra window read")))
    })
    .await
    .unwrap();
    assert!(observations.next().is_none());
    assert_eq!(
        result,
        json!({"status":"ready","windowId":7,"windowInput":{"status":"ready","windowId":7}})
    );
}

#[tokio::test(start_paused = true)]
async fn reports_original_window_loss_during_recovery() {
    let unavailable = json!({"windowId":7,"windowInput":{"status":"unavailable","windowId":7}});
    let mut observations = [
        pending(0),
        WindowRestoreObservation::Unavailable(unavailable),
    ]
    .into_iter();
    let result = wait_for_window_restore(&CancellationToken::new(), || {
        future::ready(Ok(observations
            .next()
            .expect("unexpected extra window read")))
    })
    .await
    .unwrap();
    assert_eq!(
        result,
        json!({"status":"unavailable","windowId":7,"windowInput":{"status":"unavailable","windowId":7}})
    );
}

#[tokio::test(start_paused = true)]
async fn recovery_times_out_with_latest_routing_evidence() {
    let start = Instant::now();
    let mut samples = 0;
    let result = wait_for_window_restore(&CancellationToken::new(), || {
        samples += 1;
        future::ready(Ok(pending(samples)))
    })
    .await
    .unwrap();
    assert_eq!(start.elapsed(), WINDOW_RESTORE_TIMEOUT);
    assert!(samples > 1);
    assert_eq!(result["status"], "timedOut");
    assert_eq!(
        result["windowDiagnostics"]["compositorWindows"][0]["bounds"],
        json!([31, 196, 85 + samples, 157])
    );
}

#[tokio::test(start_paused = true)]
async fn cancelled_recovery_stops_observing_the_window() {
    let cancel = CancellationToken::new();
    let sampled = tokio::sync::Notify::new();
    let mut samples = 0;
    let (result, ()) = tokio::join!(
        wait_for_window_restore(&cancel, || {
            samples += 1;
            sampled.notify_one();
            future::ready(Ok(pending(samples)))
        }),
        async {
            sampled.notified().await;
            cancel.cancel();
        }
    );
    assert_eq!(result.unwrap_err(), "Window restoration wait was cancelled");
    assert_eq!(samples, 1);
}
