"""Fixed read-only Git queries. No caller-defined options or ref syntax."""

import re
from pathlib import PurePosixPath

from app.core.errors import AppError, ErrorCode
from app.services.git.repo import _run_git
from app.services.tooling.developer_catalog import GIT

_REF = r"^(HEAD|[0-9a-fA-F]{7,64})$"


def schema(name):
    props = {"repo": {"type": "string", "minLength": 1, "maxLength": 1024}}
    for k in GIT[name][1].split():
        props[k] = (
            {"type": "string", "pattern": _REF}
            if k != "path"
            else {"type": "string", "minLength": 1, "maxLength": 512}
        )
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def report(target, name, a):
    op = name.split(".")[1]
    base = a.get("base", "HEAD")
    rev = a.get("revision", "HEAD")
    path = a.get("path", "file")
    if (
        not all(re.fullmatch(_REF, r) for r in (base, rev))
        or not path
        or path.startswith(("-", "/"))
        or any(c in path for c in ":\\\0\n\r")
        or ".." in PurePosixPath(path).parts
    ):
        raise AppError(ErrorCode.VALIDATION_ERROR, "请使用有效的 Git 提交标识和仓库内相对路径。", status_code=422)
    diff = ["diff", "--no-ext-diff", "--no-textconv"]
    log = ["log", "--no-show-signature", "--no-notes", "--max-count=100", "--format=%H %cs %s"]
    args = {
        "current": ["branch", "--show-current"],
        "head_id": ["rev-parse", "--verify", "HEAD"],
        "parents": ["rev-list", "--parents", "-n", "1", rev, "--"],
        "merge_base": ["merge-base", base, rev],
        "divergence": ["rev-list", "--left-right", "--count", base + "..." + rev, "--"],
        "range_log": [*log, base + ".." + rev, "--"],
        "range_stats": [*diff, "--numstat", base, rev, "--"],
        "range_files": [*diff, "--name-status", "--no-renames", base, rev, "--"],
        "renames": [*diff, "--name-status", "--diff-filter=R", "-M", "-l200", base, rev, "--"],
        "directory_stats": [*diff, "--dirstat=files,0", base, rev, "--"],
        "contributors": ["shortlog", "--summary", "--numbered", "HEAD", "--"],
        "merges": [*log, "--merges", "HEAD", "--"],
        "roots": ["rev-list", "--max-parents=0", "--max-count=100", "HEAD", "--"],
        "recent_branches": [
            "for-each-ref",
            "--count=100",
            "--sort=-committerdate",
            "--format=%(refname:short) %(committerdate:short)",
            "refs/heads/",
        ],
        "contains": [
            "for-each-ref",
            "--count=100",
            "--contains=" + rev,
            "--format=%(refname:short)",
            "refs/heads/",
        ],
        "tag_points": [
            "for-each-ref",
            "--count=100",
            "--points-at=" + rev,
            "--format=%(refname:short)",
            "refs/tags/",
        ],
        "file_history": [*log, "--no-ext-diff", "--no-textconv", "HEAD", "--", ":(literal)" + path],
        "index_modes": ["ls-files", "--stage", "--"],
    }[op]
    _, raw, _ = _run_git(target, args, timeout=15, max_bytes=65537, read_query=True)
    rows = raw[:65536].decode("utf8", "replace").splitlines()
    if op == "divergence":
        left, right = map(int, rows[0].split())
        return {"base_only": left, "revision_only": right}
    return {
        "items": [s[:512] for s in rows[:100]],
        "truncated": len(raw) > 65536 or len(rows) >= 100 or any(len(s) > 512 for s in rows),
    }
