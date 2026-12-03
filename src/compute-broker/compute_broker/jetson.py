"""Client for the Jetson's compute endpoints. The broker only ever asks; the Jetson decides."""

from .net import http_json

UNREACHABLE = {"ok": False, "refused": "jetson_unreachable", "transient": True,
               "detail": "the Jetson did not answer"}


class Jetson:
    """status(), wake(), sleep(). A network error is a transient refusal, never an exception."""

    def __init__(self, url, timeout=5):
        self.url = url.rstrip("/")
        self.timeout = timeout

    def status(self):
        """The Jetson's compute status, or {"box": "unknown", "error": ...} when unreachable."""
        code, data = http_json("GET", self.url + "/api/compute/status", timeout=self.timeout)
        if code != 200 or not isinstance(data, dict):
            err = data.get("error") if isinstance(data, dict) else None
            return {"box": "unknown", "error": err or "HTTP %s" % code}
        return data

    def wake(self, who, why, user=False):
        """Ask for a wake. 200 -> {"ok": True, ...}; 409 -> the refusal body."""
        body = {"who": who, "why": why}
        if user:
            body["user"] = True
        return self._act("wake", body)

    def sleep(self, who, why):
        """Ask for a hibernate (the Jetson refuses unless it is safe)."""
        return self._act("sleep", {"who": who, "why": why})

    def _act(self, action, body):
        code, data = http_json("POST", "%s/api/compute/%s" % (self.url, action), body,
                               timeout=self.timeout)
        if code == 0:
            return dict(UNREACHABLE, detail=(data or {}).get("error", UNREACHABLE["detail"]))
        if code == 200 and isinstance(data, dict):
            return data
        if isinstance(data, dict) and data.get("refused"):
            data.setdefault("ok", False)
            data.setdefault("transient", False)
            return data
        return {"ok": False, "refused": "jetson_error", "transient": True,
                "detail": "the Jetson answered HTTP %s" % code}

    def human_sleep(self):
        """The owner's hibernate from the dashboard (the Jetson's human route, which also sets the
        manual wake hold). Returns {"ok": bool, "detail", "refused"?}; never raises."""
        code, data = http_json("POST", self.url + "/api/control/hibernate", {}, timeout=30)
        data = data if isinstance(data, dict) else {}
        if code == 0:
            return dict(UNREACHABLE, detail=data.get("error", UNREACHABLE["detail"]))
        if code == 200:
            return {"ok": bool(data.get("ok", True)), "detail": data.get("detail")}
        if code == 409:
            return {"ok": False, "refused": "interlocked", "detail": data.get("error") or "refused"}
        return {"ok": False, "refused": "jetson_error",
                "detail": str(data.get("detail") or data.get("error") or "HTTP %s" % code)}
