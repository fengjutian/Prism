"""JSON transports carry binary artifacts inline, never write caller-defined paths."""

import base64


def encode(value):
    if isinstance(value, bytes):
        return {"base64": base64.b64encode(value).decode("ascii")}
    if isinstance(value, tuple) and len(value) == 2 and isinstance(value[1], bytes):
        return {"type": value[0], **encode(value[1])}
    if isinstance(value, tuple | list):
        return [encode(v) for v in value]
    if isinstance(value, dict):
        return {k: encode(v) for k, v in value.items()}
    return value
