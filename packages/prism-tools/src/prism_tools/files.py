import hashlib


def inspect_files(op, args, read_bytes):
    if op == "checksum":
        body = read_bytes(args["path"])
        return {"bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}
    if op == "compare":
        left, right = (read_bytes(p) for p in args["paths"])
        offset = None
        if left != right:
            offset = next(
                (i for i, (x, y) in enumerate(zip(left, right, strict=False)) if x != y),
                min(len(left), len(right)),
            )
        return {"equal": offset is None, "first_difference": offset, "sizes": [len(left), len(right)]}
    if op != "duplicates":
        raise ValueError
    groups = {}
    remaining = 32 * 1024**2
    for path in args["files"]:
        body = read_bytes(path)
        remaining -= len(body)
        if remaining < 0:
            raise ValueError
        groups.setdefault(hashlib.sha256(body).hexdigest(), []).append(path)
    return {"groups": [paths for paths in groups.values() if len(paths) > 1], "checked": len(args["files"])}
