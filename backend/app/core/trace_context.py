"""Read active trace identifiers without initializing telemetry providers."""

from opentelemetry.trace import format_span_id, format_trace_id, get_current_span


def current_trace_ids() -> tuple[str | None, str | None]:
    """Return the trace and span IDs when an active span has a valid context."""
    context = get_current_span().get_span_context()
    if not context.is_valid:
        return None, None
    return format_trace_id(context.trace_id), format_span_id(context.span_id)
