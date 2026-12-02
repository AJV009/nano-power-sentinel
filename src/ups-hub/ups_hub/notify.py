"""Post to the self-hosted ntfy (topic "servers", the one the owner subscribes
to for server health). The token is read from a file at send time, never
logged, never in the environment."""

import urllib.request


def post(url, topic, token_file, title, body, priority=3, tags=""):
    try:
        with open(token_file) as fh:
            token = fh.read().strip()
    except Exception as exc:
        print("[ups-hub] ntfy: no token (%s), not sent: %s" % (exc, title), flush=True)
        return False
    req = urllib.request.Request(
        "%s/%s" % (url.rstrip("/"), topic), data=body.encode("utf-8"), method="POST",
        headers={"Title": title.encode("utf-8").decode("latin-1", "replace"),
                 "Priority": str(priority), "Tags": tags,
                 "X-Service": "home",   # for notify-hub (_TEMP_/notify-hub); plain ntfy ignores it
                 "Authorization": "Bearer " + token})
    try:
        with urllib.request.urlopen(req, timeout=10) as res:
            ok = 200 <= res.status < 300
    except Exception as exc:
        print("[ups-hub] ntfy post failed (%s): %s" % (exc, title), flush=True)
        return False
    print("[ups-hub] ntfy %s: %s" % ("sent" if ok else "refused", title), flush=True)
    return ok
