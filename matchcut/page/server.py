"""matchcut's local app: the matches on this computer, a menu to add one, and each match cut into the
moments of the game with its video.

`matchcut app` serves it on 127.0.0.1 only and opens the browser. Adding a match uploads its events
file (Wyscout zip or files, or an event table) and either picks its video on this computer (used where
it is, not copied) or uploads it (moved into data/video/<id>/). The match is added and cut in the
background; its page then lists every part, plays them from the video (HTTP range requests: nothing
is re-encoded), lets the analyst widen a part, check the video offset on the kick-offs, and download
the Sportscode timeline. Requests must come from the app's own pages: the Host header is checked
and every POST carries a header other web pages cannot send.
"""

from __future__ import annotations

import json
import re
import threading
import traceback
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, Optional
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree as ET

from matchcut import config
from matchcut.page import extensions as X
from matchcut.page import uploads as U

HERE = Path(__file__).parent
HOME_PAGE = HERE / "home.html"
MATCH_PAGE = HERE / "match.html"
DEFAULT_PORT = 8765
MAX_BODY = 10_000
CHUNK = 1 << 20
CLIENT_HEADER = "X-Matchcut"  # a custom header: other web pages cannot post to this server
MATCH_RE = re.compile(r"^/(?:match|video)/(\d+)$|^/api/matches/(\d+)(?:/(extend|offset|timeline\.xml))?$")


class App:
    """State of the app: the cut matches in memory and the background jobs."""

    def __init__(self):
        self.lock = threading.Lock()
        self.cut: Dict[int, tuple] = {}  # match_id -> (MatchData, parts)
        self.jobs: Dict[str, dict] = {}

    # ---------------------------------------------------------------- matches
    def matches(self):
        from matchcut.io.manifest import MANIFEST_DIR, resolve

        out = []
        for p in sorted(MANIFEST_DIR.glob("*.json")):
            try:
                m = json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                continue
            ev, v = m.get("events") or {}, m.get("video") or {}
            label = ev.get("label")
            if not label:
                mj = resolve(ev.get("path", "")) / "match.json"
                try:
                    label = json.loads(mj.read_text(encoding="utf-8")).get("label") if mj.exists() else None
                except ValueError:
                    label = None
            out.append(
                {
                    "match_id": m.get("match_id"),
                    "label": label or f"Match {m.get('match_id')}",
                    "source": ev.get("source"),
                    "video": bool(v.get("path")) and resolve(v["path"]).exists(),
                    "offset_s": v.get("offset_s"),
                    "offset_status": v.get("offset_status", "no video"),
                }
            )
        return sorted(out, key=lambda r: str(r["label"]))

    def get(self, match_id: int):
        """The match and its parts (cut on first use)."""
        with self.lock:
            if match_id in self.cut:
                return self.cut[match_id]
        from matchcut.cut import parts
        from matchcut.io.load import load_match

        md = load_match(match_id)
        p = parts(md)
        with self.lock:
            self.cut[match_id] = (md, p)
        return md, p

    def payload(self, match_id: int) -> Dict:
        from matchcut.cut import summary
        from matchcut.io.manifest import find_manifest

        md, p = self.get(match_id)
        q = p.copy()
        q.insert(0, "clip_id", q["part_id"])
        video = (find_manifest(match_id) or {}).get("video") or {}
        ev = md.events.dropna(subset=["video_s"])
        kickoffs = [
            {"period": str(per), "video_s": float(g["video_s"].min())}
            for per, g in ev.groupby("period", sort=False)
            if per in ("1H", "2H", "1E", "2E")
        ]
        ext = X.load_extensions(X.extensions_path(match_id))
        keep = set(q["part_id"])
        return {
            "match_id": match_id,
            "title": md.label,
            "rules": str(md.set_piece_rules),
            "video": bool(md.video_path) and Path(md.video_path).exists(),
            "offset": {
                "offset_s": float(md.video_offset_s),
                "offset_rate": float(md.video_offset_rate),
                "status": video.get("offset_status", "no video"),
                "tolerance_s": video.get("offset_tolerance_s"),
            },
            "kickoffs": sorted(kickoffs, key=lambda k: k["video_s"]),
            "clips": json.loads(q.to_json(orient="records")),
            "summary": summary(p),
            "extensions": {k: v for k, v in ext.items() if k in keep},
            "extend_step_s": config.get("page", "extend_step_s"),
            "max_extend_s": config.get("page", "max_extend_s"),
            "notes": md.notes,
        }

    def extend(self, match_id: int, clip_id: str, before_s: float, after_s: float) -> Dict:
        _, p = self.get(match_id)
        part = p.set_index("part_id", drop=False)
        if clip_id not in part.index:
            raise ValueError("unknown part")
        with self.lock:
            row = X.save_extension(
                X.extensions_path(match_id),
                clip_id,
                match_id,
                before_s,
                after_s,
                part.loc[clip_id, "start_video_s"],
                part.loc[clip_id, "end_video_s"],
            )
        return {"ok": True, "before_s": row["before_s"], "after_s": row["after_s"]}

    def set_offset(self, match_id: int, offset_s: float, status: str) -> Dict:
        from matchcut.io.ingest import record_offset

        if status not in ("unverified", "verified_visual"):
            raise ValueError("status must be unverified or verified_visual")
        md, p = self.get(match_id)
        rate = float(md.video_offset_rate)
        record_offset(
            match_id, round(float(offset_s), 3), status, rate=rate, note="checked on the kick-offs in the app"
        )
        with self.lock:
            md.video_offset_s = round(float(offset_s), 3)
            p["start_file_s"] = md.file_time(p["start_video_s"].to_numpy()).round(3)
            p["end_file_s"] = md.file_time(p["end_video_s"].to_numpy()).round(3)
        return {"ok": True, "offset_s": md.video_offset_s, "status": status}

    def timeline(self, match_id: int) -> bytes:
        from matchcut.cut import instances
        from matchcut.io.manifest import find_manifest
        from matchcut.sportscode import to_xml

        _, p = self.get(match_id)
        video = (find_manifest(match_id) or {}).get("video") or {}
        inst = instances(p, video.get("duration_s"), X.load_extensions(X.extensions_path(match_id)))
        tree = to_xml(inst)
        ET.indent(tree, space="  ")
        return b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(tree.getroot(), encoding="utf-8")

    def video_path(self, match_id: int) -> Optional[Path]:
        from matchcut.io.load import find_video_file

        return find_video_file(match_id)

    # ---------------------------------------------------------------- adding a match
    def add(self, body: Dict) -> Dict:
        token = str(body.get("token", ""))
        info = U.detect(token)
        if not info.get("format") or info.get("match_id") is None:
            raise ValueError("; ".join(info["problems"]) or "no match in the uploaded files")
        from matchcut.io.manifest import manifest_path

        if manifest_path(info["match_id"]).exists():
            raise ValueError(f"match {info['match_id']} is already added")
        video = None
        if body.get("video_path"):
            video = U.allowed_video(str(body["video_path"]))
        job = uuid.uuid4().hex[:12]
        with self.lock:
            self.jobs[job] = {"state": "running", "step": "Starting", "match_id": info["match_id"], "error": None}
        label = str(body.get("label") or "").strip() or None
        threading.Thread(target=self._add, args=(job, token, info, video, label), daemon=True).start()
        return {"job": job, "match_id": info["match_id"]}

    def _step(self, job: str, text: str) -> None:
        with self.lock:
            self.jobs[job]["step"] = text

    def _add(self, job: str, token: str, info: Dict, video: Optional[Path], label: Optional[str]) -> None:
        from matchcut.io import ingest
        from matchcut.io.table import read_table

        mid = int(info["match_id"])
        folder = U.staging(token)
        try:
            if info.get("video") and video is None:  # the uploaded video moves into data/video/<id>/
                src = folder / info["video"]["name"]
                dst = ingest.VIDEO_DIR / str(mid) / f"{mid}_broadcast{src.suffix.lower()}"
                if dst.exists():
                    raise FileExistsError(f"{dst} already exists")
                dst.parent.mkdir(parents=True, exist_ok=True)
                src.replace(dst)
                video = dst
            self._step(job, "Copying the events and checking the video" if video else "Copying the events")
            if info["format"] == "event_table":
                ingest.add_table(mid, read_table(folder / info["source_file"]), label=label, video=video)
            else:
                src = folder / info["source_file"]
                ingest.add_match(mid, src if src.suffix.lower() == ".zip" else folder, video)
                if label:
                    ingest.set_label(mid, label)
            self._step(job, "Cutting the match into its moments")
            self.get(mid)
            U.discard(token)
            with self.lock:
                self.jobs[job].update(state="done", step="Done")
        except Exception as exc:  # reported on the page
            traceback.print_exc()
            with self.lock:
                self.jobs[job].update(state="error", error=str(exc))

    def job(self, job: str) -> Dict:
        with self.lock:
            if job not in self.jobs:
                raise KeyError("unknown job")
            return dict(self.jobs[job])


def _handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "matchcut"
        protocol_version = "HTTP/1.1"  # keep-alive and byte ranges as browsers expect for video

        def log_message(self, *args):  # quiet console
            pass

        def _common_headers(self) -> None:
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")

        def _send(self, status: int, body: bytes, ctype: str, head: bool = False, extra: Optional[dict] = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self._common_headers()
            self.end_headers()
            if not head:
                self.wfile.write(body)

        def _json(self, status: int, obj, head: bool = False) -> None:
            self._send(status, json.dumps(obj).encode("utf-8"), "application/json", head)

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
            url = urlsplit(self.path)
            path, query = url.path, parse_qs(url.query)
            try:
                if path == "/":
                    return self._send(200, HOME_PAGE.read_bytes(), "text/html; charset=utf-8", head)
                if path == "/api/matches":
                    return self._json(200, app.matches(), head)
                if path == "/api/videos":
                    return self._json(200, U.candidate_videos(), head)
                if path == "/api/jobs":
                    return self._json(200, app.job(query.get("id", [""])[0]), head)
                if path == "/api/uploads":
                    return self._json(200, U.detect(query.get("token", [""])[0]), head)
                m = MATCH_RE.match(path)
                if m and path.startswith("/match/"):
                    return self._send(200, MATCH_PAGE.read_bytes(), "text/html; charset=utf-8", head)
                if m and path.startswith("/video/"):
                    return self._video(app.video_path(int(m.group(1))), head)
                if m and m.group(2) and not m.group(3):
                    return self._json(200, app.payload(int(m.group(2))), head)
                if m and m.group(3) == "timeline.xml":
                    mid = int(m.group(2))
                    disp = {"Content-Disposition": f'attachment; filename="{mid}_parts.xml"'}
                    return self._send(200, app.timeline(mid), "application/xml", head, disp)
            except (KeyError, ValueError, FileNotFoundError) as e:
                return self._json(404, {"error": str(e)}, head)
            self._send(404, b'{"error": "not found"}', "application/json", head)

        def do_GET(self):  # noqa: N802 (http.server naming)
            self._get(head=False)

        def do_HEAD(self):  # noqa: N802
            self._get(head=True)

        def do_POST(self):  # noqa: N802
            url = urlsplit(self.path)
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            upload = url.path == "/api/uploads"
            if length <= 0 or (not upload and length > MAX_BODY):
                self.close_connection = True  # the body is not read: do not reuse the connection
                return self._json(413 if length > MAX_BODY else 400, {"error": "bad request"})
            if not self._local() or self.headers.get(CLIENT_HEADER) != "1":
                self.close_connection = True
                return self._json(403, {"error": "forbidden"})
            try:
                if upload:
                    q = parse_qs(url.query)
                    token = q.get("token", [""])[0] or U.new_token()
                    U.save(token, q.get("name", [""])[0], self.rfile, length, CHUNK)
                    return self._json(200, U.detect(token))
                body = json.loads(self.rfile.read(length))
                m = MATCH_RE.match(url.path)
                if url.path == "/api/matches":
                    return self._json(200, app.add(body))
                if m and m.group(3) == "extend":
                    res = app.extend(
                        int(m.group(2)), str(body["clip_id"]), float(body["before_s"]), float(body["after_s"])
                    )
                    return self._json(200, res)
                if m and m.group(3) == "offset":
                    return self._json(
                        200, app.set_offset(int(m.group(2)), float(body["offset_s"]), str(body["status"]))
                    )
            except (ValueError, KeyError, TypeError, FileExistsError) as e:
                self.close_connection = True
                return self._json(400, {"error": str(e)})
            self._json(404, {"error": "not found"})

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

        def _video(self, video: Optional[Path], head: bool = False) -> None:
            if video is None or not video.exists():
                return self._send(404, b'{"error": "no video for this match"}', "application/json", head)
            size = video.stat().st_size
            rng = self._range(self.headers.get("Range"), size)
            if rng == "unsatisfiable":
                return self._range_error(size)
            start, end, status = (0, size - 1, 200) if rng is None else (rng[0], rng[1], 206)
            self.send_response(status)
            self.send_header("Content-Type", "video/quicktime" if video.suffix.lower() == ".mov" else "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self._common_headers()
            self.end_headers()
            if head:
                return
            try:
                with video.open("rb") as f:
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


def make_server(app: App, port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    """A server for `app` on this computer only (port 0 picks a free port)."""
    server = ThreadingHTTPServer(("127.0.0.1", port), _handler(app))
    server.daemon_threads = True
    return server


def serve(port: int = DEFAULT_PORT, open_browser: bool = True, match_id: Optional[int] = None) -> None:
    """Run the app until Ctrl+C; open its home page, or a match's page."""
    app = App()
    if match_id is not None:
        app.get(int(match_id))  # cut before opening its page
    server = make_server(app, port)
    url = f"http://127.0.0.1:{server.server_address[1]}/" + (f"match/{match_id}" if match_id is not None else "")
    print(f"matchcut app · open {url} · stop with Ctrl+C")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
