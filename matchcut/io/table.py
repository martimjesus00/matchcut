"""Event tables: one row per event with the flat columns of a Wyscout-style event store.

An export from a database client (JSON: a list of rows, or `{"<query>": [rows]}`; or CSV) of one
match's events. It is read through the same mapping as a ClickHouse store (matchcut.io.clickhouse:
column aliases, locations kept in metres, versions), so it gives the same events as the store and
as the match's Wyscout files. Tag columns (secondary types, possession types) may come as lists,
as text joined with "|" or as "['a', 'b']".
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from matchcut.io.clickhouse import latest_versions, match_from_raw, resolve_columns
from matchcut.model.match import MatchData

TAG_TARGETS = ("secondary", "possession_types")  # common-schema columns that hold lists of tags
TABLE_FILE = "events_table.json"


class TableError(ValueError):
    """The file is not an event table this tool can read."""


def parse_tags(v) -> List[str]:
    """A list of tags from a list, "a|b", "['a', 'b']" or nothing."""
    if isinstance(v, (list, tuple, np.ndarray)):
        return [str(t) for t in v]
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return []
    s = str(v).strip()
    if not s:
        return []
    if s.startswith("["):
        try:
            return [str(t) for t in ast.literal_eval(s)]
        except (ValueError, SyntaxError):
            s = s.strip("[]")
    return [t.strip().strip("'\"") for t in s.replace(",", "|").split("|") if t.strip().strip("'\"")]


def rows_of(data) -> Optional[list]:
    """The rows of a parsed JSON export, or None when it is not a table (e.g. Wyscout's events.json)."""
    if isinstance(data, dict) and len(data) == 1 and isinstance(next(iter(data.values())), list):
        data = next(iter(data.values()))
    if not isinstance(data, list) or not data or not all(isinstance(r, dict) for r in data[:50]):
        return None
    cols = resolve_columns(data[0].keys())
    flat = not isinstance(data[0].get(cols.get("type") or "", None), dict)
    return data if flat and cols.get("type") and cols.get("event_id") else None


def read_table(path: Path) -> pd.DataFrame:
    """The event table in `path` (JSON or CSV), tags as lists."""
    path = Path(path)
    if path.suffix.lower() == ".csv":
        df = pd.read_csv(path)
        if not (resolve_columns(df.columns).get("type") and resolve_columns(df.columns).get("event_id")):
            raise TableError(f"{path.name}: no event type and event id columns")
    else:
        rows = rows_of(json.loads(path.read_text(encoding="utf-8")))
        if rows is None:
            raise TableError(f"{path.name}: not a table of events (one row per event, flat columns)")
        df = pd.DataFrame(rows)
    cols = resolve_columns(df.columns)
    for target in TAG_TARGETS:
        src = cols.get(target)
        if src is not None:
            df[src] = df[src].map(parse_tags).astype(object)
    return df


def describe(df: pd.DataFrame) -> Dict:
    """Match id, teams, events and periods of a table, to show before it is added."""
    cols = resolve_columns(df.columns)
    mids = (
        sorted({int(m) for m in pd.to_numeric(df[cols["match_id"]], errors="coerce").dropna()})
        if cols.get("match_id")
        else []
    )
    teams = {}
    if cols.get("team_id"):
        names = df[cols["team_name"]] if cols.get("team_name") else pd.Series([None] * len(df), index=df.index)
        for tid, name in zip(pd.to_numeric(df[cols["team_id"]], errors="coerce"), names):
            if tid == tid and int(tid) not in teams:
                teams[int(tid)] = str(name) if isinstance(name, str) else str(int(tid))
    periods = sorted({str(p) for p in df[cols["period"]].dropna()}) if cols.get("period") else []
    return {"match_ids": mids, "teams": teams, "events": int(len(df)), "periods": periods}


def write_table(df: pd.DataFrame, path: Path) -> Path:
    """Store the table as JSON rows (tags as lists, missing values as null)."""
    rows = json.loads(df.to_json(orient="records", force_ascii=False))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def periods_of(df: pd.DataFrame) -> Dict[str, list]:
    """[start, end) of each period on the video clock, from the events' video times."""
    cols = resolve_columns(df.columns)
    if not (cols.get("period") and cols.get("video_s")):
        return {}
    t = pd.to_numeric(df[cols["video_s"]], errors="coerce")
    out = {}
    for period, v in t.groupby(df[cols["period"]].astype(str)):
        v = v.dropna()
        if len(v):
            out[period] = [round(float(v.min()), 3), round(float(v.max()) + 1.0, 3)]
    return out


def load_table_match(folder: Path, match_id: int, label: Optional[str] = None) -> MatchData:
    """A match from a stored event table (see `write_table`)."""
    raw = read_table(Path(folder) / TABLE_FILE)
    return match_from_raw(latest_versions(raw), int(match_id), {"label": label} if label else None)
