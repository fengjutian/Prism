"""Operator-only optional dependency checks. No installer is exposed as a tool."""

import importlib.metadata as metadata
import re
import shutil
import subprocess
import sys

GROUPS = ("office", "media", "developer", "browser", "workflow", "ocr", "mcp", "knowledge", "parquet", "all")


def requirements(group):
    if group not in GROUPS:
        raise ValueError("Unknown dependency group")
    found = set()
    for item in metadata.requires("prism-tools") or ():
        spec, _, marker = item.partition(";")
        if not re.fullmatch(r"""\s*extra\s*==\s*['"]""" + group + r"""['"]\s*""", marker):
            continue
        spec = re.sub(r"^([\w-]+)(<[\d.]+),(>=[\d.]+)$", r"\1\3,\2", spec.strip())
        if spec.startswith("prism-tools["):
            for nested in spec[12:-1].split(","):
                found.update(requirements(nested))
        elif re.fullmatch(r"[a-zA-Z0-9_-]+>=[\d.]+(?:,<[\d.]+)?", spec):
            found.add(spec)
        else:
            raise ValueError(f"Unexpected dependency {spec}")
    if not found:
        raise ValueError(f"No installed metadata for {group}")
    return sorted(found)


def install(group):
    subprocess.run([sys.executable, "-m", "pip", "install", *requirements(group)], check=True)


def satisfies(spec):
    name, limits = spec.split(">=")
    try:
        version = metadata.version(name)
    except metadata.PackageNotFoundError:
        return False
    lower, _, upper = limits.partition(",<")

    def parts(value):
        return tuple(int(p) for p in re.match(r"\d+(?:\.\d+)*", value).group().split("."))

    return parts(version) >= parts(lower) and (not upper or parts(version) < parts(upper))


def health(registry):
    groups = {}
    installed = metadata.metadata("prism-tools").get_all("Provides-Extra", [])
    for group in GROUPS:
        if group not in installed:
            continue  # Editable source may be newer than installed package metadata.
        missing = [s for s in requirements(group) if not satisfies(s)]
        groups[group] = {"missing": missing, "install": f"prism-tools --install {group}" if missing else None}
    probes = {name: bool(shutil.which(name)) for name in ("git", "7z", "7zz", "ffmpeg", "ffprobe", "soffice")}
    sample = registry.execute("text.frequencies", {"path": "sample"}, read_bytes={"sample": b"ok ok"}.__getitem__)
    items = registry.list()
    return {
        "core_ok": sample == {"ok": 2},
        "catalog": len(items),
        "portable": sum(t.portable for t in items),
        "groups": groups,
        "programs_on_path": probes,
    }
