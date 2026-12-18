"""Fast OCR wrapper: direct ctypes C-API binding to libtesseract-5.dll with CLI fallback."""

from __future__ import annotations

import ctypes
import os
import subprocess
import tempfile
import threading
from pathlib import Path

import cv2
import numpy as np

from ..logger import get_logger
from ..paths import find_tessdata_dir, find_tesseract_dir, find_tesseract_exe

log = get_logger("ocr")

# Tesseract Page Segmentation Modes
PSM_SINGLE_BLOCK = 6
PSM_SINGLE_LINE = 7
PSM_SINGLE_WORD = 8
PSM_SINGLE_CHAR = 10
PSM_SPARSE_TEXT = 11


class _NativeTesseract:
    """Persistent TessBaseAPI handle over libtesseract-5.dll (2-5ms per crop, zero subprocess)."""

    def __init__(self, tess_dir: Path, tessdata_dir: Path, lang: str = "eng") -> None:
        self._dll_dir_handle = os.add_dll_directory(str(tess_dir))
        dll_path = tess_dir / "libtesseract-5.dll"
        self._dll = ctypes.CDLL(str(dll_path))

        self._dll.TessVersion.restype = ctypes.c_char_p
        self._dll.TessBaseAPICreate.restype = ctypes.c_void_p
        self._dll.TessBaseAPIDelete.argtypes = [ctypes.c_void_p]
        self._dll.TessBaseAPIInit3.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
        self._dll.TessBaseAPIInit3.restype = ctypes.c_int
        self._dll.TessBaseAPISetPageSegMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self._dll.TessBaseAPISetVariable.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
        self._dll.TessBaseAPISetVariable.restype = ctypes.c_int
        self._dll.TessBaseAPISetImage.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
        ]
        self._dll.TessBaseAPIGetUTF8Text.argtypes = [ctypes.c_void_p]
        self._dll.TessBaseAPIGetUTF8Text.restype = ctypes.c_void_p
        self._dll.TessDeleteText.argtypes = [ctypes.c_void_p]
        self._dll.TessBaseAPIClear.argtypes = [ctypes.c_void_p]

        self._api = self._dll.TessBaseAPICreate()
        if not self._api:
            raise RuntimeError("TessBaseAPICreate returned NULL")

        rc = self._dll.TessBaseAPIInit3(
            self._api,
            str(tessdata_dir).encode("utf-8"),
            lang.encode("utf-8"),
        )
        if rc != 0:
            self._dll.TessBaseAPIDelete(self._api)
            self._api = None
            raise RuntimeError(f"TessBaseAPIInit3 failed with code {rc}")

        self.version = self._dll.TessVersion().decode("utf-8", errors="replace")
        # Silence Tesseract internal stderr/stdout stats when cropping blank regions
        self._dll.TessBaseAPISetVariable(self._api, b"debug_file", b"NUL")
        self._lock = threading.Lock()
        self._last_whitelist: str | None = None
        self._last_psm: int | None = None

    def recognize(self, gray_img: np.ndarray, *, psm: int = PSM_SINGLE_LINE, whitelist: str = "") -> str:
        if not self._api or gray_img is None or gray_img.size == 0:
            return ""
        if gray_img.ndim == 3:
            gray_img = cv2.cvtColor(gray_img, cv2.COLOR_BGR2GRAY)
        img = np.ascontiguousarray(gray_img, dtype=np.uint8)
        h, w = img.shape[:2]

        with self._lock:
            if self._last_psm != psm:
                self._dll.TessBaseAPISetPageSegMode(self._api, psm)
                self._last_psm = psm
            if self._last_whitelist != whitelist:
                self._dll.TessBaseAPISetVariable(
                    self._api,
                    b"tessedit_char_whitelist",
                    whitelist.encode("utf-8"),
                )
                self._last_whitelist = whitelist

            self._dll.TessBaseAPISetImage(self._api, img.ctypes.data, w, h, 1, w)
            ptr = self._dll.TessBaseAPIGetUTF8Text(self._api)
            try:
                if not ptr:
                    return ""
                raw = ctypes.cast(ptr, ctypes.c_char_p).value or b""
                return raw.decode("utf-8", errors="replace").strip()
            finally:
                if ptr:
                    self._dll.TessDeleteText(ptr)
                self._dll.TessBaseAPIClear(self._api)

    def close(self) -> None:
        with self._lock:
            if self._api:
                self._dll.TessBaseAPIDelete(self._api)
                self._api = None
        try:
            self._dll_dir_handle.close()
        except Exception:
            pass


def preprocess_hud_text(
    bgr: np.ndarray,
    *,
    scale: float = 3.0,
    invert: bool = True,
    filter_color_glow: bool = True,
) -> np.ndarray:
    """Convert white TFT HUD text crops to crisp black-on-white binary for Tesseract.

    When filter_color_glow=True, computes whiteness = clip(V - 0.85*S, 0, 255) so colorful
    5-cost/7-cost gold/prismatic card borders and shimmer effects disappear while white text stays sharp.
    """
    if bgr is None or bgr.size == 0:
        return np.zeros((16, 16), dtype=np.uint8)
    if bgr.ndim == 2:
        gray = bgr
    else:
        # Trim 2px outer border noise (often catches glowing 5-cost/7-cost vertical frame lines '|', '[')
        h, w = bgr.shape[:2]
        if w > 24 and h > 10:
            bgr = bgr[1 : h - 1, 2 : w - 1]
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        v = hsv[:, :, 2].astype(np.float32)
        if filter_color_glow:
            s = hsv[:, :, 1].astype(np.float32)
            gray = np.clip(v - 0.85 * s, 0, 255).astype(np.uint8)
        else:
            gray = v.astype(np.uint8)

    if scale != 1.0:
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)

    gray = cv2.GaussianBlur(gray, (3, 3), 0)
    _, thresh = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if invert:
        thresh = cv2.bitwise_not(thresh)
    return cv2.copyMakeBorder(thresh, 8, 8, 8, 8, cv2.BORDER_CONSTANT, value=255)


def preprocess_digits(bgr: np.ndarray, *, target_h: int = 56, use_otsu: bool = False) -> np.ndarray:
    """Height-normalized preprocessing for gold, level, stage, and countdown digits.

    Normalizing crop height to ~56px hits Tesseract 5 LSTM's optimal glyph scale (32-44px),
    and 10th/98th percentiles prevent single bright border pixels from wiping out dim '0' gold.
    """
    if bgr is None or bgr.size == 0:
        return np.zeros((16, 16), dtype=np.uint8)
    if bgr.ndim == 2:
        gray = bgr
    else:
        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        gray = hsv[:, :, 2]

    h, w = gray.shape[:2]
    scale = target_h / max(1, h)
    new_w = max(8, int(round(w * scale)))
    gray = cv2.resize(gray, (new_w, target_h), interpolation=cv2.INTER_CUBIC)

    p98 = float(np.percentile(gray, 98)) if gray.size else 0.0
    p10 = float(np.percentile(gray, 10)) if gray.size else 0.0
    if p98 - p10 < 28.0:
        return np.full((target_h + 24, new_w + 24), 255, dtype=np.uint8)

    if use_otsu:
        blur = cv2.GaussianBlur(gray, (3, 3), 0)
        _, thresh = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    else:
        cut = int(round(p10 + (p98 - p10) * 0.52))
        cut = max(75, min(220, cut))
        _, thresh = cv2.threshold(gray, cut, 255, cv2.THRESH_BINARY_INV)

    # Remove tiny border glints/frames touching crop edges without shrinking horizontal context
    fg = cv2.bitwise_not(thresh)
    num_lbl, labels, stats, _ = cv2.connectedComponentsWithStats(fg, connectivity=8)
    th_h, th_w = fg.shape[:2]
    clean_fg = np.zeros_like(fg)
    for idx in range(1, num_lbl):
        x, y, cw, ch, area = stats[idx]
        touches_border = (x <= 1 or y <= 1 or (x + cw) >= th_w - 1 or (y + ch) >= th_h - 1)
        if touches_border and ch < int(th_h * 0.42):
            continue
        if area < 12:
            continue
        clean_fg[labels == idx] = 255

    thresh = cv2.bitwise_not(clean_fg)
    return cv2.copyMakeBorder(thresh, 14, 14, 14, 14, cv2.BORDER_CONSTANT, value=255)


class OCREngine:
    """Unified OCR engine with dedicated text & digit native libtesseract-5.dll handles and CLI fallback."""

    def __init__(self, tesseract_cmd: str = "auto", prefer_native_dll: bool = True) -> None:
        self._native_text: _NativeTesseract | None = None
        self._native_digits: _NativeTesseract | None = None
        self._exe_path: Path | None = find_tesseract_exe(tesseract_cmd)
        self._tessdata: Path | None = find_tessdata_dir()
        self.backend = "unavailable"
        self.version = "unknown"

        if prefer_native_dll:
            tdir = find_tesseract_dir()
            td = find_tessdata_dir(tdir)
            if tdir and td and (tdir / "libtesseract-5.dll").exists():
                try:
                    self._native_text = _NativeTesseract(tdir, td, lang="eng")
                    self._native_digits = _NativeTesseract(tdir, td, lang="eng")
                    self.backend = "native_dll"
                    self.version = self._native_text.version
                    log.info("OCR backend: native libtesseract-5.dll (%s)", self.version)
                except Exception as e:
                    log.warning("Failed to init native libtesseract-5.dll: %s", e)
                    self.close()

        if self._native_text is None and self._exe_path is not None:
            self.backend = "cli_exe"
            self.version = str(self._exe_path)
            log.info("OCR backend: CLI %s", self._exe_path)

    @property
    def is_ready(self) -> bool:
        return self._native_text is not None or self._exe_path is not None

    def read_text(
        self,
        bgr: np.ndarray,
        *,
        psm: int = PSM_SINGLE_LINE,
        whitelist: str = "",
        digits_only: bool = False,
        use_otsu: bool = False,
        filter_color_glow: bool = True,
    ) -> str:
        prep = (
            preprocess_digits(bgr, use_otsu=use_otsu)
            if digits_only
            else preprocess_hud_text(bgr, filter_color_glow=filter_color_glow)
        )
        wl = "0123456789" if digits_only and not whitelist else whitelist

        native = self._native_digits if digits_only else self._native_text
        if native is not None:
            return native.recognize(prep, psm=psm, whitelist=wl)

        if self._exe_path is None:
            return ""

        return self._run_cli(prep, psm=psm, whitelist=wl)

    def read_int(self, bgr: np.ndarray) -> str:
        """Robust integer OCR handling 0..9 single digits and multi-digit HUD counters."""
        for use_otsu, psm in (
            (False, PSM_SINGLE_LINE),
            (False, PSM_SINGLE_WORD),
            (True, PSM_SINGLE_LINE),
            (True, PSM_SINGLE_WORD),
            (False, PSM_SINGLE_CHAR),
            (True, PSM_SINGLE_CHAR),
        ):
            txt = self.read_text(bgr, psm=psm, digits_only=True, use_otsu=use_otsu)
            digits = "".join(ch for ch in txt if ch.isdigit())
            if digits:
                return digits
        return ""

    def _run_cli(self, gray: np.ndarray, *, psm: int, whitelist: str) -> str:
        assert self._exe_path is not None
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            tmp_path = tf.name
        try:
            cv2.imwrite(tmp_path, gray)
            cmd = [str(self._exe_path), tmp_path, "stdout", "--psm", str(psm)]
            if self._tessdata:
                cmd += ["--tessdata-dir", str(self._tessdata)]
            if whitelist:
                cmd += ["-c", f"tessedit_char_whitelist={whitelist}"]
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=3.0, creationflags=flags)
            return res.stdout.strip()
        except Exception as e:
            log.debug("CLI OCR error: %s", e)
            return ""
        finally:
            try:
                os.remove(tmp_path)
            except OSError:
                pass

    def close(self) -> None:
        if self._native_text is not None:
            self._native_text.close()
            self._native_text = None
        if self._native_digits is not None:
            self._native_digits.close()
            self._native_digits = None
