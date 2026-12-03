# W7900 dashboard (phase 4)

One phone-first page for the whole W7900, served by the compute broker itself at `/` (same port as the API).
Plan: [plans/2026-12-03-compute-broker-phases-2-4.md](plans/2026-12-03-compute-broker-phases-2-4.md), task C.
Screenshots: `docs/screens/w7900-dash/` (390x844 `m-*.png`, 1280x800 `d-*.png`).

Stack: vanilla JS ES modules, hand-written SVG charts, no build step, no CDN. HyCross theme (tokens copied
from the building-new-apps skill). Installable PWA; the service worker cache name is the content hash of the
shell, so a broker restart after an edit ships the new files. Strict CSP (no inline script or style).
Polling: `GET /status` every 5 s (paused while the tab is hidden), live / numbers stale / offline pill.
All paths are relative, so it works behind any path prefix.

## Screens and where each number comes from

| Screen | What | Source |
|---|---|---|
| Now | Box state in words (Awake / Asleep / Not sure) | `GET /status` -> `box.box` (Jetson compute status) |
| | UPS line | `status.ups` (hub snapshot) |
| | Live tiles: GPU busy, GPU power, GPU temp, CPU, memory, VRAM (tap = that graph) | `status.vitals` = hub snapshot `box.vitals` (null while asleep) |
| | Who is using it: Release, +1 h, Pin, Resume, Cancel | `status.leases` merged with `GET /queue` (queued, paused); `POST /leases/<id>/renew`, `DELETE`, `/pin`, `/resume` |
| | Sleep when idle: On / Test only / Off, countdown, blockers | `status.idle`; `POST /idle` |
| | Wake now (asleep) / Keep awake + Sleep now (awake) | `POST /box/wake`, `POST /box/sleep` |
| Calendar | Week grid, Saturdays shaded, add and cancel | `GET /bookings?from&to`, `POST /bookings`, `DELETE /bookings/<id>` (task A) |
| History | Range 24 h / 7 d / 30 d / 90 d, 11 figures, each with an (i) note on how it is derived | `GET /history`, `GET /usage` |
| Log | Usage log (kind chips, search, Older) and Scheduler decisions | `GET /log`, `GET /decisions` (task B) |

Panels whose route answers 404 (bookings, queue, decisions before tasks A and B are deployed) show a plain
empty state; the Book button is hidden then.

History figures: awake / asleep strip; GPU busy; CPU busy (7 d max); CPU load average; power (GPU and wall);
GPU temperature; memory and VRAM (7 d max); lease timeline per caller; hours per caller; awake vs in-use hours
per day; wakes and sleeps per day. Every chart has axis labels with units and a tap or hover readout.
Times are shown in the broker's zone (`BROKER_TZ`, default Asia/Kolkata), not the phone's.

## Data

- `sample` (idle.tick, per minute, 7 days) is the awake / GPU / load / lease-count source.
- `vital(ts, json)`: a 60 s ticker stores the hub's box vitals (gpu busy / power / temp junction / VRAM,
  CPU util / temp, memory used, UPS wall watts). 7 days.
- `hour(ts, awake_min, samples, gpu_avg, gpu_max, load_avg, load_max, power_avg, temp_max, leases_max, wakes, sleeps, wall_avg)`:
  rolled up every 10 min from the last 3 hours (idempotent upsert, whole 7 days at start-up), kept 400 days.
  `wakes` / `sleeps` are state changes between consecutive known samples. `power_avg` is GPU power, `wall_avg` the UPS reading.
- `/history`: `step_s` 60 (24 h), 600 (7 d, means), 3600 (30 d, 90 d from `hour`; vram / cpu / mem are null there).
- `/usage`: hours per caller = lease `ready_at` to `ended_at` (or now), clipped to the range; overlapping leases each count.
  Per-day totals use local days; spans feed the lease timeline (cap 500).
- `/log?n=&kind=&q=&before=` -> `{rows: [{id, ts, kind, who, detail}], kinds, next}`; `q` is a literal substring.

## Controls

- `POST /box/wake {minutes, what?}`: a `user: true` lease with priority `owner`, who `owner (dashboard)`. Refused with 409 `exclusive_held` while an exclusive lease holds the box (the box is up anyway, and an
  owner lease queued behind it would make the scheduler pause that job).
- `POST /box/sleep {confirm: true, force?}`: refused 400 without confirm; 409 `leases_active` (with the lease list)
  while any lease is waiting / waking / ready / queued / paused unless `force`; otherwise `Jetson.human_sleep()`
  = the Jetson's human `POST /api/control/hibernate` (this also sets the Jetson's manual wake hold: that is what a
  human hibernate means there). Logged as `owner_sleep`. Jetson refusal -> 502 with its words.

## Files

`src/compute-broker/compute_broker/`: `history.py` (tables, rollup, series, usage), `routes_dash.py` (`install(app)`,
`/status`, `/history`, `/usage`, `/log`), `static.py` (files, hash, CSP), `boxctl.py`; `jetson.py` gained `human_sleep`.
`src/compute-broker/web/`: `index.html`, `sw.js`, `manifest.webmanifest`, `icons/`, `css/` (tokens, base, app, now, cal, hist, log),
`js/` (app, api, ui, fmt, now, controls, leases, idle, cal, calform, hist, charts, charts2, chartkit, log).
`run.py` has one added line: `routes_dash.install(app)`. Deploy must copy `web/` next to `compute_broker/`.
Tests: `tests/test_dash.py`, `tests/test_code_size_broker.py`; demo with seeded data and stand-ins for the
bookings / queue routes: `python3 tests/dash_seed.py` (local only).
