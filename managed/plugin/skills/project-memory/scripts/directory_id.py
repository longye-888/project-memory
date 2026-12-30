"""Windows 目录的完整身份，以及可验证的旧版身份。"""

import json
import os
from pathlib import Path


def directory_ids(path: Path) -> tuple[tuple[int, int], ...]:
    """同一目录句柄读取两代标识。宽文件号不能降为 64 位。"""
    if os.name != "nt":
        info = path.stat()
        return ((info.st_dev, info.st_ino),)

    import ctypes as c
    from ctypes import wintypes as w

    class Legacy(c.Structure):
        _fields_ = [("attrs", w.DWORD), ("times", w.FILETIME * 3), ("volume", w.DWORD),
                    ("size_high", w.DWORD), ("size_low", w.DWORD), ("links", w.DWORD),
                    ("high", w.DWORD), ("low", w.DWORD)]

    class FileId(c.Structure):
        _fields_ = [("volume", c.c_uint64), ("number", c.c_ubyte * 16)]

    api = c.WinDLL("kernel32", use_last_error=True)
    create = api.CreateFileW
    create.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
    create.restype = w.HANDLE
    legacy = api.GetFileInformationByHandle
    legacy.argtypes = [w.HANDLE, c.POINTER(Legacy)]
    extended = api.GetFileInformationByHandleEx
    extended.argtypes = [w.HANDLE, c.c_int, c.POINTER(FileId), w.DWORD]
    close = api.CloseHandle
    close.argtypes = [w.HANDLE]
    # 只查属性，允许其他进程读写及删除，不跟随最终重解析点。
    handle = create(str(path), 0, 7, None, 3, 0x02000000 | 0x00200000, None)
    if handle == w.HANDLE(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        old, full = Legacy(), FileId()
        if not legacy(handle, c.byref(old)):
            raise c.WinError(c.get_last_error())
        if not old.attrs & 0x10 or old.attrs & 0x400:
            raise ValueError("工作树目录身份异常")
        if not extended(handle, 18, c.byref(full), c.sizeof(full)):
            raise c.WinError(c.get_last_error())
        number = int.from_bytes(full.number, "little")
        if not number:
            raise ValueError("无法核对目录编号")
        primary = (full.volume, number)
        if number == (old.high << 32 | old.low) and old.volume != full.volume:
            return primary, (old.volume, number)
        return (primary,)
    finally:
        close(handle)


def state_id(workspace) -> str:
    """保留唯一匹配的历史绑定，新状态统一使用当前完整标识。"""
    gitdir = Path(workspace.git("rev-parse", "--absolute-git-dir").rstrip("\r\n")).resolve()
    prefix = [str(Path.cwd()), str(gitdir)]
    ids = [workspace.digest([*prefix, *pair]) for pair in directory_ids(gitdir)]
    path = workspace.STATE
    if len(ids) > 1 and workspace.existing(path):
        if not workspace.plain(path) or path.stat().st_size > 65536:
            raise ValueError("交接状态不安全或超限")
        stored = json.loads(path.read_bytes()).get("binding")
        if stored in ids:
            return stored
    return ids[0]
