"""Small Windows runtime checks used by desktop launchers.

Camera APIs are denied when this project is started inside a low-integrity
sandbox.  Detect that condition before probing camera backends so the failure
is not misreported as a hardware or driver problem.
"""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes


TOKEN_QUERY = 0x0008
TOKEN_INTEGRITY_LEVEL = 25
SECURITY_MANDATORY_LOW_RID = 0x1000
SECURITY_MANDATORY_MEDIUM_RID = 0x2000
SECURITY_MANDATORY_HIGH_RID = 0x3000
SECURITY_MANDATORY_SYSTEM_RID = 0x4000


class _SidAndAttributes(ctypes.Structure):
    _fields_ = [("sid", ctypes.c_void_p), ("attributes", wintypes.DWORD)]


class _TokenMandatoryLabel(ctypes.Structure):
    _fields_ = [("label", _SidAndAttributes)]


def windows_integrity_rid() -> int | None:
    """Return the current process integrity RID, or ``None`` if unavailable."""
    if os.name != "nt":
        return None

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    advapi32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)

    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)
    ):
        return None

    try:
        size = wintypes.DWORD()
        advapi32.GetTokenInformation(
            token, TOKEN_INTEGRITY_LEVEL, None, 0, ctypes.byref(size)
        )
        if size.value == 0:
            return None

        buffer = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(
            token,
            TOKEN_INTEGRITY_LEVEL,
            buffer,
            size,
            ctypes.byref(size),
        ):
            return None

        label = ctypes.cast(
            buffer, ctypes.POINTER(_TokenMandatoryLabel)
        ).contents.label
        count_ptr = advapi32.GetSidSubAuthorityCount(label.sid)
        if not count_ptr or count_ptr.contents.value == 0:
            return None
        rid_ptr = advapi32.GetSidSubAuthority(
            label.sid, count_ptr.contents.value - 1
        )
        return int(rid_ptr.contents.value) if rid_ptr else None
    finally:
        kernel32.CloseHandle(token)


def windows_integrity_name() -> str:
    rid = windows_integrity_rid()
    if rid is None:
        return "unknown"
    if rid < SECURITY_MANDATORY_LOW_RID:
        return "untrusted"
    if rid < SECURITY_MANDATORY_MEDIUM_RID:
        return "low"
    if rid < SECURITY_MANDATORY_HIGH_RID:
        return "medium"
    if rid < SECURITY_MANDATORY_SYSTEM_RID:
        return "high"
    return "system"


def camera_access_is_sandboxed() -> bool:
    """True when Windows camera access is expected to be blocked by MIC."""
    return windows_integrity_name() in {"untrusted", "low"}


def set_above_normal_process_priority() -> int:
    """Request ABOVE_NORMAL priority and return the effective class value."""
    if os.name != "nt":
        return -1
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.argtypes = []
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.SetPriorityClass.restype = wintypes.BOOL
        kernel32.GetPriorityClass.argtypes = [wintypes.HANDLE]
        kernel32.GetPriorityClass.restype = wintypes.DWORD
        process = kernel32.GetCurrentProcess()
        kernel32.SetPriorityClass(process, 0x00008000)
        return int(kernel32.GetPriorityClass(process))
    except (AttributeError, OSError):
        return 0
