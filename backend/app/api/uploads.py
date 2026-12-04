"""上传类路由的可用性守卫。

上传端点用到 `UploadFile` / `File(...)`，而 FastAPI 在**注册路由时**就要求
`python-multipart`——一次依赖没同步的升级会让整个应用起不来。这个代价与
「上传功能不可用」完全不成比例，所以每个上传模块都成对提供两个路由：

- `router`：装了 `python-multipart` 时的真实实现；
- `unavailable_router`：没装时返回 501 的占位。

「探测依赖 → 打一条告警 → 二选一注册」这三步以前在 `main.py` 里重复了五遍，
每加一个上传入口就要再抄一遍。现在只有这一个入口。
"""

from __future__ import annotations

import importlib.util
import logging

from fastapi import APIRouter, FastAPI

logger = logging.getLogger(__name__)


def multipart_available() -> bool:
    """`python-multipart` 是否可用（上传端点能否注册）。"""
    return importlib.util.find_spec("multipart") is not None


def include_upload_router(
    app: FastAPI,
    *,
    real: APIRouter,
    unavailable: APIRouter,
    feature: str,
    label: str,
    hint: str = "pip install -r requirements.txt 修复",
) -> bool:
    """按依赖是否存在注册真实上传路由或 501 占位路由，返回是否注册了真实路由。

    降级只影响这一个端点，其余接口照常工作——这是刻意选的：少一个上传按钮
    比整个后端起不来好得多。
    """
    if multipart_available():
        app.include_router(real)
        return True

    logger.warning(
        "python-multipart 未安装：%s端点降级为 501（%s）",
        label,
        hint,
        extra={"fields": {"feature": feature}},
    )
    app.include_router(unavailable)
    return False
