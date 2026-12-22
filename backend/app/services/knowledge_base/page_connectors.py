"""Explicit page allowlists for Microsoft Graph, Confluence Cloud and Feishu Docs."""

import json
import os
import re
from urllib.parse import quote

from .parsing import _strip_html


def _parts(value):
    if isinstance(value, dict):
        for key, part in value.items():
            if key == "innerHtml" and isinstance(part, str):
                yield _strip_html(part)
            else:
                yield from _parts(part)
    elif isinstance(value, list):
        for item in value:
            yield from _parts(item)


def page_records(kind, fetch):
    token = os.environ["KNOWLEDGE_SOURCE_TOKEN"]
    ids = json.loads(os.environ["KNOWLEDGE_PAGE_IDS"])
    readers = json.loads(os.environ["KNOWLEDGE_PAGE_READERS"])
    if not token.strip() or not isinstance(ids, list) or not 1 <= len(ids) <= 100:
        raise ValueError("Supply token and 1 to 100 page IDs")
    if not isinstance(readers, list) or not readers:
        raise ValueError("Explicit reader list required")
    records = []
    for page in ids:
        if not isinstance(page, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", page):
            raise ValueError("Invalid page identifier")
        if kind == "sharepoint":
            site = os.environ["KNOWLEDGE_SHAREPOINT_SITE_ID"]
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.,-]+", site):
                raise ValueError("Invalid SharePoint site ID")
            url = f"https://graph.microsoft.com/v1.0/sites/{quote(site, safe=',')}/pages/{page}"
            data = fetch(url + "/microsoft.graph.sitePage?$expand=canvasLayout", token)
            body = "\n".join(_parts(data["canvasLayout"]))
        elif kind == "confluence":
            cloud = os.environ["KNOWLEDGE_CONFLUENCE_CLOUD_ID"]
            if not re.fullmatch(r"[a-zA-Z0-9-]+", cloud) or not page.isdigit():
                raise ValueError("Expected Confluence Cloud ID and numeric page ID")
            url = f"https://api.atlassian.com/ex/confluence/{cloud}/wiki/api/v2/pages/{page}"
            data = fetch(url + "?body-format=storage", token)
            body = _strip_html(data["body"]["storage"]["value"])
        elif kind == "feishu":
            url = f"https://open.feishu.cn/open-apis/docx/v1/documents/{page}/raw_content"
            data = fetch(url, token)
            if data.get("code") != 0:
                raise ValueError("Feishu rejected the request")
            body = data["data"]["content"]
        else:
            raise ValueError("Unknown page connector")
        if not isinstance(body, str) or not body.strip():
            raise ValueError("Page has no readable text")
        records.append({"id": page, "content": body.strip(), "readers": readers})
    return records
