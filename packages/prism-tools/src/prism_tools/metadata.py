"""Derived discovery metadata for opt-in builtin catalogs. Never grants access."""

from collections import Counter

from . import (
    advanced_catalog,
    api_examples,
    business_catalog,
    developer_catalog,
    extensions,
    host_catalog,
    local_catalog,
    pro_catalog,
    quality_catalog,
)
from .project_kits import PROJECT_KITS
from .tool_family import ToolFamily

# Classification is shared across tiers. Kit membership is specific to a catalog.
CATEGORIES = {
    "finance": "data",
    "document": "office",
    "workspace": "workspace",
    "local_directory": "workspace",
    "browser": "browser",
    "git": "git",
    "database": "data",
    "data": "data",
    "text": "data",
    "knowledge": "knowledge",
    "desktop": "execution",
    "shell": "execution",
    "code": "execution",
    "api": "execution",
    **dict.fromkeys(("archive7z", "rar", "zip_aes", "zip", "tar", "gzip"), "archives"),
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
# Keep legacy phrases verbatim when plain tokenization would change matching.
CUSTOM_SEARCH = {
    "zip.list": ("查看压缩包", "压缩包清单", "list zip"),
    "zip.verify": ("压缩包完整性", "校验压缩包", "verify zip"),
    "zip.read_text": ("预览压缩文件", "read zip text"),
    "zip.create": ("打包文件", "创建压缩包", "compress files"),
    "tar.extract": ("解压 TAR 或 TGZ 到产物中心", "extract tar"),
    "zip.extract": ("解压", "解压缩", "unzip", "extract archive"),
    "zip.add": ("追加压缩文件", "add to zip"),
    "zip.remove": ("移除压缩包成员", "remove from zip"),
}
CUSTOM_TERMS = {
    "word.add_table": "word add_table",
    "excel.add_sheet": "excel add_sheet",
    "file.checksum": "file hash",
    "file.compare": "compare files",
    "file.duplicates": "duplicate files",
    "data.inspect": "table profile",
    "data.convert": "convert csv json excel",
    "data.merge": "merge tables",
    "data.deduplicate": "remove duplicates",
    "data.select": "select columns",
    "data.filter": "filter rows",
    "data.sort": "sort rows",
    "tar.create": "create tar",
    "tar.list": "list tar",
    "tar.read_text": "read tar text",
    "archive7z.create": "7z create",
    "archive7z.list": "7z list",
    "archive7z.read_text": "7z read_text",
    "archive7z.verify": "7z verify",
    "archive7z.extract": "7z extract",
    "rar.read_text": "rar read_text",
    "zip_aes.create": "encrypted zip create",
    "zip_aes.list": "encrypted zip list",
    "zip_aes.read_text": "encrypted zip read_text",
    "zip_aes.verify": "encrypted zip verify",
    "zip_aes.extract": "encrypted zip extract",
    "gzip.decompress": "gunzip",
}


# Standalone capabilities are declared once in extensions.py. Their namespace
# still maps to one shared Insights kit, so hosts can authorize them by module.
for _name, (_description, _) in extensions.TOOLS.items():
    _prefix = _name.split(".", 1)[0]
    FAMILY_BY_NAME[_name] = ToolFamily(extensions.GROUPS[_prefix], _prefix + "Insights", "")
    SEARCH_ALIASES[_name] = (_description, _name.replace(".", " ").replace("_", " "))

# Host tools have no portable entry and stay outside one-click kits by default.
for _name, (_description, _, _, _category) in host_catalog.TOOLS.items():
    SEARCH_ALIASES[_name] = (_description, _name.replace(".", " ").replace("_", " "))


def _families(**kits: str) -> dict[str, ToolFamily]:
    return {key: ToolFamily(CATEGORIES[key], kit, "") for key, kit in kits.items()}


CATALOGS = (
    (business_catalog.TOOLS, "Business", {}),
    (developer_catalog.BROWSER, _families(browser="pageAudit"), {}),
    (developer_catalog.WINDOWS, _families(desktop="nativeWindow"), {}),
    (
        developer_catalog.LOCAL,
        _families(desktop="uiReview", shell="buildReports", code="sourceReview", api="contractReview"),
        {},
    ),
    (developer_catalog.GIT, _families(git="gitReview"), {}),
    (developer_catalog.SQL, _families(database="sqliteReview"), {}),
    (api_examples.TOOLS, _families(api="apiLab"), {}),
    (
        local_catalog.BASE_TOOLS,
        _families(
            file="fileChecks",
            data="tables",
            gzip="tar",
            **{
                key: key
                for key in (
                    "pdf",
                    "word",
                    "excel",
                    "ppt",
                    "image",
                    "video",
                    "archive7z",
                    "rar",
                    "zip_aes",
                    "tar",
                    "zip",
                )
            },
        ),
        {},
    ),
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
        if tools is developer_catalog.BROWSER and name.startswith("browser.web_"):
            family = ToolFamily(family.category, "designAudit", "")
        elif name == "zip.to_tar":
            family = ToolFamily(family.category, "tar", "")
        FAMILY_BY_NAME[name] = family
        keywords = overrides.get(name, family.keywords)
        term = CUSTOM_TERMS.get(name, name.replace(".", " ").replace("_", " "))
        aliases = CUSTOM_SEARCH.get(name, (description, term))
        SEARCH_ALIASES[name] = (*aliases, keywords) if keywords else aliases

KITS_BY_NAME = {name: (family.kit,) for name, family in FAMILY_BY_NAME.items()}
for kits, members in PROJECT_KITS.items():
    if not kits or len(set(kits)) != len(kits):
        raise ValueError(f"Invalid tool kit membership: {kits}")
    for name, phrases in members.items():
        if name in KITS_BY_NAME:
            raise ValueError(f"Duplicate builtin tool: {name}")
        category = "archives" if name == "workspace.export_zip" else CATEGORIES[name.split(".", 1)[0]]
        FAMILY_BY_NAME[name] = ToolFamily(category, kits[0], "")
        KITS_BY_NAME[name] = kits
        SEARCH_ALIASES[name] = phrases

KIT_SIZES = Counter(kit for memberships in KITS_BY_NAME.values() for kit in memberships)
ACCESS_KITS = {name: {kit: KIT_SIZES[kit] for kit in memberships} for name, memberships in KITS_BY_NAME.items()}
