"""Exclusive file creation relative to a verified Windows directory handle."""

import ctypes
import msvcrt
import os
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

from app.services.tooling.workspace.local_directory import _windows_final_path


def delete_verified_file(path: Path, verify) -> None:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    open_file.restype = wintypes.HANDLE
    expected = "\\\\?\\" + str(path)
    # GENERIC_READ | DELETE, exclusive handle, OPEN_EXISTING.
    handle = open_file(expected, 0x80010000, 0, None, 3, 0x80, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle(handle)
        raise
    with os.fdopen(fd, "rb") as stream:
        if os.path.normcase(_windows_final_path(fd)) != os.path.normcase(expected):
            raise OSError("File is redirected")
        verify(stream)
        disposition = kernel.SetFileInformationByHandle
        disposition.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        disposition.restype = wintypes.BOOL
        delete = wintypes.BOOL(True)
        if not disposition(handle, 4, ctypes.byref(delete), ctypes.sizeof(delete)):
            raise ctypes.WinError(ctypes.get_last_error())


class UnicodeString(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.USHORT),
        ("maximum_length", wintypes.USHORT),
        ("buffer", wintypes.LPWSTR),
    ]


class ObjectAttributes(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.ULONG),
        ("root", wintypes.HANDLE),
        ("name", ctypes.POINTER(UnicodeString)),
        ("attributes", wintypes.ULONG),
        ("security_descriptor", ctypes.c_void_p),
        ("security_qos", ctypes.c_void_p),
    ]


class IoStatusBlock(ctypes.Structure):
    _fields_ = [("status", ctypes.c_void_p), ("information", ctypes.c_size_t)]


@contextmanager
def verified_directory(parent: Path):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    open_dir = kernel.CreateFileW
    open_dir.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    open_dir.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    actual_path = kernel.GetFinalPathNameByHandleW
    actual_path.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    actual_path.restype = wintypes.DWORD

    expected = "\\\\?\\" + str(parent)
    # FILE_TRAVERSE | FILE_READ_ATTRIBUTES, share read/write, OPEN_EXISTING,
    # FILE_FLAG_BACKUP_SEMANTICS to permit opening a directory.
    directory = open_dir(expected, 0xA0, 3, None, 3, 0x02000000, None)
    if directory == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        path_buffer = ctypes.create_unicode_buffer(32768)
        size = actual_path(directory, path_buffer, len(path_buffer), 0)
        if not 0 < size < len(path_buffer) or os.path.normcase(path_buffer.value) != os.path.normcase(expected):
            raise OSError("Parent directory is redirected")
        yield directory
    finally:
        close(directory)


def create_relative_directories(root: Path, parts: list[str]) -> None:
    """Create missing path components below a verified directory.

    Every existing component is reopened and checked, so a junction or symlink
    cannot redirect creation outside the granted directory.
    """
    current = root
    for part in parts:
        candidate = current / part
        try:
            create_relative_file(current, part, create_directory=True)
        except OSError:
            with verified_directory(candidate):
                pass
        current = candidate


def create_relative_file(parent: Path, name: str, *, create_directory: bool = False) -> int:
    """Create one new leaf. The caller validates the leaf before invoking this function."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    close = kernel.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    close.restype = wintypes.BOOL
    with verified_directory(parent) as directory:
        create = ctypes.WinDLL("ntdll").NtCreateFile
        create.argtypes = [
            ctypes.POINTER(wintypes.HANDLE),
            wintypes.ULONG,
            ctypes.POINTER(ObjectAttributes),
            ctypes.POINTER(IoStatusBlock),
            ctypes.c_void_p,
            wintypes.ULONG,
            wintypes.ULONG,
            wintypes.ULONG,
            wintypes.ULONG,
            ctypes.c_void_p,
            wintypes.ULONG,
        ]
        create.restype = wintypes.LONG
        encoded_length = len(name.encode("utf-16-le"))
        leaf = UnicodeString(encoded_length, encoded_length + 2, name)
        attrs = ObjectAttributes(
            ctypes.sizeof(ObjectAttributes),
            directory,
            ctypes.pointer(leaf),
            0x1040,
            None,
            None,
        )
        result = wintypes.HANDLE()
        status_block = IoStatusBlock()
        # GENERIC_WRITE | SYNCHRONIZE, FILE_ATTRIBUTE_NORMAL, FILE_CREATE,
        # FILE_NON_DIRECTORY_FILE | FILE_SYNCHRONOUS_IO_NONALERT.
        status = create(
            ctypes.byref(result),
            0x40100000,
            ctypes.byref(attrs),
            ctypes.byref(status_block),
            None,
            0x10 if create_directory else 0x80,
            0,
            2,
            0x21 if create_directory else 0x60,
            None,
            0,
        )
        if status < 0:
            code = status & 0xFFFFFFFF
            if code == 0xC0000035:  # STATUS_OBJECT_NAME_COLLISION
                raise FileExistsError(code, f"Exclusive creation failed: {code:#x}")
            if code in {0xC0000034, 0xC000003A}:  # name/path not found
                raise FileNotFoundError(code, f"Exclusive creation failed: {code:#x}")
            raise OSError(f"Exclusive creation failed: {code:#x}")
        if create_directory:
            close(result)
            return 0
        try:
            return msvcrt.open_osfhandle(result.value, os.O_WRONLY | os.O_BINARY)
        except BaseException:
            close(result)
            raise
