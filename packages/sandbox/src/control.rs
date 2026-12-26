use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

use crate::output::OutputSink;

/// A handle the host can use to ask the supervisor to stop a running sandbox.
///
/// Cancellation is cooperative: the supervisor checks the token between
/// `try_wait` polls, then kills the process tree and runs cleanup.
#[derive(Clone, Default)]
pub struct CancelToken {
    cancelled: Arc<AtomicBool>,
}

impl CancelToken {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn cancel(&self) {
        self.cancelled.store(true, Ordering::SeqCst);
    }

    pub fn is_cancelled(&self) -> bool {
        self.cancelled.load(Ordering::SeqCst)
    }
}

/// Optional hooks for one execution.
pub struct ExecutionOptions {
    pub sink: Option<Arc<dyn OutputSink>>,
    pub cancel: Option<CancelToken>,
}

impl Default for ExecutionOptions {
    fn default() -> Self {
        Self {
            sink: None,
            cancel: None,
        }
    }
}

impl ExecutionOptions {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn with_sink(mut self, sink: Arc<dyn OutputSink>) -> Self {
        self.sink = Some(sink);
        self
    }

    pub fn with_sink_opt(mut self, sink: Option<Arc<dyn OutputSink>>) -> Self {
        self.sink = sink;
        self
    }

    pub fn with_cancel(mut self, cancel: CancelToken) -> Self {
        self.cancel = Some(cancel);
        self
    }
}
