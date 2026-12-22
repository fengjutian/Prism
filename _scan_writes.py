import ast, os

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend", "app", "api")
WRITE_METHODS = {"post", "put", "patch", "delete"}

for dirpath, _, files in os.walk(ROOT):
    for fn in files:
        if not fn.endswith(".py"):
            continue
        path = os.path.join(dirpath, fn)
        rel = os.path.relpath(path, ROOT)
        src = open(path, encoding="utf-8").read()
        tree = ast.parse(src, filename=path)
        router_deps = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                f = node.value.func
                if isinstance(f, ast.Name) and f.id == "APIRouter":
                    for kw in node.value.keywords:
                        if kw.arg == "dependencies":
                            router_deps.append(ast.unparse(kw.value))
        for node in tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for dec in node.decorator_list:
                if not (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)):
                    continue
                if not (isinstance(dec.func.value, ast.Name) and dec.func.value.id in ("router", "unavailable_router")):
                    continue
                method = dec.func.attr
                if method not in WRITE_METHODS:
                    continue
                route = ast.unparse(dec.args[0]) if dec.args else "?"
                seg = ast.get_source_segment(src, node) or ""
                has_read_only = ("require_permission(READ" in seg or "require_permission( read" in seg) 
                perms = []
                for token in ("WRITE_AGENTS","WRITE_TOOLS","WRITE_POLICY","WRITE_KEYS","WRITE_SKILLS","WRITE_MEMBERS","WRITE_SECRETS","READ","INVOKE_TOOLS"):
                    if f"require_permission({token}" in seg or f"require_permission({token}," in seg:
                        perms.append(token)
                # only when no write perm at all
                if not any(p.startswith("WRITE_") for p in perms):
                    print(f"{rel}:{node.lineno} {method.upper()} {route} perms={perms} routerdeps={router_deps}")
