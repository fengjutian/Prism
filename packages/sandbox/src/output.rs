/// Which child stream produced a chunk.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Stream {
    Stdout,
    Stderr,
}

/// Optional live output consumer.
///
/// The supervisor calls [`OutputSink::push`] for every chunk read from the
/// child, including chunks beyond the configured byte budget. Enforcing a
/// separate streaming limit is the host's job.
pub trait OutputSink: Send + Sync {
    fn push(&self, stream: Stream, bytes: &[u8]);
}
