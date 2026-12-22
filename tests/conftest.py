"""Shared fixtures. The public suite pins the provisional set-piece rule so that its results never
depend on a private file; reference-match tests run where the World Cup 2026 final (Wyscout 5828004)
has been added (matchcut add 5828004 --events ...) and are skipped elsewhere."""

import os
import sys
from pathlib import Path

import pytest

os.environ["MATCHCUT_SET_PIECE_RULES"] = "provisional"
sys.path.insert(0, str(Path(__file__).parent))

FINAL_ID = 5828004
SPAIN, ARGENTINA = 1598, 12274


def _has_final() -> bool:
    from matchcut.io.manifest import manifest_path

    return manifest_path(FINAL_ID).exists()


requires_final = pytest.mark.skipif(not _has_final(), reason="reference match not added (matchcut add 5828004)")


@pytest.fixture(scope="session")
def final_events():
    from matchcut.io.load import load_match

    return load_match(FINAL_ID)
