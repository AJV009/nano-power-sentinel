# Compute broker, phases 2 to 4: build plan (3 Dec 2026)

Replaces the outline in `2026-12-02-compute-broker-phases-2-3.md`. Spec: [COMPUTE-BROKER.md](../COMPUTE-BROKER.md).
Owner decisions (3 Dec): the Saturday cut is unpredictable, so **no booking may start or run on a
Saturday (IST)**; asking for the box right now on a Saturday is allowed. Build all phases without
waiting. Phase 4 (new): one dashboard for the whole W7900 with controls, logs and usage graphs,
in the app drawer.

## Rules for every task

- Code lives in `src/compute-broker/`. Stdlib only, Python 3.9 (pvt). No file over 300 lines. Short docstrings.
- The broker is pluggable. A feature module exposes `install(app)`, which calls `app.store.ensure(SCHEMA)`,
  appends route callables to `app.routes` and `(period_s, fn(now))` pairs to `app.tickers`. Read the docstring
  of `compute_broker/web.py` (route signature, `Raw`) and `store.py` (`ensure`, `add_columns`, `run`, `rows`).
  `run.py` gets one `install` line per module, nothing else.
- `app` fields: `store, jetson, hub, leases, idle, clock, cfg, notifier, routes, tickers`.
- Every time-dependent function takes `now`. Tests drive a fake clock and the fakes in `tests/broker_fakes.py`.
- Tests are plain scripts like `tests/test_broker.py` (the `check(name, got, want)` style), run with
  `python3 tests/<file>.py`, ending "ALL PASS". Real HTTP against a broker on a random local port.
- **Never touch anything live**: no ssh, no call to pvt, the Jetson, the hub or the box, no `w7900` command,
  no systemctl. The box is doing someone else's heavy work. Deploy is done by the orchestrator.
- Do not edit files another task owns (listed per task). Shared files: only the one `install` line in `run.py`.
- Time zone: `cfg["tz"]` (`BROKER_TZ`, default `Asia/Kolkata`), via `zoneinfo`.
- No private identifiers in code or tests (no real IPs, MACs, user names; use `owner`, `10.0.0.x`).

## Phase 2: bookings (task A)

Owns: `compute_broker/bookings.py`, `compute_broker/calrules.py`, `compute_broker/routes_bookings.py`,
`client/` (the CLI), `tests/test_bookings.py`, `scripts/install-w7900-cli.sh`. May add one blocker to `idle.py`.

- Table `booking(id, who, what, priority, start, minutes, repeat, exclusive, state, lease_id, reason, created)`.
  `repeat` is `""`, `daily`, `weekdays` or `weekly`. `priority` is `low`, `normal`, `high` or `owner`.
  States: `booked`, `active` (its lease exists), `done`, `cancelled`, `missed` (the wake was refused for good).
- `calrules.py` (pure): `is_saturday(ts, tz)`, `spans_saturday(start, minutes, tz)`,
  `next_start(start, repeat, tz)` (daily skips Saturday; weekdays = Mon to Fri), `next_free(start, minutes, tz)`
  (the same clock time on the next day that is not Saturday), `blocked(frm, to, tz)` -> the Saturdays in a range
  as `[{start, end, kind: "saturday", label}]`.
- `POST /bookings {who, what, start (epoch), minutes, priority?, repeat?, exclusive?}` -> the booking.
  Refusals are 409 `{"error", "code", "next_free"}`: `saturday` (starts on or runs into a Saturday; weekly on a
  Saturday too), `past` (start more than 60 s ago), `clash`.
- Clash rule: two bookings clash only when they overlap in time and at least one is `exclusive`. Higher priority
  wins: the loser is the newcomer (refused) or, when the newcomer ranks higher, the existing one (state
  `cancelled`, reason "bumped by <id>", its owner gets a notify-hub `info` push). Equal priority: first booked
  wins. A repeating booking is checked for its next 14 occurrences.
- `GET /bookings?from=&to=` -> `{"bookings": [...occurrences in range, repeats expanded, each with "start",
  "end", "series": id], "blocked": [...]}`; default range now to now + 7 days. `GET /bookings/<id>`.
  `DELETE /bookings/<id>` cancels (a repeating one: the whole series).
- Ticker (30 s): a `booked` booking whose start is within 5 min becomes a lease
  (`app.leases.create(who, what, minutes + 5, now, priority)`), state `active`. A repeating booking spawns the
  lease and moves its own `start` to `next_start`, staying `booked`; the fired occurrence is recorded as a
  separate `active` row with `repeat=""`. When the lease ends -> `done`; when it is refused -> `missed`
  with the reason and an `action` push "Booking missed". A booking found more than 15 min late (broker was down)
  is `missed`.
- Idle blocker: "a booking starts in N min" when the next booking starts within 60 min (`idle.evaluate` gets an
  optional argument; keep its existing callers working).
- CLI: turn `client/w7900` into a package `client/w7900_cli/` (each file under 300 lines) that
  `scripts/install-w7900-cli.sh` packs into ONE executable file with `python3 -m zipapp -p "/usr/bin/env python3"`.
  Keep `client/w7900` runnable from the repo as a 5-line launcher. All existing commands, exit codes and output
  stay byte-compatible (tests/test_broker.py and tests/broker_http_checks.py call it; keep them passing).
  New: `w7900 book --at WHEN --for 2h --why TEXT [--repeat daily|weekdays|weekly] [--priority P] [--exclusive]
  [--who W]`, `w7900 bookings [--json]`, `w7900 unbook <id>`. WHEN: `HH:MM` (today, or tomorrow if past),
  `today HH:MM`, `tomorrow HH:MM`, `mon..sun HH:MM`, `YYYY-MM-DD HH:MM`, `+90m` / `+2h`; local time.
  A refusal prints the reason and the next free time, exit 2.
- Update `skill/SKILL.md` (booking section, Saturday rule) and `docs/COMPUTE-BROKER.md` (phase 2 section).

## Phase 3: queue and the Claude scheduler (task B)

Owns: `compute_broker/queue.py`, `compute_broker/scheduler.py`, `compute_broker/guard.py`,
`compute_broker/claude_run.py`, `compute_broker/routes_queue.py`, `scheduler/PROMPT.md`,
`tests/test_queue.py`. May edit `leases.py` (keep it under 300 lines; move helpers out if needed).

- Lease gets columns (via `store.add_columns`): `exclusive INTEGER`, `checkpointable INTEGER`, `pause_cmd TEXT`,
  `resume_cmd TEXT`, `pinned INTEGER`, `paused_at REAL`. `POST /leases` accepts `exclusive`, `checkpointable`,
  `pause_cmd`, `resume_cmd`. Defaults keep today's behaviour exactly: a plain lease is shared and never queued
  unless an exclusive lease holds the box.
- New lease states: `queued` (cannot start yet) and `paused`. Both count as active for expiry. A lease is
  `queued` instead of woken when (a) it is exclusive and another lease is ready/waking/waiting, or (b) an
  exclusive lease is ready/waking/waiting. A queued lease's `until` clock starts when it is granted, not when asked.
- `queue.py`: `Queue(app)`; `on_change(now)` is called when a lease is created, ends, or is released (hook from
  `Leases`: an optional `on_change` callable attribute, called after those transitions). Deterministic rule
  first: grant queued leases in priority order (`owner` > `high` > `normal` > `low`), then oldest first, as long
  as rule (a)/(b) allows. Granting = the normal wake path.
- The Claude session runs only for a real conflict: a queued lease outranks a ready one that blocks it, or two
  queued leases of equal priority both want exclusive. Never on a timer. At most one run at a time; a second
  conflict during a run is picked up when it finishes.
- `claude_run.py`: `decide(state: dict, timeout=120) -> dict | None`. Runs the command in `cfg["scheduler_cmd"]`
  (`BROKER_SCHEDULER_CMD`, default empty = scheduler off, deterministic only) with the prompt on stdin
  (`scheduler/PROMPT.md` + the state JSON) and parses the last JSON object in stdout. Any failure -> None.
  Runs in its own thread so the ticker never blocks. Tests use a fake command (a tiny script that prints JSON).
- Decision JSON: `{"grant": [ids in order], "pause": [ids], "ask_owner": "text or null", "reasons": "..."}`.
- `guard.py` (pure): `check(decision, state, cfg) -> (ok_decision, rejected: [(what, why)])`. Fixed rules:
  unknown ids dropped; pause only a `ready` lease that is `checkpointable`, has a `pause_cmd`, is not `pinned`,
  is not priority `owner`, whose `who` matches none of `cfg["protected"]` (`BROKER_PROTECTED`, comma list of
  substrings, default `trading,algo`), and only for a queued lease of strictly higher priority. A rejected
  pause falls back to the deterministic rule (the newcomer stays queued) and, if `ask_owner` is set or anything
  was rejected, one `action` push "W7900 queue needs you".
- Pausing: run `pause_cmd` through `cfg["box_ssh"]` (`BROKER_BOX_SSH`, default empty = cannot pause, guard
  rejects) as `<box_ssh> <pause_cmd>` with a 60 s timeout via an injectable runner; on success the lease is
  `paused` (its remaining time is frozen), the queued lease is granted. When the pre-empting lease ends, run
  `resume_cmd` and set the paused lease back to `ready` with its remaining time. A failed pause leaves
  everything as it was and is logged.
- Table `decision(id, ts, trigger, state_json, decision_json, applied_json, rejected_json, source)`;
  `source` is `rule` or `claude`. Every decision is stored and also written to the usage log (`kind="decision"`).
- Routes: `GET /queue` -> `{"queued": [...], "paused": [...], "running": bool}`; `GET /decisions?n=50`;
  `POST /leases/<id>/pin {pinned: bool}`; `POST /leases/<id>/resume` (owner undo: resume a paused lease now;
  the lease that pre-empted it goes back to `queued` if it is exclusive).
- `scheduler/PROMPT.md`: the job, the state format, the decision format, the fixed rules it must respect,
  "answer with one JSON object only".
- `Leases._public` returns the new fields; `GET /leases?all=1&from=&to=` returns ended leases too (for the
  dashboard timeline), newest first, capped at 500.
- Update `docs/COMPUTE-BROKER.md` (phase 3 section) and `skill/SKILL.md` (exclusive / checkpointable leases).

## Phase 4: the dashboard (task C)

Owns: `compute_broker/history.py`, `compute_broker/routes_dash.py`, `compute_broker/static.py`,
`compute_broker/boxctl.py`, `web/` (all front-end files), `tests/test_dash.py`, `tests/test_code_size_broker.py`.
Follow the owner's `building-new-apps` skill (read
`references/theme.md`, `structure.md`, `pwa-live.md`; copy `assets/tokens.css`, `base.css`,
`test_code_size.py`). HyCross theme, phone first (412 px), vanilla JS ES modules, no build step, installable PWA
with the skill's cache recipe. Look at `src/ups-dash/` in this repo for the look of the existing power dashboard.

- Served by the broker itself at `/` (same port; files under `web/`, with `static.py` returning `Raw`).
  API paths stay where they are; everything the page needs is also under `/api/...` aliases only if needed.
- Screens (bottom tabs): **Now**, **Calendar**, **History**, **Log**.
  - Now: box state in plain words, UPS line, live GPU / CPU / memory / temperature / power from the hub
    snapshot (`GET /status` gains `vitals`), active leases (who, what, time left, Release, +1 h), queue and
    paused leases (Pin, Resume), idle mode switch (on / dry / off) with the blockers in plain words and the
    countdown, and controls: **Wake now** (a `user: true` lease, length picker 1 h / 4 h / 8 h),
    **Keep awake**, **Sleep now**.
  - Calendar: week view with bookings, Saturdays shaded "no bookings (power cut day)", add-booking sheet, cancel.
  - History: range 24 h / 7 d / 30 d / 90 d. Graphs: awake vs asleep timeline, GPU busy %, CPU load, power draw
    and temperature when present, lease timeline (one row per caller), hours used per caller (bar), wake and
    sleep counts per day. Each figure says how it is derived (tap for the note).
  - Log: the usage log with a kind filter and search, plus the scheduler decisions (reasons, what was rejected).
- `history.py`: the per-minute sample (written in `idle.tick`) only keeps 7 days. Add a table
  `hour(ts, awake_min, samples, gpu_avg, gpu_max, load_avg, load_max, power_avg, temp_max, leases_max)` rolled up
  from samples by a ticker (every 10 min, idempotent upsert of the last 3 hours), kept for 400 days.
  Extend the sample with what the hub snapshot offers (GPU power, temperature, VRAM, CPU temp, memory) by
  wrapping, not editing, `idle.py`: a 60 s ticker of its own that writes a second table
  `vital(ts, json)` (7 days). Routes: `GET /history?range=24h|7d|30d|90d` -> `{"points": [...], "step_s"}`
  (minutes for 24 h, 10-minute means for 7 d, hours beyond), `GET /usage?range=` -> hours per caller and per
  day from the lease table, `GET /log?n=&kind=&q=&before=`.
- `boxctl.py`: `POST /box/sleep {confirm: true, force?: bool}` -> asks the Jetson's human hibernate
  (read `src/ups-dash/ups_dash/control.py` and `server.py` for the exact route and body; add a `human_sleep()`
  method to `compute_broker/jetson.py`). Refused with 409 `leases_active` while any lease is active unless
  `force` is true. Logged as `kind="owner_sleep"`. `POST /box/wake {minutes}` is just a `user: true` lease.
- Until tasks A and B land, their routes may be missing: every panel must render an empty state on 404.
  Contract for those routes is in the two sections above.
- `tests/test_dash.py`: every new route against a real local broker with the fakes; `/` serves the page;
  the service worker and manifest have the right content types; rollup math on a hand-made sample set.
- Write `docs/DASHBOARD-W7900.md` (screens, each number's source, files).

## Integration (orchestrator)

Review each task, run all tests, headless Playwright at 390×844 and desktop, deploy to pvt
(`scripts/deploy-broker.sh`), app drawer entry, Gatus, URLS.md, BUILD-LOG, fresh review agent.
