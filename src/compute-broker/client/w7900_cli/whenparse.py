"""Turn the --at text of `w7900 book` into epoch seconds (local time of the machine running the CLI)."""

import re
import time
from datetime import datetime, timedelta

from .core import minutes

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
FORMS = "HH:MM, today HH:MM, tomorrow HH:MM, mon..sun HH:MM, YYYY-MM-DD HH:MM, +90m, +2h"


def bad(text):
    """Exit with the accepted forms."""
    raise SystemExit("w7900: bad time %r (try %s)" % (text, FORMS))


def parse_when(text, now=None):
    """Epoch for WHEN. `now` (epoch) is injectable for tests."""
    now = time.time() if now is None else now
    text = str(text).strip().lower()
    if text.startswith("+"):
        return now + minutes(text[1:]) * 60
    cur = datetime.fromtimestamp(now)
    m = re.fullmatch(r"(?:(today|tomorrow|[a-z]{3,9}|\d{4}-\d{2}-\d{2})\s+)?(\d{1,2}):(\d{2})", text)
    if not m or int(m.group(2)) > 23 or int(m.group(3)) > 59:
        bad(text)
    word, hh, mm = m.group(1), int(m.group(2)), int(m.group(3))
    at = lambda day: datetime(day.year, day.month, day.day, hh, mm)    # noqa: E731
    if word is None:
        out = at(cur)
        return (out if out > cur else out + timedelta(days=1)).timestamp()
    if word == "today":
        return at(cur).timestamp()
    if word == "tomorrow":
        return at(cur + timedelta(days=1)).timestamp()
    if word[:3] in DAYS and not word[0].isdigit():
        ahead = (DAYS.index(word[:3]) - cur.weekday()) % 7
        out = at(cur + timedelta(days=ahead))
        return (out if out > cur else out + timedelta(days=7)).timestamp()
    try:
        return at(datetime.strptime(word, "%Y-%m-%d")).timestamp()
    except ValueError:
        bad(text)
