"""Reads the hub's copy of the Jetson's last snapshot, and says whether it is fresh."""

from .net import http_json

STALE_S = 30


class Hub:
    """read(now) -> {"fresh": bool, "snap": dict or None, "why": str}."""

    def __init__(self, url, stale_s=STALE_S, timeout=4):
        self.url = url.rstrip("/")
        self.stale_s = stale_s
        self.timeout = timeout

    def read(self, now):
        """A stale or unreachable hub gives fresh=False: every idle condition is then unknown."""
        code, mirror = http_json("GET", self.url + "/api/mirror", timeout=self.timeout)
        push = mirror.get("last_push") if code == 200 and isinstance(mirror, dict) else None
        if not isinstance(push, (int, float)) or isinstance(push, bool):
            return {"fresh": False, "snap": None, "why": "hub unreachable or never pushed"}
        if now - push > self.stale_s:
            return {"fresh": False, "snap": None,
                    "why": "hub snapshot is %d s old" % (now - push)}
        code, snap = http_json("GET", self.url + "/api/now", timeout=self.timeout)
        if code != 200 or not isinstance(snap, dict):
            return {"fresh": False, "snap": None, "why": "hub snapshot unreadable"}
        return {"fresh": True, "snap": snap, "why": ""}
