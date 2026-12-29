"""Shared document references. Only authorized paths cross into the worker."""
from copy import deepcopy

from app.services.artifacts.service import ArtifactStore

_FAMILIES = frozenset(
    "word excel ppt pdf visio ocr convert data text diagram image mail calendar file knowledge audio video".split()
)
_FIELDS = {
    "path": "artifact_id",
    "paths": "artifact_ids",
    "files": "artifact_ids",
    "picture": "picture_artifact_id",
    "overlay": "overlay_artifact_id",
    "baseline": "baseline_artifact_id",
}


class InvalidArtifact(ValueError):
    """Unavailable, inaccessible or incompatible artifact."""


def document_schema(name, schema):
    if name.partition(".")[0] not in _FAMILIES:
        return schema
    props = schema.get("properties", {})
    pairs = [(k, v) for k, v in _FIELDS.items() if k in props and v not in props]
    if not pairs:
        return schema
    schema = deepcopy(schema)
    props = schema["properties"]
    required = schema.setdefault("required", [])
    for key, alias in pairs:
        props[alias] = {**props[key], "description": f"使用上一步返回的产物 ID，与 {key} 二选一。"}
        if alias == "artifact_ids":
            props[key] = {**props[key], "description": "授权相对路径列表，可混用 artifact:<id>。"}
        branches = [{"required": [field]} for field in (key, alias)]
        if key in required:
            required.remove(key)
            rule = {"oneOf": branches}
        else:
            rule = {"not": {"required": [key, alias]}}
        schema.setdefault("allOf", []).append(rule)
    return schema


def resolve_documents(db, name, args, fields=()):
    if name.partition(".")[0] not in _FAMILIES:
        return args, {}
    normalized = dict(args)
    inputs = {}
    store = ArtifactStore(db)

    def resolve(value, explicit=False):
        if not explicit and not value.startswith("artifact:"):
            return value
        ref = value.removeprefix("artifact:")
        artifact_id, _, suffix = ref.partition(".")
        path = store.resolve_input(artifact_id)
        if path is None or path.stat().st_size > 16 * 1024**2:
            raise InvalidArtifact(artifact_id)
        if suffix and ("." + suffix).lower() != path.suffix.lower():
            raise InvalidArtifact(artifact_id)
        key = f"artifact:{artifact_id}{path.suffix}"
        inputs[key] = path
        return key

    for key, alias in _FIELDS.items():
        plural = alias == "artifact_ids"
        if plural and alias in normalized:
            if "paths" in args or "files" in args:
                raise ValueError
            # Only one of files/paths is declared by each catalog entry.
            from_files = "files" in fields
            if (key == "files") != from_files:
                continue
        explicit = alias in normalized
        if explicit and key in args:
            raise ValueError
        if not explicit and key not in args:
            continue
        value = normalized.pop(alias) if explicit else args[key]
        normalized[key] = [resolve(v, explicit) for v in value] if plural else resolve(value, explicit)

    if name == "ppt.redesign" and "data" in args:
        data = normalized["data"] = deepcopy(args["data"])
        if "images" in data:
            data["images"] = {k: resolve(v) for k, v in data["images"].items()}
        if "image" in data.get("illustration", {}):
            data["illustration"]["image"] = resolve(data["illustration"]["image"])
    return normalized, inputs
