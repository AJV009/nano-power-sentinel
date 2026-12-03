"""Phase 3: exclusive leases, the queue, guard rules and the Claude scheduler (a fake command).

Real Leases/Queue/web on an injected clock, fake Jetson/hub on loopback, pause/resume through an
injected runner (no ssh), the scheduler is a tiny script that prints JSON. Usage: python3 tests/test_queue.py"""

import json
import os
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from broker_fakes import FAILS, FakeHub, FakeJetson, T0, build, call, check, serve   # noqa: E402
from compute_broker import claude_run, guard, routes_queue, web                    # noqa: E402
import queue_review_checks                                                         # noqa: E402

FAKE = '''import json, sys
mode = sys.argv[1]
text = sys.stdin.read()
state = json.loads(text.split("STATE:\\n", 1)[1])
if mode == "sleep":
    import time; time.sleep(30)
if mode == "garbage":
    print("sorry, I cannot decide"); sys.exit(0)
ls = state["leases"]
ready = [x["id"] for x in ls if x["state"] == "ready" and x["checkpointable"]]
queued = [x["id"] for x in ls if x["state"] == "queued"]
print("thinking... {not json")
print(json.dumps({"grant": queued[:1], "pause": ready, "ask_owner": "ping" if mode == "ask" else None,
                  "reasons": "test"}))
'''


def setup(cmd="", **cfg):
    clock = [T0]
    jet, hub = FakeJetson(), FakeHub(clock)
    jet.box = "awake"
    app = build(jet, hub, clock, **dict({"scheduler_cmd": cmd, "box_ssh": "ssh box"}, **cfg))
    app.routes, app.tickers, app.calls, app.notifier = [], [], [], app.rec

    def runner(argv, timeout):
        app.calls.append(argv)
        return app.rc, "out"
    app.rc = 0
    routes_queue.install(app, runner=runner, spawn=lambda fn: fn(), timeout=3)
    return app, clock, jet


def st(app, lid):
    return app.leases.get(lid)["state"]


def lease(app, clock, who, prio="normal", minutes=60, **kw):
    clock[0] += 1
    return app.leases.create(who, "job", minutes, clock[0], prio, **kw)["id"]


def basics():
    app, clock, _ = setup()
    a, b = lease(app, clock, "a"), lease(app, clock, "b")
    got = app.leases.get(a)
    check("plain leases: both ready, shared, not queued", (st(app, a), st(app, b)), ("ready", "ready"))
    check("plain lease defaults", (got["exclusive"], got["checkpointable"], got["pinned"], got["pause_cmd"]),
          (False, False, False, ""))
    check("plain leases write no decision", app.queue.decisions(), [])
    x = lease(app, clock, "x", exclusive=True)
    check("exclusive behind shared leases -> queued", st(app, x), "queued")
    app.leases.release(a, clock[0])
    check("still queued while one shared lease remains", st(app, x), "queued")
    app.leases.release(b, clock[0])
    check("exclusive granted when the box is free", st(app, x), "ready")
    p = lease(app, clock, "p")
    check("plain behind exclusive -> queued", st(app, p), "queued")
    app.leases.release(x, clock[0])
    check("plain granted when exclusive ends", st(app, p), "ready")

    # until starts at grant, not at ask
    app, clock, _ = setup()
    a = lease(app, clock, "a", exclusive=True)
    q = lease(app, clock, "q", minutes=10, exclusive=True)
    asked = clock[0]
    clock[0] += 1000
    app.leases.release(a, clock[0])
    got = app.leases.get(q)
    check("granted lease's until = grant + minutes", (got["state"], got["until"]), ("ready", clock[0] + 600))
    check("queued lease was asked earlier", got["asked"], asked)

    # priority then FIFO
    app, clock, _ = setup()
    h = lease(app, clock, "holder", exclusive=True)
    ids = {n: lease(app, clock, n, pr, exclusive=True) for n, pr in
           [("low", "low"), ("n1", "normal"), ("high", "high"), ("n2", "normal"), ("own", "owner")]}
    order, cur = [], h
    for _ in range(5):
        app.leases.release(cur, clock[0])
        cur = [i for n, i in ids.items() if st(app, i) == "ready"][0]
        order.append([n for n, i in ids.items() if i == cur][0])
    check("grant order: priority, then oldest first", order, ["own", "high", "n1", "n2", "low"])

    # queued leases expire on their own after a day, paused ones never
    app, clock, _ = setup()
    a = lease(app, clock, "a", exclusive=True)
    q = lease(app, clock, "q", exclusive=True)
    app.leases.tick(clock[0] + 90000)
    check("queued lease ends after a day", app.leases.get(q)["state"], "ended")


def guard_tests():
    cfg = {"protected": ["trading", "algo"], "box_ssh": "ssh box"}
    ls = [
        dict(id="r1", who="bob", priority="low", state="ready", exclusive=False, checkpointable=True, pause_cmd="p"),
        dict(id="r2", who="bob", priority="low", state="ready", exclusive=False, checkpointable=False, pause_cmd="p"),
        dict(id="r3", who="bob", priority="low", state="ready", exclusive=False, checkpointable=True, pause_cmd=""),
        dict(id="r4", who="bob", priority="low", state="ready", exclusive=False, checkpointable=True, pause_cmd="p",
             pinned=True),
        dict(id="r5", who="bob", priority="owner", state="ready", exclusive=False, checkpointable=True, pause_cmd="p"),
        dict(id="r6", who="Algo-Pilot-run", priority="low", state="ready", exclusive=False, checkpointable=True,
             pause_cmd="p"),
        dict(id="r7", who="bob", priority="normal", state="ready", exclusive=False, checkpointable=True,
             pause_cmd="p"),
        dict(id="p1", who="bob", priority="paused", state="paused", exclusive=False, checkpointable=True,
             pause_cmd="p"),
        dict(id="q1", who="amy", priority="normal", state="queued", exclusive=True),
    ]
    state = {"leases": ls}

    def run(dec, c=cfg):
        ok, rej = guard.check(dec, state, c)
        return ok["pause"], [w for w, _ in rej]

    check("guard: allowed pause", run({"pause": ["r1"]}), (["r1"], []))
    for lid, why in [("r2", "not checkpointable"), ("r3", "no pause_cmd"), ("r4", "pinned"), ("r5", "owner priority"),
                     ("r6", "protected"), ("r7", "equal priority"), ("p1", "not ready"), ("q1", "queued"),
                     ("zz", "unknown id")]:
        check("guard: pause rejected, " + why, run({"pause": [lid]}), ([], ["pause " + lid]))
    check("guard: no box_ssh -> no pause", run({"pause": ["r1"]}, dict(cfg, box_ssh="")), ([], ["pause r1"]))
    plain_q = [dict(x) for x in ls[:-1]] + [dict(id="q1", who="amy", priority="high", state="queued",
                                                  exclusive=False)]
    ok, rej = guard.check({"pause": ["r1"]}, {"leases": plain_q}, cfg)
    check("guard: higher-priority newcomer that is not blocked by it -> rejected", (ok["pause"], len(rej)), ([], 1))
    ok, rej = guard.check({"grant": ["q1", "r1", "nope", "q1"], "ask_owner": " ", "reasons": 5}, state, cfg)
    check("guard: grant only queued ids once; blank ask_owner dropped",
          (ok["grant"], ok["ask_owner"], ok["reasons"], len(rej)), (["q1"], None, "5", 2))
    check("guard: garbage decision -> empty", guard.check("junk", state, cfg)[0]["pause"], [])
    check("guard: non-string ids dropped", guard.check({"pause": [1, None, ["r1"]]}, state, cfg)[1], [])


def scheduler(mode, script, url_tests=False):
    cmd = "%s %s %s" % (sys.executable, script, mode)
    app, clock, _ = setup(cmd)
    p = lease(app, clock, "bob", "low", 60, checkpointable=True, pause_cmd="pause-p", resume_cmd="resume-p")
    q = lease(app, clock, "amy", "high", 600, exclusive=True)
    return app, clock, p, q


def scheduler_tests():
    script = os.path.join(tempfile.mkdtemp(), "fake_sched.py")
    open(script, "w").write(FAKE)

    app, clock, p, q = scheduler("pause", script)
    row = app.store.get_lease(p)
    check("pause: command went through box_ssh", app.calls, [["ssh", "box", "pause-p"]])
    check("pause: lease paused, newcomer granted", (st(app, p), st(app, q)), ("paused", "ready"))
    check("pause: preempter recorded", row["preempted_by"], q)
    check("pause: running flag cleared", app.queue.view()["running"], False)
    d = app.queue.decisions()
    check("decision stored with source claude", [x["source"] for x in d if x["trigger"] == "conflict"], ["claude"])
    check("decision keeps applied + usage log row", (d[-1]["applied"] if d[-1]["source"] == "claude" else None,
                                                    len(app.store.recent_log(50, "decision")) >= 1),
          ({"paused": [p], "granted": [q]}, True))
    clock[0] += 5000   # past the original `until`: a paused lease must not expire
    app.leases.tick(clock[0])
    check("paused lease frozen, no expiry", st(app, p), "paused")
    clock[0] = T0 + 2000
    app.leases.release(q, clock[0])
    got = app.leases.get(p)
    check("preempter ended -> resume_cmd run, lease ready",
          (app.calls[-1], got["state"]), (["ssh", "box", "resume-p"], "ready"))

    # frozen remaining time, exact
    app, clock, p, q = scheduler("pause", script)
    ask = app.leases.get(p)["asked"]
    paused_until = app.leases.get(p)["until"]
    pause_t = app.store.get_lease(p)["paused_at"]
    clock[0] += 4000
    app.leases.release(q, clock[0])
    check("resume: until = resume time + remaining at pause", app.leases.get(p)["until"],
          clock[0] + (paused_until - pause_t))

    # failed pause leaves everything as it was
    app, clock, _ = setup("%s %s pause" % (sys.executable, script))
    app.rc = 1
    p = lease(app, clock, "bob", "low", 60, checkpointable=True, pause_cmd="pause-p")
    q = lease(app, clock, "amy", "high", 30, exclusive=True)
    check("failed pause: states intact", (st(app, p), st(app, q)), ("ready", "queued"))
    d = [x for x in app.queue.decisions() if x["source"] == "claude"][0]
    check("failed pause: logged as rejected", d["rejected"][0][0], "pause " + p)
    check("failed pause: one action push", [t for k, t in app.rec.sent if k == "action"], ["W7900 queue needs you"])
    check("failed pause: pause_failed in the usage log", len(app.store.recent_log(20, "pause_failed")), 1)

    # protected / pinned / ask_owner
    app, clock, _ = setup("%s %s ask" % (sys.executable, script))
    p = lease(app, clock, "algo-runner", "low", 60, checkpointable=True, pause_cmd="pause-p")
    q = lease(app, clock, "amy", "high", 30, exclusive=True)
    check("protected lease never paused", (st(app, p), st(app, q), app.calls), ("ready", "queued", []))
    check("rejection + ask_owner -> a single push", [t for k, t in app.rec.sent if k == "action"],
          ["W7900 queue needs you"])

    # garbage / timeout / no scheduler -> deterministic fallback
    for mode in ("garbage", "sleep"):
        t0 = time.time()
        app, clock, p, q = scheduler(mode, script)
        check("scheduler %s: fallback keeps state" % mode, (st(app, p), st(app, q), app.calls), ("ready", "queued", []))
        check("scheduler %s: decision stored as rule" % mode,
              [x["source"] for x in app.queue.decisions() if x["trigger"] == "conflict"], ["rule"])
        app.leases.release(p, clock[0])
        check("scheduler %s: deterministic grant after the holder ends" % mode, st(app, q), "ready")
    check("scheduler sleep: killed at the timeout", time.time() - t0 < 10, True)
    check("decide: no command -> None", claude_run.decide({"leases": []}), None)
    check("decide: timeout -> None", claude_run.decide({"leases": []}, 1, "%s %s sleep" % (sys.executable, script)), None)
    check("last_json: last object wins", claude_run.last_json('x {"a":1} y {"b":{"c":2}} {bad'), {"b": {"c": 2}})
    app, clock, _ = setup("")
    lease(app, clock, "bob", "low", 60, checkpointable=True, pause_cmd="pause-p")
    lease(app, clock, "amy", "high", 30, exclusive=True)
    check("scheduler off: conflict recorded as rule, nothing paused", ([x["source"] for x in app.queue.decisions()
                                                                        if x["trigger"] == "conflict"], app.calls), (["rule"], []))


def http_tests():
    script = os.path.join(tempfile.mkdtemp(), "fake_sched.py")
    open(script, "w").write(FAKE)
    app, clock, _ = setup("%s %s pause" % (sys.executable, script))
    url = "http://127.0.0.1:%d" % serve(web.make_handler(app)).server_address[1]
    code, out = call(url, "POST", "/leases", {"who": "bob", "what": "train", "minutes": 60, "priority": "low",
                                                  "checkpointable": True, "pause_cmd": "pause-p",
                                                  "resume_cmd": "resume-p"})
    p = out["id"]
    check("POST /leases with queue fields", (code, out["state"], out["checkpointable"], out["exclusive"]),
          (200, "ready", True, False))
    clock[0] += 1
    code, out = call(url, "POST", "/leases", {"who": "amy", "minutes": 30, "priority": "high", "exclusive": True})
    q = out["id"]
    check("exclusive high lease granted by pausing", (st(app, p), out["state"]), ("paused", "ready"))
    check("GET /queue", call(url, "GET", "/queue")[1], {"queued": [], "paused": [app.leases.get(p)],
                                                          "running": False})
    code, out = call(url, "GET", "/decisions?n=5")
    check("GET /decisions", (code, [x["source"] for x in out["decisions"]]), (200, ["claude"]))
    code, out = call(url, "POST", "/leases/%s/resume" % p)
    check("owner resume: lease ready, pinned", (code, out["state"], out["pinned"]), (200, "ready", True))
    check("owner resume: exclusive preempter back to queued", st(app, q), "queued")
    check("owner resume ran resume_cmd", app.calls[-1], ["ssh", "box", "resume-p"])
    check("resume of a ready lease -> 409", call(url, "POST", "/leases/%s/resume" % p)[0], 409)
    check("resume unknown -> 404", call(url, "POST", "/leases/nope/resume")[0], 404)
    check("pin route", call(url, "POST", "/leases/%s/pin" % q, {"pinned": True})[1]["pinned"], True)
    check("pin bad body -> 400", call(url, "POST", "/leases/%s/pin" % q, {"pinned": "yes"})[0], 400)
    check("pin unknown -> 404", call(url, "POST", "/leases/nope/pin", {"pinned": True})[0], 404)
    check("bad pause_cmd type -> 400", call(url, "POST", "/leases", {"who": "z", "minutes": 5, "pause_cmd": 5})[0], 400)
    app.leases.release(q, clock[0])
    code, out = call(url, "GET", "/leases?all=1")
    ids = [x["id"] for x in out["leases"]]
    check("GET /leases?all=1 includes ended, newest first", (code, ids[0], q in ids), (200, q, True))
    check("from/to filter", [x["id"] for x in call(url, "GET", "/leases?all=1&from=%s" % (T0 + 0.5))[1]["leases"]], [q])
    check("GET /leases (no all) is still the active list", sorted(
        x["id"] for x in call(url, "GET", "/leases")[1]["leases"]), sorted(
        x["id"] for x in app.leases.active()))

    # real thread: the Claude run must not block the caller
    app, clock, _ = setup("%s %s pause" % (sys.executable, script))
    app.queue.spawn = lambda fn: threading.Thread(target=fn, daemon=True).start()
    p = lease(app, clock, "bob", "low", 60, checkpointable=True, pause_cmd="pause-p")
    q = lease(app, clock, "amy", "high", 30, exclusive=True)
    end = time.time() + 10
    while time.time() < end and st(app, p) != "paused":
        time.sleep(0.05)
    check("threaded run applies the decision", (st(app, p), st(app, q)), ("paused", "ready"))


def main():
    basics()
    guard_tests()
    scheduler_tests()
    http_tests()
    queue_review_checks.run_all(setup, lease, st)
    print("\nALL PASS" if not FAILS else "\nFAILED: %s" % FAILS)
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
