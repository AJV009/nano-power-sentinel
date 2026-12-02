# UPS sentinel split: server copy of the dashboard + dead-man alert

**Status:** BUILT 2026-11-05 (steps 0-4 live, step 5 is the user's bookmark, step 7 later).
What was built differs from the draft in three places, marked **As built** below.
Server copy: https://hub.example.ts.net:8088 (tailnet only).

## Facts this design rests on (the owner, 2026-11-05)

- The home internet (modem/ONT + router) is on the UPS, so it stays up in a power cut,
  until the UPS output goes off (battery flat, or our own park at `park_floor_pct`).
- The Jetson stays on during the Saturday cut. A silent Jetson on Saturday is a real
  alert, so no mute window.
- Alert style: "home silent" after ~3 min, then a back-online report on return.
- The UPS battery is currently weak (6-8 min at 105 W, see BUILD-LOG 2026-11-04), so in
  a long cut the output, and with it the home internet, goes off within minutes.

## Shape: mirror, not move

The Jetson keeps the whole of ups-dash, unchanged. A new uplink pushes its data to a
new **hub** on the server, which keeps a full copy of history and serves the same
web UI. Reasons:

- Safety stays local and offline-capable. ups-dash is more than a dashboard: it runs
  the park arm/guard, the stuck-before-OS power-cycle, the box hibernate polls and the
  wake/hibernate controls. Splitting it would mean refactoring proven, safety-adjacent
  code. Mirroring touches none of it.
- DASHBOARD.md decision D1 still holds: the Jetson dashboard keeps working on the home
  network with no internet and no server.
- The server gets what it is good at: history that outlives the SD card, a URL that
  answers when the Jetson is dead, and alerting about the Jetson itself.

Rejected: moving ups-dash to the server and slimming the Jetson to a NUT agent (a big
refactor of safety code, and loses the local dashboard in an internet outage);
stopgap only (no history off the SD card).

## What runs where

| Machine | Unit | New? | Job |
|---|---|---|---|
| Jetson | nut-driver, nut-server, ups-sentinel, ups-dash, nut-stall-watchdog | no | unchanged: UPS, hibernate/wake logic, park, WoL, LAN dashboard, power-sentinel ntfy alerts |
| Jetson | `ups-uplink.service` (system, Python 3 stdlib, `Restart=always`) | yes | reads `telemetry.db` read-only, pushes new rows plus the live `/api/now` snapshot to the hub |
| the server | `ups-hub.service` (user unit, linger, uv venv Python 3.12, stdlib only) | yes | ingest API, its own SQLite history, the same web bundle served read-only, `/health`, back-online report |
| the server | `tailscale serve` https `:8088` → `127.0.0.1:8088` (or the next free port) | yes | tailnet URL `https://hub.example.ts.net:8088` |
| the server | Gatus entry in `server-monitoring/the server/config.d/checks.yaml` | yes | "Home power: Jetson heartbeat" → ntfy `servers` |
| streaming-oracle | nothing new | | its Gatus already peer-checks pvt, so a dead hub is noticed there |

The hub reuses the `ups_dash` package in a **mirror mode**: store, episodes, logtext and
the read endpoints of server.py, with no collector, no NUT, no park, no controls. Read
paths are shared and write paths stay Jetson-only. Every file stays under 300 lines.

## Data flow

```
Jetson                                              the server
ups-dash --writes--> telemetry.db (WAL)
                         | read-only, by rowid
ups-uplink --HTTPS POST every 5 s, bearer token---> ups-hub :8088 (tailnet only)
            (new sample/event/episode rows             | inserts, acks highest ids
             + /api/now snapshot = heartbeat)          v
                                                    hub.db --> web UI (read-only)
                                                       |
                                       /health <------ Gatus (60 s) --> ntfy "servers"
```

- Cursor: the hub acks the highest row ids it stored. The uplink keeps them in
  `/var/lib/ups-uplink/cursor.json`, written only on change. It adds no SD writes per
  sample: the existing `telemetry.db` is the buffer.
- When the hub or the internet is away, the uplink retries with backoff, then sends the
  backlog in batches (≤ 2000 rows each). Nothing is lost while `telemetry.db` still holds
  the rows. Its retention is unchanged at first.
- Episodes are mutable (an open episode gets closed later), so they are pushed as
  upserts by id. Samples and events are append-only.
- Secrets: an ingest token in `/etc/ups-dash/hub.json` on the Jetson (0600) and in
  `creds/` on the server. Never in the repo or the mirror.

## If the server is down, the Jetson still does

Everything that matters: NUT, hibernate/wake, park, WoL, the LAN dashboard at
`https://jetson.example.ts.net`. The uplink just backs up and catches up later.

Existing caveat, not new: the Jetson's own power-sentinel alerts post to the ntfy on
the server (moved 2026-11-04). With pvt down they wait in ups-dash's notify queue.

## Alert rules (ntfy topic `servers`)

The hub's `/health` answers 200 or 503 from the age of the last push and the last
snapshot. Gatus polls it every 60 s.

| Situation | Detected by | Message | Priority |
|---|---|---|---|
| No push for 3 min, last snapshot on mains and healthy | hub `/health` → Gatus (failure-threshold 3) | "Home silent since 11:17: Jetson, its internet or the hub path is down" | high |
| No push, last snapshot on battery, or park armed/parked | hub | "Home offline since 11:17: power cut, UPS on battery (expected while the battery is weak)" | default |
| Pushes resume | hub, sent once | back-online report: gap length, UPS on battery from-to, PC hibernated/woke, park outcome, read from the backfilled rows | default |
| Hub itself down | streaming-oracle's Gatus peer check of pvt (existing) + a Gatus endpoint check on hub `:8088` | existing Gatus wording | high |

**As built (step 4):** the hub sends the "silent" and "back online" messages
itself, because only it knows what home was last doing. Gatus
(`config.d/home-power.yaml`, its own file) guards the hub instead:
"ups-hub (home dead-man) running" checks `/health` (`hub == ok`, i.e. the
watchdog loop is ticking) and alerts after 3 misses. A second row, "Home: Jetson
pushing to the hub", is display-only with no alert, so a silence never alerts
twice. The step 0 direct check was removed when this went in.

No Saturday mute, because the Jetson stays on. Power-cut events themselves keep coming
from the Jetson (power-sentinel topic), as today, so `servers` only carries the
"can't see home" alerts.

## Migration order (each step reversible on its own)

| # | Step | Rollback | Effort |
|---|---|---|---|
| 0 | **Stopgap, ship before the trip:** a Gatus endpoint check from pvt to `https://jetson.example.ts.net/api/now` over the tailnet, every 60 s, failure-threshold 3, condition `[STATUS] == 200` and `[BODY].ups.status` present (a stale or dead NUT shows up here too) → ntfy `servers` | delete the entry, reload Gatus | 45 min |
| 1 | Hub on pvt in mirror mode with an empty DB, unit + linger + tailscale serve, Gatus check on the hub | `systemctl --user disable --now ups-hub`, `tailscale serve` off | 0.5 day |
| 2 | Backfill: `sqlite3 .backup` on the Jetson, copy it to the hub, set the cursor to its max ids | delete hub.db | 1 h |
| 3 | `ups-uplink` on the Jetson; verify row counts and the latest sample match for 24 h | `systemctl disable --now ups-uplink` (the Jetson is otherwise untouched) | 0.5 day |
| 4 | Switch the dead-man from step 0's direct Jetson check to hub `/health` with the richer messages | restore the step 0 entry | 2 h |
| 5 | Phone bookmark/PWA → hub URL; the Jetson URL stays as the local fallback | bookmark back | user, 5 min |
| 6 | Docs: dated sections in BUILD-LOG.md, DASHBOARD.md (D1 amended), mirror/ refresh, FACTS.md; MAC-fragment scan before pushing to AJV009/nano-power-sentinel | n/a | 1 h |
| 7 | Later, optional: cut the Jetson's retention (e.g. 30 days) once the hub has run clean for a few weeks, to spare the SD card | raise it back | 30 min |

**As built:** step 2 needed no separate copy. The uplink starts with cursor 0 and
backfills everything through the same path, in 2000-row batches 0.5 s apart
(~1000 rows/s, ~23% of one core at nice 15; 1.4M samples ≈ 25 min).

Total: about 1.5-2 days of work for steps 1-6. Step 0 stands alone and is worth
shipping first: with the battery this weak, it is the only way to learn from away that
home has gone dark.

## Decided: view-only (the owner, 2026-11-05)

The hub shows live state and full history. A bar under the title on every tab
says how fresh the copy is and has an **Open Jetson dashboard ↗** button. The hub
refuses every PUT/POST other than ingest with a 403 naming the Jetson URL, and
`body.mirror` hides the control button rows and the config save bar. Controls
can still be added later as a thin relay to the Jetson's `/api/control/*`
without changing the shape.

## As built: names, paths, gotchas

| What | Where |
|---|---|
| hub code | repo `src/ups-hub/` (run.py, ups_hub/{live,ingest,watch,web,notify}.py); on pvt `~/projects/ups-hub/{ups-dash,ups-hub}`, rsynced, sw.js stamped like `scripts/deploy.sh` |
| hub runtime | uv venv `~/projects/ups-hub/.venv` (Python 3.12, stdlib only); user unit `~/.config/systemd/user/ups-hub.service` (linger, `Restart=always`, `MemoryMax=256M`, `TZ=Asia/Kolkata`) |
| hub data | `~/.local/share/ups-hub/{telemetry.db,state.json}`; never rolled up or pruned |
| hub secrets | `~/.config/ups-hub/ingest.token` (0600); ntfy token read from `~/project/_TEMP_/creds/ntfy.token` (same file unit-alert.sh uses) |
| tailnet | `sudo tailscale serve --bg --https=8088 http://127.0.0.1:8088` |
| uplink | repo `src/ups-dash/{uplink.py,ups_dash/uplink.py}` (deployed with the dashboard) + `src/jetson/systemd/ups-uplink.service` (User=jetson, nice 15, `ConditionPathExists=/etc/ups-dash/hub.json`) |
| uplink config | `/etc/ups-dash/hub.json` (root:jetson 0640: hub url + token); cursor `/var/lib/ups-uplink/cursor.json` |
| web | `web/js/mirror.js`, `web/css/mirror.css`; a no-op on the Jetson (`api/mirror` is a 404 there) |
| own look | `src/ups-hub/web-override/` (manifest "Sentinel ☁", amber bolt + cloud icons), served by the hub in place of the shared files; `mirror.js` also sets the tab title and favicon. Deploy with `scripts/deploy-hub.sh` (its sw.js stamp covers the overrides) |
| tests | `tests/test_hub.py` (real hub on loopback; ingest idempotence, view-only refusals, silence once, restart, backlog wait, report) |

Gotcha: **the Jetson has no MagicDNS** (Tailscale DNS isn't accepted there), so
the hub's name didn't resolve. Fixed with one `/etc/hosts` line,
`100.x.y.z hub.example.ts.net`, which keeps HTTPS
certificate checks intact. If pvt ever gets a new tailnet IP, update that line.

Rollback, whole thing: `systemctl disable --now ups-uplink` on the Jetson, then
`systemctl --user disable --now ups-hub` and `sudo tailscale serve --https=8088 off`
on pvt, and delete `config.d/home-power.yaml`. Nothing else on the Jetson changed.
