"""Local website checks and workflow analysis. No arbitrary code or network targets."""

from prism_tools.quality_catalog import FAMILIES as FAMILIES
from prism_tools.quality_catalog import KEYWORD_OVERRIDES as KEYWORD_OVERRIDES
from prism_tools.quality_catalog import TOOLS as TOOLS

RENDER = {n for n in TOOLS if n.startswith("site.") and n != "site.assets"}
PATH = {"type": "string", "minLength": 1, "maxLength": 512}
FIELDS = {
    "before": PATH,
    "reference": PATH,
    "candidate": PATH,
    "viewport": {
        "type": "object",
        "properties": {
            "width": {"type": "integer", "minimum": 240, "maximum": 1920},
            "height": {"type": "integer", "minimum": 240, "maximum": 1440},
        },
        "required": ["width", "height"],
        "additionalProperties": False,
    },
}


def constrain(name, props):
    if name == "workflow.diff":
        props["paths"] = {"type": "array", "items": PATH, "minItems": 2, "maxItems": 2}
    if name in RENDER and "candidate" in props:
        props["tolerance"] = {"type": "integer", "minimum": 0, "maximum": 100, "default": 12}
        props["max_ratio"] = {"type": "number", "minimum": 0, "maximum": 1, "default": 0.01}
        props["max_shift"] = {"type": "number", "minimum": 0, "maximum": 100, "default": 4}
        if name != "site.layout_diff":
            props["ignore_regions"] = {
                "type": "array",
                "maxItems": 10,
                "items": {
                    "type": "object",
                    "properties": {
                        k: {"type": "integer", "minimum": 0 if k in ("x", "y") else 1, "maximum": 4096}
                        for k in ("x", "y", "width", "height")
                    },
                    "additionalProperties": False,
                    "required": ["x", "y", "width", "height"],
                },
            }
