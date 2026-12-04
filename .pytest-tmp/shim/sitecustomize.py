"""Local-only shim: make tempfile.mkdtemp() usable under the DSH Windows sandbox.

`tempfile.mkdtemp()` creates the directory with mode 0o700, which yields a
security descriptor the sandbox token cannot write into. `os.mkdir()` (default
mode) inherits the writable grant from its parent, so replicate mkdtemp with it.

This file lives outside the repository sources and is not part of the project.
"""

from __future__ import annotations

import os
import tempfile

_candidate = tempfile._get_candidate_names


def _mkdtemp(suffix: str | None = None, prefix: str | None = None, dir: str | None = None) -> str:
    base = dir or tempfile.gettempdir()
    suffix = suffix or ""
    prefix = prefix or "tmp"
    for _ in range(10_000):
        path = os.path.join(base, prefix + next(_candidate()) + suffix)
        try:
            os.mkdir(path)
        except FileExistsError:
            continue
        return path
    raise FileExistsError(f"could not create a temp dir in {base}")


tempfile.mkdtemp = _mkdtemp
