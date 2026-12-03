"""Phone notifications through notify-hub's client (service "ups"), never a raw ntfy post."""

import subprocess
import sys

SERVICE = "ups"


class Notifier:
    """send(kind, title, body). With no BROKER_NOTIFY path the message is only logged."""

    def __init__(self, path="", log=print):
        self.path = path
        self.log = log

    def send(self, kind, title, body=""):
        """Never raises: a failed push must not break a lease or an idle check."""
        self.log("[broker] notify %s: %s - %s" % (kind, title, body))
        if not self.path:
            return False
        try:
            subprocess.run([sys.executable, self.path, SERVICE, kind, title, body or "-"],
                           timeout=15, check=False, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
            return True
        except Exception as exc:
            self.log("[broker] notify failed: %s" % exc)
            return False
