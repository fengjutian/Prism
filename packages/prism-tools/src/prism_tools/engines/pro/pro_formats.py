import csv
import io
import re
from datetime import UTC, datetime
from html import escape
from html.parser import HTMLParser
from pathlib import PurePosixPath
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from defusedxml.ElementTree import fromstring
from docx import Document
from openpyxl import load_workbook
from pptx import Presentation

from prism_tools.engines.local import local_office, local_zip
from prism_tools.engines.pro import pro_excel


class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self.skip += 1
        if tag in ("br", "p", "li", "div", "tr", "h1", "h2", "h3"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head"):
            self.skip = max(0, self.skip - 1)

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def _text(raw):
    p = _Text()
    p.feed(raw)
    p.close()
    return "".join(p.parts).strip()


def _table(rows):
    return (
        "<table>"
        + "".join(
            "<tr>" + "".join("<td>" + escape(str(v if v is not None else "")) + "</td>" for v in row) + "</tr>"
            for row in rows
        )
        + "</table>"
    )


def _package(kind, title, text):
    buf = io.BytesIO()
    body = "".join("<p>" + escape(line) + "</p>" for line in text.splitlines())
    with ZipFile(buf, "w") as z:
        if kind == "epub":
            z.writestr("mimetype", "application/epub+zip")
            z.writestr(
                "META-INF/container.xml",
                '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                '<rootfiles><rootfile full-path="book.opf" media-type="application/oebps-package+xml"/>'
                "</rootfiles></container>",
            )
            z.writestr(
                "book.opf",
                '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
                '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">'
                f"urn:uuid:{uuid4()}</dc:identifier><dc:title>{escape(title)}</dc:title><dc:language>"
                'und</dc:language><meta property="dcterms:modified">'
                f"{datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}</meta></metadata><manifest><item "
                'id="body" href="body.xhtml" media-type="application/xhtml+xml"/><item id="nav" '
                'href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/></manifest><spine>'
                '<itemref idref="body"/></spine></package>',
            )
            for name, markup in [
                ("body", body),
                ("nav", f'<nav epub:type="toc"><ol><li><a href="body.xhtml">{escape(title)}</a></li></ol></nav>'),
            ]:
                z.writestr(
                    name + ".xhtml",
                    '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
                    f"<head><title>{escape(title)}</title></head><body>{markup}</body></html>",
                    ZIP_DEFLATED,
                )
        else:
            mime = "application/vnd.oasis.opendocument.text"
            z.writestr("mimetype", mime)
            z.writestr(
                "META-INF/manifest.xml",
                '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
                'manifest:version="1.2"><manifest:file-entry manifest:full-path="/" '
                f'manifest:media-type="{mime}"/><manifest:file-entry manifest:full-path="content.xml" '
                'manifest:media-type="text/xml"/></manifest:manifest>',
            )
            body = body.replace("<p>", "<text:p>").replace("</p>", "</text:p>")
            z.writestr(
                "content.xml",
                '<office:document-content xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
                'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" office:version="1.2">'
                f"<office:body><office:text>{body}</office:text></office:body></office:document-content>",
                ZIP_DEFLATED,
            )
    return kind, buf.getvalue()


def _extract(kind, body):
    with ZipFile(io.BytesIO(body)) as z:
        local_zip._entries(z)
        if kind == "odt":
            root = fromstring(z.read("content.xml"))
            return "\n".join("".join(e.itertext()) for e in root.iter() if e.tag.split("}")[-1] in ("p", "h"))
        base = fromstring(z.read("META-INF/container.xml")).find(".//{*}rootfile").attrib["full-path"]
        opf = fromstring(z.read(base))
        manifest = {i.attrib["id"]: i.attrib["href"] for i in opf.findall(".//{*}item")}
        pages = []
        size = 0
        for item in opf.findall(".//{*}itemref"):
            key = str(PurePosixPath(base).parent / manifest[item.attrib["idref"]])
            size += z.getinfo(key).file_size
            if size > 16000000 or len(pages) >= 200:
                raise ValueError
            pages.append(_text(z.read(key).decode("utf-8-sig")))
        return "\n".join(pages)


def convert(op, a, data):
    body = data[0]
    if op in ("epub_text", "odt_text"):
        return "txt", _extract(op.split("_")[0], body).encode()
    if op.startswith(("text_", "markdown_", "html_", "csv_")):
        if len(body) > 2000000:
            raise ValueError
        text = body.decode("utf-8-sig")
        if text.count("\n") > 50000:
            raise ValueError
    if op in ("text_epub", "text_odt"):
        return _package(op.split("_")[1], a.get("title", ""), text)
    if op == "text_rtf":
        units = memoryview(text.encode("utf-16-le")).cast("h")
        return "rtf", (
            r"{\rtf1\ansi\uc1 " + "".join(r"\par " if u == 10 else rf"\u{u}?" for u in units if u != 13) + "}"
        ).encode()
    if op == "csv_excel":
        rows = []
        cells = 0
        for row in csv.reader(io.StringIO(text)):
            cells += len(row)
            if cells > 100000 or len(row) > 1024 or any(len(v) > 32767 for v in row):
                raise ValueError
            rows.append(row)
        return local_office._save(pro_excel._write(rows), "xlsx")
    if op.startswith("html_"):
        value = _text(text)
        if op == "html_text":
            return "txt", value.encode()
        doc = Document()
        for line in value.splitlines():
            doc.add_paragraph(line)
        return local_office._save(doc, "docx")
    parts = ['<!doctype html><meta charset="UTF-8">']
    if op == "markdown_html":
        for line in text.splitlines():
            match = re.match(r"^(#{1,6}) ", line)
            tag = "h" + str(len(match[1])) if match else "p"
            value = line[match.end() :] if match else line
            parts.append(f"<{tag}>{escape(value)}</{tag}>")
    elif op == "word_html":
        doc = Document(local_office._source(body))
        parts.extend("<p>" + escape(p.text) + "</p>" for p in doc.paragraphs)
        parts.extend(_table([c.text for c in row.cells] for row in t.rows) for t in doc.tables)
    elif op == "excel_html":
        parts.append(
            _table(pro_excel._rows(load_workbook(local_office._source(body), keep_links=False)[a["sheet"]]))
        )
    elif op == "ppt_html":
        for i, s in enumerate(Presentation(local_office._source(body)).slides, 1):
            parts.append(f"<h2>{i}</h2>")
            parts.extend("<p>" + escape(sh.text) + "</p>" for sh in s.shapes if sh.has_text_frame)
    return "html", "\n".join(parts).encode()
