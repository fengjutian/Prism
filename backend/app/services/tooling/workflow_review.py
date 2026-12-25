"""Read-only inspection of the same DSL used by the workflow runtime."""

import json
import re
from collections import Counter
from graphlib import TopologicalSorter

import prism_workflow_dsl as dsl

from app.services.tooling.developer_catalog import WINDOWS
from app.services.tooling.workspace.local_directory import read_local_bytes


def _read(path, grant):
    data = read_local_bytes(path, grant_key=grant)
    if len(data) > 512000:
        raise ValueError
    return dsl.load(data.decode("utf-8-sig"))


def _layers(spec):
    graph = TopologicalSorter({n.id: {e.source for e in spec.predecessors(n.id)} for n in spec.nodes})
    graph.prepare()
    layers = []
    while graph.is_active():
        layer = sorted(graph.get_ready())
        layers.append(layer)
        graph.done(*layer)
    return layers


def _requirements(spec):
    tools = set()
    agents = set()
    for node in spec.nodes:
        step = node.get("step") if node.kind == "loop" else node.spec
        if step.get("tool"):
            tools.add(str(step["tool"]))
        if step.get("agent"):
            agents.add(str(step["agent"]))
    fields = sorted(set(re.findall(r"\{\{\s*input\.([a-zA-Z_]\w*)", json.dumps(spec.to_dict()))))
    return {"tools": sorted(tools), "agents": sorted(agents), "input_fields": fields}


def _lint(spec):
    issues = []
    for node in spec.nodes:

        def flag(code, node_id=node.id):
            issues.append({"node": node_id, "code": code})

        policy = node.get("retry", {})
        attempts = policy.get("max", 1) if isinstance(policy, dict) else None
        if type(attempts) is not int or not 1 <= attempts <= 10:
            flag("invalid_retry_limit")
        elif attempts > 1 and node.kind in ("tool", "http", "loop", "agent"):
            flag("check_retry_idempotence")
        if node.kind == "branch" and {e.port for e in spec.outgoing(node.id)} != {"true", "false"}:
            flag("branch_coverage")
        if node.kind == "loop" and node.get("max") is None:
            flag("implicit_loop_limit")
        step = node.get("step") if node.kind == "loop" else node.spec
        if step.get("kind", node.kind) == "tool" and not step.get("agent"):
            flag("no_agent_binding")
        if (
            step.get("kind", node.kind) == "tool"
            and str(step.get("tool")).startswith("desktop.")
            and step.get("tool") in WINDOWS
        ):
            flag("requires_conversation_approval")
        if node.get("join") == "any" and len(spec.predecessors(node.id)) < 2:
            flag("redundant_join_any")
    return {"issues": issues, "count": len(issues)}


def _diff(a, b):
    def edges(spec):
        return {(e.source, e.target, e.port or "") for e in spec.edges}

    before, after = ({n["id"]: n for n in s.to_dict()["nodes"]} for s in (a, b))
    return {
        "added": sorted(after.keys() - before.keys()),
        "removed": sorted(before.keys() - after.keys()),
        "changed": sorted(k for k in before.keys() & after.keys() if before[k] != after[k]),
        "added_edges": sorted(edges(b) - edges(a)),
        "removed_edges": sorted(edges(a) - edges(b)),
        "output_changed": a.output != b.output,
        "failure_policy_changed": a.failure_policy != b.failure_policy,
    }


def process(op, a, grant):
    if op == "diff":
        return _diff(*(_read(p, grant) for p in a["paths"]))
    try:
        spec = _read(a["path"], grant)
    except dsl.WorkflowSpecError as exc:
        if op == "validate":
            return {"valid": False, "issue": str(exc)[:512]}
        raise
    if op == "validate":
        return {
            "valid": True,
            "nodes": len(spec.nodes),
            "edges": len(spec.edges),
            "kinds": dict(Counter(n.kind for n in spec.nodes)),
        }
    if op == "requirements":
        return _requirements(spec)
    if op == "lint":
        return _lint(spec)
    if op == "plan":
        return {
            "layers": _layers(spec),
            "branches": {
                n.id: [e.as_dict() for e in spec.outgoing(n.id)] for n in spec.nodes if n.kind == "branch"
            },
            "joins": {n.id: n.get("join", "all") for n in spec.nodes if len(spec.predecessors(n.id)) > 1},
        }
    if op == "diagram":
        return "mmd", dsl.to_mermaid(spec).encode()
    if op == "normalize":
        return "json", json.dumps(spec.to_dict(), ensure_ascii=False, indent=2).encode()
    raise ValueError
