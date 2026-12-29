"""Bounded file comparisons and tabular transformations with artifact-only output.

实现见 `prism_tools.engines.local.local_data` 与 `prism_tools.files`——表格读取、
去重、排序、导出只有一份，在 prism-tools 里。这里只做宿主适配：把后端的
目录授权（或已上传的输入）包装成引擎要的 reader。
"""

from __future__ import annotations

from prism_tools.engines.local import local_data as _engine
from prism_tools.files import inspect_files as inspect_bytes

from app.services.tooling.office._prism import call, reader


def inspect_files(op, args, grant, *, read=None):
    return inspect_bytes(op, args, read or reader(grant))


def transform(op, args, grant, *, read=None):
    return call(_engine.transform, op, args, read or reader(grant))
