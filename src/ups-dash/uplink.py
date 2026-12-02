#!/usr/bin/env python3
"""ups-uplink entry point (ups-uplink.service). Reads /etc/ups-dash/hub.json:
{"url": "https://<hub>:8088", "token": "<ingest token>"}. Without that file
the unit doesn't start (ConditionPathExists), so a site with no hub runs
exactly as before."""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from ups_dash.uplink import Uplink     # noqa: E402

CONF = os.environ.get("UPS_UPLINK_CONF", "/etc/ups-dash/hub.json")
DB = os.environ.get("UPS_DASH_DB", "/var/lib/ups-dash/telemetry.db")
DASH = os.environ.get("UPS_UPLINK_DASH", "http://127.0.0.1:8088")
STATE = os.environ.get("STATE_DIRECTORY", "/var/lib/ups-uplink")


def main():
    with open(CONF) as fh:
        conf = json.load(fh)
    Uplink(conf["url"], conf["token"], DB, DASH,
           os.path.join(STATE, "cursor.json")).run()


if __name__ == "__main__":
    main()
