"""Phases of the game, possession by possession (events alone)."""

import numpy as np
import pandas as pd
import pytest
from conftest import ARGENTINA, SPAIN, requires_final

from matchcut.model import phases

# Event-level phase counts on the World Cup 2026 final (provisional set-piece rule): transition =
# the first 10 s of every possession won in open play; kick-offs are restarts.
EVENT_COUNTS = {
    SPAIN: {"offensive": 656, "set_piece": 323, "transition": 291, None: 39},
    ARGENTINA: {"offensive": 368, "set_piece": 217, "transition": 246, None: 38},
}


def _table():
    return pd.DataFrame(
        {
            "possession_key": [1, 2, 3, -99],
            "team_id": [10, 20, 10, 20],
            "start_video_s": [0.0, 20.0, 40.0, 60.0],
            "end_video_s": [15.0, 35.0, 55.0, 60.0],
            "origin": ["set_piece", "transition", "open_play", "open_play"],
            "transition_end_s": [0.0, 26.0, 40.0, 60.0],
        }
    ).set_index("possession_key")


@pytest.mark.parametrize(
    "key, t, expected",
    [
        (1, 3.0, "set_piece"),
        (2, 20.0, "transition"),
        (2, 25.9, "transition"),
        (2, 26.0, "offensive"),
        (3, 41.0, "offensive"),
        (-99, 60.0, "offensive"),
        (7, 1.0, None),
        (np.nan, 1.0, None),
    ],
)
def test_phase_at(key, t, expected):
    assert phases.phase_at(_table(), np.array([key], dtype=float), np.array([t]))[0] == expected


def test_moments_are_the_thirds():
    assert list(phases.moment_of(np.array([10.0, 50.0, 90.0]))) == ["build_up", "progression", "finishing"]


@requires_final
def test_event_phases_of_the_reference_match(final_events):
    ev = final_events.events
    for team, expected in EVENT_COUNTS.items():
        got = (
            ev.loc[ev.team_id == team, "phase"]
            .map(lambda p: p if isinstance(p, str) else None)
            .value_counts(dropna=False)
        )
        assert {(k if isinstance(k, str) else None): int(v) for k, v in got.items()} == expected


@requires_final
def test_kick_offs_are_restarts(final_events):
    """Wyscout does not tag kick-offs: the four period starts and the kick-off after the goal are found."""
    table = phases.possession_phases(final_events)
    kick = table[table["start_type"] == "kick_off"]
    assert kick["period"].tolist() == ["1H", "2H", "1E", "2E", "2E"]
    assert (kick["origin"] == "open_play").all()
    assert (kick["transition_end_s"] == kick["start_video_s"]).all()


@requires_final
def test_lone_goal_kicks_are_static_build_up(final_events):
    ev = final_events.events
    lone = ev[ev["possession_id"].isna() & (ev["type"] == "goal_kick")]
    assert len(lone) == 3
    assert (lone["phase"] == "offensive").all() and lone["static_build_up"].all()
    assert (lone["possession_key"] < 0).all() and (lone["poss_start_type"] == "goal_kick").all()


@requires_final
def test_a_lone_penalty_is_a_set_piece_of_its_own(final_events):
    """A penalty Wyscout leaves without a possession (straight out of play) keeps its phase."""
    from matchcut.model.match import EVENT_COLUMNS, MatchData

    md = final_events
    raw = md.events[EVENT_COLUMNS].copy()
    lone = raw.index[raw["possession_id"].isna() & (raw["type"] == "goal_kick")][0]
    raw.loc[lone, "type"] = "penalty"
    raw.loc[lone, "possession_team_id"] = np.nan
    fresh = MatchData(
        match_id=md.match_id,
        label=md.label,
        date=md.date,
        competition=md.competition,
        teams=md.teams,
        players=md.players,
        events=raw,
        formations=md.formations,
    )
    e = phases.annotate_events(fresh).loc[lone]
    assert e["possession_key"] == -e["event_id"]
    assert e["poss_start_type"] == "penalty" and not e["static_build_up"]
    assert e["phase"] == "set_piece"  # provisional rule A: penalties are set pieces
