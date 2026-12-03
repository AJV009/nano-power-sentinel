# Compute broker, phase 1: implementation plan

**Goal:** any machine or app can ask for the W7900 ("I need it for 2 h"), the box wakes, the caller
releases it, and the box hibernates by itself after 30 min with nobody using it.

**Architecture:** three small pieces, each safe without the others. The Jetson (ups-dash) gets two new
actions with their own safety rules. box-agent reports who is using the box. A broker on the hub host
keeps leases, a usage log and the idle rule, and only ever asks the Jetson.

**Tech stack:** Python stdlib only (`http.server`, `sqlite3`, `urllib`), Python 3.6-compatible on the
Jetson and the box, 3.9 on the hub host. Tests are the repo's plain scripts (`python3 tests/test_x.py`,
`check(name, got, want)`, exit 1 on failure).

**Spec:** [../COMPUTE-BROKER.md](../COMPUTE-BROKER.md)

## Global constraints

- No code file over 300 lines; short docstring on every module and public function.
- No private identifiers in this repo: Jetson `10.0.0.10`, box `10.0.0.20`, hub `hub.example.ts.net`.
- Nothing here weakens `/api/control/*`, the sentinel, the governor or the park. The sentinel is not edited.
- If the broker or the hub host is down, the box stays as it is.
- Phone notifications go through notify-hub (service `ups`), never raw ntfy.
- Idle sleep ships in **dry** mode (logs "would sleep") and is switched on after one verified cycle.

## Decisions added while planning (not in the spec)

| Decision | Why |
|---|---|
| A wake refused for a passing reason (on battery, below the gate, parked) leaves the lease **waiting**; the broker retries every 30 s | after an outage the box is below the gate for ~2 h; a caller should queue, not fail |
| Input idle is measured by box-agent watching `/dev/input/event*` timestamps (unit gets `SupplementaryGroups=input`) | works on Wayland and X11, does not depend on the desktop setting logind's IdleHint |
| CPU load counts as activity (`load1` and `load15` under 0.7 to be idle) | a CPU-only job in a detached ssh/tmux has no GPU use and no typing |
| A `sleep` block inhibitor (`systemd-inhibit`) blocks idle sleep | a one-line way to keep the box up by hand |
| `idle on / off / dry` switch on the broker | a kill switch that needs no deploy |
| Lease marker files on the box (`jobs`) are dropped | the lease table already knows; nothing reads the files |
| Broker port **8812**, bound to localhost, published with `tailscale serve` | free on the hub host |

## Interfaces (the contract between tasks)

**box-agent `GET /activity`**, and the same object as `activity` inside `GET /vitals`:

```json
{"ts": 1.0, "input_idle_s": 12.3, "input_devices": 4,
 "sessions": [{"id": "3", "user": "u", "type": "wayland", "remote": false, "tty": null, "idle_s": 12.3}],
 "tty_idle_s": 900.0, "user_idle_s": 12.3,
 "load1": 0.2, "load15": 0.1, "gpu_busy_pct": 0, "gpu_procs": [{"pid": 1, "comm": "python"}],
 "inhibited": false, "errors": []}
```

`user_idle_s` = min(`input_idle_s`, `tty_idle_s`); a value that cannot be measured is `null` and
`user_idle_s` is then `null` too (unknown is never "idle").

**Jetson**

| Call | Body | Answers |
|---|---|---|
| `GET /api/compute/status` | | `{"box": "awake", "ssh": true, "can_wake": null or "<refusal>", "can_sleep": null or "<refusal>", "hold": bool, "charge": 53.0, "wake_gate": 85.0}` |
| `POST /api/compute/wake` | `{who, why, user?}` | 200 `{"ok": true, "sent": true}` (or `"already": "awake"`); 409 `{"ok": false, "refused": "<code>", "detail": "...", "transient": bool}` |
| `POST /api/compute/sleep` | `{who, why}` | 200 `{"ok": true}`; 409 as above |

Refusal codes. Wake: `ups_unreadable`, `on_battery`, `output_off`, `parked`, `below_gate` (all transient),
`held` (not transient; lifted by `user: true`), `other_os` (not transient). Sleep: `not_awake`, `other_os`,
`on_battery`, `ups_unreadable`, `parked`, `cut_in_flight`, `no_activity_report`, `user_active`, `inhibited`.

**Broker** (hub host, `127.0.0.1:8812`): `POST /leases {who, what, minutes, priority?, user?}` →
`{"id", "state"}`; `GET /leases/<id>`; `POST /leases/<id>/renew {minutes}`; `DELETE /leases/<id>`;
`GET /status`; `GET /health`; `POST /idle {mode: on|off|dry}`. Lease states: `waiting` (with `reason`),
`waking`, `ready`, `refused` (with `reason`), `ended` (with `how`: released / expired).

---

## Task 1: Jetson, the `idle` cause

**Files:** modify `src/ups-dash/ups_dash/{events,states,cause,boxpoll,notify_events_states}.py`;
test `tests/test_compute.py` (new).

- [x] Move `CAUSE_*`, `MANUAL_CAUSES`, `CAUSE_LABEL` from `states.py` to `events.py` (states.py is at 298
  lines; it re-exports events). Add `CAUSE_IDLE = "idle"`, in `MANUAL_CAUSES`, label
  "it was idle, so the compute broker put it to sleep". `_manual_short(CAUSE_IDLE)` = "Box asleep (idle)".
- [x] New events `COMPUTE_WAKE = "compute_wake"`, `COMPUTE_SLEEP = "compute_sleep"`,
  `COMPUTE_REFUSED = "compute_refused"` in the catalog (severity ok, priority low, notify off).
- [x] `cause.recover_from_store`: `COMPUTE_SLEEP → CAUSE_IDLE`. `boxpoll._box_state`: an `idle` cause reads
  `hibernated` like `self_sleep`.
- [x] `notify_events_states`: entering `MANUAL_DOWN` with cause `idle` sends no push (the broker sends one).
- [x] Tests: classify gives `(MANUAL_DOWN, "Box asleep (idle)")`; intent `idle` then silence → `idle`;
  restart recovery from a `compute_sleep` event → `idle`; a resume line after it → `None`; an outage that
  starts after an idle sleep leaves the cause `idle`.

## Task 2: Jetson, the compute actions

**Files:** create `src/ups-dash/ups_dash/compute.py`; modify `server.py` (route `GET /api/compute/status`,
`POST /api/compute/<action>`), `settings.py` (`COMPUTE_IDLE_SEC`, env `UPS_DASH_COMPUTE_IDLE_SEC`, default
1800); test `tests/test_compute.py`.

- [x] `can_wake(snap, hold, user=False) -> (code, detail, transient) or None`, pure, in the order of the
  refusal list above. `below_gate` compares `ups.charge` with `tunables.wake_charge_pct`.
- [x] `can_sleep(snap, idle_floor) -> (code, detail, transient) or None`, pure. `user_active` when
  `activity.user_idle_s` is `null` or below the floor.
- [x] `handle(action, body, collector, store) -> (payload, http_status)`: wake sends the magic packet
  (`control.magic_packet`), clears the hold only with `user: true`; sleep declares intent `CAUSE_IDLE`,
  stores `COMPUTE_SLEEP`, calls `control.box_hibernate`, places **no** hold. Every refusal stores
  `COMPUTE_REFUSED {action, who, why, refused}`.
- [x] `status(collector)`: the table row above; `ssh` is a 1 s TCP connect to the box's port 22.
- [x] Tests, one per refusal code plus: wake while the `box_absent` episode is open succeeds (the gap in
  spec §1); wake with a hold needs `user: true` and then clears it; sleep places no hold; the six
  invariants of spec §3 each have a named check.
- [x] Review-focus tests: `{}` body (no who/why) is accepted and logged as `who: "?"`; a non-JSON body;
  the snapshot being `None` just after a restart (wake refuses `ups_unreadable`, never raises).

## Task 3: box-agent, `/activity`

**Files:** create `src/box-agent/box_agent/{activity.py,inputwatch.py}`; modify `web.py` (route),
`vitals.py` (`"activity"` key), `src/box/systemd/box-agent.service` (`SupplementaryGroups=input`),
`__init__.py` (version bump); test `tests/test_activity.py` (new).

- [x] `inputwatch.InputWatch(root="/dev/input", sys="/sys/class/input")`: a daemon thread that selects on
  keyboard/pointer event devices (capabilities `key` or `rel` non-zero), stamps `last_input`, rescans every
  60 s, survives a device vanishing. `idle_s(now)` is `None` until a device could be opened.
- [x] `activity.block(now=None, run=subprocess.run)`: sessions from `loginctl` (class `user` only), tty idle
  from the tty's atime, `/proc/loadavg`, `/dev/kfd` holders from `/proc/*/fd`, block inhibitors from
  `systemd-inhibit --list`. Every probe is wrapped: a failure adds to `errors` and yields `null`.
- [x] Tests with fake `/dev/input`, `/proc` trees and a fake `run`: parsing, the `min` rule, `null`
  propagation, a `delay` inhibitor not counting, a greeter session not counting.

## Task 4: the broker

**Files:** create `src/compute-broker/run.py`, `src/compute-broker/compute_broker/{__init__,config,store,
jetson,leases,idle,web,notify}.py`, `src/compute-broker/compute-broker.service`, `scripts/deploy-broker.sh`;
test `tests/test_broker.py` (new, fake Jetson + fake hub HTTP servers on localhost).

- [x] `store.Store(path)`: tables `lease(id, who, what, priority, asked, until, state, reason, ready_at,
  ended_at, how, user)`, `log(ts, kind, who, detail)`, `sample(ts, json)`, `kv(k, v)`.
- [x] `jetson.Jetson(url)`: `status()`, `wake(who, why, user)`, `sleep(who, why)`; never raises, a network
  error is `{"ok": False, "refused": "jetson_unreachable", "transient": True}`.
- [x] `leases.Leases(store, jetson)`: `create`, `get`, `renew`, `release`, `tick(now)` (expire, retry
  `waiting` every 30 s, `waking → ready` when `status().box == "awake"`; `waking` for over 5 min goes back
  to `waiting` with reason `no_response`).
- [x] `idle.Idle(store, jetson, hub_url, cfg)`: `tick(now)` once a minute; reads the hub's `/api/now` and
  `/api/mirror`; conditions of spec §2c plus the load and inhibitor rules; `idle_since` resets on any
  failed or unknown condition and on a stale hub (last push over 30 s); modes on / off / dry.
- [x] `web`: the API table above; `GET /status` = box, leases, idle (mode, since, blockers), last 50 log rows.
- [x] `notify`: "W7900 asleep (idle)" routine; "W7900 wake refused" action (not for transient refusals);
  "Lease over, GPU busy" info.
- [x] Tests: lease life cycle; waiting → ready when the fake Jetson stops refusing; expiry; idle timer
  resets on input, on a lease, on GPU load, on a stale hub, on Windows; dry mode never calls sleep; a
  refused sleep is logged once per reason, not every minute.
- [x] Review-focus tests: two leases, one released, box stays leased; renew of an ended lease is an
  error; broker restart keeps leases and restarts the idle timer from zero; `minutes` missing or absurd
  (0, 100000) is rejected with a clear message.

## Task 5: the `w7900` command and the skill

**Files:** create `src/compute-broker/client/w7900` (one self-contained stdlib script),
`src/compute-broker/skill/SKILL.md`, `scripts/install-w7900-cli.sh`.

- [x] `up --for 2h --why "…" [--who X] [--user] [--wait 20m | --no-wait]`, `release [id]`, `renew --for`,
  `status`, `run --for … --why … -- cmd`, `idle on|off|dry`. Broker URL from `$W7900_BROKER`, else
  `~/.config/w7900/broker`. The last lease id is kept in `~/.cache/w7900/lease`.
- [x] Exit codes: 0 ready, 2 refused, 3 still waiting at the `--wait` limit, 4 broker unreachable.
- [x] `run` releases on exit and on SIGINT/SIGTERM, and returns the command's exit code.
- [x] The skill: when to use, the three commands, never a raw wake call.

## Task 6: deploy and verify live

- [x] Jetson: `scripts/deploy.sh`, restart ups-dash when no outage is in flight; `curl /api/compute/status`.
- [x] Box (once awake): deploy box-agent, add the `input` group line to the unit, check `/activity` while
  typing and after sitting still.
- [x] Hub host: `scripts/deploy-broker.sh`, user unit, `tailscale serve --https=8812`, app-drawer
  `internal` entry, `URLS.md`, a Gatus check on `/health`.
- [x] End to end on the real box: `w7900 up` from asleep; `w7900 release`; watch a dry idle cycle say
  "would sleep" after 30 min; switch idle on; watch one real idle sleep; wake it with a lease again.
- [x] `shadow-job` and `morning-job`: nothing live to move (timers disabled; see IDEAS.md row A′).
- [x] Docs: BUILD-LOG entry, COMPUTE-BROKER.md status → built, IDEAS.md row A, README pointer.

## Review focus

1. A lease is asked for while the box is recovering below the gate: it waits and becomes ready by itself.
2. The owner is typing and no lease exists: the box is never slept (covered in tasks 2 and 4).
3. The hub's copy of the snapshot is stale or the Jetson is unreachable: no sleep, leases wait.
4. The box is on Windows: never slept, a lease is refused with a clear reason.
5. An outage during a lease: the governor hibernates it, the sentinel wakes it, the lease is still there.
