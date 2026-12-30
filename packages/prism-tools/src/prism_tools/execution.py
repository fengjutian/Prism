"""Dispatch only declared tools. Host-selected readers and trusted repositories are capabilities."""

from functools import partial
from importlib import import_module

from . import advanced_catalog, developer_catalog, extensions, local_catalog, pro_catalog, quality_catalog
from .business_catalog import TOOLS as BUSINESS
from .engines import bundle, git_ops, insights, sqlite_tools, workflow_review
from .engines.local import local_zip, secure_archive
from .files import inspect_files
from .metadata import KITS_BY_NAME

# Optional engines are imported only if requested. Core catalog operations have no dependencies.
_LOADERS = {
    name: partial(import_module, path)
    for name, path in {
        "base": "prism_tools.engines.shared.base",
        "business": "prism_tools.engines.business",
        "inspection": "prism_tools.engines.inspection",
        "advanced_local": "prism_tools.engines.advanced.advanced_local",
        "pro_local": "prism_tools.engines.pro.pro_local",
        "developer_local": "prism_tools.engines.developer_local",
        "site_review": "prism_tools.engines.site_review",
        "local_data": "prism_tools.engines.local.local_data",
        "code_navigation": "prism_tools.engines.code_navigation",
    }.items()
}


def _load(module, extra):
    try:
        return _LOADERS[module]()
    except ImportError as exc:
        raise ImportError(f"Install prism-tools[{extra}] for {module}: {exc}") from exc


def portable(name):
    return (
        name in extensions.TOOLS
        or name in BUSINESS
        or name in local_catalog.BASE_TOOLS
        or name in advanced_catalog.TOOLS
        or (name in pro_catalog.TOOLS and name not in pro_catalog.HOST_TOOLS)
        or name in quality_catalog.TOOLS
        or name in developer_catalog.LOCAL
        or name in developer_catalog.BROWSER
        or name.startswith(("git.", "database.", "code."))
        and name in KITS_BY_NAME
    )


def _check_files(name, a):
    key = {"file.checksum": "path", "file.compare": "paths", "file.duplicates": "files"}[name]
    if set(a) != {key}:
        raise ValueError("Unexpected or missing arguments")
    paths = [a[key]] if key == "path" else a[key]
    if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p for p in paths):
        raise ValueError("Expected non-empty path strings")
    if name == "file.compare" and len(paths) != 2:
        raise ValueError("Comparison requires two paths")


def dispatch(name, a, reader, repository, secret, embed=None, embedding_name=None, knowledge_index=None):
    kind, op = name.split(".", 1)
    if name in BUSINESS:
        if set(a) != set(BUSINESS[name][1].split()):
            raise ValueError("Check required fields with --describe")
        return _load("business", "office").run(kind, op, a, reader, embed, embedding_name, knowledge_index)
    if name in extensions.TOOLS:
        if set(a) != set(extensions.TOOLS[name][1].split()):
            raise ValueError("Check required fields with --describe")
        if kind in {"pdf", "word", "excel", "ppt", "ocr"}:
            reader(a["path"])  # Check input access before optional imports. The reader caches bytes.
            return _load("inspection", "office").inspect_document(name, a, reader)
        return insights.analyze(name, a, reader, embed, embedding_name, knowledge_index)
    if kind == "git":
        if repository is None:
            raise PermissionError("Select a trusted repository when creating the registry")
        return git_ops.inspect(repository, name, a)
    if kind == "database":
        return sqlite_tools.inspect(name, a, reader)
    if kind == "workflow":
        return workflow_review.process(op, a, reader)
    if name == "site.assets":
        return bundle.bundle(a["path"], reader)
    if name in developer_catalog.BROWSER or kind == "site":
        return _load("site_review", "browser").process(name if kind == "browser" else op, a, reader)
    if name in developer_catalog.LOCAL:
        return _load("developer_local", "developer").process(name, a, reader)
    if kind == "code":
        return _load("code_navigation", "developer").navigate(name, a, reader)
    if name in pro_catalog.TOOLS:
        return _load("pro_local", "office").process(kind, op, a, reader)
    if name in advanced_catalog.TOOLS:
        return _load("advanced_local", "office").process(kind, op, a, reader)
    if kind == "file":
        _check_files(name, a)
        return inspect_files(op, a, reader)
    if kind == "data":
        return _load("local_data", "office").transform(op, a, reader)
    if kind in secure_archive.FORMATS:
        if "password_ref" in a:
            if secret is None:
                raise PermissionError("Provide a host credential resolver")
            a = {**a, "password_ref": secret(a["password_ref"])}
        return secure_archive.process(name, a, reader, local_zip._validate)
    if kind == "gzip":
        return local_zip._gzip_file(name, a, reader)
    if kind == "tar" or name == "zip.to_tar":
        return local_zip._tar_operation(name, a, reader)
    if kind == "zip":
        return local_zip.process(name, a, reader)
    return _load("base", "office").process(name, a, reader)


def execute(
    name,
    arguments,
    read_bytes,
    repository,
    secret,
    embed=None,
    embedding_name=None,
    knowledge_index=None,
):
    if not portable(name):
        raise NotImplementedError(f"{name} requires a host executor")
    if not isinstance(arguments, dict):
        raise ValueError("Arguments must be an object")
    remaining = 32 * 1024**2
    cache = {}

    def reader(path):
        nonlocal remaining
        if not isinstance(path, str) or not path:
            raise ValueError("Expected a non-empty input name")
        if read_bytes is None:
            raise PermissionError("No input reader configured")
        if path not in cache:
            if len(cache) >= 200:
                raise ValueError("Too many input files")
            body = read_bytes(path)
            if not isinstance(body, bytes):
                raise TypeError("The input reader must return bytes")
            remaining -= len(body)
            if remaining < 0:
                raise ValueError("Inputs exceed 32 MiB")
            cache[path] = body
        return cache[path]

    try:
        return dispatch(
            name,
            arguments,
            reader,
            repository,
            secret,
            embed,
            embedding_name,
            knowledge_index,
        )
    except KeyError as exc:
        raise ValueError(f"Missing input or argument: {exc}") from exc
