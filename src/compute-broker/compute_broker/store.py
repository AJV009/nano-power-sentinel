"""SQLite store: leases, the usage log, per-minute samples and a small key/value table."""

import os
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS lease(id TEXT PRIMARY KEY, who TEXT, what TEXT, priority TEXT,
  asked REAL, until REAL, state TEXT, reason TEXT, code TEXT, ready_at REAL, ended_at REAL,
  how TEXT, user INTEGER, try_at REAL, woke_at REAL);
CREATE TABLE IF NOT EXISTS log(ts REAL, kind TEXT, who TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS sample(ts REAL, json TEXT);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
"""
FIELDS = ("who", "what", "priority", "asked", "until", "state", "reason", "code", "ready_at",
          "ended_at", "how", "user", "try_at", "woke_at")
ACTIVE = ("waiting", "waking", "ready")
SAMPLE_KEEP_S = 7 * 86400


class Store:
    """Thread-safe (one lock) wrapper; the HTTP threads and the ticker share it."""

    def __init__(self, path):
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.db.executescript(SCHEMA)

    def _run(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    def _rows(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    # -- for feature modules (bookings, queue, history): their own tables --
    def ensure(self, schema):
        """Run a module's CREATE TABLE IF NOT EXISTS script."""
        with self.lock:
            self.db.executescript(schema)

    def add_columns(self, table, cols):
        """Add missing columns ({name: sql type}) to a table; safe to call at every start."""
        have = {r["name"] for r in self._rows("PRAGMA table_info(%s)" % table)}
        for name, kind in cols.items():
            if name not in have:
                self._run("ALTER TABLE %s ADD COLUMN %s %s" % (table, name, kind))

    def run(self, sql, args=()):
        """Execute and commit one statement (feature modules)."""
        return self._run(sql, args)

    def rows(self, sql, args=()):
        """Query rows as dicts (feature modules)."""
        return self._rows(sql, args)

    def add_lease(self, **row):
        """Insert a lease; keys are the lease columns (id required)."""
        cols = ["id"] + [k for k in FIELDS if k in row]
        self._run("INSERT INTO lease(%s) VALUES(%s)" % (",".join(cols), ",".join("?" * len(cols))),
                  [row[c] for c in cols])

    def update_lease(self, lease_id, **row):
        """Change some columns of one lease."""
        cols = [k for k in row if k in FIELDS]
        if cols:
            self._run("UPDATE lease SET %s WHERE id=?" % ",".join(c + "=?" for c in cols),
                      [row[c] for c in cols] + [lease_id])

    def get_lease(self, lease_id):
        """One lease as a dict, or None."""
        rows = self._rows("SELECT * FROM lease WHERE id=?", (lease_id,))
        return rows[0] if rows else None

    def active_leases(self):
        """Leases that are waiting, waking or ready, oldest first."""
        marks = ",".join("?" * len(ACTIVE))
        return self._rows("SELECT * FROM lease WHERE state IN (%s) ORDER BY asked" % marks, ACTIVE)

    def log(self, ts, kind, who="", detail=""):
        """Append one usage-log row."""
        self._run("INSERT INTO log VALUES(?,?,?,?)", (ts, kind, who, detail))

    def recent_log(self, n=50, kind=None):
        """The last n log rows, newest first (optionally one kind)."""
        if kind:
            return self._rows("SELECT * FROM log WHERE kind=? ORDER BY rowid DESC LIMIT ?", (kind, n))
        return self._rows("SELECT * FROM log ORDER BY rowid DESC LIMIT ?", (n,))

    def add_sample(self, ts, text):
        """Store one per-minute sample and drop those older than 7 days."""
        self._run("INSERT INTO sample VALUES(?,?)", (ts, text))
        self._run("DELETE FROM sample WHERE ts < ?", (ts - SAMPLE_KEEP_S,))

    def samples(self):
        """All samples, oldest first."""
        return self._rows("SELECT * FROM sample ORDER BY ts")

    def kv_get(self, key, default=None):
        """A stored setting, or the default."""
        rows = self._rows("SELECT v FROM kv WHERE k=?", (key,))
        return rows[0]["v"] if rows else default

    def kv_set(self, key, value):
        """Store a setting."""
        self._run("INSERT OR REPLACE INTO kv VALUES(?,?)", (key, value))
