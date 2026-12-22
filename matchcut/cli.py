"""matchcut: cut a football match into the moments of the game.

matchcut add <match_id> --events <folder|zip> [--video <file>] [--copy-video]
matchcut offset <match_id> --offset-s -0.44 --status verified_visual [--tolerance-s 0.15] [--note ...]
matchcut cut <match_id> [--team T] [--xml PATH] [--no-page] [--port N] [--no-browser]
matchcut cut --events <folder|zip> [--video <file> --offset-s S]      (no manifest needed)
matchcut list
matchcut check <match_id> [--hashes]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from matchcut import __version__, config


def _dump(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, default=str))


def cmd_add(args) -> int:
    from matchcut.io.ingest import add_match

    m = add_match(args.match_id, Path(args.events), Path(args.video) if args.video else None, args.copy_video)
    _dump(
        {
            "match_id": m["match_id"],
            "events": m["events"]["path"],
            "video": (m["video"] or {}).get("path"),
            "periods": m["periods"],
            "offset_status": (m["video"] or {}).get("offset_status", "no video"),
        }
    )
    return 0


def cmd_offset(args) -> int:
    from matchcut.io.ingest import record_offset

    m = record_offset(args.match_id, args.offset_s, args.status, args.rate, args.tolerance_s, note=args.note or "")
    v = m["video"]
    _dump({k: v.get(k) for k in ("path", "offset_s", "offset_rate", "offset_status", "offset_tolerance_s")})
    return 0


def cmd_cut(args) -> int:
    """The match cut into the moments of the game, as a Sportscode timeline and a page to browse."""
    from matchcut import cut as C
    from matchcut.io.load import load_match
    from matchcut.io.manifest import find_manifest
    from matchcut.page.extensions import extensions_path, load_extensions
    from matchcut.sportscode import write_xml

    if args.match_id is None and not args.events and args.source == "files":
        raise SystemExit("give a match id (added with matchcut add) or --events <folder|zip>")
    md = load_match(
        args.match_id,
        source=args.source,
        path=args.events,
        video_path=args.video,
        video_offset_s=args.offset_s,
        set_piece_rules=args.rules,
    )
    p = C.parts(md)
    if args.team:
        team_id = int(args.team) if str(args.team).isdigit() else md.team_id_by_name(args.team)
        p = p[p["team_id"] == team_id]
    video = (find_manifest(md.match_id) or {}).get("video") or {}
    out = Path(args.xml) if args.xml else config.OUTPUT_DIR / f"{md.match_id}_parts.xml"
    write_xml(C.instances(p, video.get("duration_s"), load_extensions(extensions_path(md.match_id))), out)
    offset_status = video.get("offset_status", "no video in the manifest")
    if args.offset_s is not None:
        offset_status = f"given on the command line ({args.offset_s} s)"
    _dump(
        {
            "match_id": md.match_id,
            "match": md.label,
            "parts": len(p),
            "minutes": C.summary(p),
            "set_piece_rules": str(md.set_piece_rules),
            "xml": str(out),
            "offset_status": offset_status,
            "notes": md.notes,
        }
    )
    if args.no_page:
        return 0
    if find_manifest(md.match_id) is None:
        print("To browse the parts with the video, add the match first: matchcut add <id> --events ... --video ...")
        return 0
    from matchcut.page.server import serve

    serve(port=args.port, open_browser=not args.no_browser, match_id=md.match_id)
    return 0


def cmd_app(args) -> int:
    """The app: the matches on this computer, a menu to add one, each match cut with its video."""
    from matchcut.page.server import serve

    serve(port=args.port, open_browser=not args.no_browser)
    return 0


def cmd_list(args) -> int:
    from matchcut.io.manifest import MANIFEST_DIR

    rows = []
    for p in sorted(MANIFEST_DIR.glob("*.json")):
        m = json.loads(p.read_text(encoding="utf-8"))
        v = m.get("video") or {}
        rows.append(
            {
                "match_id": m.get("match_id"),
                "events": (m.get("events") or {}).get("path"),
                "video": v.get("path"),
                "offset_s": v.get("offset_s"),
                "offset_status": v.get("offset_status", "no video"),
            }
        )
    _dump(rows)
    return 0


def cmd_check(args) -> int:
    from matchcut.io.manifest import load_manifest, verify

    rows = verify(load_manifest(args.match_id), hashes=args.hashes)
    _dump(rows)
    ok = all(r["exists"] and r["size_ok"] is not False and r["hash_ok"] is not False for r in rows)
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="matchcut", description="Cut a football match into the moments of the game.")
    ap.add_argument("--version", action="version", version=f"matchcut {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    a = sub.add_parser("add", help="copy a match's Wyscout files and record its video (writes the manifest)")
    a.add_argument("match_id", type=int)
    a.add_argument("--events", required=True, help="Wyscout folder or zip (holds events.json)")
    a.add_argument("--video", help="the match video (left where it is unless --copy-video)")
    a.add_argument("--copy-video", action="store_true", help="copy the video into data/video/<id>/")
    a.set_defaults(func=cmd_add)

    o = sub.add_parser("offset", help="record the video offset checked on stills")
    o.add_argument("match_id", type=int)
    o.add_argument("--offset-s", type=float, required=True, help="event video time minus file time (s)")
    o.add_argument("--rate", type=float, default=0.0, help="drift of the offset, seconds per second")
    o.add_argument("--status", required=True, choices=["unverified", "verified_visual", "verified_frame"])
    o.add_argument("--tolerance-s", type=float)
    o.add_argument("--note")
    o.set_defaults(func=cmd_offset)

    c = sub.add_parser("cut", help="cut the match into its moments: timeline (XML) and page")
    c.add_argument("match_id", type=int, nargs="?")
    c.add_argument("--source", choices=["files", "clickhouse"], default="files")
    c.add_argument("--events", help="Wyscout folder or zip, instead of an added match")
    c.add_argument("--video", help="video file (default: the manifest's)")
    c.add_argument("--offset-s", type=float, help="video offset (s) instead of the manifest's")
    c.add_argument("--rules", choices=["auto", "provisional", "confidential"], help="set-piece rules")
    c.add_argument("--team", help="only this team's rows (name or id)")
    c.add_argument("--xml", help="where to write the timeline (default outputs/<id>_parts.xml)")
    c.add_argument("--no-page", action="store_true", help="write the timeline only")
    c.add_argument("--port", type=int, default=8765)
    c.add_argument("--no-browser", action="store_true")
    c.set_defaults(func=cmd_cut)

    w = sub.add_parser("app", help="the app in the browser: add a match (upload) and browse it cut")
    w.add_argument("--port", type=int, default=8765)
    w.add_argument("--no-browser", action="store_true")
    w.set_defaults(func=cmd_app)

    s = sub.add_parser("list", help="the matches added on this computer")
    s.set_defaults(func=cmd_list)

    k = sub.add_parser("check", help="check that a match's files are the ones recorded")
    k.add_argument("match_id", type=int)
    k.add_argument("--hashes", action="store_true", help="also compare checksums (slower)")
    k.set_defaults(func=cmd_check)
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    sys.exit(main())
