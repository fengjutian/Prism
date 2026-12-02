"""路径安全归一化（`safe_relative_path`）。

这个函数是**多处** zip 解压与产物收集的地基：执行器上报的路径、zip 成员名、
技能包里的相对路径都过它。它返回 None 的语义是「这条路径不可用」——
所以它**只能**返回 None，不能抛异常。

`.` 是最容易漏的一个：归一化之后 `PurePosixPath(".").parts` 是空的，
取 `parts[0]` 会 IndexError。`.` 不是理论情况——zip 成员名与 URL 路径段
都能是它。
"""

from __future__ import annotations

import pytest

from app.services.artifacts import safe_relative_path


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("a/b.txt", "a/b.txt"),
        ("a\\b.txt", "a/b.txt"),
        ("./a/b.txt", "a/b.txt"),
        ("/a/b.txt", "a/b.txt"),
    ],
)
def test_normalizes_ordinary_paths(raw: str, expected: str):
    assert safe_relative_path(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        ".",
        "./",
        "..",
        "../etc/passwd",
        "a/../../etc/passwd",
        "/abs/path",
        "C:/windows/system32",
    ],
)
def test_rejects_unsafe_paths(raw: str):
    """判不出来的路径一律当「不可用」，返回 None 而不是抛异常。"""
    assert safe_relative_path(raw) is None


def test_dot_does_not_raise():
    """回归：`.` 曾经让这里抛 IndexError。"""
    assert safe_relative_path(".") is None
    assert safe_relative_path("./") is None
