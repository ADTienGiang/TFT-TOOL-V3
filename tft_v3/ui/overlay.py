"""Transparent click-through HUD overlay rendered above TFT borderless window via Tkinter + Win32."""

from __future__ import annotations

import threading
import tkinter as tk
from typing import Any

from ..logger import get_logger
from ..platform.win32 import make_window_clickthrough

log = get_logger("overlay")

STATE_COLORS = {
    "idle": "#94a3b8",
    "rolling": "#22c55e",
    "all_in": "#ef4444",
    "buying": "#eab308",
    "leveling": "#38bdf8",
    "waiting": "#f59e0b",
    "paused": "#f97316",
    "board": "#a855f7",
    "decoy": "#ec4899",
    "scouting": "#06b6d4",
    "equipping": "#10b981",
    "error": "#dc2626",
}


class GameOverlay:
    """Thread-safe non-activating, click-through status HUD."""

    def __init__(self, initial_cfg: dict[str, Any]) -> None:
        self._lock = threading.Lock()
        self._cfg = dict(initial_cfg.get("overlay", {}))
        self._keys = dict(initial_cfg.get("keys", {}))
        self._state: dict[str, Any] = {
            "state": "idle",
            "status_text": "Sẵn sàng",
            "dry_run": bool(initial_cfg.get("dry_run", False)),
            "tracker": {"gold": None, "level": None, "rolls_done": 0, "progress": {}},
        }
        self._dirty = True
        self._stop_evt = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._run_tk, name="GameOverlayUI", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None

    def update_state(self, state_snapshot: dict[str, Any]) -> None:
        with self._lock:
            self._state = state_snapshot
            self._dirty = True

    def update_config(self, cfg: dict[str, Any]) -> None:
        with self._lock:
            self._cfg = dict(cfg.get("overlay", {}))
            self._keys = dict(cfg.get("keys", {}))
            self._dirty = True

    def _compute_geometry(self, root: tk.Tk, width: int, height: int, pos: str) -> str:
        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        margin_x = 16
        margin_y = 48
        if pos == "top-right":
            x, y = sw - width - margin_x, margin_y
        elif pos == "bottom-left":
            x, y = margin_x, sh - height - 160
        elif pos == "bottom-right":
            x, y = sw - width - margin_x, sh - height - 160
        else:
            x, y = margin_x, margin_y
        return f"{width}x{height}+{max(0, x)}+{max(0, y)}"

    def _run_tk(self) -> None:
        try:
            root = tk.Tk()
            root.title("TFT Tool V3 Overlay")
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            root.configure(bg="#0b101b")

            frame = tk.Frame(root, bg="#0b101b", highlightbackground="#c89b3c", highlightthickness=1, padx=10, pady=7)
            frame.pack(fill="both", expand=True)

            top_row = tk.Frame(frame, bg="#0b101b")
            top_row.pack(fill="x")
            dot = tk.Label(top_row, text="●", fg="#94a3b8", bg="#0b101b", font=("Segoe UI", 10, "bold"))
            dot.pack(side="left")
            title_lbl = tk.Label(top_row, text="TFT V3", fg="#f0d28c", bg="#0b101b", font=("Segoe UI", 9, "bold"))
            title_lbl.pack(side="left", padx=(4, 8))
            status_lbl = tk.Label(top_row, text="Sẵn sàng", fg="#e2e8f0", bg="#0b101b", font=("Segoe UI", 9))
            status_lbl.pack(side="left")

            stats_lbl = tk.Label(frame, text="Vàng: -- | Cấp: -- | Roll: 0", fg="#cbd5e1", bg="#0b101b", font=("Consolas", 9), anchor="w")
            stats_lbl.pack(fill="x", pady=(3, 0))

            targets_lbl = tk.Label(frame, text="Mục tiêu: (chưa chọn)", fg="#93c5fd", bg="#0b101b", font=("Segoe UI", 8), anchor="w", justify="left")
            targets_lbl.pack(fill="x", pady=(2, 0))

            keys_lbl = tk.Label(frame, text="F3 Roll | F4 All-in | F5 Đảo | F6 Nhử | F7 Scout | F8 Đồ | F12 Dừng", fg="#64748b", bg="#0b101b", font=("Segoe UI", 7), anchor="w")
            keys_lbl.pack(fill="x", pady=(3, 0))

            root.attributes("-alpha", 0.90)
            root.update_idletasks()
            root.update()
            style_applied = False

            def tick() -> None:
                nonlocal style_applied
                if self._stop_evt.is_set():
                    root.quit()
                    return

                with self._lock:
                    dirty = self._dirty
                    self._dirty = False
                    cfg = dict(self._cfg)
                    keys = dict(self._keys)
                    st = dict(self._state)

                if dirty:
                    enabled = bool(cfg.get("enabled", True))
                    if not enabled:
                        root.withdraw()
                    else:
                        root.deiconify()
                        opacity = max(0.35, min(1.0, float(cfg.get("opacity", 0.88))))

                        state_name = str(st.get("state", "idle"))
                        color = STATE_COLORS.get(state_name, "#94a3b8")
                        dot.configure(fg=color)
                        dry_tag = " [DRY]" if st.get("dry_run") else ""
                        status_lbl.configure(text=f"{st.get('status_text', 'Sẵn sàng')}{dry_tag}", fg=color if state_name != "idle" else "#e2e8f0")

                        tr = st.get("tracker", {})
                        g = tr.get("gold")
                        lv = tr.get("level")
                        stage = tr.get("stage")
                        rolls = tr.get("rolls_done", 0)
                        stage_txt = f" | {stage}" if stage else ""
                        stats_lbl.configure(text=f"Vàng: {g if g is not None else '--'} | Cấp: {lv if lv is not None else '--'}{stage_txt} | Roll: {rolls}")

                        prog = tr.get("progress", {})
                        if prog:
                            parts = []
                            for cname, pinfo in list(prog.items())[:6]:
                                mark = "✓" if pinfo.get("done") else ""
                                parts.append(f"{cname} {pinfo.get('have', 0)}/{pinfo.get('want', 0)}{mark}")
                            targets_lbl.configure(text="Mục tiêu: " + " · ".join(parts))
                        else:
                            targets_lbl.configure(text="Mục tiêu: (chưa chọn)")

                        if cfg.get("compact", False):
                            keys_lbl.pack_forget()
                            height = 76
                        else:
                            k_str = (
                                f"{str(keys.get('toggle_roll','f3')).upper()} Roll | "
                                f"{str(keys.get('all_in','f4')).upper()} All-in | "
                                f"{str(keys.get('board_flip','f5')).upper()} Đảo | "
                                f"{str(keys.get('decoy','f6')).upper()} Nhử | "
                                f"{str(keys.get('scout','f7')).upper()} Scout | "
                                f"{str(keys.get('item_equip','f8')).upper()} Đồ | "
                                f"{str(keys.get('kill','f12')).upper()} Dừng"
                            )
                            keys_lbl.configure(text=k_str)
                            keys_lbl.pack(fill="x", pady=(3, 0))
                            height = 96

                        pos = str(cfg.get("position", "top-left"))
                        root.geometry(self._compute_geometry(root, 365, height, pos))
                        root.update_idletasks()
                        if not style_applied:
                            make_window_clickthrough(root.winfo_id(), opacity=opacity)
                            style_applied = True
                        else:
                            root.attributes("-alpha", opacity)

                root.after(140, tick)

            root.after(50, tick)
            root.mainloop()
            try:
                root.destroy()
            except Exception:
                pass
            del root
        except Exception:
            log.exception("Overlay thread terminated unexpectedly")
