"""Bounded source checks on files already observed through authorized tools."""

import re
from dataclasses import replace
from pathlib import PurePosixPath
from uuid import uuid4

from app.services.model_providers.model_gateway import ToolCall

PREVIEW = "workspace.compare_interaction"
SOURCE = (".js", ".ts", ".jsx", ".tsx", ".vue", ".html", ".py")
PLACEHOLDER = re.compile(
    r"\bNotImplementedError\b|^\s*pass\s*$|=>\s*\{\s*\}|\bTODO\b|throw new Error\(['\"]not implemented",
    re.I | re.M,
)
BUTTON = re.compile(r"<(?:button|Button)\b([^>]{0,1000})>", re.S)
ROUTE = re.compile(r"""(?:fetch|request|axios\.\w+)\s*\(\s*['"](/[\w./-]+)""")
API = re.compile(r"""(?:@\w+|\b(?:app|router))\.(?:get|post|put|patch|delete)\(\s*['"](/[\w./-]+)""", re.I)


def inspect_source(path, text):
    flags = []
    for match in PLACEHOLDER.finditer(text):
        flags.append(("placeholder", text.count("\n", 0, match.start()) + 1))
        if len(flags) >= 5:
            break
    for match in BUTTON.finditer(text):
        if not re.search(
            r"onClick|@click|v-on:click|submit|disabled|href|formAction|\{\.\.\.", match.group(1), re.I
        ):
            flags.append(("button", text.count("\n", 0, match.start()) + 1))
        if len(flags) >= 10:
            break
    return {
        "flags": flags,
        "requests": ROUTE.findall(text)[:25],
        "routes": API.findall(text)[:25],
        "imports": re.findall(r"""(?:from\s*|import\s*\(\s*|src\s*=\s*)['"]([^'"]{1,150})""", text)[:60],
        "ui": path.endswith((".tsx", ".jsx", ".vue"))
        and bool(re.search(r"export (?:default )?(?:function|const|class) [A-Z]", text)),
    }


def findings(d):
    files = d.get("sources", {})
    imports = {PurePosixPath(p).stem for f in files.values() for p in f["imports"]}
    routes = {p for f in files.values() for p in f["routes"]}
    issues = []
    for path, f in files.items():
        for kind, line in f["flags"]:
            issues.append({"kind": kind, "path": path, "line": line})
        if (
            f["ui"]
            and PurePosixPath(path).stem not in imports
            and PurePosixPath(path).stem not in {"App", "index", "page", "layout", "main"}
        ):
            issues.append({"kind": "entry", "path": path})
        for req in f["requests"]:
            if not any(req == p or req.endswith(p) for p in routes):
                issues.append({"kind": "api", "path": path, "endpoint": req})
    return issues[:40]


def observe_audit(d, call, result, bad, recorder, turn):
    if not d.get("project"):
        return
    args = getattr(call, "arguments", {}) or {}
    if call.name == PREVIEW and d.get("flow") and args.get("steps") == d["flow"]:
        passed = not bad and result.get("matched") is True
        d["flow_passed"] = passed
        recorder.event(
            "feature.flow",
            iteration=turn,
            passed=passed,
            checks=[
                {"step": i + 1, "passed": s.get("matched") is True}
                for i, s in enumerate(result.get("steps") or [])
                if isinstance(s, dict)
            ][:8],
        )
    if bad or call.name not in {
        "local_directory.read",
        "local_directory.create",
        "local_directory.modify",
        "workspace.managed_read",
        "workspace.managed_write",
        "local_directory.edit",
        "workspace.managed_edit",
    }:
        return
    path = args.get("path", "")
    if not isinstance(path, str) or not path.endswith(SOURCE):
        return
    text = result.get("text") if call.name.endswith("read") else args.get("text")
    fragment = False
    if call.name.endswith("edit"):
        text = args.get("new")
        fragment = True
    files = d.setdefault("sources", {})
    if not isinstance(text, str) or (path not in files and len(files) >= 64):
        return
    files[path] = inspect_source(path, text[:120000])
    recorder.event(
        "feature.audit",
        iteration=turn,
        files=len(files),
        issues=findings(d),
        partial=fragment or len(text) > 120000,
    )


def next_flow(d, names):
    if (
        not d.get("flow")
        or d["restricted"]
        or d.get("flow_passed")
        or d.get("flow_started")
        or PREVIEW not in names
    ):
        return None
    d["flow_started"] = True
    return ToolCall(id="flow_" + uuid4().hex[:18], name=PREVIEW, arguments={"steps": d["flow"]})


def repair_arguments(reply, tools, recorder, turn):
    if not reply.tool_calls:
        return reply
    schemas = {t["function"]["name"]: t["function"].get("parameters", {}) for t in tools or []}
    calls = []
    for call in reply.tool_calls:
        args = dict(call.arguments)
        for key, rule in schemas.get(call.name, {}).get("properties", {}).items():
            value = args.get(key)
            if not isinstance(rule, dict) or not isinstance(value, str):
                continue
            if rule.get("type") == "integer" and re.fullmatch(r"-?(?:0|[1-9]\d{0,8})", value):
                args[key] = int(value)
            elif rule.get("type") == "boolean" and value.lower() in ("true", "false"):
                args[key] = value.lower() == "true"
        if args != call.arguments:
            recorder.event("tool.arguments_normalized", iteration=turn, tool=call.name)
            call = replace(call, arguments=args)
        calls.append(call)
    return replace(reply, tool_calls=tuple(calls))
