"""House rule: no code file over 300 lines in the compute broker (server, front end, tests).
Run: python3 tests/test_code_size_broker.py (also collected by pytest)."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LIMIT = 300
CODE = ("*.py", "*.js", "*.mjs", "*.css", "*.sh")
SCOPES = ("src/compute-broker", "tests")
SKIP = ("__pycache__/", "vendor/", ".venv/", "node_modules/")
ONLY = ("tests/test_dash.py", "tests/test_code_size_broker.py", "tests/test_broker.py", "tests/test_bookings.py",
        "tests/test_queue.py", "tests/broker_fakes.py", "tests/broker_http_checks.py", "tests/dash_seed.py",
        "tests/test_integration_broker.py", "tests/queue_review_checks.py", "tests/bookings_review_checks.py",
        "tests/bookings_rig.py", "tests/bookings_cli_checks.py")


def code_files():
    """Broker code files (server, client, web, and its tests), skipping caches and vendored code."""
    for scope in SCOPES:
        for pat in CODE:
            for p in (ROOT / scope).rglob(pat):
                rel = p.relative_to(ROOT).as_posix()
                if rel.startswith(SKIP) or any(s in rel for s in SKIP):
                    continue
                if scope == "tests" and rel not in ONLY:
                    continue
                yield rel, p


def over_the_limit():
    """{file: lines} for every broker file above LIMIT."""
    return {rel: n for rel, p in code_files() if (n := len(p.read_text(errors="ignore").splitlines())) > LIMIT}


def test_no_code_file_over_the_limit():
    """Every broker code file stays at or under LIMIT lines."""
    over = over_the_limit()
    assert not over, "split these into modules (lines): %s" % over


if __name__ == "__main__":
    bad = over_the_limit()
    n = len(list(code_files()))
    print("%s: %d files checked, limit %d" % ("FAIL" if bad else "ok", n, LIMIT), bad or "")
    print("ALL PASS" if not bad else "FAILED")
    sys.exit(1 if bad else 0)
