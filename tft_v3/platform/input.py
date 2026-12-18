"""Low-level Win32 SendInput controller using hardware scan codes and virtual-desktop absolute mouse."""

from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes

from ..logger import get_logger
from .win32 import enable_dpi_awareness, get_virtual_desktop

log = get_logger("input")

user32 = ctypes.WinDLL("user32", use_last_error=True)

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
INPUT_HARDWARE = 2

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_u",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("_u", _INPUT_UNION),
    ]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.restype = wintypes.BOOL

# Virtual key table for common TFT bindings
VK_MAP: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pagedown": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "insert": 0x2D,
    "delete": 0x2E,
    "`": 0xC0,
    "grave": 0xC0,
    "tilde": 0xC0,
    "-": 0xBD,
    "=": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
    ";": 0xBA,
    "'": 0xDE,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
    "\\": 0xDC,
}
for _i in range(1, 13):
    VK_MAP[f"f{_i}"] = 0x6F + _i
for _ch in "abcdefghijklmnopqrstuvwxyz":
    VK_MAP[_ch] = ord(_ch.upper())
for _d in "0123456789":
    VK_MAP[_d] = ord(_d)

EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E}


def key_name_to_vk(name: str) -> int:
    key = name.strip().lower()
    if key in VK_MAP:
        return VK_MAP[key]
    raise ValueError(f"Unknown key name: {name!r}")


def _send_input(*inputs: INPUT) -> int:
    arr = (INPUT * len(inputs))(*inputs)
    return int(user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)))


class InputController:
    """Thread-safe hardware-scan-code input sender with dry-run & safety-release support."""

    def __init__(self, dry_run: bool = False) -> None:
        enable_dpi_awareness()
        self.dry_run = dry_run
        self._lock = threading.Lock()
        self._held_mouse_left = False
        self._held_mouse_right = False
        self._held_vks: set[int] = set()

    def _to_abs(self, x: int, y: int) -> tuple[int, int]:
        vd = get_virtual_desktop()
        nx = int(round((x - vd.left) * 65535.0 / max(1, vd.width - 1)))
        ny = int(round((y - vd.top) * 65535.0 / max(1, vd.height - 1)))
        nx = max(0, min(65535, nx))
        ny = max(0, min(65535, ny))
        return nx, ny

    def get_cursor_pos(self) -> tuple[int, int]:
        pt = wintypes.POINT()
        if user32.GetCursorPos(ctypes.byref(pt)):
            return (int(pt.x), int(pt.y))
        return (0, 0)

    def move_rel(self, dx: int, dy: int) -> None:
        """Send a relative hardware-style mouse delta (compatible with Unreal Raw Input)."""
        if self.dry_run or (dx == 0 and dy == 0):
            return
        inp = INPUT(
            type=INPUT_MOUSE,
            mi=MOUSEINPUT(
                dx=int(dx),
                dy=int(dy),
                mouseData=0,
                dwFlags=MOUSEEVENTF_MOVE,
                time=0,
                dwExtraInfo=0,
            ),
        )
        _send_input(inp)

    def move(self, x: int, y: int, *, tol: int = 5, max_steps: int = 28, max_step_px: int = 180) -> bool:
        """Move cursor reliably inside Unreal Engine raw-input games (TFTClient-Win64-Shipping).

        Uses SetCursorPos first (verifying after 12ms so game frames don't snap it back),
        then falls back to damped closed-loop relative deltas to avoid Windows acceleration overshoot.
        """
        if self.dry_run:
            return True

        tx, ty = int(x), int(y)
        cx, cy = self.get_cursor_pos()
        if abs(tx - cx) <= tol and abs(ty - cy) <= tol:
            return True

        # Fast path: SetCursorPos + 12ms verify (almost 1 full frame so raw-input snapback is caught)
        user32.SetCursorPos(tx, ty)
        time.sleep(0.012)
        cx, cy = self.get_cursor_pos()
        if abs(tx - cx) <= tol and abs(ty - cy) <= tol:
            return True

        # Closed-loop damped relative stepping (prevents pointer-acceleration oscillation)
        gain_x = 1.0
        gain_y = 1.0
        for _ in range(max_steps):
            cx, cy = self.get_cursor_pos()
            err_x = tx - cx
            err_y = ty - cy
            if abs(err_x) <= tol and abs(err_y) <= tol:
                return True

            # Apply 0.72 damping when close to target so acceleration doesn't bounce across the button
            damp_x = 0.72 if abs(err_x) < 90 else 0.85
            damp_y = 0.72 if abs(err_y) < 90 else 0.85
            step_x = int(round((err_x * damp_x) / gain_x))
            step_y = int(round((err_y * damp_y) / gain_y))
            step_x = max(-max_step_px, min(max_step_px, step_x))
            step_y = max(-max_step_px, min(max_step_px, step_y))
            if step_x == 0 and abs(err_x) > tol:
                step_x = 1 if err_x > 0 else -1
            if step_y == 0 and abs(err_y) > tol:
                step_y = 1 if err_y > 0 else -1

            self.move_rel(step_x, step_y)
            time.sleep(0.006)

            nx, ny = self.get_cursor_pos()
            act_x = nx - cx
            act_y = ny - cy
            if abs(step_x) >= 6 and abs(act_x) >= 3 and (step_x * act_x > 0):
                est = act_x / float(step_x)
                gain_x = max(0.3, min(3.5, 0.55 * gain_x + 0.45 * est))
            if abs(step_y) >= 6 and abs(act_y) >= 3 and (step_y * act_y > 0):
                est = act_y / float(step_y)
                gain_y = max(0.3, min(3.5, 0.55 * gain_y + 0.45 * est))

        cx, cy = self.get_cursor_pos()
        ok = abs(tx - cx) <= 14 and abs(ty - cy) <= 14
        if not ok:
            log.warning("Mouse move(%d,%d) settled at (%d,%d)", tx, ty, cx, cy)
        return ok

    def _mouse_flag(self, flag: int) -> None:
        if self.dry_run:
            return
        inp = INPUT(
            type=INPUT_MOUSE,
            mi=MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=flag, time=0, dwExtraInfo=0),
        )
        _send_input(inp)

    def click(
        self,
        x: int,
        y: int,
        *,
        button: str = "left",
        settle: float = 0.008,
        hover: float = 0.028,
        hold: float = 0.032,
        after: float = 0.012,
    ) -> bool:
        with self._lock:
            if self.dry_run:
                log.info("[DRY-RUN] click(%s) @ (%d, %d)", button, x, y)
                time.sleep(max(0.0, settle + after))
                return True
            if not self.move(x, y):
                # One immediate retry in case user nudged the physical mouse mid-move
                time.sleep(0.012)
                if not self.move(x, y):
                    return False
            if settle > 0:
                time.sleep(settle)
            if hover > 0:
                time.sleep(hover)
            down_flag = MOUSEEVENTF_LEFTDOWN if button == "left" else MOUSEEVENTF_RIGHTDOWN
            up_flag = MOUSEEVENTF_LEFTUP if button == "left" else MOUSEEVENTF_RIGHTUP
            self._mouse_flag(down_flag)
            if button == "left":
                self._held_mouse_left = True
            else:
                self._held_mouse_right = True
            try:
                if hold > 0:
                    time.sleep(hold)
            finally:
                self._mouse_flag(up_flag)
                if button == "left":
                    self._held_mouse_left = False
                else:
                    self._held_mouse_right = False
            if after > 0:
                time.sleep(after)
            return True

    def drag(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        *,
        mode: str = "human",
    ) -> None:
        """Drag unit or item between two screen coordinates using raw-input-safe cursor stepping."""
        with self._lock:
            if self.dry_run:
                log.info("[DRY-RUN] drag(%s) (%d,%d) -> (%d,%d)", mode, x1, y1, x2, y2)
                time.sleep(0.02)
                return

            if mode == "fastest":
                pre_down = 0.010
                hold_before_move = 0.018
                steps = 2
                step_dt = 0.010
                settle_before_up = 0.018
                after_up = 0.010
            else:
                pre_down = 0.014
                hold_before_move = 0.024
                steps = 4
                step_dt = 0.012
                settle_before_up = 0.022
                after_up = 0.012

            self.move(x1, y1)
            time.sleep(pre_down)
            self._mouse_flag(MOUSEEVENTF_LEFTDOWN)
            self._held_mouse_left = True
            try:
                time.sleep(hold_before_move)
                for s in range(1, steps + 1):
                    t = s / steps
                    ix = int(round(x1 + (x2 - x1) * t))
                    iy = int(round(y1 + (y2 - y1) * t))
                    self.move(ix, iy)
                    time.sleep(step_dt)
                time.sleep(settle_before_up)
            finally:
                self._mouse_flag(MOUSEEVENTF_LEFTUP)
                self._held_mouse_left = False
            time.sleep(after_up)

    def press_key(self, key_name: str, hold: float = 0.040, after: float = 0.012) -> None:
        vk = key_name_to_vk(key_name)
        scan = user32.MapVirtualKeyW(vk, 0)
        ext = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0

        with self._lock:
            if self.dry_run:
                log.info("[DRY-RUN] press_key(%s)", key_name)
                time.sleep(max(0.0, hold + after))
                return

            down_flags = KEYEVENTF_SCANCODE | ext
            up_flags = KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP | ext
            # Use vk fallback if hardware scan code is unavailable
            use_vk = 0 if scan else vk
            if not scan:
                down_flags = ext
                up_flags = KEYEVENTF_KEYUP | ext

            down_inp = INPUT(
                type=INPUT_KEYBOARD,
                ki=KEYBDINPUT(wVk=use_vk, wScan=scan, dwFlags=down_flags, time=0, dwExtraInfo=0),
            )
            up_inp = INPUT(
                type=INPUT_KEYBOARD,
                ki=KEYBDINPUT(wVk=use_vk, wScan=scan, dwFlags=up_flags, time=0, dwExtraInfo=0),
            )
            _send_input(down_inp)
            self._held_vks.add(vk)
            try:
                if hold > 0:
                    time.sleep(hold)
            finally:
                _send_input(up_inp)
                self._held_vks.discard(vk)
            if after > 0:
                time.sleep(after)

    def release_all(self) -> None:
        """Safety cleanup: release any mouse button or key still marked held."""
        with self._lock:
            if self.dry_run:
                self._held_mouse_left = False
                self._held_mouse_right = False
                self._held_vks.clear()
                return
            if self._held_mouse_left:
                self._mouse_flag(MOUSEEVENTF_LEFTUP)
                self._held_mouse_left = False
            if self._held_mouse_right:
                self._mouse_flag(MOUSEEVENTF_RIGHTUP)
                self._held_mouse_right = False
            for vk in list(self._held_vks):
                scan = user32.MapVirtualKeyW(vk, 0)
                ext = KEYEVENTF_EXTENDEDKEY if vk in EXTENDED_VKS else 0
                flags = (KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP | ext) if scan else (KEYEVENTF_KEYUP | ext)
                inp = INPUT(
                    type=INPUT_KEYBOARD,
                    ki=KEYBDINPUT(wVk=0 if scan else vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0),
                )
                _send_input(inp)
                self._held_vks.discard(vk)
