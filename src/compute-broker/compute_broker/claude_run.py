"""Ask the Claude scheduler for a decision: one headless command, prompt on stdin, JSON on stdout."""

import json
import os
import shlex
import shutil
import subprocess
import tempfile

PROMPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scheduler", "PROMPT.md")


def last_json(text):
    """The last top-level JSON object in `text` (a decision may follow log noise), or None."""
    dec, found, i = json.JSONDecoder(), None, 0
    while True:
        i = text.find("{", i)
        if i < 0:
            return found
        try:
            obj, end = dec.raw_decode(text, i)
        except ValueError:
            i += 1
            continue
        if isinstance(obj, dict):
            found = obj
        i = end


def decide(state, timeout=120, cmd="", prompt_file=PROMPT):
    """Run `cmd` (BROKER_SCHEDULER_CMD) in an empty temp dir with PROMPT.md + the state on stdin.
    Returns the decision dict, or None on any failure (no command, error, timeout, no usable JSON)."""
    if not cmd:
        return None
    work = tempfile.mkdtemp(prefix="broker-sched-")
    try:
        with open(prompt_file) as f:
            prompt = f.read()
        text = prompt + "\n\nSTATE:\n" + json.dumps(state, indent=1) + "\n"
        res = subprocess.run(shlex.split(cmd), input=text, capture_output=True, text=True,
                             timeout=timeout, cwd=work)
        out = last_json(res.stdout or "")
        if res.returncode != 0 or not out or not ({"grant", "pause", "ask_owner"} & set(out)):
            return None
        return out
    except Exception:
        return None
    finally:
        shutil.rmtree(work, ignore_errors=True)
