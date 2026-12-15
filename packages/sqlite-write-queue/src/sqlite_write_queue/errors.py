class WriteQueueError(RuntimeError):
    """Base exception for queue lifecycle and capacity failures."""


class WriteQueueClosed(WriteQueueError):
    """Raised when work is submitted after shutdown has begun."""


class WriteQueueFull(WriteQueueError):
    """Raised when bounded queue capacity is exhausted."""


class WriteResultTimeout(WriteQueueError):
    """Raised when a caller stops waiting before an accepted write finishes."""

