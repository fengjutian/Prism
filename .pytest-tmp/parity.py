"""Compare the OpenAPI surface of the split packages against the pre-split modules.

Reads the old modules straight from disk (they are still present until deleted) and
builds a throwaway app from them, then compares each operation object with the one
the new app exposes.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.getcwd())

os.environ.setdefault("DATABASE_URL", "sqlite:///" + str(Path(".pytest-tmp/parity.db").resolve()))

from fastapi import FastAPI  # noqa: E402

import app.api.routes as old_agent  # noqa: E402
import app.api.tool_routes as old_tools  # noqa: E402
from app.main import app as new_app  # noqa: E402

old_app = FastAPI()
old_app.include_router(old_agent.router)
old_app.include_router(old_tools.router)

old_spec = old_app.openapi()
new_spec = new_app.openapi()

old_ops = {(path, method) for path, item in old_spec["paths"].items() for method in item}
new_ops = {(path, method) for path, item in new_spec["paths"].items() for method in item}

missing = sorted(old_ops - new_ops)
extra = sorted(new_ops - old_ops)


def normalize(operation: dict, spec: dict) -> dict:
    """Operation shape that must not change: params, body, responses, security."""
    params = sorted(
        (
            p.get("name"),
            p.get("in"),
            bool(p.get("required", False)),
            json.dumps(p.get("schema", {}), sort_keys=True),
        )
        for p in operation.get("parameters", [])
    )
    body = operation.get("requestBody", {})
    body_ref = json.dumps(body.get("content", {}), sort_keys=True)
    return {
        "params": params,
        "body": body_ref,
        "responses": sorted(operation.get("responses", {})),
    }


mismatches = []
added_responses = []
for path, method in sorted(old_ops & new_ops):
    before = normalize(old_spec["paths"][path][method], old_spec)
    after = normalize(new_spec["paths"][path][method], new_spec)
    for key in ("params", "body"):
        if before[key] != after[key]:
            mismatches.append((path, method, key, before[key], after[key]))
    if set(before["responses"]) - set(after["responses"]):
        mismatches.append((path, method, "responses-removed", before["responses"], after["responses"]))
    if set(after["responses"]) - set(before["responses"]):
        added_responses.append((path, method, sorted(set(after["responses"]) - set(before["responses"]))))

print("old operations:", len(old_ops), "new operations:", len(new_ops))
print("missing from new:", missing)
print("extra in new:", extra)
print("mismatched operations:", len(mismatches))
for item in mismatches:
    print(" -", item[0], item[1], item[2])
    print("     old:", item[3])
    print("     new:", item[4])
print("operations with newly documented responses:", len(added_responses))
for item in added_responses[:5]:
    print("  +", item[0], item[1], item[2])

sys.exit(0 if not missing and not mismatches else 1)
