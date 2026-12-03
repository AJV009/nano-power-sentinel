"""Shared pieces of the w7900 CLI: broker URL, one HTTP call, duration parsing, the remembered lease id."""

import getpass, json, os, re, socket, sys, time  # noqa: E401
import urllib.error
import urllib.request

OK, REFUSED, WAITING, UNREACHABLE = 0, 2, 3, 4


class Unreachable(Exception):
    """The broker did not answer."""


def broker_url():
    """Broker URL from the environment or the config file."""
    url = os.environ.get("W7900_BROKER", "").strip()
    if not url:
        try:
            with open(os.path.expanduser("~/.config/w7900/broker")) as fh:
                url = fh.readline().strip()
        except OSError:
            pass
    if not url:
        sys.exit("w7900: no broker URL; set $W7900_BROKER or write ~/.config/w7900/broker")
    return url.rstrip("/")


def call(method, path, body=None):
    """One broker call -> (http_status, json). Raises Unreachable on a network error."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(broker_url() + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=20) as res:
            code, raw = res.status, res.read()
    except urllib.error.HTTPError as exc:
        code, raw = exc.code, exc.read()
    except Exception as exc:
        raise Unreachable("broker %s not reachable: %s" % (broker_url(), exc))
    try:
        return code, json.loads(raw or b"null")
    except ValueError:
        return code, {"error": "broker sent a non-JSON reply (HTTP %s)" % code}


def minutes(text):
    """90, 90m, 2h, 1h30m -> minutes."""
    m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m?)?", str(text).strip())
    if not m or not (m.group(1) or m.group(2)):
        raise SystemExit("w7900: bad duration %r (try 90m, 2h, 1h30m)" % text)
    return int(m.group(1) or 0) * 60 + int(m.group(2) or 0)


def cache_file():
    """Where the last lease id is kept."""
    return os.path.expanduser("~/.cache/w7900/lease")


def remember(lease_id):
    """Keep the last lease id so `release` works with no argument."""
    try:
        os.makedirs(os.path.dirname(cache_file()), exist_ok=True)
        open(cache_file(), "w").write(lease_id + "\n")
    except OSError:
        pass


def last_id(given):
    """The id given, else the last remembered one."""
    if given:
        return given
    try:
        return open(cache_file()).read().strip()
    except OSError:
        sys.exit("w7900: no lease id given and none remembered")


def default_who():
    """user@hostname."""
    try:
        return "%s@%s" % (getpass.getuser(), socket.gethostname())
    except Exception:
        return "unknown@unknown"


def hhmm(ts):
    """Epoch -> local HH:MM."""
    return time.strftime("%H:%M", time.localtime(ts))


def line(lease):
    """One human line for a lease state."""
    text = lease["state"]
    if lease.get("reason"):
        text += ": " + lease["reason"]
    return text


def fail(out, code):
    """Print a broker error and return the 'refused' exit code."""
    print("w7900: %s" % out.get("error", "HTTP %s" % code), file=sys.stderr)
    return REFUSED

