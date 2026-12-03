---
name: w7900
description: Use when a session needs the W7900 GPU box, wants to know whether it is awake, or is about to run a long job on it. Asks the compute broker for a lease that wakes the box safely and releases it afterwards.
---

# w7900: borrow the GPU box through the broker

The W7900 box hibernates when nobody uses it and must not be woken during power trouble. The compute
broker is the only front door: it asks the UPS controller, which checks the power is safe. Use the
`w7900` command (install: `scripts/install-w7900-cli.sh <broker-url>`; broker URL in `$W7900_BROKER` or
`~/.config/w7900/broker`).

## Commands

- Is it awake, who has it, why is it not sleeping: `w7900 status`
- Get it (blocks until ready, prints `ready <id>`): `w7900 up --for 2h --why "fine-tune run"`
- Queue without blocking: `w7900 up --for 2h --why "nightly" --no-wait` (exit 3 = still waiting)
- Long job: `w7900 renew --for 1h` (before the lease ends; an ended lease cannot be renewed)
- Done: `w7900 release` (uses the last id; or `w7900 release <id>`)
- One command inside a lease, released on exit or Ctrl-C: `w7900 run --for 90m --why "eval" -- python eval.py`
- Idle-sleep switch (owner only): `w7900 idle on|off|dry`
- Book a slot ahead: `w7900 book --at "tomorrow 09:00" --for 2h --why "nightly eval" [--repeat daily|weekdays|weekly] [--priority low|normal|high|owner] [--exclusive]`
  (`--at`: `HH:MM`, `today|tomorrow|mon..sun HH:MM`, `YYYY-MM-DD HH:MM`, `+90m`; local time). The broker starts the
  lease and wakes the box 5 min before. List: `w7900 bookings`; cancel: `w7900 unbook <id>` (a repeat: whole series).

Durations: `90`, `90m`, `2h`, `1h30m`. Add `--json` for scripts. Always give a real `--why`: it is the log.

## Exit codes and what to do

- 0 ready. Use the box now (ssh, API). Release when finished.
- 2 refused or ended. The message says why; `held` means the owner parked it on purpose and `other_os`
  means it is running Windows. Do not retry in a loop; tell the owner.
- 3 still waiting at the `--wait` limit. The usual reasons are mains trouble, the UPS below its charge
  gate after an outage (can take hours), or a park in progress. The lease stays queued and wakes the box by
  itself; release it if you no longer need it.
- 4 broker unreachable. Do not try to wake the box some other way; report it.

## Bookings and the Saturday rule

No booking may start or run on a Saturday (IST): the weekly power cut is unpredictable. `w7900 book` for such a
time exits 2 and prints the next free time. Asking for the box right now (`w7900 up`) on a Saturday is still
allowed. Two bookings clash only when they overlap and at least one is `--exclusive`; the higher priority wins
(equal: first booked), and a bumped booking is cancelled. Exit 2 also covers a past time or a clash.

## Hard rules

1. Never call the Jetson's wake endpoint and never send a magic packet (wakeonlan, etherwake) yourself.
   Those skip the power-safety checks that the broker path enforces.
2. Always release: use `w7900 release`, or prefer `w7900 run` so release happens even on failure. A forgotten
   lease keeps the box awake until it expires.

## Exclusive and checkpointable leases (queue)

By default a lease is shared: several can hold the box at once. Two optional flags change that (sent on
`POST /leases`; the CLI may not expose them yet, use the API):

- `"exclusive": true` needs the box to itself. It is `queued` while any other lease holds the box, and any
  lease is `queued` while an exclusive one holds it. A queued lease's time starts when it is granted, not when
  asked. Grants go by priority (`owner` > `high` > `normal` > `low`), then oldest first.
- `"checkpointable": true` with `"pause_cmd"` / `"resume_cmd"` (run on the box over ssh) lets the broker
  freeze this job when a strictly higher-priority lease is waiting, and resume it when that one ends. The job
  must survive the pause command. Never set it for live trading; those leases are never paused.

`GET /leases/<id>` can now say `queued` (keep waiting; it needs no action) or `paused` (the owner or a
higher-priority job pre-empted it; its time is frozen until it resumes).
