"""Settings: every definition and threshold of the cut lives in config/settings.json, checked here.

The schema below lists every key with its type and meaning; the file must match it exactly (no
missing, unknown or mistyped keys), and code asks for keys through `get()` (no defaults in code).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List, Tuple

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
CACHE_DIR = DATA_DIR / "cache"
OUTPUT_DIR = ROOT / "outputs"
SETTINGS_PATH = ROOT / "config" / "settings.json"

NUM = (int, float)
STRS = ("list", str)  # list of strings
NUMS = ("list", NUM)  # list of numbers
SCHEMA: Dict[str, Dict[str, Tuple[tuple, str]]] = {
    "pitch": {
        "length": (NUM, "pitch length (m); Wyscout x 0-100 maps to 0-length"),
        "width": (NUM, "pitch width (m); Wyscout y 0-100 maps to 0-width"),
    },
    "moments": {
        "build_up_max_m": (NUM, "ball depth below which the team is in its build-up (first third)"),
        "progression_max_m": (NUM, "ball depth below which the team is in progression (middle third)"),
    },
    "channels": {
        "central_min_m": (NUM, "width where the central channel starts"),
        "central_max_m": (NUM, "width where the central channel ends"),
        "lanes_m": (NUMS, "four widths splitting the five lanes"),
    },
    "phases": {
        "transition_s": (NUM, "first seconds of a possession won in open play = defence-to-attack transition"),
        "transition_start_types": (STRS, "Wyscout possession types that start a transition"),
        "set_piece_types": (STRS, "start types that make a possession a set piece under the provisional rule"),
        "set_piece_possession_tags": (STRS, "possession types that make a possession a set piece, in priority order"),
        "kick_off_spot": (NUMS, "centre spot in Wyscout units (x, y): where a kick-off pass starts"),
        "kick_off_spot_tolerance": (NUM, "Wyscout units around the centre spot that still count as a kick-off"),
    },
    "possessions": {
        "max_event_gap_s": (NUM, "longest gap between two events of a possession still counted as play"),
        "dead_ball_after": (STRS, "event types after which the ball is out of play"),
        "last_event_hold_s": (NUM, "seconds a possession lasts after its last event"),
    },
    "finishing": {
        "box_front_m": (NUM, "distance of the penalty box's front edge from the goal line"),
        "box_half_width_m": (NUM, "half the width of the penalty box"),
    },
    "video": {
        "clip_pre_s": (NUM, "seconds before an event when a timeline instance is cut around it"),
        "clip_post_s": (NUM, "seconds after an event when a timeline instance is cut around it"),
        "max_clip_s": (NUM, "longest timeline instance cut around events"),
    },
    "page": {
        "extend_step_s": (NUM, "seconds each extend button adds before or after a part"),
        "max_extend_s": (NUM, "most seconds a part can be extended on each side"),
    },
    "parts": {
        "grid_hz": (NUM, "instants per second at which the match is read"),
        "min_seconds": (NUM, "shortest part kept"),
        "min_third_s": (NUM, "a third shorter than this joins its neighbour (no flicker at the lines)"),
        "bridge_gap_s": (NUM, "a gap without a possession shorter than this does not split a part"),
    },
    "app": {
        "video_folders": (STRS, "folders where the app looks for match videos to pick (used in place, not copied)"),
        "video_suffixes": (STRS, "file endings the app treats as videos"),
        "max_events_upload_mb": (NUM, "largest events file (zip, json, csv) the app accepts"),
        "max_listed_videos": (int, "most videos the app lists to pick from, newest first"),
    },
    "clickhouse": {
        "connect_timeout_s": (NUM, "connection timeout of the ClickHouse loader"),
        "send_receive_timeout_s": (NUM, "query timeout of the ClickHouse loader"),
        "max_events_per_match": (int, "row cap when loading one match's events"),
        "location_units": (str, "how the store keeps event locations: 'wyscout' (0-100), 'metres' or 'auto'"),
        "store_pitch_m": (NUMS, "pitch (length, width) in metres a store keeping metres scales Wyscout units to"),
    },
}


class ConfigError(ValueError):
    """config/settings.json does not match SCHEMA, or code asked for a key that does not exist."""


# Relations between keys that must hold: (section, key, test on the whole settings, message).
CHECKS = [
    (
        "channels",
        "lanes_m",
        lambda st: (
            len(st["channels"]["lanes_m"]) == 4 and list(st["channels"]["lanes_m"]) == sorted(st["channels"]["lanes_m"])
        ),
        "must be 4 ascending widths",
    ),
    (
        "channels",
        "central_max_m",
        lambda st: st["channels"]["central_max_m"] > st["channels"]["central_min_m"],
        "must be greater than channels.central_min_m",
    ),
    (
        "moments",
        "progression_max_m",
        lambda st: st["moments"]["progression_max_m"] > st["moments"]["build_up_max_m"],
        "must be greater than moments.build_up_max_m",
    ),
    (
        "clickhouse",
        "location_units",
        lambda st: st["clickhouse"]["location_units"] in ("auto", "wyscout", "metres"),
        "must be 'auto', 'wyscout' or 'metres'",
    ),
]


def _type_name(types) -> str:
    if isinstance(types, tuple) and types and types[0] == "list":
        return f"list of {_type_name(types[1])}"
    if isinstance(types, tuple):
        return " or ".join(t.__name__ for t in types)
    return types.__name__


def _type_ok(value, types) -> bool:
    if isinstance(types, tuple) and types and types[0] == "list":
        return isinstance(value, list) and all(_type_ok(v, types[1]) for v in value)
    if isinstance(value, bool):  # bool is an int subclass: never a valid number here
        return False
    return isinstance(value, types)


def validate(settings: dict) -> List[str]:
    """All problems of `settings` against SCHEMA (empty list = valid)."""
    if not isinstance(settings, dict):
        return ["the file must contain one JSON object (sections)"]
    errors = []
    for section in settings:
        if not section.startswith("_") and section not in SCHEMA:
            errors.append(f"unknown section: {section}")
    for section, keys in SCHEMA.items():
        if section not in settings:
            errors.append(f"missing section: {section}")
            continue
        values = settings[section]
        if not isinstance(values, dict):
            errors.append(f"section is not an object: {section}")
            continue
        for key in values:
            if not key.startswith("_") and key not in keys:
                errors.append(f"unknown: {section}.{key}")
        for key, (types, _desc) in keys.items():
            if key not in values:
                errors.append(f"missing: {section}.{key}")
            elif not _type_ok(values[key], types):
                errors.append(f"type: {section}.{key} = {values[key]!r} (expected {_type_name(types)})")
    if not errors:
        for section, key, test, message in CHECKS:
            if not test(settings):
                errors.append(f"value: {section}.{key} = {settings[section][key]!r} {message}")
    return errors


def _no_duplicates(pairs):
    keys = [k for k, _ in pairs]
    dup = sorted({k for k in keys if keys.count(k) > 1})
    if dup:
        raise ConfigError(f"duplicate keys {dup}")
    return dict(pairs)


def _no_constants(name):
    raise ConfigError(f"{name} is not a valid number")


def parse_settings(text: str, name: str = "settings.json") -> dict:
    """Strict JSON: duplicate keys and NaN/Infinity are errors."""
    try:
        return json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constants)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{name}: invalid JSON ({exc})") from None
    except ConfigError as exc:
        raise ConfigError(f"{name}: {exc}") from None


def load_settings(path: Path = SETTINGS_PATH) -> dict:
    settings = parse_settings(path.read_text(encoding="utf-8"), path.name)
    errors = validate(settings)
    if errors:
        raise ConfigError(f"{path.name} is invalid:\n  " + "\n  ".join(errors))
    return settings


SETTINGS = load_settings()


def get(section: str, key: str):
    """Value of `section.key` from config/settings.json. Unknown keys raise ConfigError (no defaults)."""
    if key not in SCHEMA.get(section, {}):
        raise ConfigError(f"{section}.{key} is not a configuration key (see SCHEMA in matchcut/config.py)")
    return SETTINGS[section][key]


def load_env() -> None:
    """Load the .env file (ClickHouse credentials) if python-dotenv is installed."""
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover
        return
    load_dotenv(env_path, override=False)


load_env()
