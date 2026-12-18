"""Filesystem path resolution for both source and frozen (PyInstaller) runs."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_root() -> Path:
    """Writable root directory where config.yaml, cache/, logs/, tesseract/ live."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def bundle_root() -> Path:
    """Read-only bundle root for embedded UI assets & default templates."""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS")).resolve()
    return app_root()


def config_path() -> Path:
    return app_root() / "config.yaml"


def default_config_path() -> Path:
    p = app_root() / "config.default.yaml"
    if p.exists():
        return p
    return bundle_root() / "config.default.yaml"


def cache_dir() -> Path:
    d = app_root() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def images_dir() -> Path:
    d = cache_dir() / "img"
    d.mkdir(parents=True, exist_ok=True)
    return d


def scout_dir() -> Path:
    d = cache_dir() / "scout"
    d.mkdir(parents=True, exist_ok=True)
    return d


def comps_path() -> Path:
    return cache_dir() / "comps.json"


def logs_dir() -> Path:
    d = app_root() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def web_dir() -> Path:
    return bundle_root() / "tft_v3" / "ui" / "web"


def find_tesseract_dir() -> Path | None:
    """Locate portable or system Tesseract directory containing libtesseract-5.dll / tesseract.exe."""
    candidates = [
        app_root() / "tesseract",
        bundle_root() / "tesseract",
        Path(r"C:\Program Files\Tesseract-OCR"),
        Path(r"C:\Program Files (x86)\Tesseract-OCR"),
    ]
    env_dir = os.environ.get("TESSERACT_DIR")
    if env_dir:
        candidates.insert(0, Path(env_dir))

    for d in candidates:
        if d.is_dir() and ((d / "libtesseract-5.dll").exists() or (d / "tesseract.exe").exists()):
            return d

    exe = shutil.which("tesseract")
    if exe:
        return Path(exe).resolve().parent
    return None


def find_tesseract_exe(configured: str = "auto") -> Path | None:
    if configured and configured.lower() != "auto":
        p = Path(configured)
        if p.exists():
            return p
    tdir = find_tesseract_dir()
    if tdir:
        exe = tdir / "tesseract.exe"
        if exe.exists():
            return exe
    exe = shutil.which("tesseract")
    return Path(exe) if exe else None


def find_tessdata_dir(tdir: Path | None = None) -> Path | None:
    base = tdir or find_tesseract_dir()
    if base:
        td = base / "tessdata"
        if td.is_dir():
            return td
    env_prefix = os.environ.get("TESSDATA_PREFIX")
    if env_prefix:
        p = Path(env_prefix)
        if p.is_dir():
            return p
    return None
