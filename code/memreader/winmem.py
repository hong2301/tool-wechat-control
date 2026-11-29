# -*- coding: utf-8 -*-
"""Windows 进程内存读取（只读，不改目标进程）。

给「不落盘就读到微信新消息」用。这一层只做最基础的事：

    pids_of("Weixin.exe")            → [(pid, name)]
    regions(pid)                     → 可读内存区域列表
    read(pid, addr, size)            → bytes
    scanner(pid, needles)            → 在全部可读区域里找字节串
    iter_ascii_strings(pid, region)  → 枚举某区域里的 C 字符串

约定：
- **只读**（PROCESS_VM_READ），不 WriteProcessMemory、不挂调试器、不改任何字节
- 扫内存要能中途放弃（大进程 300MB+，给 deadline）
- 所有结构体用 64 位布局（微信 4.x 是 x64）
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as w
import time
from typing import Iterator, List, Optional, Tuple

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010

MEM_COMMIT = 0x1000
MEM_IMAGE = 0x1000000          # 模块映像（扫描时跳过）
MEM_MAPPED = 0x40000           # 映射文件（跳过）
PAGE_NOACCESS = 0x01
PAGE_GUARD = 0x100

TH32CS_SNAPPROCESS = 0x2
INVALID_HANDLE = w.HANDLE(-1).value

MAX_USER_ADDR = 0x7FFFFFFFFFFF
CHUNK = 4 << 20                # 单次 ReadProcessMemory 上限 4MB


class MEMORY_BASIC_INFORMATION64(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_ulonglong),
        ("AllocationBase", ctypes.c_ulonglong),
        ("AllocationProtect", w.DWORD),
        ("__alignment1", w.DWORD),
        ("RegionSize", ctypes.c_ulonglong),
        ("State", w.DWORD),
        ("Protect", w.DWORD),
        ("Type", w.DWORD),
        ("__alignment2", w.DWORD),
    ]


class PROCESSENTRY32(ctypes.Structure):
    _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD),
                ("th32ProcessID", w.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
                ("th32ModuleID", w.DWORD), ("cntThreads", w.DWORD),
                ("th32ParentProcessID", w.DWORD), ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", w.DWORD), ("szExeFile", ctypes.c_char * 260)]


_k32.OpenProcess.restype = w.HANDLE
_k32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
_k32.VirtualQueryEx.restype = ctypes.c_size_t
_k32.VirtualQueryEx.argtypes = [w.HANDLE, ctypes.c_void_p,
                                ctypes.POINTER(MEMORY_BASIC_INFORMATION64),
                                ctypes.c_size_t]
_k32.ReadProcessMemory.restype = w.BOOL
_k32.ReadProcessMemory.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                   ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
_k32.CloseHandle.argtypes = [w.HANDLE]
_k32.CreateToolhelp32Snapshot.restype = w.HANDLE
_k32.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
_k32.Process32First.argtypes = [w.HANDLE, ctypes.POINTER(PROCESSENTRY32)]
_k32.Process32Next.argtypes = [w.HANDLE, ctypes.POINTER(PROCESSENTRY32)]


# ---------------------------------------------------------------------------
def pids_of(exe_name: str) -> List[Tuple[int, str]]:
    """按 exe 名找进程（不区分大小写）。"""
    out: List[Tuple[int, str]] = []
    snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE:
        return out
    try:
        pe = PROCESSENTRY32()
        pe.dwSize = ctypes.sizeof(pe)
        ok = _k32.Process32First(snap, ctypes.byref(pe))
        while ok:
            name = pe.szExeFile.decode("utf-8", "replace")
            if name.lower() == exe_name.lower():
                out.append((pe.th32ProcessID, name))
            ok = _k32.Process32Next(snap, ctypes.byref(pe))
    finally:
        _k32.CloseHandle(snap)
    return out


def open_process(pid: int):
    return _k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)


def close(handle) -> None:
    try:
        _k32.CloseHandle(handle)
    except Exception:
        pass


def regions(pid: int, handle=None) -> List[dict]:
    """可读的私有内存区域（跳过映像/映射文件/NOACCESS/GUARD）。"""
    h = handle or open_process(pid)
    own = handle is None
    out: List[dict] = []
    if not h:
        return out
    try:
        addr = 0
        mbi = MEMORY_BASIC_INFORMATION64()
        while addr < MAX_USER_ADDR:
            got = _k32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi),
                                      ctypes.sizeof(mbi))
            if not got:
                break
            size = mbi.RegionSize or 0
            base = mbi.BaseAddress
            if size <= 0:
                break
            readable = (mbi.State == MEM_COMMIT and
                        mbi.Protect not in (PAGE_NOACCESS,) and
                        not (mbi.Protect & PAGE_GUARD) and
                        (mbi.Protect & 0xEE))
            heap_like = mbi.Type not in (MEM_IMAGE, MEM_MAPPED)
            if readable and heap_like:
                out.append({"base": base, "size": size, "protect": mbi.Protect,
                            "type": mbi.Type})
            addr = base + size
    finally:
        if own:
            close(h)
    return out


def read(pid: int, addr: int, size: int, handle=None) -> bytes:
    h = handle or open_process(pid)
    own = handle is None
    if not h:
        return b""
    try:
        buf = ctypes.create_string_buffer(size)
        got = ctypes.c_size_t(0)
        ok = _k32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, size,
                                    ctypes.byref(got))
        return buf.raw[:got.value] if ok else b""
    finally:
        if own:
            close(h)


def scan(pid: int, needles: List[bytes], deadline_s: float = 20.0,
         progress=None) -> List[Tuple[int, bytes]]:
    """在全部可读私有区域里找字节串，返回 [(地址, 命中的 needle)]。"""
    h = open_process(pid)
    if not h:
        return []
    hits: List[Tuple[int, bytes]] = []
    end = time.time() + deadline_s
    scanned = 0
    try:
        for rg in regions(pid, handle=h):
            if time.time() > end:
                break
            base, size, off = rg["base"], rg["size"], 0
            while off < size:
                if time.time() > end:
                    break
                n = min(CHUNK, size - off)
                data = read(pid, base + off, n, handle=h)
                if not data:
                    break
                scanned += len(data)
                for nd in needles:
                    i = data.find(nd)
                    while i >= 0:
                        hits.append((base + off + i, nd))
                        i = data.find(nd, i + 1)
                off += n
            if progress:
                progress(scanned, len(hits))
    finally:
        close(h)
    return hits


def iter_cstrings(pid: int, base: int, size: int, min_len: int = 4,
                  handle=None) -> Iterator[Tuple[int, str]]:
    """枚举区域里可打印的 C 字符串（UTF-8 可解码）。"""
    data = read(pid, base, size, handle=handle)
    i = 0
    n = len(data)
    while i < n:
        if 32 <= data[i] < 127 or data[i] >= 0x80:
            j = i
            while j < n and (32 <= data[j] < 127 or data[j] >= 0x80):
                j += 1
            if j - i >= min_len:
                try:
                    s = data[i:j].decode("utf-8")
                    if s.isprintable():
                        yield base + i, s
                except UnicodeDecodeError:
                    pass
            i = j
        else:
            i += 1


def hexdump(data: bytes, base: int = 0, width: int = 16,
            mark: Optional[bytes] = None) -> str:
    lines = []
    for i in range(0, len(data), width):
        chunk = data[i:i + width]
        hexs = " ".join(f"{b:02x}" for b in chunk)
        asc = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        tag = " <== " if mark and mark in chunk else ""
        lines.append(f"0x{base + i:012X}  {hexs:<{width*3}} {asc}{tag}")
    return "\n".join(lines)
