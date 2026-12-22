# matchcut

Cut a football match into the moments of the game, for both teams, from Wyscout event data and the
match video: a Sportscode / Hudl timeline to import with the video, and a local page to browse every
part with the video and widen any part that was cut too soon.

| Moment (each team's point of view) | What it is |
|---|---|
| Organised attack · Organised defence | the team's / the opponent's organised offensive phase, split by the third where the ball is: **Build-up**, **Progression**, **Finishing** in attack; **Opponent's third**, **Middle third**, **Own third** in defence |
| Attacking transition · Defensive transition | the first 10 s of a possession won in open play by the team / by the opponent |
| Attacking set piece · Defending set piece | inside a set-piece situation taken by the team / by the opponent |
| Penalty for · Penalty against | when the set-piece rules give penalties a phase of their own |

One team's organised attack is exactly the other's organised defence, and so on. It works from the
events alone: no tracking data is needed. The definitions are in [docs/METHOD.md](docs/METHOD.md).

## Install

Python 3.9 or later.

```bash
git clone https://github.com/martimjesus00/matchcut.git
cd matchcut
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"          # add ,clickhouse to load events from a ClickHouse store
.venv/bin/python -m pytest                 # tests that need a reference match are skipped
```

## Use

### The app

```bash
.venv/bin/matchcut app        # opens the browser; stop with Ctrl+C
```

* **+ Add a match**: drop the match's events (a Wyscout zip, `events.json` with `match.json`, or an
  event table exported from a database as JSON or CSV), check the name, and pick the video: one on
  this Mac (Downloads, Movies or Desktop; played where it is, not copied) or an upload (copied into
  `data/video/`). **Add and cut the match** adds it and cuts it in the background.
* The match page lists every part with filters (team, moment, third, period) and plays it from the
  video; the extend buttons widen a part cut too soon. **Video sync** plays the kick-offs with a
  marker at Wyscout's time: set the delay until the ball is struck at the marker and save it.
  **Download timeline (XML)** gives the Sportscode / Hudl timeline, with the parts as widened.
* The menu lists the matches added on this computer.

### The command line

The same steps without the browser:

```bash
# 1. add a match: its Wyscout files (a folder or zip holding events.json) and its video
.venv/bin/matchcut add 5828004 --events ~/Downloads/5828004.zip --video ~/Movies/final.mp4

# 2. check the video offset on a few stills (kick-offs, goal kicks) and record it
.venv/bin/matchcut offset 5828004 --offset-s 0.10 --status verified_visual --tolerance-s 0.2 \
    --note "ball struck 0.1 s after the event time at both kick-offs"

# 3. cut it: timeline in outputs/5828004_parts.xml, and the match's page in the app
.venv/bin/matchcut cut 5828004
```

* `matchcut cut --events <folder|zip> --no-page` cuts a match without adding it (timeline only).
* `--team <name>` keeps one team's rows; `--no-page` writes the timeline only; `--xml` chooses where.
* `matchcut list` shows the matches added on this computer; `matchcut check <id> --hashes` checks
  that their files are still the ones recorded.
* The timeline starts with a `Video start` instance at 0 s, so that Sportscode keeps every part at
  its own time. Parts widened on the page are exported widened.

### The video offset

Wyscout's `videoTimestamp` is the clock of Wyscout's own video. A video from another source, or a
recording that starts earlier, is shifted from it: `file time = (videoTimestamp - offset_s) / (1 +
offset_rate)` (the app shows `-offset_s` as the delay). A new match starts at 0 s, **unverified**;
check it on the kick-offs (the app's Video sync, or stills and `matchcut offset`). Until then every
part says so.

### Event tables

A table with one row per event and the flat columns of a Wyscout-style event store (`id`,
`match_id`, `match_period`, `video_timestamp`, `primary_type`, `secondary_types`, `x`, `y`,
`team_id`, `possession_id`, ...), exported from a database client as JSON (a list of rows, or a
client's `{"<query>": [rows]}`) or CSV. Locations kept in metres are turned back into Wyscout units;
tag columns may be lists or text joined with `|`. One match per table.

### Set pieces

By default a set piece is every possession that starts from a corner, a free kick or a penalty
(rule A). A club can use its own definition instead: a Python module at `private/set_piece_rules.py`
(git-ignored) defining `RULES_NAME` and `situations(md)` (see `matchcut/model/set_pieces.py`). It is
used whenever it is there; `--rules provisional` forces rule A.

### Events from a ClickHouse store

`matchcut cut <id> --source clickhouse` reads the events from a Wyscout-style ClickHouse store
(read-only account in `.env`, see `.env.example`). Locations kept in metres are turned back into
Wyscout units and the newest version of each event is kept, so the store and the files give the
same events.

## Data and privacy

Nothing about a match is versioned: Wyscout files, manifests (they hold this computer's paths), the
analyst's extensions and the outputs stay in git-ignored folders (`data/`, `outputs/`, `private/`).
`scripts/git_guard.py install` adds git hooks that refuse private paths, match data and media, and
any term listed in `private/leak_terms.txt`.

## Origin

matchcut is the match-cutting part of the
[performance analysis platform](https://github.com/martimjesus00/performance-analysis-platform)
(its decisions D-007, D-016, D-017 and D-018), published as a tool of its own. From the same events
and rules it gives exactly the platform's parts, every column of every part (the platform can also
place the ball from tracking data).

## Licence

All rights reserved; published for viewing only (see [LICENSE](LICENSE)). No event, tracking or
video data is included.
