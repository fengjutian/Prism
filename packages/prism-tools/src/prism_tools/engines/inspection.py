"""Inspect documents in memory without following embedded references."""

import io
import re
import zipfile

from defusedxml import ElementTree
from PIL import Image, ImageOps
from pypdf import PdfReader

_REVISION_TAGS = frozenset(
    {
        "ins",
        "del",
        "moveFrom",
        "moveTo",
        "rPrChange",
        "pPrChange",
        "tblPrChange",
        "trPrChange",
        "tcPrChange",
        "sectPrChange",
    }
)
_VISIBLE_OPERATORS = re.compile(
    rb"(?:^|\s)(?:Tj|TJ|'|\"|Do|re|f|F|f\*|S|s|B|B\*|b|b\*|sh)(?:\s|$)"
)
_FONT_FILE_KEYS = ("/FontFile", "/FontFile2", "/FontFile3")


def _resolved(value):
    return value.get_object() if hasattr(value, "get_object") else value


def _target_page(pdf, destination):
    destination = _resolved(destination)
    if destination is None:
        return None
    try:
        first = destination[0]
        for index, page in enumerate(pdf.pages, 1):
            reference = getattr(page, "indirect_reference", None)
            if reference is not None and (reference == first or reference == _resolved(first)):
                return index
    except (IndexError, KeyError, TypeError):
        return None
    return None


def _page_has_visible_content(page):
    contents = page.get_contents()
    if contents is None:
        return False
    data = contents.get_data()
    return bool(data and _VISIBLE_OPERATORS.search(data))


def _font_details(font):
    data = _resolved(font)
    name = str(data.get("/BaseFont", ""))
    descriptor = data.get("/FontDescriptor")
    if descriptor is None and "/DescendantFonts" in data:
        descendants = _resolved(data["/DescendantFonts"])
        if descendants:
            descriptor = _resolved(descendants[0]).get("/FontDescriptor")
    embedded = False
    if descriptor is not None:
        embedded = any(key in _resolved(descriptor) for key in _FONT_FILE_KEYS)
    return {
        "name": name,
        "embedded": embedded,
        "subset": bool(re.match(r"^[A-Z]{6}\+", name)),
    }


def scan(op, body, args):
    with Image.open(io.BytesIO(body)) as image:
        if image.width * image.height > 16000000:
            raise ValueError("Image exceeds 16 MP")
        gray = ImageOps.grayscale(image)
        if op == "deskew":
            angle = float(args["degrees"])
            if not -45 <= angle <= 45:
                raise ValueError("Rotation must be within 45 degrees")
            out = gray.rotate(angle, expand=True, fillcolor=255, resample=Image.Resampling.BICUBIC)
        elif op == "binarize":
            threshold = int(args["threshold"])
            if not 0 <= threshold <= 255:
                raise ValueError("Invalid threshold")
            out = gray.point(lambda v: 255 if v >= threshold else 0)
        elif op == "autocrop":
            out = gray.crop(ImageOps.invert(gray).getbbox())
        else:
            out = ImageOps.autocontrast(gray)
        buffer = io.BytesIO()
        out.save(buffer, format="PNG")
        return "png", buffer.getvalue()


def pages(op, body):
    pdf = PdfReader(io.BytesIO(body))
    result = []
    for i, page in enumerate(pdf.pages, 1):
        if op == "links":
            annotations = page.get("/Annots", []).get_object() if "/Annots" in page else []
            for ref in annotations:
                obj = _resolved(ref)
                if obj.get("/Subtype") != "/Link":
                    continue
                action = obj.get("/A")
                url = ""
                if action is not None:
                    url = str(_resolved(action).get("/URI", ""))
                if url:
                    kind, target = "external", None
                else:
                    kind, target = "internal", _target_page(pdf, obj.get("/Dest"))
                    if target is None and action is not None:
                        target = _target_page(pdf, _resolved(action).get("/D"))
                result.append({"page": i, "url": url, "kind": kind, "target_page": target})
        elif op == "page_sizes":
            result.append(
                {
                    "page": i,
                    "width": float(page.mediabox.width),
                    "height": float(page.mediabox.height),
                    "rotation": int(page.rotation or 0),
                }
            )
        elif op == "blank_candidates":
            if not _page_has_visible_content(page) and not page.get("/Annots"):
                result.append(i)
        else:
            resources = _resolved(page.get("/Resources")) or {}
            fonts = _resolved(resources.get("/Font")) or {}
            details = [_font_details(font) for font in fonts.values()]
            result.append(
                {
                    "page": i,
                    "fonts": [detail["name"] for detail in details],
                    "details": details,
                }
            )
    return result


def local(tag):
    return tag.rsplit("}", 1)[-1]


def inspect_xml(kind, op, body):
    pattern = {
        "word": r"word/(document|endnotes|footnotes|header\d*|footer\d*|comments)\.xml",
        "excel": r"xl/(workbook|worksheets/sheet\d+)\.xml",
        "ppt": r"ppt/slides/slide\d+\.xml",
    }[kind]
    result = []
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        remaining = 16 * 1024**2
        for info in archive.infolist():
            part = info.filename
            if (
                kind == "excel"
                and op == "external_links"
                and re.fullmatch(r"xl/externalLinks/_rels/externalLink\d+\.xml\.rels", part)
            ):
                pass
            elif not re.fullmatch(pattern, part):
                continue
            remaining -= info.file_size
            if remaining < 0:
                raise ValueError("XML exceeds 16 MiB")
            root = ElementTree.fromstring(archive.read(info), forbid_dtd=True)
            if op == "hidden_slides" and root.get("show") in {"0", "false", "off"}:
                result.append(part)
            if op == "animations":
                result.append({"part": part, "nodes": sum(local(x.tag).startswith("anim") for x in root.iter())})
            for node in root.iter():
                tag = local(node.tag)
                attr = {local(k): v for k, v in node.attrib.items()}
                if op == "placeholders" and tag == "p":
                    result.extend(re.findall(r"\{\{([^{}]+)\}\}", "".join(node.itertext())))
                elif op == "revisions" and tag in _REVISION_TAGS:
                    result.append(
                        {
                            "change": tag,
                            "author": attr.get("author"),
                            "date": attr.get("date"),
                            "id": attr.get("id"),
                            "text": "".join(node.itertext()),
                        }
                    )
                elif op == "footnotes" and tag == "footnote" and "type" not in attr:
                    result.append("".join(node.itertext()))
                elif op == "bookmarks" and tag == "bookmarkStart":
                    result.append(attr.get("name"))
                elif op == "named_ranges" and tag == "definedName":
                    result.append(
                        {
                            "name": attr.get("name"),
                            "range": node.text,
                            "hidden": attr.get("hidden") in {"1", "true"},
                            "local_sheet_id": attr.get("localSheetId"),
                        }
                    )
                elif op == "merged_ranges" and tag == "mergeCell":
                    result.append({"part": part, "range": attr.get("ref")})
                elif op == "formula_errors" and tag == "c" and attr.get("t") == "e":
                    result.append({"part": part, "cell": attr.get("r"), "error": node.findtext("{*}v")})
                elif op == "external_links" and tag == "Relationship" and attr.get("TargetMode") == "External":
                    result.append(attr.get("Target"))
                elif op == "alt_text" and tag == "pic":
                    props = node.find(".//{*}cNvPr")
                    result.append(
                        {
                            "part": part,
                            "name": props.get("name", "") if props is not None else "",
                            "description": props.get("descr", "") if props is not None else "",
                        }
                    )
                elif op == "transitions" and tag == "transition":
                    result.append({"part": part, "effects": [local(child.tag) for child in node]})
    return result


def inspect_document(name, args, reader):
    kind, op = name.split(".")
    body = reader(args["path"])
    if kind == "pdf":
        return pages(op, body)
    if kind == "ocr":
        return scan(op, body, args)
    return inspect_xml(kind, op, body)
