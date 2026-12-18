"""TFT Tool V3 entry point."""

from __future__ import annotations

import argparse
import json
import sys

from tft_v3.logger import setup_logging
from tft_v3.platform.win32 import enable_dpi_awareness


def run_selftest() -> int:
    from tft_v3.config import ConfigManager
    from tft_v3.platform.input import INPUT
    from tft_v3.vision.capture import ScreenCapture
    from tft_v3.vision.items import ItemBarRecognizer
    from tft_v3.vision.ocr import OCREngine
    import ctypes

    cfg_mgr = ConfigManager()
    cfg = cfg_mgr.get()
    cap = ScreenCapture(monitor_setting=cfg.get("monitor", "auto"))
    ocr = OCREngine(
        tesseract_cmd=str(cfg.get("ocr", {}).get("tesseract_cmd", "auto")),
        prefer_native_dll=bool(cfg.get("ocr", {}).get("prefer_native_dll", True)),
    )
    items = ItemBarRecognizer()
    frame = cap.grab()

    report = {
        "input_struct_bytes": ctypes.sizeof(INPUT),
        "capture_backend": cap.backend,
        "frame_shape": list(frame.shape),
        "monitor": cap.monitor.to_dict(),
        "ocr_backend": ocr.backend,
        "ocr_version": ocr.version,
        "ocr_ready": ocr.is_ready,
        "item_templates": items.template_count,
        "champions_configured": len(cfg.get("champions", {})),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    cap.close()
    ocr.close()
    ok = report["ocr_ready"] and report["frame_shape"][0] > 0 and report["item_templates"] > 0
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    enable_dpi_awareness()
    setup_logging()

    parser = argparse.ArgumentParser(description="TFT Tool V3 — Full Local Automation Suite")
    parser.add_argument("--web", action="store_true", help="Mở giao diện trên trình duyệt thay vì cửa sổ WebView2")
    parser.add_argument("--port", type=int, default=0, help="Cổng HTTP nội bộ (0 = tự chọn)")
    parser.add_argument("--calibrate", action="store_true", help="Mở thẳng công cụ Hiệu Chỉnh Trực Quan")
    parser.add_argument("--selftest", action="store_true", help="Chạy kiểm tra nhanh DXGI, OCR và template")
    args = parser.parse_args(argv)

    if args.selftest:
        return run_selftest()

    if args.calibrate:
        from tft_v3.config import ConfigManager
        from tft_v3.ui.calibrator import VisualCalibrator
        from tft_v3.vision.capture import ScreenCapture
        from tft_v3.vision.items import ItemBarRecognizer
        from tft_v3.vision.ocr import OCREngine
        from tft_v3.vision.reader import HudReader

        cfg_mgr = ConfigManager()
        cfg = cfg_mgr.get()
        cap = ScreenCapture(monitor_setting=cfg.get("monitor", "auto"))
        ocr = OCREngine(str(cfg["ocr"]["tesseract_cmd"]), bool(cfg["ocr"]["prefer_native_dll"]))
        reader = HudReader(ocr, cfg["champions"], float(cfg["ocr"]["match_threshold"]))
        item_rec = ItemBarRecognizer()
        try:
            VisualCalibrator(cfg_mgr, cap, reader, item_rec)._launch()
        finally:
            cap.close()
            ocr.close()
        return 0

    from tft_v3.ui.desktop import launch_app

    launch_app(web_only=args.web, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
