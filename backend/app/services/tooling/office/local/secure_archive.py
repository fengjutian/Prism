"""Fixed 7-Zip commands with stdin credentials and bounded stdout extraction."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from app.core.errors import AppError, ErrorCode
from app.services.tooling.workspace.local_directory import read_local_bytes

LIMIT = 16 * 1024**2
FORMATS = {"archive7z": "7z", "rar": "rar", "zip_aes": "zip"}


def binary():
    if os.name == "nt":
        for base, suffix in (("LOCALAPPDATA", "Prism/tools/7-Zip"), ("ProgramFiles", "7-Zip")):
            if os.environ.get(base):
                path = Path(os.environ[base]) / suffix / "7z.exe"
                if path.is_file() and path.with_name("7z.dll").is_file():
                    return str(path)
    for program in ("7zz", "7z"):
        found = shutil.which(program)
        if found and Path(found).is_absolute() and Path(found).resolve().parent != Path.cwd():
            return found
    raise AppError(
        ErrorCode.TOOL_EXECUTION_FAILED, "请安装完整的 7-Zip 并确认服务可找到 7z 或 7zz。", status_code=422
    )


def _command(root, params, password, deadline, limit):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ValueError
    cmd = [binary(), *params[:1], "-bd", "-y", "-sccUTF-8", "-spd", "-mmt=2", *params[1:]]
    with subprocess.Popen(
        cmd,
        cwd=root,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as child:
        timer = threading.Timer(min(remaining, 30), child.kill)
        timer.start()
        try:
            if password:
                child.stdin.write((password + "\n").encode())
            child.stdin.close()
            data = child.stdout.read(limit + 1)
            if len(data) > limit or child.wait() != 0:
                raise ValueError
            return data
        finally:
            timer.cancel()
            if child.poll() is None:
                child.kill()


def _list(root, source, kind, password, deadline, validate):
    data = _command(root, ["l", "-slt", "-ba", "-t" + kind, "--", source], password, deadline, 512 * 1024)
    result = {}
    total = 0
    text = data.decode("utf-8").replace("\r\n", "\n")
    first = text.find("Path = ")
    if first < 0:
        raise ValueError
    for block in text[first:].strip("\n").split("\n\n"):
        fields = {}
        for line in block.split("\n"):
            key, sep, value = line.partition(" = ")
            if not sep or key in fields:
                raise ValueError
            fields[key] = value
        path = fields["Path"].replace(os.sep, "/")
        validate([path])
        attrs = fields.get("Attributes", "")
        if (
            any(fields.get(k) for k in ("Symbolic Link", "Hard Link", "Copy Link", "Comment"))
            or any(fields.get(k) == "+" for k in ("Alternate Stream", "Split Before", "Split After", "Anti"))
            or any(part.startswith(("l", "b", "c", "p", "s")) for part in attrs.split() if len(part) >= 10)
        ):
            raise ValueError
        if fields.get("Folder") == "+" or attrs.startswith("D"):
            continue
        size = int(fields["Size"])
        total += size
        if path in result or not 0 <= size <= LIMIT or total > 2 * LIMIT or len(result) >= 50:
            raise ValueError
        result[path] = {"name": path, "size": size, "encrypted": fields.get("Encrypted") == "+"}
    validate(result)
    return result


def _create(root, kind, args, grant, password, deadline, validate):
    if kind == "zip" and not (password.isascii() and password.isprintable()):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "创建加密 ZIP 请使用可打印 ASCII 密码。中文密码可改用 7z 格式。",
            status_code=422,
        )
    paths = args["files"]
    validate(paths)
    if kind == "rar" or (kind == "zip" and not password) or not 1 <= len(paths) <= 50:
        raise ValueError
    folder = root / "input"
    folder.mkdir()
    total = 0
    for path in paths:
        data = read_local_bytes(path, grant_key=grant)
        total += len(data)
        if total > 2 * LIMIT:
            raise ValueError
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    output = root / ("archive." + kind)
    options = ["-p", "-mhe=on" if kind == "7z" else "-mem=AES256"] if password else []
    _command(folder, ["a", "-t" + kind, *options, "--", str(output), "."], password, deadline, 128 * 1024)
    if not 0 < output.stat().st_size <= LIMIT:
        raise ValueError
    return [(output.name, output.read_bytes())]


def process(name, args, grant, validate):
    prefix, op = name.split(".")
    kind = FORMATS[prefix]
    password = args.get("password_ref", "")
    if "password_ref" in args and (
        not password or len(password.encode()) > 512 or any(ord(c) < 32 for c in password)
    ):
        raise ValueError
    deadline = time.monotonic() + 75
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        if op == "create":
            return _create(root, kind, args, grant, password, deadline, validate)
        if not args["path"].lower().endswith("." + kind):
            raise ValueError
        data = read_local_bytes(args["path"], grant_key=grant)
        source = "input." + kind
        if kind == "rar" and data.startswith(b"Rar!\x1a\x07\x01\x00"):
            kind = "rar5"
        (root / source).write_bytes(data)
        entries = _list(root, source, kind, password, deadline, validate)
        if op == "list":
            return {"items": list(entries.values())}
        names = [args["member"]] if op == "read_text" else args.get("members", list(entries))
        if not names or len(names) != len(set(names)):
            raise ValueError
        outputs = []
        for key in names:
            entry = entries[key]
            if entry["encrypted"] and not password:
                raise AppError(
                    ErrorCode.TOOL_EXECUTION_FAILED, "加密成员需要已授权的密码凭据引用。", status_code=422
                )
            body = _command(root, ["x", "-so", "-t" + kind, "--", source, key], password, deadline, entry["size"])
            if len(body) != entry["size"]:
                raise ValueError
            if op == "read_text":
                text = body.decode("utf-8-sig")
                if "\0" in text:
                    raise ValueError
                return {"text": text[:16000], "truncated": len(text) > 16000}
            if op == "extract":
                outputs.append((key, body))
        if op == "verify":
            return {"ok": True, "files": len(entries)}
        if op != "extract":
            raise ValueError
        return outputs
