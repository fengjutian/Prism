"""Local syntax-based reports; never import or execute the selected source."""

import ast
import io
import json
import re
import tokenize
import tomllib
from collections import Counter, defaultdict
from graphlib import CycleError, TopologicalSorter
from pathlib import PurePosixPath

_FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
_DEFINITION = (*_FUNCTION, ast.ClassDef)


def _module(source):
    if len(source) > 512000:
        raise ValueError
    return ast.parse(source)


def _imports(root):
    for node in ast.walk(root):
        if isinstance(node, ast.Import | ast.ImportFrom):
            for item in node.names:
                module = node.module or item.name if isinstance(node, ast.ImportFrom) else item.name
                yield {"module": module, "alias": item.asname or item.name.split(".")[0], "line": node.lineno}


def _graph(op, a, paths, texts):
    modules = {}
    for path, text in zip(paths, texts, strict=True):
        key = PurePosixPath(path).stem
        if key in modules:
            raise ValueError
        modules[key] = _module(text)
    if op == "duplicates":
        bodies = defaultdict(list)
        for key, tree in modules.items():
            for node in ast.walk(tree):
                if isinstance(node, _FUNCTION) and len(node.body) > 1:
                    bodies[ast.dump(ast.Module(body=node.body, type_ignores=[]))].append(
                        [key, node.name, node.lineno]
                    )
        return {"groups": [group for group in bodies.values() if len(group) > 1][:100]}
    deps = {
        k: sorted({i["module"].split(".")[0] for i in _imports(v)} & modules.keys()) for k, v in modules.items()
    }
    if op == "module_graph":
        return {"dependencies": deps}
    if op == "cycles":
        try:
            tuple(TopologicalSorter(deps).static_order())
        except CycleError as exc:
            return {"cycle": exc.args[1]}
        return {"cycle": []}
    if a["module"] not in deps:
        raise ValueError
    affected = {a["module"]}
    for _ in deps:
        affected |= {k for k, v in deps.items() if affected.intersection(v)}
    return {"upstream": sorted(affected - {a["module"]})}


def _calls(tree):
    edges = []

    class Visitor(ast.NodeVisitor):
        owner = "<module>"

        def visit_FunctionDef(self, node):
            old = self.owner
            self.owner = node.name
            self.generic_visit(node)
            self.owner = old

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_Call(self, node):
            if len(edges) < 300 and isinstance(node.func, ast.Name | ast.Attribute):
                edges.append([self.owner, getattr(node.func, "id", None) or node.func.attr, node.lineno])
            self.generic_visit(node)

    Visitor().visit(tree)
    return {"edges": edges}


def report(op, a, paths, inputs):
    texts = [b.decode("utf-8-sig") for b in inputs]
    if len(paths) > 1:
        return _graph(op, a, paths, texts)
    text = texts[0]
    lines = text.splitlines()
    if op == "json_format":
        return "json", json.dumps(json.loads(text), allow_nan=False, indent=2, ensure_ascii=False).encode()
    if op == "toml_check":
        return {"keys": sorted(tomllib.loads(text))[:500]}
    if op == "patch_summary":
        changes = []
        for line in lines:
            if line.startswith("diff --git "):
                changes.append({"header": line[:256], "added": 0, "removed": 0})
            elif changes and line.startswith(("+", "-")) and not line.startswith(("+++ ", "--- ")):
                changes[-1]["added" if line[0] == "+" else "removed"] += 1
        return {"files": changes[:200]}
    if op == "whitespace":
        return {
            "trailing": [i for i, line in enumerate(lines, 1) if line.rstrip() != line][:200],
            "tabs": [i for i, line in enumerate(lines, 1) if line.startswith("\t")][:200],
            "crlf": text.count("\r\n"),
            "newline": text.endswith("\n"),
        }
    if op in ("todos", "metrics"):
        comments = [t for t in tokenize.generate_tokens(io.StringIO(text).readline) if t.type == tokenize.COMMENT]
        if op == "todos":
            return {
                "todos": [
                    [t.start[0], t.string[:180]]
                    for t in comments
                    if re.search(r"\b(TODO|FIXME|XXX)\b", t.string, re.I)
                ][:200]
            }
        return {"lines": len(lines), "comments": len(comments), "blank": sum(not line.strip() for line in lines)}
    root = _module(text)
    nodes = list(ast.walk(root))
    defs = [n for n in nodes if isinstance(n, _DEFINITION)]
    functions = [n for n in defs if isinstance(n, _FUNCTION)]
    if op == "call_graph":
        return _calls(root)
    if op == "ast":
        return {"types": Counter(type(n).__name__ for n in nodes)}
    if op in ("imports", "unused_imports"):
        used = {n.id for n in nodes if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
        return {"imports": [i for i in _imports(root) if op == "imports" or i["alias"] not in used][:300]}
    if op == "outline":
        return "md", (
            "# API\n\n"
            + "\n".join(
                f"- {n.name} (L{n.lineno})"
                for n in root.body
                if isinstance(n, _DEFINITION) and not n.name.startswith("_")
            )
            + "\n"
        ).encode()
    if op == "docstrings":
        rows = [[n.lineno, n.name] for n in defs if not n.name.startswith("_") and not ast.get_docstring(n)]
    elif op == "long_functions":
        rows = [
            [n.name, n.end_lineno - n.lineno + 1] for n in functions if n.end_lineno - n.lineno + 1 >= a["lines"]
        ]
    elif op == "tests":
        rows = [[n.lineno, n.name] for n in functions if n.name.startswith("test")]
    elif op == "complexity":
        branches = (
            ast.If,
            ast.For,
            ast.AsyncFor,
            ast.While,
            ast.ExceptHandler,
            ast.IfExp,
            ast.BoolOp,
            ast.comprehension,
        )
        rows = [[n.name, 1 + sum(isinstance(c, branches) for c in ast.walk(n))] for n in functions[:200]]
    elif op == "signatures":
        rows = [
            [n.name, ast.unparse(n.args)[:240], ast.unparse(n.returns)[:80] if n.returns else None]
            for n in functions[:150]
        ]
    elif op == "inheritance":
        rows = [[n.name, [ast.unparse(v)[:80] for v in n.bases[:8]]] for n in defs if isinstance(n, ast.ClassDef)]
    elif op == "decorators":
        rows = [[n.name, ast.unparse(d)[:128]] for n in defs for d in n.decorator_list]
    else:
        types = {
            "exceptions": (ast.Raise, ast.ExceptHandler),
            "async_points": (ast.Await, ast.AsyncFor, ast.AsyncWith),
            "assertions": (ast.Assert,),
        }[op]
        rows = [
            [n.lineno, type(n).__name__, lines[n.lineno - 1].strip()[:140]] for n in nodes if isinstance(n, types)
        ]
    return {"items": rows[:200], "count": len(rows)}
