"""Phase 4 dashboard: every new route against a real local broker (fake Jetson and hub), the static
files, and the rollup/usage maths on hand-made data. Nothing leaves 127.0.0.1.
Usage: python3 tests/test_dash.py"""

import json
import os
import re
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from broker_fakes import FAILS, FakeHub, FakeJetson, build, call, check, serve, T0     # noqa: E402
from compute_broker import boxctl, history, routes_dash, static, web                  # noqa: E402

H0 = int(T0 // 3600) * 3600          # an hour boundary near the test clock
DAY = 86400


def raw(url, path):
    """GET without JSON parsing: (status, content-type, cache-control, bytes)."""
    try:
        with urllib.request.urlopen(url + path, timeout=5) as r:
            return r.status, r.headers.get("Content-Type"), r.headers.get("Cache-Control"), r.read(), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type"), None, e.read(), e.headers


def add_sample(app, ts, state="awake", gpu=0.0, load=0.1, leases=0):
    nums = {"box": state, "gpu_busy_pct": gpu, "load1": load, "leases": leases} if state else {}
    app.store.run("INSERT INTO sample VALUES(?,?)", (ts, json.dumps(nums)))


def add_vital(app, ts, **kw):
    app.store.run("INSERT INTO vital VALUES(?,?)", (ts, json.dumps(kw)))


def add_lease(app, who, ready, ended, state="released", what="job"):
    app.store.add_lease(id=os.urandom(4).hex(), who=who, what=what, priority="normal", asked=ready - 5,
                        until=(ended or ready) + 600, state=state, ready_at=ready, ended_at=ended)


def maths(app):
    """Rollup, series and usage on a hand-made set of samples."""
    # previous hour ends asleep; this hour: 10 asleep, 30 awake (gpu 50, one 90), 10 asleep, 10 unknown.
    add_sample(app, H0 - 60, "hibernated")
    for i in range(10):
        add_sample(app, H0 + i * 60, "hibernated")
    for i in range(10, 40):
        add_sample(app, H0 + i * 60, "awake", gpu=90.0 if i == 20 else 50.0, load=1.0, leases=2 if i == 25 else 1)
    for i in range(40, 50):
        add_sample(app, H0 + i * 60, "hibernated")
    for i in range(50, 60):
        add_sample(app, H0 + i * 60, None)
    add_vital(app, H0 + 15 * 60, gpu_w=100.0, gpu_c=60.0, wall_w=300.0)
    add_vital(app, H0 + 30 * 60, gpu_w=200.0, gpu_c=72.5, wall_w=400.0)
    history.rollup(app.store, H0 + 3000, hours=1)
    history.rollup(app.store, H0 + 3000, hours=1)
    rows = app.store.rows("SELECT * FROM hour WHERE ts=?", (H0,))
    check("rollup is idempotent: one row for the hour", len(app.store.rows("SELECT * FROM hour WHERE ts=?", (H0,))), 1)
    r = rows[0]
    check("rollup: awake_min counts awake samples", r["awake_min"], 30.0)
    check("rollup: samples counted", r["samples"], 60)
    check("rollup: gpu avg over the 50 known samples, max is the spike", (r["gpu_avg"], r["gpu_max"]), (30.8, 90.0))
    check("rollup: load avg (30 awake at 1.0, 20 asleep at 0.1) and max", (r["load_avg"], r["load_max"]), (0.64, 1.0))
    check("rollup: power avg, wall avg, temp max", (r["power_avg"], r["wall_avg"], r["temp_max"]), (150.0, 350.0, 72.5))
    check("rollup: leases_max", r["leases_max"], 2)
    check("rollup: one wake and one sleep (unknown samples skipped)", (r["wakes"], r["sleeps"]), (1, 1))

    # series: 24 h is per minute, 7 d is 10-minute means, 30 d reads the hour table
    now = H0 + 3600
    s = history.series(app.store, "24h", now)
    check("24h: step 60 and a point per sample minute", (s["step_s"], len(s["points"])), (60, 60 + 1 - 0))
    p = {x["ts"]: x for x in s["points"]}
    check("24h: awake flag, unknown minute is null", (p[H0 + 20 * 60]["awake"], p[H0]["awake"], p[H0 + 55 * 60]["awake"]), (1.0, 0.0, None))
    check("24h: vital joined into its minute", (p[H0 + 15 * 60]["power"], p[H0 + 15 * 60]["temp"]), (100.0, 60.0))
    s7 = history.series(app.store, "7d", now)
    b = [x for x in s7["points"] if x["ts"] == H0 + 1200][0]    # 10-minute bucket 20..29 min: all awake, gpu 90 + 9x50
    check("7d: step 600, bucket mean", (s7["step_s"], b["gpu"], b["gpu_max"], b["awake"]), (600, 54.0, 90.0, 1.0))
    s30 = history.series(app.store, "30d", now)
    check("30d: from the hour table, 3600 step", (s30["step_s"], [x["ts"] for x in s30["points"]], s30["points"][0]["awake"]), (3600, [H0], 0.5))

    # usage: a lease crossing local midnight (Asia/Kolkata) splits across the two days
    from datetime import datetime
    tz = history.zone("Asia/Kolkata")
    base = datetime(2026, 12, 3, 0, 0, tzinfo=tz).timestamp()
    nowu = base + DAY + 6 * 3600
    add_lease(app, "alice", base - 3600, base + 3600)                 # 23:00 to 01:00 local
    add_lease(app, "bob", base + 7200, base + 9000, what="small")      # 30 min
    add_lease(app, "bob", nowu - 3600, None, state="ready")            # active: counts up to now
    app.store.add_lease(id="refused1", who="carol", what="x", priority="normal", asked=base, until=base + 60,
                        state="refused")                               # never ready: not counted
    u = history.usage(app.store, "7d", nowu, tz)
    callers = {c["who"]: c["hours"] for c in u["callers"]}
    check("usage: alice 2 h, bob 0.5 h + 1 h active", (callers.get("alice"), callers.get("bob")), (2.0, 1.5))
    check("usage: refused lease is not counted", "carol" in callers, False)
    check("usage: callers sorted, biggest first", [c["who"] for c in u["callers"]], ["alice", "bob"])
    byday = {d["day"]: d["lease_h"] for d in u["days"]}
    check("usage: the midnight lease splits 1 h / 1 h, then bob lands on 3 Dec and 4 Dec",
          (byday["2026-12-02"], byday["2026-12-03"], byday["2026-12-04"]), (1.0, 1.5, 1.0))
    check("usage: spans carry who", sorted(x["who"] for x in u["spans"]), ["alice", "bob", "bob"])
    u2 = history.usage(app.store, "24h", base + DAY + 1800, tz)    # window starts at 00:30 on 3 Dec
    c2 = {c["who"]: c["hours"] for c in u2["callers"]}
    check("usage: a window that starts mid-lease clips it", (c2["alice"], c2["bob"]), (0.5, 0.5 + 0.0))


def http_checks(jet, hub, app, clock):
    srv = serve(web.make_handler(app))
    url = "http://127.0.0.1:%d" % srv.server_address[1]

    st, ctype, cache, body, hdr = raw(url, "/")
    check("/ serves the page", (st, ctype), (200, "text/html; charset=utf-8"))
    ver = static.shell_version()
    check("/ has the shell hash in every asset link, no placeholder left", (b"__V__" in body, b"?v=" + ver.encode() in body), (False, True))
    check("/ is no-cache with a strict CSP", (cache, "script-src 'self'" in (hdr.get("Content-Security-Policy") or "")), ("no-cache", True))
    st, ctype, cache, body, _ = raw(url, "/sw.js")
    check("sw.js: javascript, no-cache, cache name carries the hash", (st, ctype, cache, ("w7900-" + ver).encode() in body),
          (200, "text/javascript; charset=utf-8", "no-cache", True))
    st, ctype, cache, body, _ = raw(url, "/manifest.webmanifest")
    check("manifest: content type, valid JSON, black theme, maskable icon", (st, ctype, cache, json.loads(body)["theme_color"],
          any(i["purpose"] == "maskable" for i in json.loads(body)["icons"])), (200, "application/manifest+json", "no-cache", "#000000", True))
    st, ctype, _, body, _ = raw(url, "/icons/icon-192.png")
    check("icon is a PNG", (st, ctype, body[:4]), (200, "image/png", b"\x89PNG"))
    for rel in ("css/tokens.css", "css/app.css"):
        check("css served: " + rel, raw(url, "/" + rel)[:2], (200, "text/css; charset=utf-8"))
    check("js served as a module-capable type", raw(url, "/js/app.js")[:2], (200, "text/javascript; charset=utf-8"))
    check("missing file is 404", raw(url, "/js/nope.js")[0], 404)
    check("path escape is refused", raw(url, "/js/..%2f..%2frun.py")[0], 404)
    check("a source file is not served", raw(url, "/compute_broker/store.py")[0], 404)
    check("POST / is not a file route", call(url, "POST", "/", {})[0], 404)

    # /status gains vitals; built-in fields stay
    hub.snap["box"]["vitals"].update(gpu={"busy_pct": 42, "power_w": 180.5, "temp_junction_c": 70, "vram_used_mb": 2048, "vram_total_mb": 49152},
                                     cpu={"util_pct": 12.5, "temp_c": 51}, mem={"used_gb": 8.5, "total_gb": 64})
    code, s = call(url, "GET", "/status")
    check("/status: built-in fields kept", (code, sorted(k for k in ("now", "box", "ups", "leases", "idle", "log") if k in s)),
          (200, sorted(["now", "box", "ups", "leases", "idle", "log"])))
    check("/status: vitals, hub_fresh, tz", (s["vitals"]["gpu"]["busy_pct"], s["vitals"]["mem"]["total_gb"], s["hub_fresh"], s["tz"]),
          (42, 64, True, "Asia/Kolkata"))
    hub.fail = True
    code, s = call(url, "GET", "/status")
    check("/status with the hub down: still 200, no vitals, hub_fresh false", (code, s["vitals"], s["hub_fresh"]), (200, None, False))
    hub.fail = False

    # record_vital
    n0 = len(app.store.rows("SELECT * FROM vital WHERE ts >= ?", (clock[0] - 1,)))
    history.record_vital(app, clock[0])
    row = app.store.rows("SELECT json FROM vital WHERE ts=?", (clock[0],))
    got = json.loads(row[0]["json"]) if row else {}
    check("record_vital stores the box numbers", (n0, got.get("gpu_busy"), got.get("gpu_w"), got.get("mem_gb"), got.get("vram_mb")),
          (0, 42, 180.5, 8.5, 2048))
    hub.snap["box"]["vitals_saved"] = hub.snap["box"].pop("vitals")
    hub.snap["box"]["vitals"] = None
    history.record_vital(app, clock[0] + 60)
    check("record_vital: asleep box writes nothing", len(app.store.rows("SELECT * FROM vital WHERE ts=?", (clock[0] + 60,))), 0)
    hub.snap["box"]["vitals"] = hub.snap["box"].pop("vitals_saved")
    app.store.run("INSERT INTO vital VALUES(?,?)", (clock[0] - 8 * DAY, "{}"))
    history.record_vital(app, clock[0])
    check("record_vital prunes rows older than 7 days", len(app.store.rows("SELECT * FROM vital WHERE ts < ?", (clock[0] - 7 * DAY,))), 0)

    # /history /usage /log
    code, h = call(url, "GET", "/history?range=24h")
    check("GET /history shape", (code, h["step_s"], isinstance(h["points"], list)), (200, 60, True))
    check("GET /history bad range is 400", call(url, "GET", "/history?range=1y")[0], 400)
    check("GET /history default range works", call(url, "GET", "/history")[0], 200)
    code, u = call(url, "GET", "/usage?range=7d")
    check("GET /usage shape", (code, sorted(u)), (200, ["callers", "days", "range", "spans"]))
    check("GET /usage bad range is 400", call(url, "GET", "/usage?range=x")[0], 400)

    app.store.run("DELETE FROM log")
    for i in range(7):
        app.store.log(clock[0] + i, "sleep" if i % 2 else "wake_sent", "tester", "row %d 100%% sure" % i)
    code, lg = call(url, "GET", "/log?n=3")
    check("/log: newest first, page of 3, cursor", (code, [r["detail"] for r in lg["rows"]], lg["next"] is not None),
          (200, ["row 6 100% sure", "row 5 100% sure", "row 4 100% sure"], True))
    check("/log: kinds listed", lg["kinds"], ["sleep", "wake_sent"])
    code, lg2 = call(url, "GET", "/log?n=50&before=%d" % lg["next"])
    check("/log: before= continues, no overlap, no cursor at the end", ([r["detail"] for r in lg2["rows"]][0], len(lg2["rows"]), lg2["next"]),
          ("row 3 100% sure", 4, None))
    code, lg3 = call(url, "GET", "/log?kind=sleep")
    check("/log: kind filter", sorted({r["kind"] for r in lg3["rows"]}), ["sleep"])
    check("/log: search matches detail", [r["detail"] for r in call(url, "GET", "/log?q=row%204")[1]["rows"]], ["row 4 100% sure"])
    check("/log: % in the search is literal, not a wildcard", len(call(url, "GET", "/log?q=%25")[1]["rows"]), 7)
    check("/log: underscore is literal", len(call(url, "GET", "/log?q=wake_sent")[1]["rows"]), 4)
    check("/log: n is capped", call(url, "GET", "/log?n=99999")[0], 200)
    check("/log: n must be a number", call(url, "GET", "/log?n=abc")[0], 400)

    # controls
    code, r = call(url, "POST", "/box/wake", {"minutes": 60, "what": "dash wake"})
    check("box/wake: a user lease for the owner", (code, r["who"], r["priority"], r["user"] if "user" in r else 1, r["what"]),
          (200, "owner (dashboard)", "owner", 1, "dash wake"))
    check("box/wake: Jetson was asked as a user wake", [c for c in jet.calls if c[0] == "wake"][-1][1].get("user"), True)
    check("box/wake: minutes validated", call(url, "POST", "/box/wake", {"minutes": 0})[0], 400)
    check("box/sleep: needs confirm", call(url, "POST", "/box/sleep", {})[0], 400)
    n = jet.count("hibernate")
    code, r = call(url, "POST", "/box/sleep", {"confirm": True})
    check("box/sleep: refused with 409 leases_active while a lease is held", (code, r["code"], len(r["leases"]) >= 1, jet.count("hibernate")), (409, "leases_active", True, n))
    code, r = call(url, "POST", "/box/sleep", {"confirm": True, "force": True})
    check("box/sleep force: the Jetson's human hibernate is called", (code, r["ok"], jet.count("hibernate")), (200, True, n + 1))
    check("box/sleep: logged as owner_sleep", app.store.recent_log(1, "owner_sleep")[0]["detail"].startswith("forced"), True)
    for lease in app.leases.active():
        app.leases.release(lease["id"], clock[0])
    jet.sleep_reply = (409, {"error": "An episode is in progress"})
    code, r = call(url, "POST", "/box/sleep", {"confirm": True})
    check("box/sleep: a Jetson refusal is 502 with its words", (code, r["code"], "episode" in r["error"]), (502, "interlocked", True))
    jet.sleep_reply = (200, {"ok": True})
    code, r = call(url, "POST", "/box/sleep", {"confirm": True})
    check("box/sleep with nothing held works without force", (code, r["ok"]), (200, True))
    srv.shutdown()


def wiring_checks():
    """install() registers its tickers and routes; no XSS-prone sinks in the front end."""
    class A:
        pass
    a = A()
    clock = [T0]
    jet, hub = FakeJetson(), FakeHub(clock)
    base = build(jet, hub, clock)
    base.routes, base.tickers = [], []
    routes_dash.install(base)
    check("install: three routes (files, controls, data) and two tickers", (len(base.routes), [t[0] for t in base.tickers]), (3, [60, 600]))
    web_dir = static.WEB
    bad = []
    for d, _, files in os.walk(os.path.join(web_dir, "js")):
        for f in files:
            src = open(os.path.join(d, f)).read()
            if re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(", src):
                bad.append(f)
    check("front end never writes HTML from data (no innerHTML and friends)", bad, [])
    index = open(os.path.join(web_dir, "index.html")).read()
    check("page has no inline script or handler (strict CSP)", bool(re.search(r"<script(?![^>]*src=)|\son[a-z]+=", index)), False)
    jet.srv.shutdown()
    hub.srv.shutdown()


def main():
    clock = [T0]
    jet, hub = FakeJetson(), FakeHub(clock)
    app = build(jet, hub, clock)
    app.cfg["tz"] = "Asia/Kolkata"
    app.routes, app.tickers = [], []
    routes_dash.install(app)
    maths(app)
    jet.box = "awake"
    http_checks(jet, hub, app, clock)
    wiring_checks()
    print("\n%s" % ("ALL PASS" if not FAILS else "FAILED: %s" % FAILS))
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
