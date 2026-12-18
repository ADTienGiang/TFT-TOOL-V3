"""Win32 helpers: DPI awareness, monitor metrics, foreground window check, overlay styles."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# Extended window styles
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

LWA_ALPHA = 0x00000002
GA_ROOT = 2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SWP_FRAMECHANGED = 0x0020
HWND_TOPMOST = ctypes.c_void_p(-1)

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

_IS_64 = ctypes.sizeof(ctypes.c_void_p) == 8
if _IS_64:
    _GetWindowLongPtr = user32.GetWindowLongPtrW
    _SetWindowLongPtr = user32.SetWindowLongPtrW
    _GetWindowLongPtr.argtypes = [wintypes.HWND, ctypes.c_int]
    _GetWindowLongPtr.restype = ctypes.c_longlong
    _SetWindowLongPtr.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_longlong]
    _SetWindowLongPtr.restype = ctypes.c_longlong
else:
    _GetWindowLongPtr = user32.GetWindowLongW
    _SetWindowLongPtr = user32.SetWindowLongW
    _GetWindowLongPtr.argtypes = [wintypes.HWND, ctypes.c_int]
    _GetWindowLongPtr.restype = ctypes.c_long
    _SetWindowLongPtr.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    _SetWindowLongPtr.restype = ctypes.c_long

user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, ctypes.c_ubyte, wintypes.DWORD]
user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
user32.SetWindowPos.argtypes = [
    wintypes.HWND,
    ctypes.c_void_p,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_uint,
]
user32.SetWindowPos.restype = wintypes.BOOL

kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

_GAME_PROC_SUBSTRS = ("tftclient", "league of legends")


@dataclass(frozen=True, slots=True)
class VirtualDesktop:
    left: int
    top: int
    width: int
    height: int


_dpi_enabled = False


def enable_dpi_awareness() -> bool:
    """Enable Per-Monitor V2 DPI awareness so screen coords match physical pixels 1:1."""
    global _dpi_enabled
    if _dpi_enabled:
        return True
    try:
        fn = user32.SetProcessDpiAwarenessContext
        fn.argtypes = [ctypes.c_void_p]
        fn.restype = wintypes.BOOL
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (HANDLE)-4
        if fn(ctypes.c_void_p(-4)):
            _dpi_enabled = True
            return True
    except Exception:
        pass
    try:
        shcore = ctypes.WinDLL("shcore", use_last_error=True)
        shcore.SetProcessDpiAwareness(2)
        _dpi_enabled = True
        return True
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
        _dpi_enabled = True
        return True
    except Exception:
        return False


def get_virtual_desktop() -> VirtualDesktop:
    left = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    top = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    width = max(1, user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
    height = max(1, user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
    return VirtualDesktop(left=left, top=top, width=width, height=height)


def get_foreground_title() -> str:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def get_foreground_process_name() -> str:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    hproc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not hproc:
        return ""
    try:
        size = wintypes.DWORD(512)
        buf = ctypes.create_unicode_buffer(512)
        if kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
            path = buf.value
            return path.rsplit("\\", 1)[-1].lower()
    finally:
        kernel32.CloseHandle(hproc)
    return ""


def is_game_focused(allowed_titles: list[str]) -> bool:
    # Always accept verified TFT / League game process executables regardless of localized window title
    proc = get_foreground_process_name()
    if proc and any(p in proc for p in _GAME_PROC_SUBSTRS):
        return True
    if not allowed_titles:
        return True
    title = get_foreground_title().strip().lower()
    if not title:
        return False
    # Avoid matching our own control panel ("TFT Tool V3") as the game window
    if "tft tool" in title:
        return False
    for allowed in allowed_titles:
        a = allowed.strip().lower()
        if not a:
            continue
        if a == "tft":
            if title == "tft":
                return True
        elif a in title:
            return True
    return False


def make_window_clickthrough(hwnd: int, opacity: float = 0.88) -> bool:
    """Apply click-through, topmost, non-activating layered styles to top-level overlay HWND."""
    if not hwnd:
        return False
    try:
        top = user32.GetAncestor(hwnd, GA_ROOT) or hwnd
        ex = _GetWindowLongPtr(top, GWL_EXSTYLE)
        ex |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        _SetWindowLongPtr(top, GWL_EXSTYLE, ex)
        alpha_byte = max(60, min(255, int(round(opacity * 255))))
        user32.SetLayeredWindowAttributes(top, 0, alpha_byte, LWA_ALPHA)
        user32.SetWindowPos(
            top,
            HWND_TOPMOST,
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW | SWP_FRAMECHANGED,
        )
        return True
    except Exception:
        return False
