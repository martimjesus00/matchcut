"""Files uploaded from the app's "Add a match" menu: a staging folder per upload, and what is in it.

Accepted: Wyscout files (a zip, or events.json with match.json and the other files of a download),
an event table (JSON or CSV export of a Wyscout-style store, see matchcut.io.table), and a video.
Staging folders live in data/uploads/<token>/ (git-ignored) until the match is added.
"""

from __future__ import annotations

import json
import re
import secrets
import shutil
import zipfile
from pathlib import Path
from typing import Dict, List, Optional

from matchcut import config

UPLOAD_DIR = config.DATA_DIR / "uploads"
EVENT_SUFFIXES = (".zip", ".json", ".csv")
TOKEN_RE = re.compile(r"^[0-9a-f]{16}$")


def video_suffixes() -> tuple:
    return tuple(s.lower() for s in config.get("app", "video_suffixes"))


def new_token() -> str:
    return secrets.token_hex(8)


def staging(token: str) -> Path:
    if not TOKEN_RE.match(token or ""):
        raise ValueError("bad upload token")
    return UPLOAD_DIR / token


def safe_name(name: str) -> str:
    """A plain file name: no folders, only letters, digits, spaces and . _ - ( )."""
    base = Path(str(name or "")).name
    clean = re.sub(r"[^\w .()\-]", "_", base).strip(" .")
    if not clean:
        raise ValueError("bad file name")
    return clean


def kind_of(name: str) -> str:
    s = Path(name).suffix.lower()
    if s in video_suffixes():
        return "video"
    if s in EVENT_SUFFIXES:
        return "events"
    raise ValueError(f"{name}: not a match file (zip, json, csv) or a video ({', '.join(video_suffixes())})")


def save(token: str, name: str, stream, length: int, chunk: int = 1 << 20) -> Path:
    """Write `length` bytes from `stream` to the upload's folder (an events file must stay small)."""
    name = safe_name(name)
    kind = kind_of(name)
    limit = float(config.get("app", "max_events_upload_mb")) * 1024 * 1024
    if kind == "events" and length > limit:
        raise ValueError(f"{name}: larger than {config.get('app', 'max_events_upload_mb')} MB")
    folder = staging(token)
    folder.mkdir(parents=True, exist_ok=True)
    if kind == "video":
        for old in folder.iterdir():  # one video per upload
            if old.suffix.lower() in video_suffixes():
                old.unlink()
    dst = folder / name
    tmp = dst.with_name(dst.name + ".part")
    left = length
    with open(tmp, "wb") as fh:
        while left > 0:
            data = stream.read(min(chunk, left))
            if not data:
                break
            fh.write(data)
            left -= len(data)
    if left:
        tmp.unlink(missing_ok=True)
        raise ValueError(f"{name}: upload interrupted")
    tmp.replace(dst)
    return dst


def _wyscout_events(data) -> Optional[list]:
    events = data.get("events") if isinstance(data, dict) else data
    if isinstance(events, list) and events and isinstance(events[0], dict) and isinstance(events[0].get("type"), dict):
        return events
    return None


def _from_wyscout(events: list, match: Optional[dict]) -> Dict:
    teams = {}
    for e in events:
        t = e.get("team") or {}
        if t.get("id") is not None and int(t["id"]) not in teams:
            teams[int(t["id"])] = t.get("name") or str(t["id"])
    mid = (match or {}).get("wyId") or events[0].get("matchId")
    names = list(teams.values())
    return {
        "format": "wyscout_files",
        "match_id": int(mid) if mid is not None else None,
        "label": (match or {}).get("label") or (" - ".join(names[:2]) if len(names) >= 2 else None),
        "teams": teams,
        "events": len(events),
        "periods": sorted({str(e.get("matchPeriod")) for e in events if e.get("matchPeriod")}),
    }


def detect(token: str) -> Dict:
    """What the upload holds: the match (format, id, name, teams, events) and the video, if any."""
    folder = staging(token)
    files = (
        sorted(p for p in folder.iterdir() if p.is_file() and not p.name.endswith(".part")) if folder.exists() else []
    )
    out: Dict = {"token": token, "files": [p.name for p in files], "format": None, "problems": []}
    videos = [p for p in files if p.suffix.lower() in video_suffixes()]
    out["video"] = {"name": videos[0].name, "size_bytes": videos[0].stat().st_size} if videos else None
    found: List[Dict] = []
    for z in (p for p in files if p.suffix.lower() == ".zip"):
        try:
            with zipfile.ZipFile(z) as zf:
                names = zf.namelist()
                ev_name = next((n for n in sorted(names) if n.endswith("events.json")), None)
                if ev_name is None:
                    out["problems"].append(f"{z.name}: no events.json inside")
                    continue
                folder_of = ev_name[: -len("events.json")]
                match = json.loads(zf.read(folder_of + "match.json")) if folder_of + "match.json" in names else None
                events = _wyscout_events(json.loads(zf.read(ev_name)))
            if events:
                found.append({**_from_wyscout(events, match), "source_file": z.name})
        except (zipfile.BadZipFile, ValueError, KeyError) as exc:
            out["problems"].append(f"{z.name}: {exc}")
    jsons = {p.name: p for p in files if p.suffix.lower() == ".json"}
    if "events.json" in jsons:
        try:
            events = _wyscout_events(json.loads(jsons["events.json"].read_text(encoding="utf-8")))
            match = json.loads(jsons["match.json"].read_text(encoding="utf-8")) if "match.json" in jsons else None
            if events:
                found.append({**_from_wyscout(events, match), "source_file": "events.json"})
        except ValueError as exc:
            out["problems"].append(f"events.json: {exc}")
    if not found:
        from matchcut.io.table import TableError, describe, read_table

        for p in (p for p in files if p.suffix.lower() in (".json", ".csv") and p.name != "match.json"):
            try:
                info = describe(read_table(p))
            except (TableError, ValueError) as exc:
                out["problems"].append(str(exc))
                continue
            names = list(info["teams"].values())
            if len(info["match_ids"]) != 1:
                out["problems"].append(f"{p.name}: the table holds {len(info['match_ids'])} matches; export one")
                continue
            found.append(
                {
                    "format": "event_table",
                    "match_id": info["match_ids"][0],
                    "label": " - ".join(names[:2]) if len(names) >= 2 else None,
                    "teams": info["teams"],
                    "events": info["events"],
                    "periods": info["periods"],
                    "source_file": p.name,
                }
            )
    if len(found) > 1:
        out["problems"].append("more than one match in this upload: add one match at a time")
    if found:
        out.update(found[0])
    return out


def discard(token: str) -> None:
    folder = staging(token)
    if folder.exists():
        shutil.rmtree(folder)


def candidate_videos() -> List[Dict]:
    """Videos in app.video_folders (two folder levels deep), newest first, to pick one in place."""
    out, seen = [], set()
    suffixes = video_suffixes()
    for folder in config.get("app", "video_folders"):
        root = Path(folder).expanduser()
        if not root.is_dir():
            continue
        for pattern in ("*", "*/*", "*/*/*"):
            try:
                for p in root.glob(pattern):
                    if p.suffix.lower() in suffixes and p.is_file() and p.resolve() not in seen:
                        seen.add(p.resolve())
                        st = p.stat()
                        out.append(
                            {
                                "path": str(p.resolve()),
                                "name": p.name,
                                "folder": str(p.parent).replace(str(Path.home()), "~", 1),
                                "size_bytes": st.st_size,
                                "modified": st.st_mtime,
                            }
                        )
            except OSError:
                continue
    out.sort(key=lambda v: -v["modified"])
    return out[: int(config.get("app", "max_listed_videos"))]


def allowed_video(path: str) -> Path:
    """A video picked in the app must be one of the candidates (nothing else on this computer is read)."""
    p = Path(path).expanduser().resolve()
    if str(p) not in {v["path"] for v in candidate_videos()}:
        raise ValueError("pick the video from the list")
    return p
