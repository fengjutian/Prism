"""Dump the mounted route table + OpenAPI schema for before/after comparison."""

from __future__ import annotations

import json
import sys

from app.main import app

routes = []
for route in app.routes:
    if not hasattr(route, "endpoint"):
        continue
    routes.append(
        {
            "path": route.path,
            "methods": sorted(getattr(route, "methods", None) or ["WS"]),
            "name": route.name,
            "module": route.endpoint.__module__,
            "status_code": getattr(route, "status_code", None),
        }
    )
routes.sort(key=lambda r: (r["path"], ",".join(r["methods"]), r["name"]))

ordered = [
    [r["path"], ",".join(r["methods"]), r["name"]]
    for r in (
        {
            "path": route.path,
            "methods": sorted(getattr(route, "methods", None) or ["WS"]),
            "name": route.name,
        }
        for route in app.routes
        if hasattr(route, "endpoint")
    )
]

schema = app.openapi()
# operationId/tags are stable; the OpenAPI dump also pins params + response models.
out = {"routes": routes, "ordered": ordered, "openapi": schema}
with open(sys.argv[1], "w", encoding="utf-8") as fh:
    json.dump(out, fh, ensure_ascii=False, indent=2, sort_keys=True)
print(f"{len(routes)} routes -> {sys.argv[1]}")
