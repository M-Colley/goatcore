//! Start the flows together, and fail at once when one ends before it is ready.
//!
//! Each flow thread sends one message on its `ready` channel when it is
//! connected, then waits to be released. `wait_ready` returns when every flow
//! has sent it. A flow that panics while connecting never sends, so a plain
//! barrier would wait for it until the job's timeout; `wait_ready` instead
//! joins the thread that ended and resumes its panic on the caller.

use std::sync::mpsc::{Receiver, RecvTimeoutError};
use std::thread::JoinHandle;
use std::time::Duration;

/// Wait until `n` flows have reported ready on `ready`. If any thread in
/// `threads` ends first, join it and resume its panic (or panic, if it
/// returned), so the caller stops now.
pub fn wait_ready<T>(ready: &Receiver<()>, threads: &mut Vec<JoinHandle<T>>, n: usize) {
    let mut got = 0;
    while got < n {
        match ready.recv_timeout(Duration::from_millis(50)) {
            Ok(()) => got += 1,
            Err(e) => {
                if let Some(i) = threads.iter().position(JoinHandle::is_finished) {
                    match threads.swap_remove(i).join() {
                        Err(panic) => std::panic::resume_unwind(panic),
                        Ok(_) => panic!("a flow ended before it was ready"),
                    }
                }
                if e == RecvTimeoutError::Disconnected {
                    // Every sender is gone; the thread that dropped the last
                    // one is about to show as finished.
                    std::thread::sleep(Duration::from_millis(10));
                }
            }
        }
    }
}
