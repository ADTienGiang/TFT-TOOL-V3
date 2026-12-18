"""Full-screen visual calibrator over a live screenshot with interactive rect/point editing & OCR test."""

from __future__ import annotations

import copy
import threading
import tkinter as tk
from tkinter import messagebox
from typing import Any, Callable

import cv2
from PIL import Image, ImageTk

from ..config import ConfigManager, ScreenSpace
from ..logger import get_logger
from ..vision.autocalib import evaluate_calibration
from ..vision.board_vision import BOARD_COLS, BOARD_ROWS, BENCH_SLOTS
from ..vision.capture import ScreenCapture
from ..vision.items import ItemBarRecognizer
from ..vision.reader import HudReader

log = get_logger("calibrator")

# Editable calibration targets: (id, label, kind, color)
# kind: "rect" | "point" | "line" (two endpoints for interpolated row/bench)
CALIB_TARGETS: list[tuple[str, str, str, str]] = [
    ("shop_0", "Ô Shop 1 (Tên)", "rect", "#22d3ee"),
    ("shop_1", "Ô Shop 2 (Tên)", "rect", "#22d3ee"),
    ("shop_2", "Ô Shop 3 (Tên)", "rect", "#22d3ee"),
    ("shop_3", "Ô Shop 4 (Tên)", "rect", "#22d3ee"),
    ("shop_4", "Ô Shop 5 (Tên)", "rect", "#22d3ee"),
    ("click_0", "Điểm Mua 1", "point", "#facc15"),
    ("click_1", "Điểm Mua 2", "point", "#facc15"),
    ("click_2", "Điểm Mua 3", "point", "#facc15"),
    ("click_3", "Điểm Mua 4", "point", "#facc15"),
    ("click_4", "Điểm Mua 5", "point", "#facc15"),
    ("gold", "Vùng Vàng", "rect", "#f59e0b"),
    ("level", "Vùng Cấp Độ", "rect", "#60a5fa"),
    ("stage", "Vùng Vòng (Stage)", "rect", "#c084fc"),
    ("timer", "Vùng Đồng Hồ", "rect", "#fb923c"),
    ("items", "Cột Trang Bị Trái", "rect", "#f472b6"),
    ("scout_band", "Cột Scout Phải", "rect", "#f87171"),
    ("row_0", "Hàng Sân 1 (Trước)", "line", "#4ade80"),
    ("row_1", "Hàng Sân 2", "line", "#4ade80"),
    ("row_2", "Hàng Sân 3", "line", "#4ade80"),
    ("row_3", "Hàng Sân 4 (Sau)", "line", "#4ade80"),
    ("bench", "Hàng Chờ (9 ô)", "line", "#34d399"),
]


class VisualCalibrator:
    """Opens a fullscreen screenshot overlay allowing drag-to-edit of all TFT regions and points."""

    def __init__(
        self,
        config_mgr: ConfigManager,
        capture: ScreenCapture,
        reader: HudReader,
        item_rec: ItemBarRecognizer,
        on_saved: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self._cfg_mgr = config_mgr
        self._capture = capture
        self._reader = reader
        self._item_rec = item_rec
        self._on_saved = on_saved
        self._running = False

    def open_async(self) -> bool:
        if self._running:
            return False
        threading.Thread(target=self._launch, name="VisualCalibrator", daemon=True).start()
        return True

    def _launch(self) -> None:
        self._running = True
        try:
            frame_bgr = self._capture.grab()
            mon = self._capture.monitor
            space = self._cfg_mgr.screen_space(mon.left, mon.top, mon.width, mon.height)
            draft = copy.deepcopy(self._cfg_mgr.get())

            root = tk.Tk()
            root.title("TFT Tool V3 — Hiệu Chỉnh Trực Quan")
            root.attributes("-topmost", True)
            root.overrideredirect(True)
            root.geometry(f"{mon.width}x{mon.height}+{mon.left}+{mon.top}")

            rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
            pil_img = Image.fromarray(rgb)
            tk_img = ImageTk.PhotoImage(pil_img)

            canvas = tk.Canvas(root, width=mon.width, height=mon.height, highlightthickness=0, cursor="crosshair")
            canvas.pack(fill="both", expand=True)
            canvas.create_image(0, 0, anchor="nw", image=tk_img)

            # Floating toolbar at top-center
            bar = tk.Frame(root, bg="#0f172a", highlightbackground="#c89b3c", highlightthickness=2, padx=8, pady=6)
            bar.place(relx=0.5, y=10, anchor="n")

            selected_var = tk.StringVar(value=CALIB_TARGETS[0][0])
            label_by_id = {tid: lbl for tid, lbl, _, _ in CALIB_TARGETS}
            kind_by_id = {tid: knd for tid, _, knd, _ in CALIB_TARGETS}

            tk.Label(bar, text="Mục đang chỉnh:", fg="#f0d28c", bg="#0f172a", font=("Segoe UI", 9, "bold")).pack(side="left", padx=(0, 6))
            opt_labels = [f"{tid} — {lbl}" for tid, lbl, _, _ in CALIB_TARGETS]
            menu_var = tk.StringVar(value=opt_labels[0])

            def on_select_choice(val: str) -> None:
                tid = val.split(" — ")[0]
                selected_var.set(tid)
                hint_lbl.configure(text=_hint_for(kind_by_id[tid]))

            opt = tk.OptionMenu(bar, menu_var, *opt_labels, command=on_select_choice)
            opt.configure(bg="#1e293b", fg="#f8fafc", activebackground="#334155", highlightthickness=0, width=24)
            opt.pack(side="left", padx=(0, 8))

            def _hint_for(knd: str) -> str:
                if knd == "rect":
                    return "Kéo chuột trái để vẽ khung vùng mới"
                if knd == "point":
                    return "Click chuột trái để đặt điểm click"
                return "Kéo từ ô ĐẦU TRÁI sang ô ĐẦU PHẢI của hàng"

            hint_lbl = tk.Label(bar, text=_hint_for("rect"), fg="#94a3b8", bg="#0f172a", font=("Segoe UI", 9))
            hint_lbl.pack(side="left", padx=(0, 12))

            result_lbl = tk.Label(bar, text="", fg="#4ade80", bg="#0f172a", font=("Consolas", 9))
            result_lbl.pack(side="left", padx=(0, 10))

            drag_state: dict[str, Any] = {"x0": 0, "y0": 0, "temp_id": None}

            def _draw_all() -> None:
                canvas.delete("overlay")
                regs = draft["regions"]
                pts = draft["click_points"]
                brd = draft["board"]
                sc = draft["scout"]

                def draw_rect(r_base: list[float], color: str, tag: str) -> None:
                    rc = space.rect_local(r_base)
                    canvas.create_rectangle(rc.x, rc.y, rc.x + rc.w, rc.y + rc.h, outline=color, width=2, tags="overlay")
                    canvas.create_text(rc.x + 3, max(10, rc.y - 8), text=tag, fill=color, anchor="w", font=("Segoe UI", 8, "bold"), tags="overlay")

                for idx, r in enumerate(regs.get("shop_names", [])[:5]):
                    draw_rect(r, "#22d3ee", f"Shop {idx+1}")
                for idx, p in enumerate(pts[:5]):
                    px, py = space.local_point(p)
                    canvas.create_oval(px - 6, py - 6, px + 6, py + 6, outline="#facc15", fill="#facc15", tags="overlay")
                    canvas.create_text(px + 10, py, text=f"Buy {idx+1}", fill="#facc15", anchor="w", font=("Segoe UI", 8, "bold"), tags="overlay")

                draw_rect(regs["gold"], "#f59e0b", "Gold")
                draw_rect(regs["level"], "#60a5fa", "Lvl")
                draw_rect(regs["stage"], "#c084fc", "Stage")
                draw_rect(regs["timer"], "#fb923c", "Timer")
                draw_rect(regs["items"], "#f472b6", "Items")
                draw_rect(sc["band"], "#f87171", "Scout")

                # Draw scout click ticks
                sb = space.rect_local(sc["band"])
                s_cnt = max(1, int(sc.get("slots", 7)))
                for i in range(s_cnt):
                    sy = int(sb.y + (i + 0.5) * sb.h / s_cnt)
                    canvas.create_oval(sb.x + sb.w // 2 - 4, sy - 4, sb.x + sb.w // 2 + 4, sy + 4, fill="#f87171", outline="#fff", tags="overlay")

                # Draw 4x7 board hex centers
                for r_idx, row_pair in enumerate(brd.get("rows", [])[:BOARD_ROWS]):
                    p0, p1 = row_pair
                    l0 = space.local_point(p0)
                    l1 = space.local_point(p1)
                    canvas.create_line(l0[0], l0[1], l1[0], l1[1], fill="#4ade80", dash=(4, 4), tags="overlay")
                    for c_idx in range(BOARD_COLS):
                        t = c_idx / float(BOARD_COLS - 1)
                        cx = int(round(l0[0] + (l1[0] - l0[0]) * t))
                        cy = int(round(l0[1] + (l1[1] - l0[1]) * t))
                        canvas.create_oval(cx - 5, cy - 5, cx + 5, cy + 5, outline="#4ade80", width=2, tags="overlay")
                        canvas.create_text(cx, cy - 11, text=f"{r_idx},{c_idx}", fill="#bbf7d0", font=("Consolas", 7), tags="overlay")

                # Draw 9 bench centers
                bp0, bp1 = brd.get("bench", [[429, 800], [1368, 799]])
                bl0, bl1 = space.local_point(bp0), space.local_point(bp1)
                canvas.create_line(bl0[0], bl0[1], bl1[0], bl1[1], fill="#34d399", dash=(4, 4), tags="overlay")
                for b_idx in range(BENCH_SLOTS):
                    t = b_idx / float(BENCH_SLOTS - 1)
                    cx = int(round(bl0[0] + (bl1[0] - bl0[0]) * t))
                    cy = int(round(bl0[1] + (bl1[1] - bl0[1]) * t))
                    canvas.create_oval(cx - 5, cy - 5, cx + 5, cy + 5, outline="#34d399", width=2, tags="overlay")
                    canvas.create_text(cx, cy + 12, text=f"B{b_idx+1}", fill="#a7f3d0", font=("Consolas", 7), tags="overlay")

            def _apply_edit(tid: str, x0: int, y0: int, x1: int, y1: int) -> None:
                knd = kind_by_id[tid]
                if knd == "point":
                    pt = space.to_base_point(mon.left + x1, mon.top + y1)
                    idx = int(tid.split("_")[1])
                    draft["click_points"][idx] = pt
                elif knd == "rect":
                    rx, ry = min(x0, x1), min(y0, y1)
                    rw, rh = abs(x1 - x0), abs(y1 - y0)
                    if rw < 6 or rh < 6:
                        return
                    rect_b = space.to_base_rect(mon.left + rx, mon.top + ry, rw, rh)
                    if tid.startswith("shop_"):
                        idx = int(tid.split("_")[1])
                        draft["regions"]["shop_names"][idx] = rect_b
                    elif tid == "scout_band":
                        draft["scout"]["band"] = rect_b
                    else:
                        draft["regions"][tid] = rect_b
                elif knd == "line":
                    if abs(x1 - x0) < 30:
                        return
                    p_left = space.to_base_point(mon.left + min(x0, x1), mon.top + (y0 if x0 <= x1 else y1))
                    p_right = space.to_base_point(mon.left + max(x0, x1), mon.top + (y1 if x0 <= x1 else y0))
                    if tid == "bench":
                        draft["board"]["bench"] = [p_left, p_right]
                    elif tid.startswith("row_"):
                        r_idx = int(tid.split("_")[1])
                        draft["board"]["rows"][r_idx] = [p_left, p_right]

            def on_down(ev: tk.Event) -> None:
                drag_state["x0"] = ev.x
                drag_state["y0"] = ev.y
                if drag_state["temp_id"]:
                    canvas.delete(drag_state["temp_id"])
                    drag_state["temp_id"] = None

            def on_drag(ev: tk.Event) -> None:
                tid = selected_var.get()
                knd = kind_by_id[tid]
                if drag_state["temp_id"]:
                    canvas.delete(drag_state["temp_id"])
                if knd == "rect":
                    drag_state["temp_id"] = canvas.create_rectangle(
                        drag_state["x0"], drag_state["y0"], ev.x, ev.y, outline="#ffffff", width=2, dash=(3, 3)
                    )
                elif knd == "line":
                    drag_state["temp_id"] = canvas.create_line(
                        drag_state["x0"], drag_state["y0"], ev.x, ev.y, fill="#ffffff", width=2
                    )

            def on_up(ev: tk.Event) -> None:
                if drag_state["temp_id"]:
                    canvas.delete(drag_state["temp_id"])
                    drag_state["temp_id"] = None
                tid = selected_var.get()
                _apply_edit(tid, drag_state["x0"], drag_state["y0"], ev.x, ev.y)
                _draw_all()

            def on_test_ocr() -> None:
                res = evaluate_calibration(frame_bgr, space, draft, self._reader, self._item_rec)
                names = [s["champion"] or "-" for s in res.slots]
                result_lbl.configure(
                    text=f"Score {res.score}/100 | G:{res.gold} Lv:{res.level} | Shop: {', '.join(names)}"
                )

            def on_save() -> None:
                updated = self._cfg_mgr.update(
                    {
                        "regions": draft["regions"],
                        "click_points": draft["click_points"],
                        "board": draft["board"],
                        "scout": draft["scout"],
                    },
                    save=True,
                )
                log.info("Visual calibration saved to config.yaml")
                if self._on_saved:
                    self._on_saved(updated)
                root.destroy()

            def on_cancel(_ev: Any = None) -> None:
                root.destroy()

            tk.Button(bar, text="Test OCR", command=on_test_ocr, bg="#0284c7", fg="#fff", relief="flat", padx=8).pack(side="left", padx=3)
            tk.Button(bar, text="Lưu (Ctrl+S)", command=on_save, bg="#16a34a", fg="#fff", relief="flat", padx=8).pack(side="left", padx=3)
            tk.Button(bar, text="Đóng (Esc)", command=on_cancel, bg="#dc2626", fg="#fff", relief="flat", padx=8).pack(side="left", padx=3)

            canvas.bind("<ButtonPress-1>", on_down)
            canvas.bind("<B1-Motion>", on_drag)
            canvas.bind("<ButtonRelease-1>", on_up)
            root.bind("<Escape>", on_cancel)
            root.bind("<Control-s>", lambda _e: on_save())

            _draw_all()
            root.mainloop()
        except Exception as e:
            log.exception("VisualCalibrator error: %s", e)
            try:
                messagebox.showerror("Calibrator Error", str(e))
            except Exception:
                pass
        finally:
            self._running = False
