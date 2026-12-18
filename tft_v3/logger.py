"""Structured daily file logger + thread-safe ring buffer for live UI & Overlay."""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Callable

from .paths import logs_dir


@dataclass(slots=True)
class LogRecordItem:
    ts: float
    time_str: str
    level: str
    source: str
    message: str

    def to_dict(self) -> dict:
        return asdict(self)


class RingLogHandler(logging.Handler):
    def __init__(self, maxlen: int = 500) -> None:
        super().__init__()
        self._buf: deque[LogRecordItem] = deque(maxlen=maxlen)
        self._lock = threading.Lock()
        self._listeners: list[Callable[[LogRecordItem], None]] = []

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record) if self.formatter else record.getMessage()
            now = record.created or time.time()
            item = LogRecordItem(
                ts=now,
                time_str=datetime.fromtimestamp(now).strftime("%H:%M:%S"),
                level=record.levelname,
                source=record.name.replace("tft_v3.", ""),
                message=msg,
            )
            with self._lock:
                self._buf.append(item)
                listeners = list(self._listeners)
            for cb in listeners:
                try:
                    cb(item)
                except Exception:
                    pass
        except Exception:
            pass

    def recent(self, limit: int = 120) -> list[dict]:
        with self._lock:
            items = list(self._buf)[-limit:]
        return [x.to_dict() for x in items]

    def clear(self) -> None:
        with self._lock:
            self._buf.clear()

    def subscribe(self, cb: Callable[[LogRecordItem], None]) -> None:
        with self._lock:
            if cb not in self._listeners:
                self._listeners.append(cb)


_ring_handler: RingLogHandler | None = None
_initialized = False


def setup_logging(level: int = logging.INFO) -> RingLogHandler:
    global _ring_handler, _initialized
    if _initialized and _ring_handler is not None:
        return _ring_handler

    root = logging.getLogger("tft_v3")
    root.setLevel(level)
    root.propagate = False

    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%H:%M:%S")

    log_file = logs_dir() / f"tft-tool-v3-{datetime.now().strftime('%Y-%m-%d')}.log"
    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setLevel(level)
    fh.setFormatter(fmt)
    root.addHandler(fh)

    sh = logging.StreamHandler()
    sh.setLevel(level)
    sh.setFormatter(fmt)
    root.addHandler(sh)

    _ring_handler = RingLogHandler(maxlen=600)
    _ring_handler.setLevel(level)
    _ring_handler.setFormatter(logging.Formatter("%(message)s"))
    root.addHandler(_ring_handler)

    _initialized = True
    return _ring_handler


def get_ring_handler() -> RingLogHandler:
    return setup_logging()


def get_logger(name: str) -> logging.Logger:
    setup_logging()
    return logging.getLogger(f"tft_v3.{name}")
