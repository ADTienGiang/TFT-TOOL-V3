"""Non-blocking global hotkey listener using Win32 GetAsyncKeyState polling."""

from __future__ import annotations

import ctypes
import threading
import time
from typing import Callable

from ..logger import get_logger
from .input import key_name_to_vk

log = get_logger("hotkeys")

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short

MOD_MAP = {
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "shift": 0x10,
}


def parse_hotkey(spec: str) -> tuple[tuple[int, ...], int]:
    """Parse 'ctrl+f5' or 'f3' into (modifier_vks, trigger_vk)."""
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if not parts:
        raise ValueError(f"Empty hotkey spec: {spec!r}")
    mods: list[int] = []
    for p in parts[:-1]:
        if p in MOD_MAP:
            mods.append(MOD_MAP[p])
        else:
            mods.append(key_name_to_vk(p))
    trigger = key_name_to_vk(parts[-1])
    return (tuple(sorted(set(mods))), trigger)


class HotkeyManager:
    """Polls registered hotkeys at 100Hz without installing invasive low-level hooks."""

    def __init__(self, poll_interval: float = 0.01) -> None:
        self._poll_interval = poll_interval
        self._lock = threading.Lock()
        self._bindings: dict[str, tuple[tuple[int, ...], int, Callable[[], None]]] = {}
        self._prev_down: dict[str, bool] = {}
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None

    def register(self, action_id: str, key_spec: str, callback: Callable[[], None]) -> bool:
        try:
            mods, vk = parse_hotkey(key_spec)
        except ValueError as e:
            log.warning("Invalid hotkey %r for %s: %s", key_spec, action_id, e)
            return False
        with self._lock:
            self._bindings[action_id] = (mods, vk, callback)
            self._prev_down[action_id] = False
        return True

    def clear(self) -> None:
        with self._lock:
            self._bindings.clear()
            self._prev_down.clear()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._loop, name="HotkeyPoller", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        self._thread = None

    @staticmethod
    def _is_vk_down(vk: int) -> bool:
        return bool(user32.GetAsyncKeyState(vk) & 0x8000)

    def _loop(self) -> None:
        while not self._stop_evt.is_set():
            with self._lock:
                items = list(self._bindings.items())
            for action_id, (mods, vk, cb) in items:
                trigger_down = self._is_vk_down(vk)
                mods_down = all(self._is_vk_down(m) for m in mods) if mods else True
                pressed = trigger_down and mods_down
                was_pressed = self._prev_down.get(action_id, False)
                self._prev_down[action_id] = pressed
                if pressed and not was_pressed:
                    # Dispatch callback on a short worker thread so hotkeys (esp. F12 kill) never stall
                    threading.Thread(
                        target=self._safe_invoke,
                        args=(action_id, cb),
                        name=f"Hotkey-{action_id}",
                        daemon=True,
                    ).start()
            time.sleep(self._poll_interval)

    @staticmethod
    def _safe_invoke(action_id: str, cb: Callable[[], None]) -> None:
        try:
            cb()
        except Exception:
            log.exception("Hotkey handler failed for %s", action_id)
