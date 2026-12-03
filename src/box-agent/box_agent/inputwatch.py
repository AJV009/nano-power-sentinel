"""Last keyboard/pointer activity, from /dev/input/event* timestamps.

Works on Wayland and X11 alike and does not depend on the desktop setting
logind's IdleHint.  Needs read access to the event nodes (group `input`).

Safe direction: anything that cannot be measured is None, never "idle".
"""

import errno
import glob
import os
import select
import threading
import time

RESCAN_S = 60.0


def _nonzero_mask(path):
    """True when a sysfs capability bitmask (hex words) has any bit set."""
    try:
        with open(path) as fh:
            return int(fh.read().replace(" ", "").strip() or "0", 16) != 0
    except Exception:
        return False


class InputWatch(object):
    def __init__(self, root="/dev/input", sys="/sys/class/input"):
        self.root, self.sys = root, sys
        self._fds = {}            # fd -> device name
        self._last = None         # time of the last input, or of a device change
        self._lock = threading.Lock()
        self.problems = []        # why devices could not be opened, for errors
        self._started = False

    def _is_input_device(self, name):
        caps = os.path.join(self.sys, name, "device", "capabilities")
        return _nonzero_mask(os.path.join(caps, "key")) or \
            _nonzero_mask(os.path.join(caps, "rel"))

    def _stamp(self, when=None):
        with self._lock:
            self._last = time.time() if when is None else when

    def _drop(self, fd):
        try:
            os.close(fd)
        except OSError:
            pass
        self._fds.pop(fd, None)
        # A device change (unplug, resume) is unknown territory: count it as
        # activity so a sleep is never decided on a half-blind watcher.
        self._stamp()

    def scan(self):
        """Open any new keyboard/pointer node; forget problems from the last scan."""
        problems = []
        have = set(self._fds.values())
        for path in sorted(glob.glob(os.path.join(self.root, "event*"))):
            name = os.path.basename(path)
            if name in have or not self._is_input_device(name):
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError as exc:
                problems.append("%s: %s" % (name, exc.strerror or exc))
                continue
            self._fds[fd] = name
            self._stamp()
        self.problems = problems

    def _drain(self, fd):
        try:
            data = os.read(fd, 4096)
        except OSError as exc:
            if exc.errno in (errno.EAGAIN, errno.EINTR):
                return
            return self._drop(fd)          # ENODEV after unplug or resume
        if not data:
            return self._drop(fd)          # a node that reads EOF is gone
        self._stamp()

    def run(self):
        next_scan = 0.0
        while True:
            try:
                if time.time() >= next_scan:
                    self.scan()
                    next_scan = time.time() + RESCAN_S
                if not self._fds:
                    time.sleep(1.0)
                    continue
                ready, _, _ = select.select(list(self._fds), [], [], 1.0)
                for fd in ready:
                    self._drain(fd)
            except Exception:
                time.sleep(1.0)            # never let the thread die

    def start(self):
        if self._started:
            return
        self._started = True
        self.scan()
        threading.Thread(target=self.run, name="inputwatch", daemon=True).start()

    def idle_s(self, now=None):
        """Seconds since the last input, or None until a device is open."""
        with self._lock:
            last = self._last
        if not self._fds or last is None:
            return None
        return max(0.0, (time.time() if now is None else now) - last)

    def devices(self):
        return len(self._fds)
