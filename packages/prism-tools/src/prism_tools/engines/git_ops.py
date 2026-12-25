import re
from pathlib import Path

from . import inspect_refs
from .git_runner import _run_git, ensure_repo


def inspect(repository, name, args):
    target = Path(repository).resolve(strict=True)
    ensure_repo(target)
    if "repo" in args:
        raise ValueError("Pass a trusted repository to ToolRegistry, not in tool arguments")
    if name in inspect_refs.TOOLS:
        return inspect_refs.inspect(target, name, args)
    rev = args.get("revision", "HEAD")
    if not re.fullmatch(r"HEAD|[0-9a-fA-F]{7,64}", rev):
        raise ValueError("Invalid revision")
    commands = {
        "git.status": ["status", "--porcelain=v1", "--ignore-submodules=all"],
        "git.log": [
            "log",
            "--no-show-signature",
            "--no-notes",
            "-n",
            str(max(1, min(100, int(args.get("limit", 30))))),
            "--format=%H %cs %s",
        ],
        "git.diff": [
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--ignore-submodules=all",
            *(["--cached"] if args.get("staged") else []),
            "--",
        ],
        "git.show": ["show", "--no-ext-diff", "--no-textconv", "--no-show-signature", rev, "--"],
    }
    _, raw, _ = _run_git(target, commands[name], max_bytes=524289)
    return {"text": raw[:524288].decode("utf8", "replace"), "truncated": len(raw) > 524288}
