import ast, os, sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend", "app", "api")

AUTH_NAMES = {"get_principal", "require_permission", "require_platform_admin",
              "require_admin", "require_scope", "authenticate", "get_current_principal"}

def calls_in(node):
    names = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Name):
            names.add(n.id)
        if isinstance(n, ast.Attribute):
            names.add(n.attr)
    return names

rows = []
for dirpath, _, files in os.walk(ROOT):
    for fn in files:
        if not fn.endswith(".py"):
            continue
        path = os.path.join(dirpath, fn)
        tree = ast.parse(open(path, encoding="utf-8").read(), filename=path)
        # router-level dependencies
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                f = node.value.func
                if isinstance(f, ast.Name) and f.id == "APIRouter":
                    for kw in node.value.keywords:
                        if kw.arg == "dependencies":
                            print("ROUTER_DEPS", os.path.relpath(path, ROOT), ast.unparse(kw.value))
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                if not (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)):
                    continue
                if not isinstance(dec.func.value, ast.Name) or dec.func.value.id not in ("router", "unavailable_router"):
                    continue
                method = dec.func.attr
                if method not in ("get", "post", "put", "patch", "delete", "websocket"):
                    continue
                route = ast.unparse(dec.args[0]) if dec.args else "?"
                # gather defaults: Depends(...) calls in args/defaults
                dep_names = set()
                for n in ast.walk(node.args):
                    dep_names |= calls_in(n)
                for d in node.decorator_list:
                    dep_names |= calls_in(d)
                rows.append((os.path.relpath(path, ROOT), node.lineno, method.upper(), route,
                             bool(dep_names & AUTH_NAMES), sorted(dep_names & AUTH_NAMES)))

for r in sorted(rows, key=lambda x: (x[4], x[0], x[1])):
    if not r[4]:
        print("NOAUTH", r[0], r[1], r[2], r[3])
print("total", len(rows), "noauth", sum(1 for r in rows if not r[4]))
