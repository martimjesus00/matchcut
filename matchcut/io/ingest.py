"""Add a match: copy its events into data/raw/<id>/ and write its manifest (write-once).

* Wyscout files: the newest vN folder holding events.json (or the folder itself) is copied to
  data/raw/<id>/<vN or v0>; a zip is also kept as data/raw/<id>/source/<zip name>.
* An event table (matchcut.io.table): stored as data/raw/<id>/table/events_table.json.
* Video: left where it is (the manifest records its absolute path, size and block checksum), or
  copied to data/video/<id>/ with `copy_video`.
* Sources are only read. Destinations must not exist. Copies are made read-only.
* The manifest gets the checksums and the periods; the video offset starts at 0 s, "unverified",
  until stills confirm it (`record_offset`).
"""

from __future__ import annotations

import json
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path
from typing import List, Optional

from matchcut import config
from matchcut.io.manifest import (
    OFFSET_STATUSES,
    SCHEMA_VERSION,
    block_digest,
    load_manifest,
    manifest_path,
    sha256_file,
    validate_manifest,
)
from matchcut.io.wyscout_files import find_data_dir

VIDEO_DIR = config.DATA_DIR / "video"


def _rel(p: Path) -> str:
    """Path relative to the project root when inside it, absolute otherwise."""
    p = p.resolve()
    try:
        return p.relative_to(config.ROOT.resolve()).as_posix()
    except ValueError:
        return p.as_posix()


def _copy_new(src: Path, dst: Path) -> Path:
    if dst.exists():
        raise FileExistsError(f"refusing to overwrite {dst}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    dst.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    return dst


def _periods(events_dir: Path) -> dict:
    """[start, end) of each period on the video clock, from the events' video times."""
    events = json.loads((events_dir / "events.json").read_text(encoding="utf-8"))
    events = events.get("events", events) if isinstance(events, dict) else events
    spans = {}
    for e in events:
        p, v = e.get("matchPeriod"), e.get("videoTimestamp")
        if p and v is not None:
            lo, hi = spans.get(p, (float(v), float(v)))
            spans[p] = (min(lo, float(v)), max(hi, float(v)))
    return {p: [round(lo, 3), round(hi + 1.0, 3)] for p, (lo, hi) in spans.items()}


def add_match(match_id: int, events: Path, video: Optional[Path] = None, copy_video: bool = False) -> dict:
    """Copy the match's events, record its video and write its manifest; returns the manifest."""
    mid = int(match_id)
    mpath = manifest_path(mid)
    if mpath.exists():
        raise FileExistsError(f"manifest already exists: {_rel(mpath)} (edit it deliberately instead)")
    raw = config.RAW_DIR / str(mid)
    src = Path(events).expanduser()
    with tempfile.TemporaryDirectory() as tmp:
        if src.suffix.lower() == ".zip":
            with zipfile.ZipFile(src) as zf:
                zf.extractall(tmp)
            data_dir = find_data_dir(Path(tmp))
        else:
            data_dir = find_data_dir(src)
        version = data_dir.name if data_dir.name.startswith("v") else "v0"
        files = {}
        for f in sorted(data_dir.glob("*.json")):
            dst = _copy_new(f, raw / version / f.name)
            files[f.name] = {"size_bytes": dst.stat().st_size, "sha256": sha256_file(dst)}
    ev = {"source": "wyscout_files", "api_version": version, "path": _rel(raw / version), "files": files}
    if src.suffix.lower() == ".zip":
        z = _copy_new(src, raw / "source" / src.name)
        ev["archive"] = {"path": _rel(z), "size_bytes": z.stat().st_size, "sha256": sha256_file(z)}
    events_dir = config.ROOT / ev["path"] if not Path(ev["path"]).is_absolute() else Path(ev["path"])
    return _write_manifest(mid, ev, _video_entry(mid, video, copy_video), _periods(events_dir))


def _video_entry(mid: int, video: Optional[Path], copy_video: bool) -> Optional[dict]:
    """The manifest's video: left where it is (absolute path) or copied into data/video/<id>/."""
    if not video:
        return None
    v = Path(video).expanduser().resolve()
    if not v.exists():
        raise FileNotFoundError(v)
    if copy_video and not v.is_relative_to(VIDEO_DIR.resolve()):
        v = _copy_new(v, VIDEO_DIR / str(mid) / f"{mid}_broadcast{v.suffix.lower()}")
    return {
        "source": "match video",
        "path": _rel(v),
        "original_name": Path(video).name,
        "size_bytes": v.stat().st_size,
        "block_sha256": block_digest(v, 128),
        "block_mb": 128,
        "offset_s": 0.0,
        "offset_status": "unverified",
        "offset_evidence": [],
    }


def _write_manifest(mid: int, ev: dict, vid: Optional[dict], periods: dict) -> dict:
    manifest = {"schema_version": SCHEMA_VERSION, "match_id": mid, "events": ev, "video": vid, "periods": periods}
    validate_manifest(manifest)
    mpath = manifest_path(mid)
    mpath.parent.mkdir(parents=True, exist_ok=True)
    mpath.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest


def add_table(
    match_id: int, table, label: Optional[str] = None, video: Optional[Path] = None, copy_video: bool = False
) -> dict:
    """Store an event table (a DataFrame from matchcut.io.table.read_table) as a match."""
    from matchcut.io.table import TABLE_FILE, describe, periods_of, write_table

    mid = int(match_id)
    if manifest_path(mid).exists():
        raise FileExistsError(f"manifest already exists: {_rel(manifest_path(mid))} (edit it deliberately instead)")
    info = describe(table)
    if info["match_ids"] and info["match_ids"] != [mid]:
        raise ValueError(f"the table holds match(es) {info['match_ids']}, not {mid}: export one match")
    folder = config.RAW_DIR / str(mid) / "table"
    if (folder / TABLE_FILE).exists():
        raise FileExistsError(f"refusing to overwrite {folder / TABLE_FILE}")
    dst = write_table(table, folder / TABLE_FILE)
    dst.chmod(stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    names = list(info["teams"].values())
    ev = {
        "source": "event_table",
        "path": _rel(folder),
        "files": {TABLE_FILE: {"size_bytes": dst.stat().st_size, "sha256": sha256_file(dst)}},
        "label": label or (" - ".join(names[:2]) if len(names) >= 2 else f"Match {mid}"),
    }
    return _write_manifest(mid, ev, _video_entry(mid, video, copy_video), periods_of(table))


def record_offset(
    match_id: int,
    offset_s: float,
    status: str,
    rate: float = 0.0,
    tolerance_s: Optional[float] = None,
    evidence: Optional[List[dict]] = None,
    note: str = "",
) -> dict:
    """Record the video offset checked on stills (a deliberate manifest edit)."""
    if status not in OFFSET_STATUSES:
        raise ValueError(f"status must be one of {OFFSET_STATUSES}")
    m = load_manifest(match_id)
    video = m.get("video") or {}
    if not video:
        raise ValueError("the manifest has no video: add the match with --video")
    video.update({"offset_s": float(offset_s), "offset_rate": float(rate), "offset_status": status})
    if tolerance_s is not None:
        video["offset_tolerance_s"] = float(tolerance_s)
    if evidence is not None:
        video["offset_evidence"] = evidence
    if note:
        video["offset_note"] = note
    m["video"] = video
    validate_manifest(m)
    manifest_path(match_id).write_text(json.dumps(m, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return m


def set_label(match_id: int, label: str) -> dict:
    """Name the match (shown in the app and on its page) instead of the name in its files."""
    m = load_manifest(match_id)
    m["events"]["label"] = str(label).strip()
    validate_manifest(m)
    manifest_path(match_id).write_text(json.dumps(m, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return m
