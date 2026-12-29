"""A small web server for `pcbsense open`. Only this computer can reach it.

Three locks keep other web pages out: it listens on 127.0.0.1 only, it refuses requests made
under another host name, and every request for data needs a secret that only our page knows.
"""

from __future__ import annotations

import base64
import json
import secrets
import threading
import webbrowser
import zlib
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path

from pcbsense.app.session import Session, call
from pcbsense.config import Config, ConfigError
from pcbsense.parser import BoardError, read_files

MAX_BYTES = 300 * 1024 * 1024
KINDS = {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8", ".woff2": "font/woff2",
    ".kicad_pcb": "text/plain; charset=utf-8",
}
PAGES = (
    "index.html", "app.js", "backend.js", "board.js", "camera.js", "solid.js", "style.css",
    "demo.kicad_pcb", "demo-fixed.kicad_pcb", "demo-power.kicad_pcb",
    "fonts/fira-Regular.woff2", "fonts/fira-SemiBold.woff2", "fonts/fira-ExtraBold.woff2",
)
# The page may load and send only to this server, so a board cannot leave the computer.
POLICY = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)


class App:
    def __init__(self, config: Config, watched: Path | None = None) -> None:
        self.session = Session(config)
        self.watched = watched
        self.secret = secrets.token_urlsafe(24)
        self.lock = threading.Lock()

    def stamp(self) -> int:
        """Changes when the board is saved or exported again."""
        if self.watched is None:
            return 0
        try:
            if self.watched.is_dir():
                # Any file that is new, gone or changed gives another number.
                seen = [(str(p), p.stat().st_mtime_ns, p.stat().st_size)
                        for p in sorted(self.watched.rglob("*")) if p.is_file()]
                return zlib.crc32(repr(seen).encode()) or 1
            return self.watched.stat().st_mtime_ns
        except OSError:
            return 0  # the file may be being replaced right now


class Handler(BaseHTTPRequestHandler):
    app: App

    def do_GET(self) -> None:
        if not self._host_ok():
            return
        path = self.path.split("?")[0].removeprefix("/") or "index.html"
        if path == "watched":
            if self._secret_ok():
                self._watched()
        elif path in PAGES:
            kind = KINDS[Path(path).suffix]
            body = files("pcbsense.app").joinpath("web", *path.split("/")).read_bytes()
            if path == "index.html":
                body = body.replace(b"{{SECRET}}", self.app.secret.encode())
            self._send(HTTPStatus.OK, body, kind)
        else:
            self._error(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self) -> None:
        if not self._host_ok() or not self._secret_ok():
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BYTES:
            self.close_connection = True
            self._error(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "This file is too large.")
            return
        try:
            data = json.loads(self.rfile.read(length) or b"{}")
            with self.app.lock:
                answer = call(self.app.session, self.path.removeprefix("/call/"), data)
        except (BoardError, ConfigError) as error:
            self._error(HTTPStatus.BAD_REQUEST, str(error))
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            self._error(HTTPStatus.BAD_REQUEST, f"The page sent something unexpected: {error}")
        else:
            self._json(HTTPStatus.OK, answer)

    def _watched(self) -> None:
        """The board named on the command line. `?since=` avoids sending it again unchanged."""
        stamp = str(self.app.stamp())
        watched = self.app.watched
        if watched is None or self.path.endswith(f"since={stamp}"):
            self._json(HTTPStatus.OK, {"stamp": stamp, "watching": watched is not None})
            return
        try:
            if watched.suffix.lower() == ".kicad_pcb":
                board = {"text": watched.read_text(encoding="utf-8-sig")}
            else:
                board = {"files": {
                    name: base64.b64encode(data).decode("ascii")
                    for name, data in read_files(watched).items()
                }}
        except (OSError, UnicodeDecodeError, BoardError) as error:
            self._error(HTTPStatus.BAD_REQUEST, f"Cannot read {watched.name}: {error}")
            return
        self._json(HTTPStatus.OK, {
            "stamp": stamp, "watching": True, "name": watched.resolve().name, **board,
        })

    def _host_ok(self) -> bool:
        port = self.server.server_address[1]
        if self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return True
        self._error(HTTPStatus.FORBIDDEN, "Wrong host name")
        return False

    def _secret_ok(self) -> bool:
        if secrets.compare_digest(self.headers.get("X-PCBSense") or "", self.app.secret):
            return True
        self._error(HTTPStatus.FORBIDDEN, "This page is out of date. Start PCBSense again.")
        return False

    def _json(self, status: HTTPStatus, data: object) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _error(self, status: HTTPStatus, message: str) -> None:
        self._json(status, {"error": message})

    def _send(self, status: HTTPStatus, body: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", POLICY)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        """Keep the terminal quiet."""


def make_server(config: Config, board: Path | None = None, port: int = 0) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"app": App(config, board)})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.daemon_threads = True
    return server


def serve(config: Config, board: Path | None, port: int, show: bool) -> None:
    server = make_server(config, board, port)
    address = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"PCBSense is open at {address}")
    if board:
        what = "Save it in KiCad" if board.suffix == ".kicad_pcb" else "Export it again"
        print(f"Showing {board.resolve().name}. {what} and the page checks it again.")
    print("Only this computer can see it. Press Ctrl+C here to stop.", flush=True)
    if show:
        webbrowser.open(address)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")
    finally:
        server.server_close()
