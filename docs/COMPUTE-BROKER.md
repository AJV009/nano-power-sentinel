# The W7900 on demand: compute broker

**Status:** phases 1 to 4 live on pvt (3 Dec 2026): leases, idle sleep (30 min), bookings, queue + Claude scheduler (pausing jobs still off), dashboard at `:8812/`. Phase 1 verified on the real box; phases 2 to 4 verified against fakes plus read-only live checks.
Plans: [phase 1](plans/2026-12-02-compute-broker-phase1.md), [phases 2 and 3](plans/2026-12-02-compute-broker-phases-2-3.md).
Idea A in [IDEAS.md](IDEAS.md). Where this page and the phase 1 plan differ, the plan is what was built.

**Decided by the owner (2 Dec):**
- The broker runs on **pvt**; the Jetson keeps every safety rule.
- **30 min idle** before auto-hibernate.
- **The owner's own activity counts** (keyboard/mouse, ssh, a Windows session) with no booking needed.
- **Phase 1** = requests, the skill, logs and idle sleep. Calendar bookings come in phase 2, the Claude
  scheduler in phase 3.

## 1. What exists, and the gap

- The Jetson dashboard has `POST /api/control/wake` and `/hibernate`. Both sit behind `control.interlock()`,
  which **refuses while any episode is open**, and a `box_absent` episode is open the whole time the box is
  asleep. A plain `{}` wake from another machine (the trading `shadow-job` ExecStartPre does exactly this) is
  therefore refused precisely when the box needs waking; only `override` gets through, and override also
  skips the checks that matter (on battery, parked). Hibernate also sets the **manual wake hold**, which is
  right for a human and wrong for an idle sleep.
- The hub on pvt already receives the Jetson's live snapshot every 5 s (UPS, box state, vitals): the broker
  can read the box's state locally on pvt.
- box-agent on the box reports vitals (GPU busy, power, temperatures, RAM) but not *who is using it*.
- Nothing hibernates the box for being idle; nothing logs who wanted it and why.

## 2. Shape

```
 any machine / app / Claude session            pvt                                    home
 w7900 up --for 2h --why "toto"  ──lease──▶  compute-broker ──wake/sleep (tailnet)──▶ Jetson ups-dash
 w7900 release                               (leases, usage log, idle rule)            (safety rules, WoL)
                                                  ▲ reads box state + activity              │ polls
                                             ups-hub (snapshot every 5 s) ◀──uplink── box-agent /activity
```

### 2a. Jetson: two compute actions with their own rules (ups-dash)

`POST /api/compute/wake {who, why}` and `POST /api/compute/sleep {who, why}`. These are new actions, so the
human `/api/control/*` buttons keep their current meaning. Each is logged as an event.

| Action | Refused when | On success |
|---|---|---|
| wake | UPS on battery; charge below the wake gate; a park in flight; output OFF; UPS unreadable | magic packet; **clears nothing** (a human's wake hold is the human's) |
| sleep | the box is on another OS; the UPS is on battery (the governor owns that); the box reports user activity in the last 30 min | box-agent `/hibernate`; declares a new cause **`idle`** (a planned down: "Box asleep (idle)"); **no wake hold** |

A human's manual hibernate (wake hold) still beats the broker: `wake` is refused while a hold is set unless
the request says `"user": true` (a person asked, through the phone or the CLI).

### 2b. Box: who is using it (box-agent `GET /activity`)

- `sessions`: from `loginctl` (graphical / tty / ssh, with `IdleHint` / `IdleSinceHint`; KDE sets these).
- `input_idle_s`: seconds since the last keyboard/mouse input on the graphical seat.
- `gpu_busy_pct` (already sampled) and `gpu_procs`: processes holding the GPU (`/proc/*/fd` → `/dev/kfd`).
- `jobs`: lease ids the box knows are running (a lease can drop a marker file in `/run/w7900-lease/`).

ups-dash adds this block to its snapshot, so it reaches pvt through the existing uplink.

### 2c. pvt: compute-broker (user unit, stdlib Python in a uv venv, SQLite)

API on the tailnet only:

| Call | Does |
|---|---|
| `POST /leases {who, what, minutes, priority}` | records it, wakes the box if needed, returns the lease id |
| `GET /leases/<id>` | `waking` / `ready` / `refused <why>` / `ended` |
| `POST /leases/<id>/renew {minutes}` | extends a long job |
| `DELETE /leases/<id>` | releases (also expires by itself at its end time; no zombie leases) |
| `GET /status` | box state, active leases, idle timer, last 50 log lines |

**Ready** = box-agent answering + ssh port open (checked through the Jetson, which is on the LAN).

**Idle rule** (every minute): sleep when **all** of these have held for **30 min**:
- no active lease;
- GPU busy < 5 % and no GPU processes;
- no graphical input and no ssh/tty session that isn't idle;
- the box is not on another OS, and the UPS is on mains with no episode;
- (phase 2) the next booking is more than 60 min away.

**Usage log**: every lease (who, what, asked, ready, released, how long), every wake/sleep and why,
every refusal, plus 1-minute activity samples. Shown on `GET /status`, later on the super app's
Servers + Power screen.

**Notifications** go through notify-hub: "W7900 asleep (idle 30 min)" (routine), "Wake refused: on battery"
(action, to the requester and the phone), and "Lease ending, job still running" (action).

### 2d. The skill and the CLI

- A `w7900` command on pvt, G5 and the laptop:
  - `w7900 up --for 2h --why "…"` blocks until ready (or refused) and prints the lease id;
  - `w7900 release [id]`, `w7900 renew`, `w7900 status`;
  - `w7900 run --for 2h --why "…" -- <cmd>` wraps a lease around one command and releases on exit.
- A project skill `.claude/skills/w7900/` tells any Claude session to do exactly that, never a raw WoL.
- Existing callers move over in phase 1: `shadow-job` and `morning-job`.

## 3. Safety invariants (tests for each)

1. Nothing wakes the box on battery, below the gate, while parked or with the output off.
2. Nothing but the governor hibernates it during an outage.
3. A Windows session is never put to sleep. User activity in the last 30 min blocks idle sleep.
4. A human's wake hold is only lifted by a human.
5. An idle sleep is a planned down: no "Box unreachable", no wake hold, and the sentinel's outage logic is
   unchanged (it wakes only a box that was up when an outage began).
6. If the broker or pvt is down, the box simply stays as it is. The Jetson's own logic doesn't depend on it.

### 3b. Phase 3: the queue and the Claude scheduler

Code: `src/compute-broker/compute_broker/{queue,guard,claude_run,routes_queue}.py`, prompt in `scheduler/PROMPT.md`.

- **Lease fields** (all optional on `POST /leases`, defaults keep today's behaviour): `exclusive`, `checkpointable`,
  `pause_cmd`, `resume_cmd`; plus `pinned` (owner: never pause), `paused_at`, `minutes`, `preempted_by`.
  New states: `queued` (cannot start yet; ends by itself after 24 h) and `paused` (time frozen, never expires).
- **Queuing**: a lease is `queued` instead of woken when it is exclusive and another lease is ready/waking/waiting,
  or when an exclusive lease is. `until` starts at the grant. The deterministic rule grants in priority order
  (`owner` > `high` > `normal` > `low`), then oldest first, whenever a lease is created, ends or is refused
  (plus a 30 s safety pass).
- **Claude, only for a real conflict** (a queued lease outranks a lease that blocks it, or two queued equal-priority
  exclusive leases): `BROKER_SCHEDULER_CMD` is run in an empty temp dir with `PROMPT.md` + the state JSON on stdin;
  the last JSON object on stdout is the decision `{grant, pause, ask_owner, reasons}`. One run at a time, in its own
  thread, 120 s timeout. Empty command (the default) = deterministic only. Any failure = deterministic fallback.
  Suggested value on pvt (headless, no tools, no session kept):
  `BROKER_SCHEDULER_CMD="/home/<user>/.local/bin/claude-route personal -p --strict-mcp-config --no-session-persistence --allowedTools ''"`
  (same entry point and flags as the app jobs in `building-new-apps/references/notify-jobs.md`; the state is plain
  data in the prompt, so it needs no tools).
- **Fixed rules** (`guard.py`, pure, tested): unknown ids dropped; pause only a `ready`, `checkpointable` lease with
  a `pause_cmd`, not `pinned`, not priority `owner`, whose `who` contains none of `BROKER_PROTECTED` (default
  `trading,algo`), and only for a queued lease of strictly higher priority that it blocks. Anything rejected falls
  back to the deterministic rule and sends one `action` push "W7900 queue needs you" (also when `ask_owner` is set).
- **Pausing**: `<BROKER_BOX_SSH> <pause_cmd>` (60 s, empty `BROKER_BOX_SSH` = cannot pause), then the lease is
  `paused` and the newcomer is granted. When nothing blocks it any more, `resume_cmd` runs and the lease is `ready`
  again with the time it had left. A failed pause changes nothing and is logged (`pause_failed`).
- **Routes**: `GET /queue`, `GET /decisions?n=50`, `POST /leases/<id>/pin {pinned}`, `POST /leases/<id>/resume`
  (owner undo: resumes now, pins it, sends an exclusive pre-empter back to `queued`),
  `GET /leases?all=1&from=&to=` (ended leases too, newest first, max 500).
- **Decisions** are stored in table `decision` (`source` = `rule`, `claude` or `owner`) and written to the usage
  log (`kind=decision`).

## 4. Phases

| Phase | Delivers | Rough effort |
|---|---|---|
| 1 (built 2-3 Dec) | Jetson compute actions + `idle` cause, box-agent `/activity`, broker (leases, idle rule, log), CLI + skill, move `shadow-job` / `morning-job` | 2-3 days |
| 2 (built 3 Dec) | Calendar: `POST /bookings`, wake 5 min before, blocked periods (Saturday cut, outages), clash rule by priority (ask the owner on ties), a small calendar page | 1-2 days |
| 3 (built 3 Dec, pausing off) | The Claude scheduler: runs only when the queue changes; orders work; may pause a job that declares itself checkpointable; never pre-empts the owner or live trading without asking; every decision logged | 1-2 days |
| 4 (built 3 Dec) | The dashboard: state, controls, calendar, usage history, logs ([DASHBOARD-W7900.md](DASHBOARD-W7900.md)) | 1 day |

### Phase 2 as built (3 Dec 2026): bookings

- No booking may start or run on a Saturday (IST); asking for the box now on a Saturday is allowed. Refusals are
  409 `{error, code: saturday|past|clash, next_free}`.
- Table `booking`; `POST/GET /bookings`, `GET/DELETE /bookings/<id>`; GET expands repeats (daily skips Saturday,
  weekdays Mon to Fri, weekly +7 d) and lists the blocked Saturdays. Code: `compute_broker/{calrules,bookings,routes_bookings}.py`.
- Clash: overlap and at least one `exclusive`; priority low < normal < high < owner; equal = first booked wins;
  a higher newcomer bumps the existing booking (whole series) with an `info` push. A running booking is never bumped.
- A 30 s ticker turns a booking into a lease (minutes + 5) 5 min before its start; later `done`, or `missed` (wake
  refused, never ready, or found over 15 min late) with an `action` push. Idle sleep is blocked with "a booking starts in N min" within 60 min.
- CLI: `client/w7900_cli/` packed into one file by `scripts/install-w7900-cli.sh`; new `book`, `bookings`, `unbook`.
- Tests: `tests/test_bookings.py`.

## Settings

Environment variables in the broker's systemd unit (put site values in a drop-in, see INSTALL.md step 5).

| Variable | Default | Meaning |
|---|---|---|
| `BROKER_PORT`, `BROKER_BIND` | `8812`, `127.0.0.1` | where the API and the dashboard listen |
| `BROKER_DB` | `~/.local/share/compute-broker/broker.db` | SQLite file: leases, bookings, log, history |
| `BROKER_JETSON_URL` | documentation address | the sentinel's dashboard (`/api/compute/*`) |
| `BROKER_HUB_URL` | `http://127.0.0.1:8088` | the server copy of the dashboard, read for the last snapshot |
| `BROKER_IDLE_MIN` | `30` | quiet minutes before an idle sleep |
| `BROKER_IDLE_MODE` | `dry` | `on`, `off` or `dry` (log only); the dashboard or `w7900 idle` overrides it |
| `BROKER_LOAD_MAX` | `0.7` | CPU load at or above this counts as "in use" |
| `BROKER_GPU_BUSY_MAX` | `5` | GPU busy % at or above this counts as "in use" |
| `BROKER_IGNORE_GPU_PROCS` | empty | process names that may hold the GPU without counting (comma list) |
| `BROKER_TZ` | `Asia/Kolkata` | time zone for bookings and the no-booking day |
| `BROKER_NOTIFY` | empty | path to a notify script called as `<script> ups <kind> <title> <body>`; empty = log only |
| `BROKER_SCHEDULER_CMD` | empty | command for the Claude scheduler; empty = the fixed rule only |
| `BROKER_PROTECTED` | `trading,algo` | callers whose jobs are never paused (substrings of `who`) |
| `BROKER_BOX_SSH` | empty | ssh prefix used to run a job's pause/resume command; empty = pausing is off |

## 5. Open (small, can be decided while building)

- The Saturday cut's start time (the end is ~16:00-18:00 IST); needed for phase 2's blocked periods.
- Whether G5 gets the CLI in phase 1 (its migration sessions are slated to move to the W7900).
