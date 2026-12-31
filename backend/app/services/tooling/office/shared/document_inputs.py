"""Shared document references. Only authorized paths cross into the worker."""

from copy import deepcopy

from app.core.errors import AppError, ErrorCode
from app.services.artifacts.service import ArtifactStore
from app.services.conversations.upload_refs import match_upload
from app.services.tooling.office.deck import deck_pipeline, deck_studio

_FAMILIES = frozenset(
    [
        "word",
        "excel",
        "ppt",
        "pdf",
        "visio",
        "ocr",
        "convert",
        "data",
        "text",
        "diagram",
        "image",
        "mail",
        "calendar",
        "file",
        "knowledge",
        "audio",
        "video",
    ]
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
    if name in deck_studio.TOOLS:
        return deck_studio.contract(name, schema)
    if name.partition(".")[0] not in _FAMILIES:
        return schema
    if name in {"ppt.ai_review", "ppt.storyboard", "ppt.plan"}:
        schema = deepcopy(schema)
        schema["properties"]["independent" if name == "ppt.ai_review" else "use_memory"] = {"type": "boolean"}
    if (name in deck_pipeline.TOOLS or name == "ppt.create") and "artifact_id" not in schema.get("properties", {}):
        schema = deck_pipeline.schema_for(name, schema)
    if name in {"ppt.create", "ppt.create_deck"}:
        schema = deepcopy(schema)
        props = schema["properties"]
        props["aspect_ratio"] = {"type": "string", "enum": ["16:9", "4:3", "16:10"]}
        for axis in ("width_emu", "height_emu"):
            props[axis] = {"type": "integer", "minimum": 914400, "maximum": 51206400}
        schema["oneOf"] = [
            {"required": ["width_emu", "height_emu"], "not": {"required": ["aspect_ratio"]}},
            {"not": {"anyOf": [{"required": ["width_emu"]}, {"required": ["height_emu"]}]}},
        ]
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


def resolve_documents(db, name, args, fields=("paths",), *, conversation_id=None):
    if name.partition(".")[0] not in _FAMILIES:
        return args, {}
    normalized = dict(args)
    inputs = {}
    store = ArtifactStore(db)

    def resolve(value, explicit=False):
        if not explicit and not value.startswith("artifact:"):
            upload = match_upload(db, conversation_id, value) if conversation_id else None
            if not upload:
                return value
            value = upload
        ref = value.removeprefix("artifact:")
        artifact_id, _, suffix = ref.partition(".")
        path = store.resolve_input(artifact_id)
        if path is None:
            raise InvalidArtifact(artifact_id)
        if path.stat().st_size > 16 * 1024**2:
            raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, "输入文档超过 16 MiB，请拆分后重试。", status_code=413)
        if suffix and ("." + suffix).lower() != path.suffix.lower():
            raise InvalidArtifact(artifact_id)
        key = f"artifact:{artifact_id}{path.suffix}"
        inputs[key] = path
        return key

    for key, alias in _FIELDS.items():
        plural = alias == "artifact_ids"
        if plural and key not in fields:
            continue
        explicit = alias in normalized
        if explicit and key in args:
            raise ValueError
        if not explicit and key not in args:
            continue
        value = normalized.pop(alias) if explicit else args[key]
        normalized[key] = [resolve(v, explicit) for v in value] if plural else resolve(value, explicit)

    if name == "ppt.create_deck" and "slides" in args:
        if "template_artifact_id" in normalized:
            normalized["template"] = resolve(normalized.pop("template_artifact_id"), True)
            if not normalized["template"].lower().endswith(".pptx"):
                raise InvalidArtifact(args["template_artifact_id"])
        normalized["slides"] = deepcopy(args["slides"])
        brand = normalized["brand"] = deepcopy(args.get("brand", {}))
        if "logo_artifact_id" in brand:
            brand["logo"] = resolve(brand["logo_artifact_id"], True)
        visuals = [
            item.get("visual", {}) for spec in normalized["slides"] for item in [spec, *spec.get("elements", [])]
        ]
        for visual in visuals:
            if visual.get("kind") == "image":
                if "asset" in visual:
                    visual["picture_artifact_id"] = brand["assets"][visual.pop("asset")]
                explicit = "picture_artifact_id" in visual
                if explicit and "picture" in visual:
                    raise ValueError
                visual["picture"] = resolve(
                    visual.pop("picture_artifact_id") if explicit else visual["picture"], explicit
                )
    if name == "ppt.redesign" and "data" in args:
        data = normalized["data"] = deepcopy(args["data"])
        if "images" in data:
            data["images"] = {k: resolve(v) for k, v in data["images"].items()}
        if "image" in data.get("illustration", {}):
            data["illustration"]["image"] = resolve(data["illustration"]["image"])
    return normalized, inputs
