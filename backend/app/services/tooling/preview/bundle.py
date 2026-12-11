"""Collect local static dependencies without running project code."""

import posixpath
import re
from collections import deque
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

from app.core.errors import AppError
from app.services.tooling.workspace.actions import invalid
from app.services.tooling.workspace.local_directory import _read_local_bytes


def css_urls(text):
    return [
        a or b
        for a, b in re.findall(r"""url\(\s*["']?([^)'"]+?)["']?\s*\)|@import\s+["']([^"']+)["']""", text, re.I)
    ]


def module_urls(text):
    return re.findall(r"""(?:\bfrom\s*|\bimport\s*(?:\(\s*)?)["']([./][^"']+)["']""", text)


class Dependencies(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []
        self.tag = ""

    def handle_starttag(self, tag, attrs):
        self.tag = tag
        attrs = dict(attrs)
        for key in ("src", "poster", "srcset", "style", "href"):
            value = attrs.get(key)
            if not value:
                continue
            if key == "style":
                self.urls.extend(css_urls(value))
            elif key == "srcset":
                self.urls.extend(part.split()[0] for part in value.split(",") if part.strip())
            elif key != "href" or tag == "link":
                self.urls.append(value)

    def handle_endtag(self, tag):
        self.tag = ""

    def handle_data(self, data):
        if self.tag == "style":
            self.urls.extend(css_urls(data))
        elif self.tag == "script":
            self.urls.extend(module_urls(data))


def bundle(entry, grant):
    queue = deque([entry])
    seen, files, missing = set(), [], []
    total = 0
    while queue:
        name = queue.popleft()
        if name in seen:
            continue
        seen.add(name)
        if len(seen) > 128:
            raise invalid("预览依赖超过 128 项")
        try:
            _, _, data = _read_local_bytes({"path": name}, grant_key=grant)
        except AppError:
            if name == entry:
                raise
            missing.append(name)
            continue
        total += len(data)
        if total > 32 * 1024 * 1024:
            raise invalid("预览依赖超过 32 MiB")
        files.append(name)
        ext = posixpath.splitext(name)[1].lower()
        if ext not in {".html", ".htm", ".css", ".js", ".mjs"}:
            continue
        text = data.decode("utf-8-sig", errors="replace")
        if ext in {".html", ".htm"}:
            parser = Dependencies()
            parser.feed(text)
            urls = parser.urls
        else:
            urls = css_urls(text) if ext == ".css" else module_urls(text)
        for raw in urls:
            url = urlsplit(raw.strip())
            if url.scheme or url.netloc or not url.path:
                continue
            path = unquote(url.path)
            queue.append(posixpath.normpath(posixpath.join(posixpath.dirname(name), path)).lstrip("/"))
    return {"entry": entry, "files": files, "missing_or_unreadable": missing}
