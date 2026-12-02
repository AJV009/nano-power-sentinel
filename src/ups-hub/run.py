#!/usr/bin/env python3
"""ups-hub: the server-side, view-only copy of the Jetson's power dashboard.

Stdlib only. Imports the ups_dash package (store, logtext, the HTTP handler and
the web bundle) from UPS_DASH_DIR, so the Jetson and the hub serve one code
base. Design: docs/SPLIT-DESIGN.md. Settings come from the environment
(the systemd unit's EnvironmentFile); nothing secret is in it, only paths."""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DASH = os.environ.get("UPS_DASH_DIR") or os.path.join(os.path.dirname(HERE), "ups-dash")
sys.path.insert(0, DASH)
sys.path.insert(0, HERE)

from ups_dash.store import Store          # noqa: E402

from ups_hub.live import Live             # noqa: E402
from ups_hub.watch import Watch           # noqa: E402
from ups_hub import web                   # noqa: E402

DATA = os.environ.get("HUB_DATA") or os.path.expanduser("~/.local/share/ups-hub")
CONF = os.environ.get("HUB_CONF") or os.path.expanduser("~/.config/ups-hub")


def env(name, default):
    return os.environ.get(name) or default


def main():
    jetson = env("HUB_JETSON_URL", "https://jetson.example.ts.net/")
    hub_url = env("HUB_PUBLIC_URL", "https://hub.example.ts.net:8088/")
    ntfy = {"url": env("HUB_NTFY_URL", "http://127.0.0.1:8090"),
            "topic": env("HUB_NTFY_TOPIC", "servers"),
            "token_file": env("HUB_NTFY_TOKEN_FILE",
                              os.path.expanduser("~/.config/server-monitoring/ntfy.token"))}
    token_file = env("HUB_TOKEN_FILE", os.path.join(CONF, "ingest.token"))
    if not os.path.isfile(token_file):
        sys.exit("[ups-hub] no ingest token at %s" % token_file)
    store = Store(os.path.join(DATA, "telemetry.db"))
    live = Live(os.path.join(DATA, "state.json"))
    watch = Watch(live, store, ntfy, jetson, hub_url)
    watch.start()
    print("[ups-hub] dash=%s data=%s jetson=%s ntfy=%s/%s" % (
        DASH, DATA, jetson, ntfy["url"], ntfy["topic"]), flush=True)
    web.serve(live, store, watch, token_file, jetson,
              env("HUB_BIND", "127.0.0.1"), int(env("HUB_PORT", "8088")))


if __name__ == "__main__":
    main()
