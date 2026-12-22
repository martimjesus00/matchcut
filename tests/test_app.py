"""The app: add a match by uploading its files, browse it cut, check the video sync, download the
timeline. Runs on a small synthetic match (no data needed)."""

import json
import time
import urllib.error
import urllib.request
from threading import Thread

import pandas as pd
import pytest

from matchcut import config
from matchcut.io import ingest, manifest
from matchcut.page import server as S
from matchcut.page import uploads as U

TEAMS = {1: "Team A", 2: "Team B"}


def _event(i, period, video_s, team, primary, x, y, poss, poss_team, poss_types=(), secondary=(), end=None):
    other = 2 if team == 1 else 1
    match_s = video_s - (1.0 if period == "1H" else 100.0 - 2700.0)
    return {
        "id": i,
        "matchId": 7,
        "matchPeriod": period,
        "minute": int(match_s // 60),
        "second": int(match_s % 60),
        "matchTimestamp": f"00:{int(match_s // 60):02d}:{match_s % 60:06.3f}",
        "videoTimestamp": f"{video_s:.3f}",
        "relatedEventId": None,
        "type": {"primary": primary, "secondary": list(secondary)},
        "location": {"x": x, "y": y},
        "team": {"id": team, "name": TEAMS[team], "formation": "4-4-2"},
        "opponentTeam": {"id": other, "name": TEAMS[other], "formation": "4-4-2"},
        "player": {"id": 100 * team + i % 10, "name": f"P{team}{i % 10}", "position": "CM"},
        "pass": None
        if primary not in ("pass", "corner")
        else {"accurate": True, "angle": 0, "height": None, "length": 10, "recipient": None, "endLocation": end},
        "shot": None,
        "groundDuel": None,
        "aerialDuel": None,
        "infraction": None,
        "carry": None,
        "possession": None
        if poss is None
        else {
            "id": poss,
            "duration": "10.0",
            "types": list(poss_types),
            "eventsNumber": 0,
            "eventIndex": 0,
            "startLocation": {"x": x, "y": y},
            "endLocation": {"x": x, "y": y},
            "team": {"id": poss_team, "name": TEAMS[poss_team], "formation": "4-4-2"},
            "attack": None,
        },
    }


def mini_match():
    """Kick-off, organised attack, a recovery (transition), a corner, second-half kick-off."""
    ev, i = [], 0

    def add(period, t, team, primary, x, y, poss, poss_team, types=(), sec=()):
        nonlocal i
        i += 1
        ev.append(_event(i, period, t, team, primary, x, y, poss, poss_team, types, sec, {"x": x + 5, "y": y}))

    for k, t in enumerate((1.0, 3.0, 5.5, 8.0, 11.0, 14.0, 17.0)):  # A's kick-off and organised attack
        add("1H", t, 1, "pass", 50 + 5 * k, 50, 10, 1)
    add("1H", 19.0, 2, "interception", 30, 40, 11, 2, ("transition_low",))  # B wins the ball
    for k, t in enumerate((21.0, 24.0, 27.0, 31.0, 35.0, 38.0)):
        add("1H", t, 2, "pass", 35 + 8 * k, 45, 11, 2, ("transition_low",))
    add("1H", 42.0, 2, "game_interruption", 100, 0, 11, 2, ("transition_low",), ("ball_out",))
    add("1H", 50.0, 2, "corner", 100, 0, 12, 2, ("corner", "set_piece_attack"))  # B's corner
    for t in (52.0, 54.0, 57.0):
        add("1H", t, 2, "pass", 88, 50, 12, 2, ("corner", "set_piece_attack"))
    for k, t in enumerate((100.0, 102.0, 105.0, 109.0, 113.0)):  # second half: B's kick-off
        add("2H", t, 2, "pass", 50 + 4 * k, 50, 13, 2)
    counts = pd.Series([e["possession"]["id"] for e in ev if e["possession"]]).value_counts()
    index = {}
    for e in ev:
        p = e["possession"]
        if p:
            p["eventsNumber"] = int(counts[p["id"]])
            p["eventIndex"] = index.get(p["id"], 0)
            index[p["id"]] = p["eventIndex"] + 1
    match = {"wyId": 7, "label": "Team A - Team B, 0-0", "dateutc": "2026-12-01 15:00:00", "competitionId": 1}
    return {"meta": [], "events": ev}, match


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data")
    monkeypatch.setattr(config, "RAW_DIR", tmp_path / "data" / "raw")
    monkeypatch.setattr(manifest, "MANIFEST_DIR", tmp_path / "data" / "manifests")
    monkeypatch.setattr(ingest, "VIDEO_DIR", tmp_path / "data" / "video")
    monkeypatch.setattr(U, "UPLOAD_DIR", tmp_path / "data" / "uploads")
    videos = tmp_path / "Downloads"
    (videos / "sub").mkdir(parents=True)
    (videos / "match.mp4").write_bytes(b"\0" * 5000)
    (videos / "sub" / "other.mov").write_bytes(b"\0" * 10)
    (videos / "notes.txt").write_text("x")
    real_get = config.get
    monkeypatch.setattr(
        config, "get", lambda s, k: [str(videos)] if (s, k) == ("app", "video_folders") else real_get(s, k)
    )
    return tmp_path


@pytest.fixture()
def app(sandbox):
    server = S.make_server(S.App(), port=0)
    Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def _req(url, body=None, method=None, headers=None, raw=False):
    data = body if isinstance(body, (bytes, type(None))) else json.dumps(body).encode()
    hdrs = {S.CLIENT_HEADER: "1", **(headers or {})}
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method or ("POST" if data else "GET"))
    with urllib.request.urlopen(req, timeout=60) as r:
        out = r.read()
        return (out, dict(r.headers), r.status) if raw else json.loads(out)


def _wait(base, job):
    for _ in range(300):
        s = _req(f"{base}/api/jobs?id={job}")
        if s["state"] != "running":
            return s
        time.sleep(0.2)
    raise AssertionError("job did not finish")


def test_videos_are_listed_from_the_configured_folders_only(sandbox):
    names = [v["name"] for v in U.candidate_videos()]
    assert sorted(names) == ["match.mp4", "other.mov"]
    with pytest.raises(ValueError):
        U.allowed_video(str(sandbox / "data" / "elsewhere.mp4"))
    assert U.safe_name("../../etc/passwd") == "passwd" and U.safe_name("a b(1).mp4") == "a b(1).mp4"
    with pytest.raises(ValueError):
        U.kind_of("run.sh")


def test_add_a_match_by_upload_and_browse_it(app, sandbox):
    events, match = mini_match()
    found = _req(f"{app}/api/uploads?name=events.json", json.dumps(events).encode())
    token = found["token"]
    assert found["format"] == "wyscout_files" and found["match_id"] == 7 and found["events"] == len(events["events"])
    found = _req(f"{app}/api/uploads?name=match.json&token={token}", json.dumps(match).encode())
    assert found["label"] == "Team A - Team B, 0-0"
    started = _req(
        f"{app}/api/matches", {"token": token, "label": "A v B", "video_path": str(sandbox / "Downloads" / "match.mp4")}
    )
    assert _wait(app, started["job"])["state"] == "done"
    assert not (sandbox / "data" / "uploads" / token).exists()  # the staging folder is cleared

    listed = _req(f"{app}/api/matches")
    assert [(m["match_id"], m["label"], m["video"], m["offset_status"]) for m in listed] == [
        (7, "A v B", True, "unverified")
    ]
    page = _req(f"{app}/api/matches/7")
    names = {c["name"] for c in page["clips"]}
    assert {"Organised attack", "Organised defence", "Attacking transition", "Attacking set piece"} <= names
    assert [k["period"] for k in page["kickoffs"]] == ["1H", "2H"] and page["video"] is True
    kick = [c for c in page["clips"] if c["start_video_s"] == 1.0 and c["team"] == "Team A"]
    assert kick and kick[0]["name"] == "Organised attack"  # a kick-off is a restart: no transition

    saved = _req(f"{app}/api/matches/7/offset", {"offset_s": -0.44, "status": "verified_visual"})
    assert saved == {"ok": True, "offset_s": -0.44, "status": "verified_visual"}
    page = _req(f"{app}/api/matches/7")
    assert page["offset"]["offset_s"] == -0.44 and page["offset"]["status"] == "verified_visual"
    first = page["clips"][0]
    assert first["start_file_s"] == pytest.approx(first["start_video_s"] + 0.44, abs=1e-3)
    assert manifest.load_manifest(7)["video"]["offset_status"] == "verified_visual"

    assert _req(f"{app}/api/matches/7/extend", {"clip_id": first["clip_id"], "before_s": 4, "after_s": 0})["ok"]
    xml, headers, _ = _req(f"{app}/api/matches/7/timeline.xml", raw=True)
    assert b"Video start" in xml and b"A v B" not in xml and b"Team A \xc2\xb7 Organised attack" in xml
    assert "attachment" in headers["Content-Disposition"]
    _, headers, status = _req(f"{app}/video/7", headers={"Range": "bytes=0-99"}, raw=True)
    assert status == 206 and headers["Content-Range"] == "bytes 0-99/5000"
    home, _, _ = _req(f"{app}/", raw=True)
    assert b"Add a match" in home
    match_page, _, _ = _req(f"{app}/match/7", raw=True)
    assert b"Video sync" in match_page


def test_an_uploaded_video_moves_into_the_project(app, sandbox):
    events, match = mini_match()
    token = _req(f"{app}/api/uploads?name=video.mp4", b"\1" * 2048)["token"]
    found = _req(f"{app}/api/uploads?name=events.json&token={token}", json.dumps(events).encode())
    assert found["video"] == {"name": "video.mp4", "size_bytes": 2048}
    assert _wait(app, _req(f"{app}/api/matches", {"token": token})["job"])["state"] == "done"
    moved = sandbox / "data" / "video" / "7" / "7_broadcast.mp4"
    assert moved.exists() and manifest.load_manifest(7)["video"]["path"] == moved.resolve().as_posix()


def test_an_event_table_gives_the_same_parts_as_the_files(app, sandbox):
    from matchcut.cut import parts
    from matchcut.io.load import load_match

    events, match = mini_match()
    token = _req(f"{app}/api/uploads?name=events.json", json.dumps(events).encode())["token"]
    assert _wait(app, _req(f"{app}/api/matches", {"token": token})["job"])["state"] == "done"
    from_files = parts(load_match(7))
    rows = []  # the same events as a flat table, locations in metres as some stores keep them
    for e in events["events"]:
        p = e["possession"] or {}
        rows.append(
            {
                "id": e["id"],
                "match_id": 7,
                "match_period": e["matchPeriod"],
                "minute": e["minute"],
                "second": e["second"],
                "match_timestamp": e["matchTimestamp"],
                "video_timestamp": float(e["videoTimestamp"]),
                "primary_type": e["type"]["primary"],
                "secondary_types": "|".join(e["type"]["secondary"]),
                "x": e["location"]["x"] * 1.05,
                "y": e["location"]["y"] * 0.68,
                "team_id": e["team"]["id"],
                "team_name": e["team"]["name"],
                "player_id": e["player"]["id"],
                "pass_end_x": (e["pass"] or {}).get("endLocation", {}).get("x", None),
                "possession_id": p.get("id"),
                "possession_team_id": (p.get("team") or {}).get("id"),
                "possession_types": "|".join(p.get("types", [])),
                "possession_event_index": p.get("eventIndex"),
            }
        )
    for r in rows:
        r["pass_end_x"] = None if r["pass_end_x"] is None else r["pass_end_x"] * 1.05
    manifest.manifest_path(7).unlink()
    token = _req(f"{app}/api/uploads?name=export.json", json.dumps({"select ...": rows}).encode())["token"]
    found = _req(f"{app}/api/uploads?token={token}")
    assert (
        found["format"] == "event_table" and found["match_id"] == 7 and found["teams"] == {"1": "Team A", "2": "Team B"}
    )
    assert _wait(app, _req(f"{app}/api/matches", {"token": token, "label": "A v B"})["job"])["state"] == "done"
    from_table = parts(load_match(7))
    cols = ["team", "moment", "third", "start_video_s", "end_video_s"]
    assert from_table[cols].astype(str).values.tolist() == from_files[cols].astype(str).values.tolist()


def test_requests_from_other_pages_are_refused(app):
    for headers, code in (({S.CLIENT_HEADER: ""}, 403), ({"Host": "evil.example:80"}, 403)):
        with pytest.raises(urllib.error.HTTPError) as e:
            _req(f"{app}/api/uploads?name=events.json", b"{}", headers=headers)
        assert e.value.code == code
    with pytest.raises(urllib.error.HTTPError) as e:
        _req(f"{app}/api/uploads?name=run.sh", b"#!/bin/sh")
    assert e.value.code == 400
    with pytest.raises(urllib.error.HTTPError) as e:
        _req(f"{app}/api/matches", {"token": "0123456789abcdef"})
    assert e.value.code == 400
