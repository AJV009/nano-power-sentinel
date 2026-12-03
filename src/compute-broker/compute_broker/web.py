"""HTTP API (JSON in, JSON out, errors as {"error": ...}; never a traceback to the client):

  POST /leases {who, what, minutes, priority?, user?}   GET /leases   GET /leases/<id>
  POST /leases/<id>/renew {minutes}   DELETE /leases/<id>
  GET /status   GET /health   POST /idle {mode}

Feature modules add routes without editing this file: append a callable to `app.routes`.
  route(app, method, parts, query, body, now) -> None | (code, payload) | (code, Raw)
`parts` is the path split on "/", `query` a {name: last value} dict, `body` a () -> dict
callable (raises ValueError on bad JSON). Raise ValueError (400), LookupError (404) or
Conflict (409). They are tried in order, before the built-in routes."""

import json
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote

from .idle import MODES
from .leases import Conflict

MAX_BODY = 64 * 1024


class Raw:
    """A non-JSON reply (the dashboard's files): Raw(content_type, bytes, {header: value})."""

    def __init__(self, ctype, data, headers=None):
        self.ctype, self.data, self.headers = ctype, data, headers or {}


def make_handler(app):
    """`app` carries leases, idle, store, jetson, hub and clock (a () -> epoch callable)."""

    class Handler(BaseHTTPRequestHandler):
        server_version = "compute-broker/1.0"

        def log_message(self, fmt, *args):   # keep the journal for our own lines
            pass

        def _send(self, code, payload):
            headers = {}
            if isinstance(payload, Raw):
                ctype, body, headers = payload.ctype, payload.data, payload.headers
            else:
                ctype, body = "application/json", json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            for k, v in headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY or n < 0:   # a negative length would read until the client hangs up
                raise ValueError("body too large" if n > 0 else "bad Content-Length")
            raw = self.rfile.read(n) if n else b""
            if not raw:
                return {}
            try:
                data = json.loads(raw.decode("utf-8"))
            except ValueError:
                raise ValueError("body is not valid JSON")
            if not isinstance(data, dict):
                raise ValueError("body must be a JSON object")
            return data

        def _dispatch(self, method):
            path, _, qs = self.path.partition("?")
            parts = [unquote(p) for p in path.split("/") if p]
            query = {k: v[-1] for k, v in parse_qs(qs).items()}
            try:
                out = None
                for route in getattr(app, "routes", ()):
                    out = route(app, method, parts, query, self._body, app.clock())
                    if out is not None:
                        break
                if out is None:
                    out = self._route(method, parts)
            except ValueError as exc:
                return self._send(400, {"error": str(exc)})
            except LookupError as exc:
                return self._send(404, {"error": str(exc)})
            except Conflict as exc:
                return self._send(409, {"error": str(exc)})
            except Exception:
                traceback.print_exc(file=sys.stderr)
                return self._send(500, {"error": "internal error, see the broker log"})
            if out is None:
                return self._send(404, {"error": "no such route"})
            return self._send(*out)

        do_GET = lambda self: self._dispatch("GET")        # noqa: E731
        do_POST = lambda self: self._dispatch("POST")      # noqa: E731
        do_DELETE = lambda self: self._dispatch("DELETE")  # noqa: E731

        def _route(self, method, parts):
            now = app.clock()
            if method == "GET" and parts == ["health"]:
                return 200, self._health(now)
            if method == "GET" and parts == ["status"]:
                return 200, self._status(now)
            if parts == ["idle"] and method == "POST":
                mode = self._body().get("mode")
                if mode not in MODES:
                    raise ValueError("mode must be one of on, off, dry")
                app.idle.set_mode(mode, now)
                return 200, {"mode": mode}
            if parts == ["leases"]:
                if method == "GET":
                    return 200, {"leases": app.leases.active()}
                if method == "POST":
                    b = self._body()
                    lease = app.leases.create(b.get("who") or "?", b.get("what") or "", b.get("minutes"),
                                              now, b.get("priority") or "normal", bool(b.get("user")))
                    return 200, dict(lease, **{"id": lease["id"], "state": lease["state"]})
            if len(parts) >= 2 and parts[0] == "leases":
                lid = parts[1]
                if len(parts) == 2 and method == "GET":
                    lease = app.leases.get(lid)
                    if lease is None:
                        raise LookupError("no such lease")
                    return 200, lease
                if len(parts) == 2 and method == "DELETE":
                    return 200, app.leases.release(lid, now)
                if len(parts) == 3 and parts[2] == "renew" and method == "POST":
                    return 200, app.leases.renew(lid, self._body().get("minutes"), now)
            return None

        def _health(self, now):
            jet = "unreachable" if "error" in app.jetson.status() else "ok"
            return {"ok": True, "jetson": jet, "hub": "ok" if app.hub.read(now)["fresh"] else "stale"}

        def _status(self, now):
            snap = app.hub.read(now)["snap"] or {}
            return {"now": now, "box": app.jetson.status(), "ups": snap.get("ups"),
                    "leases": app.leases.active(), "idle": app.idle.status(now),
                    "log": app.store.recent_log(50)}

    return Handler


def serve(app, bind, port):
    """Run the API (blocking)."""
    srv = ThreadingHTTPServer((bind, port), make_handler(app))
    srv.daemon_threads = True
    print("[broker] serving on %s:%d" % (bind, port), flush=True)
    srv.serve_forever()
