"""Derived discovery metadata for opt-in builtin catalogs. Never grants access."""

from collections import Counter

from app.services.tooling import quality_catalog
from app.services.tooling.office import advanced_catalog, pro_catalog
from app.services.tooling.tool_family import ToolFamily

# Classification is shared across tiers. Kit membership is specific to a catalog.
CATEGORIES = {
    "file": "workspace",
    "pdf": "office",
    "word": "office",
    "excel": "office",
    "ppt": "office",
    "convert": "office",
    "ocr": "office",
    "diagram": "drawing",
    "visio": "drawing",
    "mail": "communication",
    "calendar": "communication",
    "image": "media",
    "video": "media",
    "audio": "media",
    **{key: family.category for key, family in quality_catalog.FAMILIES.items()},
}

FAMILY_BY_NAME: dict[str, ToolFamily] = {}
SEARCH_ALIASES: dict[str, tuple[str, ...]] = {}
CATALOGS = (
    (quality_catalog.TOOLS, quality_catalog.FAMILIES, quality_catalog.KEYWORD_OVERRIDES),
    (pro_catalog.TOOLS, "Pro", {}),
    (advanced_catalog.TOOLS, "Plus", {}),
)

for tools, grouping, overrides in CATALOGS:
    for name, (description, _, _) in tools.items():
        if name in FAMILY_BY_NAME:
            raise ValueError(f"Duplicate builtin tool: {name}")
        prefix = name.split(".", 1)[0]
        family = (
            ToolFamily(CATEGORIES[prefix], prefix + grouping, "")
            if isinstance(grouping, str)
            else grouping[prefix]
        )
        FAMILY_BY_NAME[name] = family
        keywords = overrides.get(name, family.keywords)
        aliases = (description, name.replace(".", " ").replace("_", " "))
        SEARCH_ALIASES[name] = (*aliases, keywords) if keywords else aliases

KIT_SIZES = Counter(item.kit for item in FAMILY_BY_NAME.values())
