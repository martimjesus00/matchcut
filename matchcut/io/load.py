"""One entry point to load a match: Wyscout files (through the match's manifest or a folder) or a
ClickHouse event store, with its video and the video offset.

File locations and the video offset come from the match manifest (`data/manifests/<match_id>.json`,
see matchcut/io/manifest.py), written by `matchcut add`. Without a manifest, a folder or zip of
Wyscout files can be given directly (no video is attached then, unless one is passed).
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from matchcut.io.manifest import find_manifest, resolve
from matchcut.model.match import MatchData
from matchcut.model.phases import annotate_events
from matchcut.model.set_pieces import resolve_mode


def find_events_path(match_id: int) -> Path:
    m = find_manifest(match_id)
    if m is None:
        raise FileNotFoundError(
            f"no manifest for match {match_id}: add it first (matchcut add {match_id} --events ...)"
        )
    return resolve(m["events"]["path"])


def find_video_file(match_id: int) -> Optional[Path]:
    """Match video from the manifest only (file names are never guessed)."""
    m = find_manifest(match_id)
    v = (m or {}).get("video") or {}
    p = resolve(v["path"]) if v.get("path") else None
    return p if p is not None and p.exists() else None


def load_match(
    match_id: Optional[int] = None,
    source: str = "files",
    path: Optional[str] = None,
    video_path: Optional[str] = None,
    video_offset_s: Optional[float] = None,
    set_piece_rules: Optional[str] = None,
) -> MatchData:
    """Load the events of one match, attach its video and annotate the phases.

    source="files": the events the manifest points to (Wyscout files or an event table, see
    matchcut.io.table), or `path`: a folder or zip of Wyscout files.
    source="clickhouse": events from a ClickHouse event store (credentials, database and tables in .env).
    `video_offset_s` overrides the manifest offset with a fixed one (seconds; file time = video_s -
    offset, no drift). Otherwise the manifest's `offset_s` and `offset_rate` apply (MatchData.file_time).
    `set_piece_rules`: 'auto' (default: private rules when installed), 'provisional' or 'confidential'
    (see matchcut.model.set_pieces).
    """
    manifest = find_manifest(match_id) if match_id is not None and not path else None
    if source == "files" and manifest is not None and manifest["events"].get("source") == "event_table":
        from matchcut.io.table import load_table_match

        md = load_table_match(resolve(manifest["events"]["path"]), match_id, manifest["events"].get("label"))
    elif source == "files":
        from matchcut.io.wyscout_files import load_match as load_files

        md = load_files(path or find_events_path(match_id))
    elif source == "clickhouse":
        from matchcut.io.clickhouse import ClickHouseSource

        md = ClickHouseSource().load_match(int(match_id))
    else:
        raise ValueError(f"Unknown source {source}")

    manifest = find_manifest(md.match_id)
    if manifest is not None and manifest["events"].get("label"):
        md.label = str(manifest["events"]["label"])
    if manifest is None:
        md.notes.append("No manifest: no video attached unless one is given (matchcut add).")
    vp = Path(video_path) if video_path else find_video_file(md.match_id)
    video_meta = (manifest or {}).get("video") or {}
    if vp is not None and vp.exists():
        md.video_path = str(vp)
    # the offset belongs to the match's video, so it applies even where the file is not present
    if video_offset_s is not None:
        md.video_offset_s = float(video_offset_s)
    elif md.video_path or video_meta:
        md.video_offset_s = float(video_meta.get("offset_s", 0.0))
        md.video_offset_rate = float(video_meta.get("offset_rate", 0.0))
        if video_meta.get("offset_status", "unverified") == "unverified":
            md.notes.append("Video offset unverified: part timings may be shifted (matchcut offset).")
    md.set_piece_rules = resolve_mode(set_piece_rules)
    annotate_events(md)
    return md
