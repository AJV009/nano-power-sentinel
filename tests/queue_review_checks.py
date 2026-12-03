"""Regression checks for the phase-3 review (3 Dec): idle vs paused leases, resume claim/backoff,
failed pauses, the non-blocking queue lock and revived leases. Called from tests/test_queue.py."""

import threading
import time

from broker_fakes import check
from compute_broker import queue as queue_mod


def _paused_pair(setup, lease, st):
    """A low checkpointable lease paused for a high exclusive one: (app, clock, jet, p, q)."""
    app, clock, jet = setup()
    p = lease(app, clock, "bob", "low", 60, checkpointable=True, pause_cmd="pause-p", resume_cmd="resume-p")
    q = lease(app, clock, "amy", "high", 30, exclusive=True)
    app.queue._finish({"pause": [p], "grant": [q]}, app.queue.state(clock[0]), clock[0])
    return app, clock, jet, p, q


def idle_and_resume(setup, lease, st):
    app, clock, jet, p, q = _paused_pair(setup, lease, st)
    check("review: pause applied", (st(app, p), st(app, q)), ("paused", "ready"))
    app.rc = 1                                   # the resume over ssh fails
    app.leases.release(q, clock[0])
    check("review: failed resume leaves it paused", st(app, p), "paused")
    calls = len(app.calls)
    for _ in range(35):                          # 35 quiet minutes, idle mode on
        clock[0] += 60
        app.idle.tick(clock[0])
    check("review: a paused lease blocks idle sleep", (jet.count("sleep"),
          any("paused" in b for b in app.idle.blockers)), (0, True))
    app.queue.on_change(clock[0] - 35 * 60 + 30, claude=False)
    check("review: no resume retry inside RESUME_RETRY_S", len(app.calls), calls)
    app.rc = 0
    app.queue.on_change(clock[0], claude=False)
    check("review: resume retried after the back-off", (st(app, p), app.calls[-1][-1]), ("ready", "resume-p"))

    # claim first: while the resume command runs, the lease already counts as live
    app, clock, jet, p, q = _paused_pair(setup, lease, st)
    later = []
    app.queue.spawn = later.append
    app.leases.release(q, clock[0])
    check("review: resume claims the box before its command runs", st(app, p), "ready")
    x = lease(app, clock, "eve", "normal", 30, exclusive=True)
    check("review: an exclusive lease asked meanwhile is queued", st(app, x), "queued")
    app.rc = 1
    later.pop()()
    check("review: failed resume -> paused again, the queued lease starts", (st(app, p), st(app, x)),
          ("paused", "ready"))


def failed_pause(setup, lease, st):
    app, clock, _ = setup()
    p1 = lease(app, clock, "bob", "low", 60, checkpointable=True, pause_cmd="pause-1")
    p2 = lease(app, clock, "cat", "low", 60, checkpointable=True, pause_cmd="pause-2")
    q = lease(app, clock, "amy", "high", 30, exclusive=True)
    real = app.queue.runner
    app.queue.runner = lambda argv, t: (1, "boom") if argv[-1] == "pause-1" else real(argv, t)
    app.queue._finish({"pause": [p1, p2]}, app.queue.state(clock[0]), clock[0])
    check("review: a failed pause does not let a second, useless pause through",
          (st(app, p1), st(app, p2), st(app, q), [c[-1] for c in app.calls]), ("ready", "ready", "queued", []))


def lock_and_races(setup, lease, st):
    app, clock, _ = setup()
    a = lease(app, clock, "a")
    e = lease(app, clock, "e", exclusive=True)
    check("review: grant() re-checks the holders", (app.leases.grant(e, clock[0]), st(app, e)), (False, "queued"))

    held, go = threading.Event(), threading.Event()

    def holder():
        with app.queue.lock:
            held.set()
            go.wait(5)
    threading.Thread(target=holder, daemon=True).start()
    held.wait(5)
    t0 = time.time()
    b = lease(app, clock, "b")
    check("review: creating a lease never waits for the queue lock", (time.time() - t0 < 1, st(app, b)),
          (True, "ready"))
    go.set()
    app.leases.release(a, clock[0])
    app.leases.release(b, clock[0])
    check("review: the queue settles afterwards", st(app, e), "ready")

    # a lease released while the ticker talks to the Jetson is not revived by the ticker
    app, clock, jet = setup()
    jet.box = "hibernated"
    w = lease(app, clock, "w")
    row = app.store.get_lease(w)
    app.leases.release(w, clock[0])
    app.leases._ready(row, clock[0])
    app.leases._wait(row, "x", "y", clock[0])
    check("review: an ended lease stays ended", st(app, w), "ended")


def run_all(setup, lease, st):
    check("review: resume back-off is 2 min", queue_mod.RESUME_RETRY_S, 120)
    idle_and_resume(setup, lease, st)
    failed_pause(setup, lease, st)
    lock_and_races(setup, lease, st)
