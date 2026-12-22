"""The match cut into the moments of the game, its timeline and its page."""

import json
import urllib.error
import urllib.request
from threading import Thread

import numpy as np
import pytest
from conftest import ARGENTINA, FINAL_ID, SPAIN, requires_final

from matchcut import config
from matchcut import cut as C
from matchcut import sportscode as sc
from matchcut.page import server as S

MIRROR = {
    "organised_attack": "organised_defence",
    "attacking_transition": "defensive_transition",
    "attacking_set_piece": "defending_set_piece",
}


def test_short_flicker_at_a_line_joins_its_neighbour():
    t = np.arange(10) * 0.2
    m = np.array(["build_up"] * 4 + ["progression"] + ["build_up"] * 5, dtype=object)
    assert set(C.smooth_moments(m, t, 0.5)) == {"build_up"}
    assert list(C.smooth_moments(m, t, 0.1)) == list(m)


@requires_final
def test_every_instant_of_play_has_one_moment_per_team_and_the_teams_mirror(final_events):
    tl = C.timeline(final_events)
    spain = tl[tl["team_id"] == SPAIN].reset_index(drop=True)
    argentina = tl[tl["team_id"] == ARGENTINA].reset_index(drop=True)
    assert (spain["video_s"].to_numpy() == argentina["video_s"].to_numpy()).all()
    both = {**MIRROR, **{v: k for k, v in MIRROR.items()}}
    mine, theirs = spain["moment"].to_numpy(dtype=object), argentina["moment"].to_numpy(dtype=object)
    known = np.array([m is not None and m == m for m in mine])
    assert known.mean() > 0.4
    assert all(both[m] == t for m, t in zip(mine[known], theirs[known]))
    assert set(mine[known]) == set(C.MOMENTS)


@requires_final
def test_parts_of_the_reference_match(final_events):
    p = C.parts(final_events)
    assert list(p.columns) == C.PART_COLUMNS and len(p) > 500
    minutes = C.summary(p)
    assert minutes["Spain"]["Organised attack"] == pytest.approx(24.3, abs=0.05)
    assert minutes["Spain"]["Attacking transition"] == pytest.approx(8.2, abs=0.05)
    assert minutes["Argentina"]["Organised attack"] == pytest.approx(12.2, abs=0.05)
    for att, dfn in MIRROR.items():
        assert minutes["Spain"][C.NAMES[att]] == pytest.approx(minutes["Argentina"][C.NAMES[dfn]], abs=0.05)
    for _, g in p.groupby("team_id"):
        g = g.sort_values("start_video_s")
        assert (g["start_video_s"].to_numpy()[1:] >= g["end_video_s"].to_numpy()[:-1] - 1e-6).all(), "no overlap"
    assert (p["seconds"] >= config.get("parts", "min_seconds")).all()
    step = 1.0 / config.get("parts", "grid_hz")
    tr = p[p["moment"].isin(["attacking_transition", "defensive_transition"])]
    assert tr["seconds"].max() <= config.get("phases", "transition_s") + step + 1e-6
    oa, od = p[p["moment"] == "organised_attack"], p[p["moment"] == "organised_defence"]
    assert set(oa["third_name"]) == set(C.ATTACK_THIRDS.values())
    assert set(od["third_name"]) == set(C.DEFENCE_THIRDS.values())
    assert p.loc[~p["moment"].isin(C.WITH_THIRD), "third_name"].isna().all()
    assert (p["start_file_s"] == np.round(final_events.file_time(p["start_video_s"].to_numpy()), 3)).all()
    assert p["part_id"].is_unique
    first = p.iloc[0]
    widened = C.instances(p.head(1), extensions={first["part_id"]: [3.0, 5.0]})[0]
    assert widened.start == pytest.approx(max(0.0, first["start_file_s"] - 3.0), abs=1e-3)
    assert widened.end == pytest.approx(first["end_file_s"] + 5.0, abs=1e-3)


@requires_final
def test_cli_writes_the_timeline(tmp_path, capsys):
    from matchcut.cli import main

    out = tmp_path / "parts.xml"
    assert main(["cut", str(FINAL_ID), "--xml", str(out), "--no-page"]) == 0
    report = json.loads(capsys.readouterr().out)
    inst = [i for i in sc.read_xml(out) if i.code != "Video start"]
    assert {i.code for i in inst} == {f"{t} · {n}" for t in ("Spain", "Argentina") for n in C.NAMES.values()}
    assert len(inst) == report["parts"]
    oa = [i for i in inst if i.code == "Spain · Organised attack"]
    assert oa and all(i.labels["Third"] in C.ATTACK_THIRDS.values() for i in oa)


@requires_final
def test_the_page_lists_the_parts_and_saves_extensions(final_events, tmp_path):
    app = S.PartsApp(C.parts(final_events), None, final_events.label, extensions_file=tmp_path / "ext.csv", match_id=1)
    server = S.make_server(app, port=0)
    Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urllib.request.urlopen(base + "/", timeout=10) as r:
            assert b"matchcut" in r.read()
        with urllib.request.urlopen(base + "/api/clips", timeout=10) as r:
            data = json.loads(r.read())
        assert len(data["clips"]) == len(app.parts) and set(data["summary"]) == {"Spain", "Argentina"}
        part = data["clips"][0]["clip_id"]

        def post(headers):
            req = urllib.request.Request(
                base + "/api/extend",
                data=json.dumps({"clip_id": part, "before_s": 4.0, "after_s": 0.0}).encode(),
                headers={"Content-Type": "application/json", **headers},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.loads(r.read())

        with pytest.raises(urllib.error.HTTPError) as e:
            post({})  # without the page's header: refused
        assert e.value.code == 403
        assert post({S.CLIENT_HEADER: "1"})["before_s"] == 4.0  # a corner cut too early: start 4 s before
        with urllib.request.urlopen(base + "/api/clips", timeout=10) as r:
            assert json.loads(r.read())["extensions"] == {part: [4.0, 0.0]}
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base + "/video", timeout=10)
        assert e.value.code == 404  # no video for this app
    finally:
        server.shutdown()
        server.server_close()
