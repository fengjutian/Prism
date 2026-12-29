"""Render cached chart values without exposing workbook contents to Office."""

import io
import re
from zipfile import ZIP_DEFLATED, ZipFile

from defusedxml import ElementTree
from prism_tools.engines.local import local_office


def preview_copy(body):
    with ZipFile(local_office._source(body)) as archive:
        names = set(archive.namelist())
        if not any(name.startswith("ppt/embeddings/") for name in names):
            return body
        if len(names) != len(archive.namelist()):
            raise ValueError
        skip = set()
        changed = {}
        for name in names:
            match = re.fullmatch(r"ppt/charts/_rels/(chart[0-9]+\.xml)\.rels", name)
            if not match:
                continue
            links = ElementTree.fromstring(archive.read(name))
            if len(links) != 1:
                continue
            link = links[0]
            target = link.get("Target", "")
            if (
                link.get("TargetMode", "Internal") != "Internal"
                or link.get("Type")
                != "http://schemas.openxmlformats.org/officeDocument/2006/relationships/package"
                or not re.fullmatch(r"\.\./embeddings/[A-Za-z0-9_-]+\.xlsx", target)
            ):
                continue
            chart = "ppt/charts/" + match[1]
            data = archive.read(chart)
            root = ElementTree.fromstring(data)
            external = root.find("{http://schemas.openxmlformats.org/drawingml/2006/chart}externalData")
            if external is None or external.get(
                "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
            ) != link.get("Id"):
                continue
            if not root.findall(".//{http://schemas.openxmlformats.org/drawingml/2006/chart}numCache"):
                raise ValueError
            stripped, n = re.subn(
                rb"<c:externalData\b[^>]*>\s*(?:<c:autoUpdate\b[^>]*/>\s*)?</c:externalData>", b"", data
            )
            if n != 1:
                raise ValueError
            changed[chart] = stripped
            skip.update([name, "ppt/" + target[3:]])
        if not changed:
            return body
        result = io.BytesIO()
        with ZipFile(result, "w", ZIP_DEFLATED) as dest:
            for name in archive.namelist():
                if name not in skip:
                    dest.writestr(name, changed[name] if name in changed else archive.read(name))
        return result.getvalue()
