"""Archive operations on authorized bytes; never extract member paths on the host."""

from __future__ import annotations

import gzip
import io
import stat
import tarfile
import unicodedata
import zipfile
import zlib
from pathlib import Path, PureWindowsPath

from prism_tools.engines.shared.support import safe_relative_path

_LIMIT = 16 * 1024**2


def _validate(names):
    seen = set()
    for name in names:
        if safe_relative_path(name) != name or "\\" in name or any(ch in '<>:"|?*' or ord(ch) < 32 for ch in name):
            raise ValueError
        if any(p.endswith((" ", ".")) or PureWindowsPath(p).is_reserved() for p in name.split("/")):
            raise ValueError
        key = unicodedata.normalize("NFC", name).casefold()
        if key in seen or any(key.startswith(s + "/") or s.startswith(key + "/") for s in seen):
            raise ValueError
        seen.add(key)


def _entries(z):
    if len(z.infolist()) > 200:
        raise ValueError
    files = {}
    names = []
    size = 0
    for item in z.infolist():
        if (
            item.orig_filename != item.filename
            or item.flag_bits & 1
            or item.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
        ):
            raise ValueError
        mode = stat.S_IFMT(item.external_attr >> 16)
        if item.is_dir():
            if mode not in (0, stat.S_IFDIR) or item.file_size:
                raise ValueError
            _validate([item.filename[:-1]])
            continue
        if mode not in (0, stat.S_IFREG):
            raise ValueError
        size += item.file_size
        if item.file_size > _LIMIT or size > 2 * _LIMIT:
            raise ValueError
        names.append(item.filename)
        files[item.filename] = item
    _validate(names)
    return files


def _pack(files):
    if len(files) > 200 or sum(map(len, files.values())) > 2 * _LIMIT:
        raise ValueError
    _validate(files)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    if buf.tell() > _LIMIT:
        raise ValueError
    return [("archive.zip", buf.getvalue())]


def _append(files, paths, grant):
    _validate([*files, *paths])
    size = sum(map(len, files.values()))
    for path in paths:
        data = grant(path)
        size += len(data)
        if size > 2 * _LIMIT:
            raise ValueError
        files[path] = data
    return _pack(files)


def process(name, args, grant):
    if name == "zip.create":
        return _append({}, args["files"], grant)
    if not args["path"].lower().endswith(".zip"):
        raise ValueError
    data = grant(args["path"])
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        files = _entries(z)
        if name == "zip.list":
            return {
                "items": [
                    {"name": key, "size": v.file_size, "compressed": v.compress_size} for key, v in files.items()
                ]
            }
        if name == "zip.verify":
            for item in files.values():
                z.read(item)
            return {"ok": True, "files": len(files)}
        if name == "zip.read_text":
            text = z.read(files[args["member"]]).decode("utf-8-sig")
            if "\0" in text:
                raise ValueError
            return {"text": text[:16000], "truncated": len(text) > 16000}
        if name == "zip.extract":
            selected = args.get("members", list(files))
            if not 1 <= len(selected) <= 50 or len(set(selected)) != len(selected):
                raise ValueError
            return [(key, z.read(files[key])) for key in selected]
        if name == "zip.remove":
            removed = set(args["members"])
            if not removed.issubset(files):
                raise ValueError
            return _pack({key: z.read(v) for key, v in files.items() if key not in removed})
        if name == "zip.add":
            return _append({key: z.read(v) for key, v in files.items()}, args["files"], grant)
    raise ValueError


def _gunzip(data, limit):
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    body = decoder.decompress(data, limit + 1)
    if len(body) > limit or not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        raise ValueError
    return body


def _gzip_file(name, args, grant):
    path = args["path"]
    filename = Path(path).name
    data = grant(path)
    if name == "gzip.compress":
        body = gzip.compress(data, compresslevel=6, mtime=0)
        filename += ".gz"
    else:
        if not filename.lower().endswith(".gz"):
            raise ValueError
        body = _gunzip(data, _LIMIT)
        if name == "gzip.verify":
            return {"ok": True, "bytes": len(body)}
        filename = filename[:-3]
    _validate([filename])
    if len(body) > _LIMIT:
        raise ValueError
    return [(filename, body)]


def _make_tar(files, compression):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for key, body in files:
            item = tarfile.TarInfo(key)
            item.size = len(body)
            if buf.tell() + len(body) > 2 * _LIMIT:
                raise ValueError
            archive.addfile(item, io.BytesIO(body))
    if buf.tell() > 2 * _LIMIT:
        raise ValueError
    result = buf.getvalue()
    filename = "archive.tar"
    if compression == "gzip":
        result = gzip.compress(result, compresslevel=6, mtime=0)
        filename += ".gz"
    if len(result) > _LIMIT:
        raise ValueError
    return [(filename, result)]


def _tar_files(data):
    if len(data) % 512 or len(data) < 1024 or data[-1024:] != bytes(1024):
        raise ValueError
    files = {}
    total = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        for index, item in enumerate(archive):
            if index >= 200 or item.sparse is not None or not 0 <= item.size <= _LIMIT:
                raise ValueError
            key = item.name
            while key.startswith("./"):
                key = key[2:]
            if item.isdir() and not item.size:
                if key not in ("", "."):
                    _validate([key])
                continue
            if item.type not in (tarfile.REGTYPE, tarfile.AREGTYPE) or key in files:
                raise ValueError
            total += item.size
            end = item.offset_data + item.size
            if total > 2 * _LIMIT or end > len(data) - 1024:
                raise ValueError
            files[key] = data[item.offset_data : end]
        if any(memoryview(data)[archive.offset :]):
            raise ValueError
    _validate(files)
    return files


def _tar_operation(name, args, grant):
    if name == "tar.create":
        paths = args["files"]
        _validate(paths)
        return _make_tar(((p, grant(p)) for p in paths), args["compression"])
    path = args["path"]
    data = grant(path)
    if name == "zip.to_tar":
        if not path.lower().endswith(".zip"):
            raise ValueError
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            return _make_tar(((key, z.read(item)) for key, item in _entries(z).items()), args["compression"])
    if path.lower().endswith((".tgz", ".tar.gz")):
        data = _gunzip(data, 2 * _LIMIT)
    elif not path.lower().endswith(".tar"):
        raise ValueError
    files = _tar_files(data)
    if name == "tar.list":
        return {"items": [{"name": key, "size": len(value)} for key, value in files.items()]}
    if name == "tar.read_text":
        text = files[args["member"]].decode("utf-8-sig")
        if "\0" in text:
            raise ValueError
        return {"text": text[:16000], "truncated": len(text) > 16000}
    if name == "tar.to_zip":
        return _pack(files)
    if name == "tar.extract":
        selected = args.get("members", list(files))
        if not 1 <= len(selected) <= 50 or len(set(selected)) != len(selected):
            raise ValueError
        return [(key, files[key]) for key in selected]
    raise ValueError
