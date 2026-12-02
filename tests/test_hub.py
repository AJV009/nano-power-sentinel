#!/usr/bin/env python3
"""ups-hub: ingest is idempotent, the HTTP surface is view-only, and the
dead-man fires once on silence, classifies power cuts, waits for the backlog
before the back-online report, and survives a hub restart.

Runs a real hub on a free loopback port with a temp DB; ntfy is replaced by a
recorder. No network beyond 127.0.0.1.   Usage: python3 tests/test_hub.py"""

import gzip
import json
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "src", "ups-dash"), os.path.join(ROOT, "src", "ups-hub")]

from ups_dash.store import Store             # noqa: E402
from ups_hub import watch as W, web          # noqa: E402
from ups_hub.live import Live                # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print("%s  %s %s" % ("ok  " if ok else "FAIL", name, detail))
    if not ok:
        FAILS.append(name)


def call(port, method, path, body=None, token=None, gz=False):
    data = json.dumps(body).encode() if body is not None else None
    if gz and data:
        data = gzip.compress(data)
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=data, method=method)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    if gz:
        req.add_header("Content-Encoding", "gzip")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def payload(t0, on_battery=False, backlog=False):
    return {"v": 1, "backlog": backlog,
            "snapshot": {"ts": t0, "ups": {"status": "OB DISCHRG" if on_battery else "OL",
                                           "on_battery": on_battery},
                         "charge": 80, "box": {"state": "awake"}, "park": {"phase": None}},
            "ring": [{"ts": t0, "charge": 80}],
            "events": [{"id": 1, "ts": t0 - 30, "kind": "ups_status",
                        "detail": json.dumps({"from": "OL", "to": "OB DISCHRG", "charge": 100, "watts": 60})},
                       {"id": 2, "ts": t0 - 20, "kind": "box_state",
                        "detail": json.dumps({"from": "awake", "to": "hibernated"})}],
            "samples": [{"ts": t0 - 1, "res": 1, "charge": 81}, {"ts": t0, "res": 1, "charge": 80}],
            "episodes": [{"id": 7, "started": t0 - 30, "kind": "outage", "charge_start": 100}]}


def main():
    tmp = tempfile.mkdtemp(prefix="hubtest-")
    tok = os.path.join(tmp, "token")
    with open(tok, "w") as fh:
        fh.write("s3cret")
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    store, live = Store(os.path.join(tmp, "t.db")), Live(os.path.join(tmp, "state.json"))
    sent = []
    W.notify.post = lambda u, t, f, title, body, prio, tags: sent.append((prio, title, body)) or True
    ntfy = {"url": "x", "topic": "servers", "token_file": "x"}
    watch = W.Watch(live, store, ntfy, "https://jetson/", "https://hub/")
    threading.Thread(target=web.serve, args=(live, store, watch, tok, "https://jetson/",
                                             "127.0.0.1", port), daemon=True).start()
    time.sleep(0.5)
    t0 = time.time()

    code, _ = call(port, "POST", "/api/ingest", payload(t0), token="wrong")
    check("ingest refuses a bad token", code == 401, code)
    for i in (1, 2):
        code, res = call(port, "POST", "/api/ingest", payload(t0), token="s3cret", gz=True)
        check("gzip ingest #%d stored" % i, code == 200 and res["stored"]["events"] == 2, res)
    st = store.stats()
    check("a repeated batch changes nothing", st["events"] == 2 and st["samples_1hz"] == 2
          and st["episodes"] == 1, st)
    code, _ = call(port, "POST", "/api/ingest", {"v": 1, "events": "x"}, token="s3cret")
    check("malformed payload is a 400", code == 400, code)
    for method, path in (("PUT", "/api/config"), ("POST", "/api/control/wake")):
        code, res = call(port, method, path, {})
        check("%s %s refused (view-only)" % (method, path), code == 403 and "jetson" in res.get("jetson_url", ""), code)
    code, m = call(port, "GET", "/api/mirror")
    check("api/mirror says mirror + jetson url", code == 200 and m["mirror"] and m["home"] == "live", m)
    for path in ("/api/now", "/api/log?limit=5", "/api/episodes", "/api/episode/7", "/api/health", "/api/config"):
        code, _ = call(port, "GET", path)
        check("GET %s" % path, code == 200, code)

    watch.step(t0 + 100)
    check("no alert before 180 s", not sent)
    watch.step(t0 + 200)
    check("silence alert after 180 s, high priority on mains",
          len(sent) == 1 and sent[0][0] == 4 and "silent" in sent[0][1], sent[-1:])
    watch.step(t0 + 260)
    check("alerts once per silence", len(sent) == 1)
    again = W.Watch(live, store, ntfy, "j", "h")
    check("silence survives a hub restart", again.silent_since is not None)

    live.push(payload(t0)["snapshot"], [], None, True)
    watch.step(time.time())
    check("no back-online report while the backlog drains", len(sent) == 1)
    live.push(payload(t0)["snapshot"], [], None, False)
    watch.step(time.time())
    check("back-online report once drained (silent, priority 2)", len(sent) == 2 and "Home back" in sent[1][1] and sent[1][0] == 2, sent[-1][1])
    check("report lists the buffered events", "OB DISCHRG" in sent[1][2] and "hibernated" in sent[1][2])

    check("power cut classified from the last snapshot",
          W.classify(payload(t0, on_battery=True)["snapshot"])[0] is True)
    check("mains classified as not a power cut", W.classify(payload(t0)["snapshot"])[0] is False)
    print("\n%d failed" % len(FAILS) if FAILS else "\nall passed")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
