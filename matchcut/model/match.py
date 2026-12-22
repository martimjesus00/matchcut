"""Common in-memory model shared by every data source (Wyscout files, ClickHouse, ...).

Coordinate conventions
----------------------
* Event data keeps the Wyscout convention: x, y in 0-100, always in the attacking
  direction of the team that performed the event (x=0 own goal line, y=0 attacking-left
  touchline).
* "Team frame" in metres: depth d in 0-105 from the team's own goal line, width w in 0-68 from
  its attacking-left touchline. The conversion from Wyscout is simply d = x * 1.05, w = y * 0.68.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from matchcut import config

PERIOD_ORDER = ["1H", "2H", "1E", "2E", "P"]

EVENT_COLUMNS = [
    "match_id",
    "event_id",
    "related_event_id",
    "period",
    "minute",
    "second",
    "match_s",
    "video_s",
    "team_id",
    "team_name",
    "team_formation",
    "opp_id",
    "opp_name",
    "opp_formation",
    "player_id",
    "player_name",
    "player_position",
    "type",
    "secondary",
    "x",
    "y",
    "end_x",
    "end_y",
    "pass_accurate",
    "pass_length",
    "pass_height",
    "recipient_id",
    "recipient_name",
    "shot_xg",
    "shot_on_target",
    "shot_goal",
    "shot_body_part",
    "duel_type",
    "duel_kept",
    "duel_recovered",
    "duel_progressed",
    "duel_stopped",
    "aerial_first_touch",
    "carry_progression",
    "possession_id",
    "possession_team_id",
    "possession_types",
    "possession_event_index",
    "possession_events_n",
    "possession_duration",
    "possession_start_x",
    "possession_start_y",
    "possession_end_x",
    "possession_end_y",
    "possession_xg",
    "possession_with_shot",
    "possession_flank",
    "yellow_card",
    "red_card",
]


def empty_events() -> pd.DataFrame:
    return pd.DataFrame(columns=EVENT_COLUMNS)


def has_tag(series_of_lists: pd.Series, tag: str) -> pd.Series:
    """Boolean mask: event secondary types (lists) contain `tag`."""
    return series_of_lists.apply(lambda tags: isinstance(tags, (list, tuple, np.ndarray)) and tag in tags)


@dataclass
class MatchData:
    match_id: int
    label: str
    date: str
    competition: str
    teams: Dict[int, dict]
    players: pd.DataFrame
    events: pd.DataFrame
    formations: pd.DataFrame = field(default_factory=pd.DataFrame)
    directions: Optional[Dict[str, int]] = None
    source: str = ""
    video_path: Optional[str] = None
    # Video clock: video_s = file_s + offset, where offset = video_offset_s + video_offset_rate * file_s
    # (the rate is a clock drift between the video file and the match clock; 0 when none was measured).
    video_offset_s: float = 0.0
    video_offset_rate: float = 0.0
    physical: Optional[pd.DataFrame] = None
    notes: List[str] = field(default_factory=list)
    # Set-piece rules for this match: 'provisional' or 'confidential' (resolved from 'auto' when the
    # match is loaded; see matchcut.model.set_pieces).
    set_piece_rules: str = "auto"
    # Explicit, documented caches of derived tables (phases, parts).
    # Keys name the producer and its parameters. Cached tables are shared: treat them as read-only.
    # Call md.cache.clear() after replacing events, formations or players.
    cache: Dict[str, Any] = field(default_factory=dict, repr=False)
    # Set-piece mode fixed on first use by matchcut.model.set_pieces.mode_of. Kept outside `cache` so that
    # clearing the caches cannot let the rules change under already-annotated events.
    _set_piece_mode: Optional[str] = field(default=None, init=False, repr=False, compare=False)

    # ------------------------------------------------------------------ helpers
    def team_name(self, team_id: int) -> str:
        return self.teams.get(int(team_id), {}).get("name", str(team_id))

    def opponent_of(self, team_id: int) -> int:
        others = [t for t in self.teams if int(t) != int(team_id)]
        return int(others[0]) if others else -1

    def team_id_by_name(self, name: str) -> int:
        name_l = name.strip().lower()
        for tid, info in self.teams.items():
            if info.get("name", "").lower() == name_l:
                return int(tid)
        for tid, info in self.teams.items():
            if name_l in info.get("name", "").lower():
                return int(tid)
        raise KeyError(f"Team '{name}' not in match {self.match_id}: {[t['name'] for t in self.teams.values()]}")

    def file_time(self, video_s):
        """Seconds into the video file of an instant on the match clock (`video_s`); arrays work too."""
        t = (np.asarray(video_s, dtype=float) - self.video_offset_s) / (1.0 + self.video_offset_rate)
        return float(t) if t.ndim == 0 else t

    def offset_at(self, video_s: float) -> float:
        """Video offset (`video_s - file_s`) at an instant of the match clock."""
        return float(video_s) - self.file_time(float(video_s))

    def score_line(self) -> str:
        """Final score including extra time (penalty shoot-outs are not goals)."""
        parts = []
        for tid, info in self.teams.items():
            score = info.get("score_total", info.get("score", ""))
            parts.append(f"{info.get('name')} {score}")
        return " - ".join(parts)

    def period_video_bounds(self) -> pd.DataFrame:
        ev = self.events.dropna(subset=["video_s"])
        if ev.empty:
            return pd.DataFrame(columns=["period", "start", "end"])
        g = ev.groupby("period")["video_s"].agg(["min", "max"]).reset_index()
        g.columns = ["period", "start", "end"]
        g["order"] = g["period"].map({p: i for i, p in enumerate(PERIOD_ORDER)})
        return g.sort_values("order").drop(columns="order").reset_index(drop=True)


def wyscout_to_team_m(x, y):
    """Wyscout 0-100 (team attacking frame) -> team frame metres (d, w)."""
    length, width = config.get("pitch", "length"), config.get("pitch", "width")
    # Wyscout x, y are percentages; (length / 100) is exactly 1.05 for 105 m, (width / 100) 0.68 for 68 m
    return np.asarray(x, dtype=float) * (length / 100.0), np.asarray(y, dtype=float) * (width / 100.0)


def match_clock_label(match_s: float) -> str:
    if match_s is None or (isinstance(match_s, float) and np.isnan(match_s)):
        return ""
    m = int(match_s // 60)
    s = int(match_s % 60)
    return f"{m:02d}:{s:02d}"
