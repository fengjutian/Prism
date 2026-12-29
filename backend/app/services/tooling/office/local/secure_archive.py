"""7-Zip 固定命令：实现见 prism-tools，这里只做宿主适配。

引擎实现在 `prism_tools.engines.local.secure_archive`，与 prism-tools 的其他
引擎共用同一份代码。这里保留的只有两件事：把后端的目录授权包装成引擎要的
reader，以及把引擎的错误翻译成后端的错误契约。
"""

from __future__ import annotations

from prism_tools.engines.local import secure_archive as _engine

from app.services.tooling.office._prism import call, reader

FORMATS = _engine.FORMATS
LIMIT = _engine.LIMIT


def binary():
    """定位 7z 可执行文件；找不到时抛后端契约里的 AppError。"""
    return call(_engine.binary)


def process(name, args, grant, validate):
    """`grant` 是后端的授权键；引擎要的是一个按路径读字节的函数。"""
    return call(_engine.process, name, args, reader(grant), validate)
