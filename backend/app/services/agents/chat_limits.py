from app.services.memory_store.tools import MEMORY_TOOL_NAMES


def controls(row):
    return getattr(row, "chat_controls", None) or {}


def private_turn(row):
    options = controls(row)
    return bool(options.get("temporary") or options.get("excluded"))


def unavailable(row, tool):
    return private_turn(row) and tool in MEMORY_TOOL_NAMES


def ceiling(run, name, global_limit):
    value = controls(run).get(name, 0)
    if not value:
        return global_limit
    return min(value, global_limit) if global_limit > 0 else value

