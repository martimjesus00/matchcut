"""Adding a match: copies of its files, its manifest (write-once), the video left in place, the offset."""

import json

import pytest

from matchcut import config
from matchcut.io import ingest, manifest


def _events(folder, n=4):
    folder.mkdir(parents=True)
    ev = [
        {"id": i, "matchId": 7, "matchPeriod": "1H" if i < 2 else "2H", "videoTimestamp": f"{10.0 + 100 * i:.3f}"}
        for i in range(n)
    ]
    (folder / "events.json").write_text(json.dumps({"meta": [], "events": ev}), encoding="utf-8")
    (folder / "match.json").write_text(json.dumps({"wyId": 7}), encoding="utf-8")
    return folder


@pytest.fixture()
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(manifest, "MANIFEST_DIR", tmp_path / "manifests")
    monkeypatch.setattr(ingest, "VIDEO_DIR", tmp_path / "video")
    return tmp_path


def test_add_copies_the_files_and_leaves_the_video_where_it_is(sandbox):
    src = _events(sandbox / "download" / "v3")
    video = sandbox / "match.mp4"
    video.write_bytes(b"\0" * 1000)
    m = ingest.add_match(7, src, video)
    assert (sandbox / "raw" / "7" / "v3" / "events.json").exists()
    assert m["periods"] == {"1H": [10.0, 111.0], "2H": [210.0, 311.0]}
    assert m["video"]["path"] == video.resolve().as_posix() and m["video"]["offset_status"] == "unverified"
    assert manifest.load_manifest(7)["events"]["files"]["events.json"]["sha256"]
    with pytest.raises(FileExistsError):
        ingest.add_match(7, src, video)  # write-once
    rows = manifest.verify(manifest.load_manifest(7), hashes=True)
    assert all(r["exists"] and r["size_ok"] and r["hash_ok"] for r in rows)


def test_offset_is_recorded_deliberately(sandbox):
    src = _events(sandbox / "download")
    video = sandbox / "match.mp4"
    video.write_bytes(b"\0" * 10)
    ingest.add_match(7, src, video, copy_video=True)
    assert (sandbox / "video" / "7" / "7_broadcast.mp4").exists()
    m = ingest.record_offset(7, -0.44, "verified_visual", tolerance_s=0.15, note="kick-offs and goal kicks")
    assert m["video"]["offset_s"] == -0.44 and m["video"]["offset_tolerance_s"] == 0.15
    with pytest.raises(ValueError):
        ingest.record_offset(7, 0.0, "probably")


def test_match_data_is_never_versioned():
    ignored = (config.ROOT / ".gitignore").read_text(encoding="utf-8").split()
    for entry in ("private/", "data/raw/**", "data/video/**", "data/manifests/", "data/labels/", "outputs/", ".env"):
        assert entry in ignored
