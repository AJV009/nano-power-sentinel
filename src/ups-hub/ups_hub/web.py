"""The hub's HTTP server: ups_dash's own handler for every read route, plus

    POST /api/ingest   the Jetson's uplink (bearer token, gzip JSON)
    GET  /api/mirror   tells the shared web bundle it is the view-only copy
    GET  /api/config   the Jetson's last relayed config, marked not editable
    GET  /health       hub and home liveness, for Gatus

and a refusal for everything that would change anything. View-only by
decision (the owner, 2026-11-05): controls stay on the Jetson's dashboard, which
the bundle links to from the mirror bar."""

import gzip
import hmac
import json
import mimetypes
import os
from http.server import ThreadingHTTPServer

from ups_dash.server import make_handler

from . import ingest

MAX_BODY = 32 * 1024 * 1024
OVERRIDE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "web-override")


def make_hub_handler(live, store, watch, token_file, jetson_url):
    Base = make_handler(live, store)

    def token():
        with open(token_file) as fh:
            return fh.read().strip()

    class HubHandler(Base):
        server_version = "ups-hub/1.0"

        def _refuse(self):
            return self._json(403, {
                "error": "View-only copy on the server. Open the Jetson dashboard "
                         "to change anything: %s" % jetson_url,
                "jetson_url": jetson_url})

        def do_GET(self):
            route = self.path.split("?", 1)[0]
            if route == "/api/mirror":
                return self._json(200, dict(watch.state(), mirror=True,
                                            jetson_url=jetson_url,
                                            last_push=live.last_push))
            if route in ("/health", "/api/hub-health"):
                st = watch.state()
                return self._json(200 if st["hub"] == "ok" else 503, st)
            if route == "/api/config":
                cfg = dict(live.config or {"tunables": live.tunables})
                cfg["editable"] = False
                cfg["view_only"] = jetson_url
                return self._json(200, cfg)
            if not route.startswith("/api/") and self._override(route.lstrip("/")):
                return None
            return Base.do_GET(self)

        def _override(self, relpath):
            """Serve web-override/<relpath> when it exists: the server copy's
            own app name and icons, so it is told apart from the Jetson's on
            a home screen. Everything else is the shared bundle."""
            full = os.path.normpath(os.path.join(OVERRIDE_DIR, relpath))
            if not full.startswith(OVERRIDE_DIR + os.sep) or not os.path.isfile(full):
                return False
            with open(full, "rb") as fh:
                body = fh.read()
            ctype = ("application/manifest+json" if full.endswith(".webmanifest")
                     else mimetypes.guess_type(full)[0] or "application/octet-stream")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            try:
                self.wfile.write(body)
            except Exception:
                pass
            return True

        def do_PUT(self):
            return self._refuse()

        def do_POST(self):
            if self.path.split("?", 1)[0].rstrip("/") != "/api/ingest":
                return self._refuse()
            given = (self.headers.get("Authorization") or "").replace("Bearer ", "", 1)
            try:
                ok = bool(given) and hmac.compare_digest(given, token())
            except Exception:
                ok = False
            if not ok:
                return self._json(401, {"error": "bad token"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0 or n > MAX_BODY:
                    raise ValueError("bad content length")
                raw = self.rfile.read(n)
                if (self.headers.get("Content-Encoding") or "") == "gzip":
                    raw = gzip.decompress(raw)
                payload = json.loads(raw.decode("utf-8"))
                ingest.validate(payload)
                counts = ingest.apply(store, payload)
            except Exception as exc:
                return self._json(400, {"error": "%s: %s" % (type(exc).__name__, exc)})
            live.push(payload.get("snapshot"), payload.get("ring"),
                      payload.get("config"), payload.get("backlog"))
            return self._json(200, {"ok": True, "stored": counts})

    return HubHandler


def serve(live, store, watch, token_file, jetson_url, bind, port):
    handler = make_hub_handler(live, store, watch, token_file, jetson_url)
    srv = ThreadingHTTPServer((bind, port), handler)
    srv.daemon_threads = True
    print("[ups-hub] serving on %s:%d" % (bind, port), flush=True)
    srv.serve_forever()
