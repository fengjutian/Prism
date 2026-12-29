"""Select from already authorized schemas. Checkpoints never supply schemas."""

import re

from app.services.tooling.core.search import (
    TOOL_SEARCH_NAME,
    deferred_reference,
    score,
    spec_chars,
    spec_name,
    tool_search_spec,
)

CHECKPOINT_TOOLS = "_checkpoint_loaded_tools"


def checkpoint_tools(first, state):
    names = getattr(state, "tool_names", ())
    if TOOL_SEARCH_NAME in names:
        deferred = {spec_name(s) for s in state.deferred_specs}
        first[CHECKPOINT_TOOLS] = [n for n in names if n != TOOL_SEARCH_NAME and n not in deferred]


def runtime_window(specs, *, bound, essential, query, count, chars, top_k, restored=()):
    """Rank explicit mentions before lexical hits, then bindings and stable catalog order."""
    names = [spec_name(s) for s in specs]
    if (count <= 0 or len(names) <= count) and (chars <= 0 or sum(map(spec_chars, specs)) <= chars):
        return specs, names, []
    # A real tool using the reserved name must never be replaced by a virtual one.
    if TOOL_SEARCH_NAME in names:
        return specs, names, []
    text = query[:4096].casefold()
    mentions = {token.rstrip(".") for token in re.findall(r"[a-z0-9_][a-z0-9_.-]*", text)}

    def rank(spec):
        name = spec_name(spec)
        return (name not in essential, name.casefold() not in mentions, -score(text, spec), name not in bound)

    head = []
    selected = set()
    used = 0
    for spec in sorted(specs, key=rank):
        name = spec_name(spec)
        size = spec_chars(spec)
        if name not in essential and ((count > 0 and len(head) >= count) or (chars > 0 and used + size > chars)):
            continue
        selected.add(name)
        head.append(spec)
        used += size
    if isinstance(restored, list):
        previous = {n for n in restored if isinstance(n, str)}
        for spec in specs:
            name = spec_name(spec)
            if name in previous and name not in selected:
                head.append(spec)
                selected.add(name)
    deferred = [s for s in specs if spec_name(s) not in selected]
    if deferred:
        head.append(tool_search_spec(top_k))
        for spec in deferred[: max(0, min(top_k, 10))]:
            ref = deferred_reference(spec)
            if chars <= 0 or used + spec_chars(ref) <= chars:
                head.append(ref)
                used += spec_chars(ref)
    return head, [spec_name(s) for s in head], deferred
