# Power + W7900 ideas: one list

**Consolidated 2026-12-02** from the super-app ideas log (`VISION.md`, 2 Dec), the Idea Board (i20, i21),
`OPEN-QUESTIONS.md`, the trading and server-move trackers, and this project's own parked notes
(BUILD-LOG "Parked ideas", DASHBOARD.md, SPLIT-DESIGN.md). Removed since: the Jetson screen
(blank at night, wake on touch), done by the owner. New power ideas go here first. Ideas that also
belong to the super app go into VISION.md as well.

| # | Idea | Where it came from | Status |
|---|---|---|---|
| A | **W7900 on demand**: other machines and apps ask for the box ("I need the GPU for ~2 h"), it wakes, they release it; a reusable skill; usage and app logs; auto-hibernate when idle and nothing is planned | VISION 2 Dec, Idea Board i20, OPEN-QUESTIONS, trading "W7900 as heavy worker", server move "G5 sessions → W7900" | **live 3 Dec** ([COMPUTE-BROKER.md](COMPUTE-BROKER.md)): leases, `w7900` command, idle sleep on, dashboard at pvt `:8812` |
| A2 | Calendar bookings: apps book time ahead like Google Calendar; the box wakes before each booking; known blocked time (Saturday cut, outages) is on the calendar | VISION 2 Dec addition | **live 3 Dec**: `w7900 book`, calendar on the dashboard; no bookings on Saturdays |
| A3 | A Claude session that sets priorities, orders the queue and can pause a less important job | VISION 2 Dec addition, Idea Board i21 | **live 3 Dec**, except pausing a job (needs an allow-list of job commands first) |
| A′ | Callers that already exist: the trading shadow job (`shadow-job` ExecStartPre) and `morning-job` wake the box at 08:50 | algo-pilot, server-move WORKLIST | nothing live to move (checked 2 Dec): the `shadow-job` timers are disabled and its wake line used the Jetson's LAN address, which the hub host cannot reach; `morning-job` has no wake line. New callers use `w7900 up` |
| B | Controls on the server copy (Wake / Hibernate from pvt's dashboard) | SPLIT-DESIGN.md "Decided: view-only" | folded into A (pvt gets controls through the broker, with A's safety rules) |
| C | Copy the Jetson's database off the SD card | DASHBOARD.md §07 / §12 (never built) | **done 5 Nov**: ups-hub on pvt keeps the full history |
| D | Keep less history on the Jetson (shorter retention) | SPLIT-DESIGN step 7 | small, safe now that C is done; with the 2 Dec write-rate fix it matters less |
| E | Adaptive hibernate: decide from the measured drain rate, not fixed percentages | BUILD-LOG parked 2026-09-20, DESIGN.md §08 | parked; worth more while the UPS is faulty |
| G | Replace the faulty UPS (warranty claim open; a fresh battery did not help) | 4 Nov evidence page, BUILD-LOG 1 Dec | waiting on APC |
| H | Does the UPS switch itself back on after it runs completely flat (not our park)? | BUILD-LOG 2026-09-20 "Open question for later" | **answered: yes** (2 Dec, from the 4 Nov run-flat test with park off: flat and self-off 13:35, unreadable, mains back 13:51:51 → `OL`, no `OFF` flag, output on by itself) |
| I | A Servers + Power screen in the super app | VISION 28 Nov, Idea Board i1 | belongs to the super-app plan; A provides its data |
