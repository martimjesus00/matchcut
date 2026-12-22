"""The analyst's extensions of parts: an append-only CSV per match (the latest row of a part wins).

A part cut too soon (a corner, say) can start earlier or end later on the page; the extension is
kept with the part's own window, so that the cut can be tuned later, and applied to the timeline.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict

import pandas as pd

from matchcut import config

EXTENSION_COLUMNS = ["clip_id", "match_id", "before_s", "after_s", "start_video_s", "end_video_s", "extended_at"]


def extensions_path(match_id: int) -> Path:
    """Where the analyst's extensions are kept (git-ignored), one file per match."""
    return config.DATA_DIR / "labels" / f"{match_id}_extensions.csv"


def save_extension(
    path: Path, clip_id: str, match_id, before_s: float, after_s: float, start_video_s, end_video_s
) -> Dict:
    """Append how much earlier a part should start and how much later it should end (s; the latest
    row of a part wins)."""
    limit = config.get("page", "max_extend_s")
    before_s, after_s = float(before_s), float(after_s)
    if not (0 <= before_s <= limit and 0 <= after_s <= limit):
        raise ValueError(f"an extension must be between 0 and {limit:g} s")
    row = {
        "clip_id": clip_id,
        "match_id": match_id,
        "before_s": before_s,
        "after_s": after_s,
        "start_video_s": start_video_s,
        "end_video_s": end_video_s,
        "extended_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=EXTENSION_COLUMNS)
        if new:
            w.writeheader()
        w.writerow(row)
    return row


def load_extensions(path: Path) -> Dict[str, list]:
    """part id -> [before_s, after_s] (the latest row of each part); empty without a file."""
    path = Path(path)
    if not path.exists():
        return {}
    df = pd.read_csv(path, dtype={"clip_id": str}).drop_duplicates("clip_id", keep="last")
    return {c: [float(b), float(a)] for c, b, a in zip(df["clip_id"], df["before_s"], df["after_s"])}
