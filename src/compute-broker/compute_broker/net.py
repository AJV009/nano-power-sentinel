"""One tiny JSON-over-HTTP helper shared by the Jetson and hub clients. Never raises."""

import json
import urllib.error
import urllib.request


def http_json(method, url, body=None, timeout=5):
    """Return (http_status, parsed_json). Status 0 means the network failed."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            code, raw = res.status, res.read()
    except urllib.error.HTTPError as exc:
        code, raw = exc.code, exc.read()
    except Exception as exc:  # refused, timeout, DNS: the caller treats all alike
        return 0, {"error": "%s: %s" % (type(exc).__name__, exc)}
    try:
        return code, json.loads(raw or b"null")
    except ValueError:
        return code, {"error": "reply was not JSON"}
