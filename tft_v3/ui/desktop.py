"""Local embedded HTTP server + PyWebView2 desktop host (with automatic browser fallback)."""

from __future__ import annotations

import json
import mimetypes
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from ..engines.orchestrator import AppOrchestrator
from ..logger import get_logger
from ..paths import cache_dir, web_dir
from .api import DesktopAPI
from .overlay import GameOverlay

log = get_logger("desktop")


def _make_handler(api: DesktopAPI, web_root: Path, cache_root: Path) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, payload: Any) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_file(self, path: Path) -> None:
            if not path.is_file():
                self.send_error(404)
                return
            ctype, _ = mimetypes.guess_type(str(path))
            data = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            if "/scout/" in self.path:
                self.send_header("Cache-Control", "no-store")
            else:
                self.send_header("Cache-Control", "public, max-age=300")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            req_path = unquote(parsed.path)

            if req_path.startswith("/cache/"):
                rel = req_path[len("/cache/") :].lstrip("/")
                target = (cache_root / rel).resolve()
                if cache_root.resolve() in target.parents or target == cache_root.resolve():
                    self._send_file(target)
                    return
                self.send_error(403)
                return

            if req_path == "/" or req_path == "":
                req_path = "/index.html"
            rel = req_path.lstrip("/")
            target = (web_root / rel).resolve()
            if web_root.resolve() in target.parents or target == web_root.resolve():
                self._send_file(target)
                return
            self.send_error(404)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if not parsed.path.startswith("/api/"):
                self.send_error(404)
                return
            method_name = parsed.path[len("/api/") :].strip("/")
            if method_name.startswith("_") or not hasattr(api, method_name):
                self._send_json(404, {"ok": False, "error": f"Unknown API method: {method_name}"})
                return
            length = int(self.headers.get("Content-Length", "0") or "0")
            body = self.rfile.read(length) if length > 0 else b"{}"
            try:
                args = json.loads(body.decode("utf-8")) if body else {}
                fn = getattr(api, method_name)
                if isinstance(args, dict):
                    res = fn(**args)
                elif isinstance(args, list):
                    res = fn(*args)
                else:
                    res = fn()
                self._send_json(200, res)
            except Exception as e:
                log.exception("API error in %s", method_name)
                self._send_json(500, {"ok": False, "error": str(e)})

    return Handler


def start_local_server(api: DesktopAPI, host: str = "127.0.0.1", port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    handler_cls = _make_handler(api, web_dir(), cache_dir())
    server = ThreadingHTTPServer((host, port), handler_cls)
    actual_port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, name="LocalUIServer", daemon=True)
    t.start()
    url = f"http://{host}:{actual_port}/"
    log.info("Embedded UI server listening on %s", url)
    return server, url


def launch_app(*, web_only: bool = False, port: int = 0) -> None:
    orch = AppOrchestrator()
    overlay = GameOverlay(orch.config_mgr.get())
    orch.set_overlay_callback(overlay.update_state)
    overlay.update_state(orch.get_live_state())
    overlay.start()

    api = DesktopAPI(orch, overlay)
    server, url = start_local_server(api, port=port)

    try:
        if web_only:
            log.info("Running in browser mode: %s (Ctrl+C to quit)", url)
            webbrowser.open(url)
            threading.Event().wait()
        else:
            import webview  # type: ignore

            webview.create_window(
                "TFT Tool V3 — Full Local Suite",
                url=url,
                width=1240,
                height=800,
                min_size=(980, 660),
                background_color="#090e17",
            )
            webview.start(debug=False)
    except KeyboardInterrupt:
        pass
    except Exception as e:
        log.warning("PyWebView failed to launch (%s), falling back to default browser at %s", e, url)
        webbrowser.open(url)
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
    finally:
        server.shutdown()
        overlay.stop()
        orch.shutdown()
