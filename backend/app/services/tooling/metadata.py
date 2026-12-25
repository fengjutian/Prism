"""Derived discovery metadata for opt-in builtin catalogs. Never grants access."""

from collections import Counter

from app.services.tooling import quality_catalog
from app.services.tooling.tool_family import ToolFamily

CATALOGS = (quality_catalog,)
FAMILIES: dict[str, ToolFamily] = {}
FAMILY_BY_NAME: dict[str, ToolFamily] = {}
SEARCH_ALIASES: dict[str, tuple[str, ...]] = {}

for catalog in CATALOGS:
    for namespace, family in catalog.FAMILIES.items():
        if namespace in FAMILIES:
            raise ValueError(f"Duplicate tool namespace: {namespace}")
        FAMILIES[namespace] = family
    for name, (description, _, _) in catalog.TOOLS.items():
        # Resolve against the declaring catalog only. Sharing a prefix never enrolls an external tool.
        family = catalog.FAMILIES[name.split(".", 1)[0]]
        FAMILY_BY_NAME[name] = family
        SEARCH_ALIASES[name] = (
            description,
            name.replace(".", " ").replace("_", " "),
            catalog.KEYWORD_OVERRIDES.get(name, family.keywords),
        )

KIT_SIZES = Counter(item.kit for item in FAMILY_BY_NAME.values())
