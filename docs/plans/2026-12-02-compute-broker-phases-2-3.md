# Compute broker, phases 2 and 3: plan outline

Both build on phase 1 ([plan](2026-12-02-compute-broker-phase1.md), [spec](../COMPUTE-BROKER.md)). The
task lists are firm; signatures are fixed once phase 1 has run for a few days.

## Phase 2: calendar bookings

**Goal:** apps book the box ahead of time; it is awake when the booking starts; known dead time is visible.

| Task | Files | Delivers |
|---|---|---|
| 2.1 bookings table + API | `compute_broker/bookings.py`, `store.py`, `web.py` | `POST /bookings {who, what, start, minutes, priority, repeat?}`, `GET /bookings?from&to`, `DELETE /bookings/<id>`; `repeat` is `daily`, `weekdays` or `weekly` |
| 2.2 blocked periods | `compute_broker/blocked.py` | kind `blocked` rows: the Saturday cut (weekly), plus every open outage read from the hub; a booking inside one is refused with the next free time |
| 2.3 clash rule | `bookings.py` | higher priority wins; equal priority asks the owner (notify-hub action with two buttons) and holds both as `pending` |
| 2.4 wake ahead | `leases.py` | a booking turns into a lease 5 min before its start; if the wake is refused it stays `waiting` and the booker is told |
| 2.5 idle rule | `idle.py` | no idle sleep when the next booking starts within 60 min |
| 2.6 calendar page | `src/compute-broker/web/` | one phone page (week view, bookings, blocked time, live state), added to the app drawer |
| 2.7 CLI | `client/w7900` | `w7900 book --at "tomorrow 09:00" --for 2h --why …`, `w7900 bookings`, `w7900 unbook <id>` |
| 2.8 existing callers | units on the hub host | `shadow-job` and `morning-job` become weekday bookings instead of a wake line in a unit |

Open before starting: the Saturday cut's usual start time.

## Phase 3: the Claude scheduler

**Goal:** a headless Claude session orders the queue, and may pause a lower-priority job for a more important one.

| Task | Files | Delivers |
|---|---|---|
| 3.1 queue + job contract | `compute_broker/queue.py` | a lease can carry `checkpointable: true` and a `pause_cmd` / `resume_cmd`; queue states |
| 3.2 trigger | `compute_broker/scheduler.py` | runs only when the queue changes (new request that cannot start, clash, a job overrunning), never on a timer |
| 3.3 the session | `src/compute-broker/scheduler/PROMPT.md`, a `claude -p` runner | reads `GET /status`, the queue and the bookings; answers with a JSON decision (`order`, `pause`, `ask_owner`) |
| 3.4 guard rails | `scheduler.py` | the broker applies a decision only if it passes fixed rules: never pre-empt the owner or live trading without asking; only pause a checkpointable job; every decision and its reasons logged |
| 3.5 owner view | calendar page | the decision log and an "undo / pin this job" control |
