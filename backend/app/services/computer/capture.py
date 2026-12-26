"""屏幕截取与 PNG 编码。

两件事必须自己做、不能借第三方库：

1. **GDI 截屏**：``GetDC(NULL)`` + ``CreateDIBSection`` + ``BitBlt``。这是系统
   自带的屏幕抓取路径，不依赖 Pillow / mss 之类的第三方包（本仓不引入新依赖）。
2. **PNG 编码**：``zlib`` + ``struct`` 手写。PNG 就是「8 字节签名 + IHDR +
   IDAT(zlib 压缩的扫描线) + IEND」，四个块各带 CRC32。

## 颜色通道：BGRA → RGB 必须显式重排

GDI 的 32 位 DIB 在内存里是 **BGRA**（等价于小端的 ``0xAARRGGBB``），
而 PNG 的 ``color type 2`` 要的是 **RGB**，且**不带 alpha**。两者通道顺序
相反：直接把 DIB 的字节塞进 PNG，红蓝会互换（截图看起来像负片）。

所以这里显式重排：取 DIB 的第 3/2/1 个字节（R/G/B）拼成 RGB，丢掉第 4 个
字节（alpha，GDI 里恒为 0 或垃圾值）。用切片赋值一次完成，不用逐像素循环。

## 缩放

``edge_limit`` 限定截图最长边。超出时**等比缩小**——缩放在 GDI 里做
（``StretchBlt`` + ``COLORONCOLOR``，等价于最近邻），比在 Python 里逐像素
重采样快一个数量级。缩小同时降低 PNG 体积，这是它存在的意义：一张 4K 截图的
base64 体积会直接顶穿模型的图片输入上限。
"""

from __future__ import annotations

import ctypes
import os
import struct
import zlib
from collections.abc import Callable
from typing import TypedDict

from app.services.computer import ComputerError, NotSupportedError

_LIBRARY_LOADER: Callable[..., ctypes.CDLL] = getattr(ctypes, "WinDLL", ctypes.CDLL)

#: GDI 的 ``DIB_RGB_COLORS``：颜色表由系统提供，我们不自定义调色板。
_DIB_RGB_COLORS = 0
#: ``BI_RGB``：未压缩的位图。
_BI_RGB = 0
#: ``SRCCOPY``：直接拷贝。
_SRC_COPY = 0x00CC0020
#: ``COLORONCOLOR``：不做平滑的缩放（最近邻）。
_COLOR_ON_COLOR = 3
#: PNG 签名。
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class CaptureResult(TypedDict):
    """一次截屏的结果。"""

    png: bytes
    width: int
    height: int
    scaled: bool


def _require_windows() -> None:
    if os.name != "nt":
        raise NotSupportedError("屏幕截取只在 Windows 上可用")


def _library(name: str) -> ctypes.CDLL:
    return _LIBRARY_LOADER(name, use_last_error=True)


class _BitmapInfoHeader(ctypes.Structure):
    """``BITMAPINFOHEADER``。"""

    _fields_ = [
        ("biSize", ctypes.c_uint32),
        ("biWidth", ctypes.c_int32),
        ("biHeight", ctypes.c_int32),
        ("biPlanes", ctypes.c_uint16),
        ("biBitCount", ctypes.c_uint16),
        ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed", ctypes.c_uint32),
        ("biClrImportant", ctypes.c_uint32),
    ]


class _BitmapInfo(ctypes.Structure):
    """``BITMAPINFO``：头 + 颜色表（我们用 RGB 模式，颜色表为空）。"""

    _fields_ = [
        ("bmiHeader", _BitmapInfoHeader),
        ("bmiColors", ctypes.c_uint32 * 3),
    ]


class _Rect(ctypes.Structure):
    """Win32 ``RECT``。"""

    _fields_ = [
        ("left", ctypes.c_int32),
        ("top", ctypes.c_int32),
        ("right", ctypes.c_int32),
        ("bottom", ctypes.c_int32),
    ]


def _user32() -> ctypes.CDLL:
    lib = _library("user32")
    lib.GetDC.argtypes = [ctypes.c_void_p]
    lib.GetDC.restype = ctypes.c_void_p
    lib.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    lib.ReleaseDC.restype = ctypes.c_int
    lib.GetSystemMetrics.argtypes = [ctypes.c_int]
    lib.GetSystemMetrics.restype = ctypes.c_int
    lib.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_Rect)]
    lib.GetWindowRect.restype = ctypes.c_bool
    lib.IsWindow.argtypes = [ctypes.c_void_p]
    lib.IsWindow.restype = ctypes.c_bool
    return lib


def _gdi32() -> ctypes.CDLL:
    lib = _library("gdi32")
    lib.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
    lib.CreateCompatibleDC.restype = ctypes.c_void_p
    lib.CreateDIBSection.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_BitmapInfo),
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
        ctypes.c_uint32,
    ]
    lib.CreateDIBSection.restype = ctypes.c_void_p
    lib.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    lib.SelectObject.restype = ctypes.c_void_p
    lib.StretchBlt.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint32,
    ]
    lib.StretchBlt.restype = ctypes.c_bool
    lib.SetStretchBltMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.SetStretchBltMode.restype = ctypes.c_int
    lib.DeleteObject.argtypes = [ctypes.c_void_p]
    lib.DeleteObject.restype = ctypes.c_bool
    lib.DeleteDC.argtypes = [ctypes.c_void_p]
    lib.DeleteDC.restype = ctypes.c_bool
    return lib


def _screen_size(user32: ctypes.CDLL) -> tuple[int, int]:
    """主屏幕尺寸（像素）。``SM_CXSCREEN`` / ``SM_CYSCREEN``。"""
    return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))


def _scaled_size(width: int, height: int, edge_limit: int | None) -> tuple[int, int, bool]:
    """按最长边等比缩小。返回 ``(宽, 高, 是否缩放过)``。"""
    if not edge_limit or edge_limit <= 0:
        return width, height, False
    longest = max(width, height)
    if longest <= edge_limit:
        return width, height, False
    factor = edge_limit / longest
    return max(1, int(width * factor)), max(1, int(height * factor)), True


def _grab(
    source_x: int,
    source_y: int,
    source_width: int,
    source_height: int,
    target_width: int,
    target_height: int,
    max_bytes: int | None,
) -> tuple[bytes, int, int]:
    """抓一块屏幕区域，返回 ``(RGB 字节, 宽, 高)``。

    缩放交给 GDI 的 ``StretchBlt``；我们只在 Python 侧做通道重排。
    """
    user32 = _user32()
    gdi32 = _gdi32()

    # 32 位 DIB 每像素 4 字节，行宽正好是 width*4（4 字节对齐，无填充）。
    raw_size = target_width * target_height * 4
    # 先查上限再干活：超限要**拒绝**，不能截断，也不能白跑一趟抓屏。
    if max_bytes is not None and raw_size > max_bytes:
        raise ComputerError("capture exceeds the allowed size", reason="capture_too_large")

    screen_dc = user32.GetDC(None)
    if not screen_dc:
        raise ComputerError("cannot obtain screen device context", reason="capture_failed")
    memory_dc = None
    bitmap = None
    previous = None
    try:
        memory_dc = gdi32.CreateCompatibleDC(screen_dc)
        if not memory_dc:
            raise ComputerError("cannot create compatible device context", reason="capture_failed")

        info = _BitmapInfo()
        info.bmiHeader.biSize = ctypes.sizeof(_BitmapInfoHeader)
        info.bmiHeader.biWidth = target_width
        # 负高度 = 自上而下存放，省掉一次上下翻转。
        info.bmiHeader.biHeight = -target_height
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        info.bmiHeader.biCompression = _BI_RGB

        raw_bits = ctypes.c_void_p()
        bitmap = gdi32.CreateDIBSection(
            screen_dc,
            ctypes.byref(info),
            _DIB_RGB_COLORS,
            ctypes.byref(raw_bits),
            None,
            0,
        )
        # ``c_void_p.value`` 的类型是 ``int | None``：为 None 说明 DIB 没建起来。
        address = raw_bits.value
        if not bitmap or address is None or address == 0:
            raise ComputerError("cannot create DIB section", reason="capture_failed")

        previous = gdi32.SelectObject(memory_dc, bitmap)
        gdi32.SetStretchBltMode(memory_dc, _COLOR_ON_COLOR)
        ok = gdi32.StretchBlt(
            memory_dc,
            0,
            0,
            target_width,
            target_height,
            screen_dc,
            source_x,
            source_y,
            source_width,
            source_height,
            _SRC_COPY,
        )
        if not ok:
            raise ComputerError("screen capture failed", reason="capture_failed")

        # 32 位 DIB 每像素 4 字节，行宽正好是 width*4（4 字节对齐，无填充）。
        bgra = ctypes.string_at(address, raw_size)
        return _bgra_to_rgb(bgra, target_width, target_height), target_width, target_height
    finally:
        if memory_dc:
            if previous:
                gdi32.SelectObject(memory_dc, previous)
            if bitmap:
                gdi32.DeleteObject(bitmap)
            gdi32.DeleteDC(memory_dc)
        user32.ReleaseDC(None, screen_dc)


def _bgra_to_rgb(bgra: bytes, width: int, height: int) -> bytes:
    """GDI 的 BGRA 字节流 → PNG 需要的 RGB 字节流。

    **这里就是最容易出错的地方**：GDI 给的是 BGRA，PNG 要的是 RGB，而且 PNG
    不带 alpha。直接照搬会让红蓝互换。下面用切片赋值一次重排完：

    - ``R`` = 第 3 个字节（索引 2）
    - ``G`` = 第 2 个字节（索引 1）
    - ``B`` = 第 1 个字节（索引 0）
    - 第 4 个字节（alpha）丢弃

    切片步长为 4，取出的是每个像素的同一通道；再以步长 3 写回，即完成交错。
    """
    rgb = bytearray(width * height * 3)
    rgb[0::3] = bgra[2::4]
    rgb[1::3] = bgra[1::4]
    rgb[2::3] = bgra[0::4]
    return bytes(rgb)


def _up_delta(current: bytes, previous: bytes) -> bytes:
    """逐字节 ``(current - previous) mod 256``。

    这是 PNG 的 ``Up`` 滤波器（用上一行的同位置像素做预测）。这里用 16 位
    「车道」大整数做减法：把每个字节放进一个 16 位车道、每条车道先加 256，
    减法就不会跨车道借位，最后取每条车道的低字节即得模 256 的差。

    比逐字节 Python 循环快约 7 倍（1920×1080 一帧：0.06s vs 0.41s）。
    """
    size = len(current)
    if size == 0:
        return b""
    if len(previous) != size:
        raise ValueError("rows must have the same length")
    lanes = bytearray(2 * size)
    lanes[0::2] = current
    previous_lanes = bytearray(2 * size)
    previous_lanes[0::2] = previous
    bias = int.from_bytes(b"\x00\x01" * size, "little")
    value = int.from_bytes(bytes(lanes), "little") + bias - int.from_bytes(bytes(previous_lanes), "little")
    return value.to_bytes(2 * size, "little")[0::2]


def _chunk(tag: bytes, payload: bytes) -> bytes:
    """一个 PNG 块：长度 + 类型 + 数据 + CRC32。"""
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload))


def encode_png(width: int, height: int, rgb: bytes) -> bytes:
    """把 RGB 像素编码成 PNG。

    :param width: 像素宽。
    :param height: 像素高。
    :param rgb: 紧密排列的 RGB 字节（每像素 3 字节，行优先）。
    """
    if width <= 0 or height <= 0:
        raise ValueError("png dimensions must be positive")
    if len(rgb) != width * height * 3:
        raise ValueError("rgb buffer size does not match the given dimensions")
    stride = width * 3
    raw = bytearray()
    previous = bytes(stride)
    for row_index in range(height):
        row = rgb[row_index * stride : (row_index + 1) * stride]
        # 滤波器类型 2 = Up。PNG 允许逐行选择滤波器，这里统一用 Up：
        # 屏幕上相邻行高度相似，压缩率明显好于不滤波。
        raw.append(2)
        raw += _up_delta(row, previous)
        previous = row

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw), 6)
    return b"".join(
        (
            _PNG_SIGNATURE,
            _chunk(b"IHDR", header),
            _chunk(b"IDAT", idat),
            _chunk(b"IEND", b""),
        )
    )


def capture_screen(*, edge_limit: int | None = None, max_bytes: int | None = None) -> CaptureResult:
    """截取整个屏幕。

    :param edge_limit: 截图最长边上限（像素）；超出则等比缩小。
    :param max_bytes: 原始位图字节上限；超出直接拒绝，不静默截断。
    :returns: ``{"png": bytes, "width": int, "height": int, "scaled": bool}``
    """
    _require_windows()
    user32 = _user32()
    width, height = _screen_size(user32)
    if width <= 0 or height <= 0:
        raise ComputerError("screen size is unavailable", reason="capture_failed")
    target_width, target_height, scaled = _scaled_size(width, height, edge_limit)
    rgb, out_width, out_height = _grab(0, 0, width, height, target_width, target_height, max_bytes)
    return {
        "png": encode_png(out_width, out_height, rgb),
        "width": out_width,
        "height": out_height,
        "scaled": scaled,
    }


def capture_window(
    handle: int,
    *,
    edge_limit: int | None = None,
    max_bytes: int | None = None,
) -> CaptureResult:
    """截取指定窗口在屏幕上的位置。

    抓的是窗口**当前在屏幕上显示的样子**：被别的窗口盖住的部分会显示盖在
    上面的内容。这与「窗口自己的渲染内容」不同（后者需要 ``PrintWindow``，
    对部分应用会拿到黑图）。

    :returns: ``{"png": bytes, "width": int, "height": int, "scaled": bool}``
    """
    _require_windows()
    user32 = _user32()
    if not user32.IsWindow(ctypes.c_void_p(handle)):
        raise ComputerError(f"unknown window handle: {handle}", reason="unknown_window")
    rect = _Rect()
    if not user32.GetWindowRect(ctypes.c_void_p(handle), ctypes.byref(rect)):
        raise ComputerError(f"cannot read the window rect: {handle}", reason="capture_failed")
    width = int(rect.right) - int(rect.left)
    height = int(rect.bottom) - int(rect.top)
    if width <= 0 or height <= 0:
        raise ComputerError(f"window has no visible area: {handle}", reason="capture_failed")
    target_width, target_height, scaled = _scaled_size(width, height, edge_limit)
    rgb, out_width, out_height = _grab(
        int(rect.left), int(rect.top), width, height, target_width, target_height, max_bytes
    )
    return {
        "png": encode_png(out_width, out_height, rgb),
        "width": out_width,
        "height": out_height,
        "scaled": scaled,
    }


__all__ = [
    "capture_screen",
    "capture_window",
    "encode_png",
]
