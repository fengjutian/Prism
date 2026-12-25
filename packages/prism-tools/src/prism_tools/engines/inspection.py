"""Inspect documents in memory without following embedded references."""

import io
import re
import zipfile

from defusedxml import ElementTree
from PIL import Image, ImageOps
from pypdf import PdfReader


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
            for ref in page.get("/Annots", []).get_object() if "/Annots" in page else []:
                obj = ref.get_object()
                if obj.get("/Subtype") == "/Link":
                    action = obj.get("/A")
                    result.append({"page": i, "url": str(action.get_object().get("/URI", "")) if action else ""})
        elif op == "page_sizes":
            result.append({"page": i, "width": float(page.mediabox.width), "height": float(page.mediabox.height)})
        elif op == "blank_candidates":
            if not page.get_contents() and not page.get("/Annots"):
                result.append(i)
        else:
            resources = page.get("/Resources")
            resources = resources.get_object() if resources else {}
            fonts = resources.get("/Font")
            fonts = fonts.get_object() if fonts else {}
            result.append({"page": i, "fonts": [str(f.get_object().get("/BaseFont", "")) for f in fonts.values()]})
    return result


def local(tag):
    return tag.rsplit("}", 1)[-1]


def inspect_xml(kind, op, body):
    pattern = {
        "word": r"word/(document|footnotes)\.xml",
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
                elif op == "revisions" and tag in {"ins", "del", "moveFrom", "moveTo"}:
                    result.append({"change": tag, "author": attr.get("author"), "text": "".join(node.itertext())})
                elif op == "footnotes" and tag == "footnote" and "type" not in attr:
                    result.append("".join(node.itertext()))
                elif op == "bookmarks" and tag == "bookmarkStart":
                    result.append(attr.get("name"))
                elif op == "named_ranges" and tag == "definedName":
                    result.append({"name": attr.get("name"), "range": node.text})
                elif op == "merged_ranges" and tag == "mergeCell":
                    result.append({"part": part, "range": attr.get("ref")})
                elif op == "formula_errors" and tag == "c" and attr.get("t") == "e":
                    result.append({"part": part, "cell": attr.get("r"), "error": node.findtext("{*}v")})
                elif op == "external_links" and tag == "Relationship" and attr.get("TargetMode") == "External":
                    result.append(attr.get("Target"))
                elif op == "alt_text" and tag == "pic":
                    props = node.find(".//{*}cNvPr")
                    result.append(
                        {"part": part, "description": props.get("descr", "") if props is not None else ""}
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
