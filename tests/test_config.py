"""Settings: the file matches the schema, code reads keys only through get(), no pitch numbers in code."""

import ast
import json
import re
from pathlib import Path

import pytest

from matchcut import config

ROOT = Path(__file__).resolve().parents[1]
CODE = sorted((ROOT / "matchcut").rglob("*.py"))


def test_settings_match_the_schema():
    assert config.validate(json.loads(config.SETTINGS_PATH.read_text(encoding="utf-8"))) == []


def test_unknown_keys_raise():
    with pytest.raises(config.ConfigError):
        config.get("parts", "no_such_key")


def test_wrong_types_and_relations_are_reported():
    st = json.loads(config.SETTINGS_PATH.read_text(encoding="utf-8"))
    st["parts"]["grid_hz"] = "5"
    st["moments"]["progression_max_m"] = 10.0
    st["clickhouse"]["location_units"] = "yards"
    errors = config.validate(st)
    assert any("parts.grid_hz" in e for e in errors)
    st["parts"]["grid_hz"] = 5
    errors = config.validate(st)
    assert any("progression_max_m" in e for e in errors) and any("location_units" in e for e in errors)


def test_every_key_in_code_exists():
    pattern = re.compile(r'config\.get\("([a-z_]+)", "([a-z_]+)"\)')
    for path in CODE:
        for section, key in pattern.findall(path.read_text(encoding="utf-8")):
            assert key in config.SCHEMA[section], f"{path.name}: {section}.{key}"


def test_no_pitch_literals_in_code():
    """Pitch size comes from settings (pitch.length / pitch.width), never from literals."""
    pattern = re.compile(r"(?<![\w.])(1\.05|0\.68|52\.5|34\.0|105\.0|68\.0)(?![\w.])")
    for path in CODE:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, float):
                assert not pattern.fullmatch(repr(node.value)), f"{path.name}:{node.lineno} literal {node.value}"
