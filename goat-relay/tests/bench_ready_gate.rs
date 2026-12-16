//! The loopback benchmark's start gate (`benches/ready_gate.rs`): a flow that
//! panics before it is ready fails the run at once, not at the job timeout.

#[path = "../benches/ready_gate.rs"]
mod ready_gate;

use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::mpsc::{channel, Receiver};
use std::thread;
use std::time::{Duration, Instant};

/// Flow threads that report ready, except `panics`, which panics first, and
/// `returns`, which ends without reporting. The others then block forever,
/// as a flow waiting at the release barrier does.
fn flows(
    n: usize,
    panics: Option<usize>,
    returns: Option<usize>,
) -> (Receiver<()>, Vec<thread::JoinHandle<()>>) {
    let (tx, rx) = channel();
    let threads = (0..n)
        .map(|i| {
            let tx = tx.clone();
            thread::spawn(move || {
                if Some(i) == panics {
                    panic!("flow {i} could not connect");
                }
                if Some(i) == returns {
                    return;
                }
                tx.send(()).unwrap();
                thread::park();
            })
        })
        .collect();
    (rx, threads)
}

#[test]
fn every_flow_ready_returns() {
    let (rx, mut threads) = flows(4, None, None);
    ready_gate::wait_ready(&rx, &mut threads, 4);
    assert_eq!(threads.len(), 4);
}

#[test]
fn a_panic_before_ready_fails_at_once_with_its_message() {
    let (rx, mut threads) = flows(4, Some(2), None);
    let start = Instant::now();
    let err = catch_unwind(AssertUnwindSafe(|| {
        ready_gate::wait_ready(&rx, &mut threads, 4)
    }))
    .expect_err("the gate must not return when a flow panicked");
    assert!(
        start.elapsed() < Duration::from_secs(5),
        "took {:?}",
        start.elapsed()
    );
    let msg = err
        .downcast_ref::<String>()
        .expect("the flow's panic message");
    assert_eq!(msg, "flow 2 could not connect");
}

#[test]
fn a_flow_that_ends_without_reporting_fails_at_once() {
    let (rx, mut threads) = flows(3, None, Some(0));
    let err = catch_unwind(AssertUnwindSafe(|| {
        ready_gate::wait_ready(&rx, &mut threads, 3)
    }))
    .expect_err("the gate must not return when a flow ended");
    assert_eq!(
        *err.downcast_ref::<&str>().unwrap(),
        "a flow ended before it was ready"
    );
}

#[test]
fn every_flow_panicking_fails_rather_than_spinning() {
    let (tx, rx) = channel::<()>();
    let mut threads: Vec<_> = (0..3)
        .map(|i| {
            let tx = tx.clone();
            thread::spawn(move || {
                let _tx = tx;
                panic!("flow {i} could not connect")
            })
        })
        .collect();
    drop(tx);
    let start = Instant::now();
    assert!(catch_unwind(AssertUnwindSafe(|| ready_gate::wait_ready(
        &rx,
        &mut threads,
        3
    )))
    .is_err());
    assert!(start.elapsed() < Duration::from_secs(5));
}
