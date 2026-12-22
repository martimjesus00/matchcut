# How matchcut cuts a match

Every number below is a setting in `config/settings.json` (key in brackets); the code has none of
its own. Decision numbers (D-0xx) are those of the
[performance analysis platform](https://github.com/martimjesus00/performance-analysis-platform),
where these rules were decided and tested.

## Data and clocks

* **Events**: Wyscout files (`events.json`, optional `match.json`), or the same columns from a
  ClickHouse store. Locations are Wyscout units, 0-100 in the attacking direction of the team that
  acted; in metres the team frame is depth `d = x * length / 100` from the team's own goal line
  [`pitch.length`, `pitch.width`].
* **Video clock** (D-008): every time is on Wyscout's video clock (`videoTimestamp`, `video_s`).
  Time in the match video file = `(video_s - offset_s) / (1 + offset_rate)`, from the match manifest,
  where `matchcut offset` records what was checked on stills (D-015).

## Possessions and phases

Each Wyscout possession gets one origin, and every event and instant of it a phase:

* **Set piece**: inside a set-piece situation. Rule A (D-007, the default): every possession that
  starts from a corner, a free kick or a penalty, as a whole [`phases.set_piece_types`,
  `phases.set_piece_possession_tags`]. A private rules module replaces rule A where it is installed
  (`private/set_piece_rules.py`); it may also give some restarts a phase of their own (penalties,
  shown as *Penalty for* / *Penalty against*). Inside a situation the set piece belongs to the team
  that took it, whoever has the ball.
* **Transition** (D-016): the first 10 s [`phases.transition_s`] of every possession won in open
  play: a duel won, an interception, a loose ball, the goalkeeper's catch, or a possession Wyscout
  tags as a transition [`phases.transition_start_types`]. A possession that starts with a restart
  (goal kick, throw-in, free kick, corner, kick-off) begins no transition.
* **Kick-offs**: Wyscout does not tag them. A kick-off is the first possession of a period, or the
  first after a goal, that starts with a pass from the centre spot [`phases.kick_off_spot` ±
  `phases.kick_off_spot_tolerance`, Wyscout units]: a restart.
* **Organised offensive phase**: the rest of the possession.
* **Lone restarts** (D-018): a goal kick won straight away by the opponent, or a penalty that goes
  straight out of play, has no Wyscout possession; each becomes a possession of the kicking team that
  starts with that restart (a lone goal kick is a static build-up, a lone penalty keeps its phase).

## The cut (D-017)

1. The match is read every 0.2 s [`parts.grid_hz`] through each period, from its first event to
   its last plus 2 s [`possessions.last_event_hold_s`]. At each instant the ball belongs to the
   possession of the last event, until the next event and for at most 10 s
   [`possessions.max_event_gap_s`], unless that event stopped play (a game interruption, a foul,
   an offside) [`possessions.dead_ball_after`].
2. Each team gets its moment at each instant: its own phase when it has the ball (organised
   attack, attacking transition, attacking set piece, or a phase of its own *for*), the mirror of
   the opponent's otherwise (organised defence, defensive transition, defending set piece, *against*).
   Dead ball and play without a possession belong to no moment.
3. Organised attack and defence carry the ball's third in the attacking team's frame: build-up below
   35 m [`moments.build_up_max_m`], progression below 70 m [`moments.progression_max_m`], finishing
   beyond. For the defending team the same thirds are named the opponent's third, the middle third
   and its own third. The ball's place is a straight line between the locations of consecutive events.
4. A third that lasts less than 1 s [`parts.min_third_s`] inside a stretch joins the longer of its
   neighbours (no flicker at a line).
5. A part ends at every change of moment, third or possession; a gap without a possession shorter
   than 1 s [`parts.bridge_gap_s`] does not end it; parts shorter than 1 s [`parts.min_seconds`]
   are dropped.
6. Each part keeps its period, its match clock and how its possession started. On the page it can be
   widened by 2 s [`page.extend_step_s`] per click, up to 30 s on each side [`page.max_extend_s`];
   the widened part is what the timeline exports.
