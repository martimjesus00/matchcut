"""Local page to browse the match's parts with the video, on this computer only (127.0.0.1).

`matchcut cut <match_id>` starts a small web server and opens the page in the browser. The parts
play straight from the match video on disk (HTTP range requests: nothing is cut or copied), and the
extend buttons append to data/labels/<match>_extensions.csv.
"""

from __future__ import annotations

import json
import re
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, Optional

import pandas as pd

from matchcut import config
from matchcut.page import extensions as X

PARTS_PAGE = Path(__file__).with_name("parts.html")
DEFAULT_PORT = 8765
MAX_BODY = 10_000
CHUNK = 1 << 20
CLIENT_HEADER = "X-Matchcut"  # a custom header: other web pages cannot post to this server


def _extension_payload(path: Optional[Path], ids) -> Dict:
    """The analyst's extensions of the listed parts, and the step and limit of the extend buttons."""
    ext = X.load_extensions(path) if path else {}
    keep = set(ids)
    return {
        "extensions": {k: v for k, v in ext.items() if k in keep},
        "extend_step_s": config.get("page", "extend_step_s"),
        "max_extend_s": config.get("page", "max_extend_s"),
    }


class PartsApp:
    """The match cut into the moments of the game (matchcut.cut), to browse with the video."""

    page = PARTS_PAGE

    def __init__(
        self,
        parts: pd.DataFrame,
        video: Optional[Path],
        title: str,
        rules: str = "",
        extensions_file: Optional[Path] = None,
        match_id=None,
    ):
        self.parts = parts.reset_index(drop=True)
        self.by_id = self.parts.set_index("part_id", drop=False)
        self.video = Path(video) if video else None
        self.title = title
        self.rules = rules
        self.match_id = match_id
        self.extensions_file = Path(extensions_file) if extensions_file else None
        self.lock = threading.Lock()

    def payload(self) -> Dict:
        from matchcut.cut import summary

        p = self.parts.copy()
        p.insert(0, "clip_id", p["part_id"])
        return {
            "title": self.title,
            "rules": self.rules,
            "video": self.video is not None and self.video.exists(),
            "pre_s": 0.0,
            "post_s": 0.0,
            "clips": json.loads(p.to_json(orient="records")),
            "summary": summary(self.parts),
            **_extension_payload(self.extensions_file, self.by_id.index),
        }

    def extend(self, clip_id: str, before_s: float, after_s: float) -> Dict:
        if clip_id not in self.by_id.index or self.extensions_file is None:
            raise ValueError("unknown part")
        part = self.by_id.loc[clip_id]
        with self.lock:
            row = X.save_extension(
                self.extensions_file,
                clip_id,
                self.match_id,
                before_s,
                after_s,
                part["start_video_s"],
                part["end_video_s"],
            )
        return {"ok": True, "before_s": row["before_s"], "after_s": row["after_s"]}


def _handler(app):
    class Handler(BaseHTTPRequestHandler):
        server_version = "matchcut"
        protocol_version = "HTTP/1.1"  # keep-alive and byte ranges as browsers expect for video

        def log_message(self, *args):  # quiet console
            pass

        def _common_headers(self) -> None:
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")

        def _send(self, status: int, body: bytes, ctype: str, head: bool = False) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self._common_headers()
            self.end_headers()
            if not head:
                self.wfile.write(body)

        def _json(self, status: int, obj) -> None:
            self._send(status, json.dumps(obj).encode("utf-8"), "application/json")

        def _local(self) -> bool:
            """Only pages of this server may talk to it (defence against DNS rebinding)."""
            port = self.server.server_address[1]
            if self.headers.get("Host") in {f"127.0.0.1:{port}", f"localhost:{port}"}:
                return True
            self.close_connection = True
            self._json(403, {"error": "forbidden host"})
            return False

        def _get(self, head: bool) -> None:
            if not self._local():
                return
            path = self.path.split("?", 1)[0]
            if path == "/":
                self._send(200, app.page.read_bytes(), "text/html; charset=utf-8", head)
            elif path == "/api/clips":
                self._send(200, json.dumps(app.payload()).encode("utf-8"), "application/json", head)
            elif path == "/video":
                self._video(head)
            else:
                self._send(404, b'{"error": "not found"}', "application/json", head)

        def do_GET(self):  # noqa: N802 (http.server naming)
            self._get(head=False)

        def do_HEAD(self):  # noqa: N802
            self._get(head=True)

        def do_POST(self):  # noqa: N802
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 < length <= MAX_BODY:
                self.close_connection = True  # the body is not read: do not reuse the connection
                return self._json(413 if length > MAX_BODY else 400, {"error": "bad request"})
            raw = self.rfile.read(length)  # always read, so the connection stays usable
            if not self._local():
                return
            if self.path != "/api/extend" or self.headers.get(CLIENT_HEADER) != "1":
                return self._json(403, {"error": "forbidden"})
            try:
                body = json.loads(raw)
                self._json(200, app.extend(str(body["clip_id"]), float(body["before_s"]), float(body["after_s"])))
            except (ValueError, KeyError, TypeError) as e:
                self._json(400, {"error": str(e)})

        @staticmethod
        def _range(header: Optional[str], size: int):
            """(start, end) of a single byte range, None to send the whole file (no, malformed or
            multiple ranges are ignored, as HTTP allows), or 'unsatisfiable'."""
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", (header or "").strip())
            if not m or not (m.group(1) or m.group(2)):
                return None
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
                if m.group(2) and int(m.group(2)) < start:
                    return None
                return "unsatisfiable" if start >= size else (start, end)
            n = int(m.group(2))
            return "unsatisfiable" if n == 0 else (max(0, size - n), size - 1)

        def _video(self, head: bool = False) -> None:
            if app.video is None or not app.video.exists():
                return self._send(404, b'{"error": "no video for this match"}', "application/json", head)
            size = app.video.stat().st_size
            rng = self._range(self.headers.get("Range"), size)
            if rng == "unsatisfiable":
                return self._range_error(size)
            start, end, status = (0, size - 1, 200) if rng is None else (rng[0], rng[1], 206)
            self.send_response(status)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self._common_headers()
            self.end_headers()
            if head:
                return
            try:
                with app.video.open("rb") as f:
                    f.seek(start)
                    left = end - start + 1
                    while left > 0:
                        chunk = f.read(min(CHUNK, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass  # the browser stopped reading (seek or pause)

        def _range_error(self, size: int) -> None:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self._common_headers()
            self.end_headers()

    return Handler


def make_server(app: PartsApp, port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    """A server for `app` on this computer only (port 0 picks a free port)."""
    server = ThreadingHTTPServer(("127.0.0.1", port), _handler(app))
    server.daemon_threads = True
    return server


def serve(md, port: int = DEFAULT_PORT, open_browser: bool = True, video: Optional[Path] = None) -> None:
    """Cut `md` into the moments of the game and serve the page to browse them until Ctrl+C."""
    from matchcut.cut import parts

    video = Path(video) if video else (Path(md.video_path) if md.video_path else None)
    app = PartsApp(
        parts(md),
        video,
        md.label,
        rules=str(md.set_piece_rules),
        extensions_file=X.extensions_path(md.match_id),
        match_id=md.match_id,
    )
    server = make_server(app, port)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"{len(app.parts)} parts · open {url} · stop with Ctrl+C")
    if not app.payload()["video"]:
        print("No video file for this match: the parts are listed without playback.")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
