"""HTTP-surface, notifier and CLI checks for tests/test_broker.py."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

from broker_fakes import BROKER, build, call, check, serve   # noqa: E402
from compute_broker import web                             # noqa: E402
from compute_broker.jetson import Jetson                   # noqa: E402
from compute_broker.notify import Notifier                 # noqa: E402


def web_tests(jet, hub, clock):
    """The HTTP surface: routes, JSON errors, /health, /status."""
    jet.box = "awake"
    jet.wake_reply = (200, {"ok": True, "sent": True})
    a = build(jet, hub, clock, mode="dry")
    srv = serve(web.make_handler(a))
    url = "http://127.0.0.1:%d" % srv.server_address[1]
    code, out = call(url, "POST", "/leases", {"who": "w", "what": "t", "minutes": 30})
    check("POST /leases -> id + state", (code, out["state"], len(out["id"])), (200, "ready", 8))
    lid = out["id"]
    check("GET /leases/<id>", call(url, "GET", "/leases/" + lid)[1]["who"], "w")
    check("GET /leases lists active", [x["id"] for x in call(url, "GET", "/leases")[1]["leases"]], [lid])
    code, out = call(url, "POST", "/leases/%s/renew" % lid, {"minutes": 15})
    check("POST renew", code, 200)
    code, out = call(url, "GET", "/status")
    check("GET /status has box, leases, idle, log",
          (code, sorted(out), out["idle"]["mode"]),
          (200, ["box", "idle", "leases", "log", "now", "ups"], "dry"))
    check("DELETE /leases/<id>", call(url, "DELETE", "/leases/" + lid)[1]["how"], "released")
    code, out = call(url, "POST", "/leases/%s/renew" % lid, {"minutes": 15})
    check("renew after release -> 409 with message", (code, "ended" in out["error"]), (409, True))
    check("DELETE unknown -> 404", call(url, "DELETE", "/leases/nope")[0], 404)
    check("GET unknown lease -> 404", call(url, "GET", "/leases/nope")[0], 404)
    check("unknown route -> 404 JSON", call(url, "GET", "/nothing")[0], 404)
    for body in ({}, {"minutes": 0}, {"minutes": 100000}):
        code, out = call(url, "POST", "/leases", dict({"who": "w"}, **body))
        check("POST /leases %s -> 400 clear message" % body, (code, "minutes" in out["error"]), (400, True))
    req = urllib.request.Request(url + "/leases", data=b"{not json", method="POST")
    try:
        urllib.request.urlopen(req, timeout=5)
    except urllib.error.HTTPError as e:
        check("non-JSON body -> 400 JSON", (e.code, "JSON" in json.loads(e.read())["error"]), (400, True))
    check("POST /idle on", call(url, "POST", "/idle", {"mode": "on"}), (200, {"mode": "on"}))
    check("POST /idle bad mode -> 400", call(url, "POST", "/idle", {"mode": "x"})[0], 400)
    check("/health ok", call(url, "GET", "/health"), (200, {"ok": True, "jetson": "ok", "hub": "ok"}))
    hub.fail = True
    check("/health hub stale", call(url, "GET", "/health")[1]["hub"], "stale")
    hub.fail = False
    jet.status_code = 500
    check("/health jetson unreachable, still 200", call(url, "GET", "/health"),
          (200, {"ok": True, "jetson": "unreachable", "hub": "ok"}))
    jet.status_code = 200
    srv.shutdown()


def notify_tests(tmp):
    """Real Notifier: logs only without a path, runs the notify-hub client with the 'ups' service."""
    logs = []
    check("no BROKER_NOTIFY: logged only", Notifier("", logs.append).send("info", "t", "b"), False)
    out = os.path.join(tmp, "args.txt")
    fake = os.path.join(tmp, "fake_notify.py")
    with open(fake, "w") as fh:
        fh.write("import sys\nopen(%r,'w').write('|'.join(sys.argv[1:]))\n" % out)
    Notifier(fake, logs.append).send("routine", "W7900 asleep (idle)", "quiet")
    check("notify client called as: ups kind title body", open(out).read(), "ups|routine|W7900 asleep (idle)|quiet")
    check("a missing client never raises", Notifier(os.path.join(tmp, "nope.py"), logs.append).send("info", "t"), True)


def cli_tests(jet, hub):
    """Run the real w7900 script as a subprocess against a real-clock broker."""
    clock = [time.time()]
    hub.push = None
    a = build(jet, hub, clock, mode="dry")
    a.clock = time.time
    srv = serve(web.make_handler(a))
    stop = threading.Event()

    def ticker():
        while not stop.is_set():
            a.leases.tick(time.time())
            time.sleep(0.1)

    threading.Thread(target=ticker, daemon=True).start()
    home = tempfile.mkdtemp()
    url = "http://127.0.0.1:%d" % srv.server_address[1]
    env = dict(os.environ, HOME=home, W7900_BROKER=url, W7900_POLL="0.1")
    cli = os.path.join(BROKER, "client", "w7900")

    def w(*args, bro=None, timeout=20):
        e = dict(env, W7900_BROKER=bro) if bro else env
        r = subprocess.run([sys.executable, cli] + list(args), env=e, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr

    jet.box = "hibernated"
    jet.wake_reply = (200, {"ok": True, "sent": True})
    threading.Timer(0.5, lambda: setattr(jet, "box", "awake")).start()
    rc, out, err = w("up", "--for", "1h30m", "--why", "cli test", "--who", "tester")
    check("up: exit 0 and 'ready <id>'", (rc, out.strip().splitlines()[-1].startswith("ready ")), (0, True))
    check("up: prints the waking state first", "waking" in out, True)
    lid = out.strip().splitlines()[-1].split()[1]
    check("up: lease is 90 minutes", round((a.leases.get(lid)["until"] - a.leases.get(lid)["asked"]) / 60), 90)
    check("up: lease id remembered", open(os.path.join(home, ".cache", "w7900", "lease")).read().strip(), lid)
    rc, out, _ = w("status")
    check("status: human summary", (rc, "box:" in out and "leases:" in out and "idle:" in out and lid in out), (0, True))
    rc, out, _ = w("release")
    check("release (remembered id): exit 0", (rc, a.leases.get(lid)["how"]), (0, "released"))

    jet.box = "hibernated"
    jet.refuse("below_gate", True, "battery 53%, needs 85%")
    rc, out, _ = w("up", "--for", "30", "--no-wait", "--why", "q")
    check("up --no-wait while waiting: exit 3", rc, 3)
    check("...prints the reason", "waiting: battery 53%, needs 85%" in out, True)
    waiting = a.leases.active()[0]["id"]
    rc, out, _ = w("up", "--for", "30", "--no-wait", "--why", "q", "--json")
    check("up --no-wait with --json: exit 3 and JSON on stdout", (rc, json.loads(out)["exit"]), (3, 3))
    a.leases.release(waiting, time.time())
    for x in a.leases.active():
        a.leases.release(x["id"], time.time())

    jet.refuse("held", False, "held by the owner")
    rc, out, _ = w("up", "--for", "30", "--why", "q")
    check("up on a non-transient refusal: exit 2", (rc, "held by the owner" in out), (2, True))
    rc, out, err = w("up", "--for", "abc", "--why", "q")
    check("up with a bad duration is rejected before asking (message)", (rc != 0, "bad duration" in err), (True, True))
    rc, out, _ = w("up", "--for", "0", "--why", "q")
    check("up --for 0: the broker's minutes message, exit 2", (rc, "minutes" in out), (2, True))
    rc, out, _ = w("up", "--for", "5000m", "--why", "q")
    check("up with absurd minutes: exit 2 with the broker's message", (rc, "minutes" in out), (2, True))

    jet.wake_reply = (200, {"ok": True, "sent": True})
    jet.box = "awake"
    rc, out, err = w("run", "--for", "10", "--why", "run test", "--", "sh", "-c", "exit 7")
    last = a.store.recent_log(20, "lease_ended")[0]
    check("run -- sh -c 'exit 7' returns 7", rc, 7)
    check("...and released the lease", (a.leases.active(), "released" in last["detail"]), ([], True))
    rc, out, _ = w("run", "--for", "10", "--why", "run test", "--", "true")
    check("run returns 0 for a good command", rc, 0)

    rc, out, _ = w("renew", "--for", "10", "nope")
    check("renew unknown id: exit 2", rc, 2)
    rc, out, _ = w("idle", "on")
    check("idle on", (rc, a.idle.mode()), (0, "on"))
    rc, out, err = w("status", bro="http://127.0.0.1:1")
    check("broker unreachable: exit 4", rc, 4)
    rc, out, err = w("up", "--for", "5", bro="http://127.0.0.1:1")
    check("up with broker unreachable: exit 4", rc, 4)
    stop.set()
    srv.shutdown()
