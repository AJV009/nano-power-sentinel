#!/usr/bin/env python3
"""compute-broker: leases on the W7900, a usage log and the idle-sleep rule.

Stdlib only, Python 3.9+. Settings come from the environment (the systemd unit's
Environment= lines). Spec: docs/COMPUTE-BROKER.md. If this process is down, the box
simply stays as it is; the Jetson's own logic never depends on it."""

import os
import sys
import threading
import time
import traceback
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)   # `python -I` does not add the script directory

from compute_broker import config, web                 # noqa: E402
from compute_broker.hub import Hub                     # noqa: E402
from compute_broker.idle import Idle                   # noqa: E402
from compute_broker.jetson import Jetson               # noqa: E402
from compute_broker.leases import Leases               # noqa: E402
from compute_broker.notify import Notifier             # noqa: E402
from compute_broker.store import Store                 # noqa: E402

LEASE_TICK_S, IDLE_TICK_S = 5, 60


def gpu_busy_from(hub):
    """() -> the hub's last GPU busy % (None when unknown), for the 'GPU busy' lease warning."""
    def read():
        snap = hub.read(time.time())["snap"] or {}
        return (((snap.get("box") or {}).get("vitals") or {}).get("gpu") or {}).get("busy_pct")
    return read


def ticker(app):
    """Background loop: lease housekeeping every 5 s, the idle rule every minute, then every
    feature module's own job from app.tickers ([period_s, fn(now)] pairs, added in main)."""
    jobs = [[LEASE_TICK_S, app.leases.tick, 0.0], [IDLE_TICK_S, app.idle.tick, 0.0]]
    jobs += [[period, fn, 0.0] for period, fn in app.tickers]
    while True:
        now = time.time()
        for job in jobs:
            if now - job[2] >= job[0]:
                job[2] = now
                try:
                    job[1](now)
                except Exception:      # one failing job never stops the others
                    traceback.print_exc()
        time.sleep(LEASE_TICK_S)


def main():
    cfg = config.load()
    store = Store(cfg["db"])
    jetson = Jetson(cfg["jetson_url"])
    hub = Hub(cfg["hub_url"])
    notifier = Notifier(cfg["notify"])
    leases = Leases(store, jetson, notifier, gpu_busy_from(hub), cfg["gpu_busy_max"])
    idle = Idle(store, jetson, hub, leases, cfg, notifier)
    app = SimpleNamespace(store=store, jetson=jetson, hub=hub, leases=leases, idle=idle, clock=time.time,
                          cfg=cfg, notifier=notifier, routes=[], tickers=[])
    # feature modules register here: each install(app) appends to app.routes / app.tickers
    from compute_broker import routes_bookings; routes_bookings.install(app)  # noqa: E401,E702
    from compute_broker import routes_dash; routes_dash.install(app)  # noqa: E401,E702
    from compute_broker import routes_queue; routes_queue.install(app)  # noqa: E401,E702
    threading.Thread(target=ticker, args=(app,), daemon=True).start()
    print("[broker] db=%s jetson=%s hub=%s idle=%s/%g min" % (
        cfg["db"], cfg["jetson_url"], cfg["hub_url"], idle.mode(), cfg["idle_min"]), flush=True)
    web.serve(app, cfg["bind"], cfg["port"])


if __name__ == "__main__":
    main()
