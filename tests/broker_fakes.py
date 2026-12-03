"""Shared fakes for tests/test_broker.py: a fake Jetson and hub (real HTTP servers), a recording
notifier, and a builder that wires the real Leases / Idle on an injected clock."""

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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BROKER = os.path.join(ROOT, "src", "compute-broker")
sys.path.insert(0, BROKER)

from compute_broker import config                       # noqa: E402
from compute_broker.hub import Hub                      # noqa: E402
from compute_broker.idle import Idle                    # noqa: E402
from compute_broker.jetson import Jetson                # noqa: E402
from compute_broker.leases import Leases                # noqa: E402
from compute_broker.store import Store                  # noqa: E402

FAILS = []
T0 = 1_000_000.0


def check(name, got, want):
    ok = got == want
    print("%s  %s%s" % ("ok  " if ok else "FAIL", name, "" if ok else "  got %r want %r" % (got, want)))
    if not ok:
        FAILS.append(name)


def serve(handler):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class FakeJetson:
    """Answers the three compute endpoints from mutable state; records every call."""

    def __init__(self):
        self.box, self.calls = "hibernated", []
        self.wake_reply = (200, {"ok": True, "sent": True})
        self.sleep_reply = (200, {"ok": True})
        self.status_code = 200
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _out(self, code, obj):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                self._out(fake.status_code, {"box": fake.box, "ssh": fake.box == "awake", "charge": 53.0,
                                             "wake_gate": 85.0, "hold": False})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                action = self.path.rsplit("/", 1)[1]
                fake.calls.append((action, body))
                self._out(*(fake.wake_reply if action == "wake" else fake.sleep_reply))

        self.srv = serve(H)
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]

    def refuse(self, code, transient=True, detail="no"):
        self.wake_reply = (409, {"ok": False, "refused": code, "detail": detail, "transient": transient})

    def count(self, action):
        return len([c for c in self.calls if c[0] == action])


def good_snap():
    return {"ts": T0, "ups": {"ok": True, "on_battery": False, "charge": 90, "flags": "OL"},
            "box": {"state": "awake", "vitals": {
                "gpu": {"busy_pct": 0},
                "activity": {"user_idle_s": 900.0, "load1": 0.1, "load15": 0.1, "gpu_busy_pct": 0,
                             "gpu_procs": [], "inhibited": False}}},
            "episode": None, "park": {"phase": None}}


class FakeHub:
    """/api/now and /api/mirror; `push` is the last_push epoch in the test clock."""

    def __init__(self, clock):
        self.snap, self.push, self.fail, self.clock = good_snap(), None, False, clock
        fake = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if fake.fail:
                    self.send_response(500)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                push = fake.clock[0] if fake.push is None else fake.push
                obj = {"last_push": push} if self.path.endswith("mirror") else fake.snap
                body = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.srv = serve(H)
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]

    def act(self, **kw):
        self.snap["box"]["vitals"]["activity"].update(kw)


class Rec:
    """Notifier stand-in that records (kind, title)."""

    def __init__(self):
        self.sent = []

    def send(self, kind, title, body=""):
        self.sent.append((kind, title))


def build(jet, hub, clock, db=":memory:", mode="on", **cfg_over):
    cfg = config.load({"BROKER_IDLE_MODE": mode, "BROKER_IGNORE_GPU_PROCS": "Xorg, kwin_wayland"})
    cfg.update(cfg_over)
    store, rec = Store(db), Rec()
    jetson, hubc = Jetson(jet.url), Hub(hub.url)

    def gpu():
        snap = hubc.read(clock[0])["snap"] or {}
        return snap["box"]["vitals"]["gpu"]["busy_pct"] if snap else None

    leases = Leases(store, jetson, rec, gpu, cfg["gpu_busy_max"])
    idle = Idle(store, jetson, hubc, leases, cfg, rec)
    return SimpleNamespace(store=store, jetson=jetson, hub=hubc, leases=leases, idle=idle, rec=rec,
                           clock=lambda: clock[0], cfg=cfg)


def call(app_url, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(app_url + path, data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def ticks(app, clock, n, step=60):
    for _ in range(n):
        clock[0] += step
        app.idle.tick(clock[0])
