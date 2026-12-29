"""Stable, code-owned packages. Registry entries cannot add themselves by prefix."""

from collections import defaultdict

from prism_tools.metadata import ACCESS_KITS

from app.services.tooling.office.local import local_catalog


def builtin_packages():
    packages = defaultdict(list)
    for name, kits in ACCESS_KITS.items():
        for kit in kits:
            packages["kit." + kit].append(name)
    families = {
        "ppt": "office.ppt",
        "word": "office.word",
        "excel": "office.excel",
        "visio": "office.visio",
        "pdf": "office.pdf",
        "image": "media.image",
        "video": "media.video",
        "convert": "document.convert",
        "file": "workspace.files",
        "data": "data.tables",
        "code": "developer.code",
    }
    for name in local_catalog.TOOLS:
        family = families.get(name.partition(".")[0])
        if family:
            packages[family].append(name)
    packages["media.image"].append("media.generate_image")
    packages["web.research"] = ["web_search", "web_fetch"]
    return {key: sorted(set(names)) for key, names in sorted(packages.items())}


PACKAGES = builtin_packages()
