#!/usr/bin/env python3
"""updates.py: is there a newer version of this dashboard on GitHub? (2026-12-23)

pages.py asks on every run; GitHub itself is asked every 6 hours. It only looks: nothing is
installed, and the notice on the System page never counts as a problem. What's new is worked out
again each time from this clone, so the notice goes as soon as update.sh has run.
"""
import os
import subprocess

from dashlib import read_json, write_json_atomic

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVERY_S, RETRY_S, SHOWN = 6 * 3600, 3600, 8


def git(repo, *args, timeout=10):
    """git's output, or None when it failed. It never stops to ask for a password."""
    try:
        r = subprocess.run(["/usr/bin/git", "-C", repo, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
                           env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
        return r.stdout.strip() if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, UnicodeDecodeError):
        return None


def current(now, state_file, repo=REPO):
    """{"checked": when GitHub last answered, "failing": bool, "count": n, "changes": [newest first],
    "own": this copy's code was changed here, so update.sh refuses}, or None when this folder isn't a clone."""
    if not os.path.isdir(os.path.join(repo, ".git")):
        return None
    s = read_json(state_file)
    s = s if isinstance(s, dict) else {}
    num = lambda k: s[k] if isinstance(s.get(k), (int, float)) and not isinstance(s.get(k), bool) and s[k] <= now else 0
    tried, checked = num("tried"), num("checked")
    failing = tried > checked
    # not while update.sh is at work: it does its own fetch
    if now - tried >= (RETRY_S if failing else EVERY_S) and not os.path.isdir(os.path.join(repo, ".git", "dash-update.lock")):
        failing = git(repo, "fetch", "-q", "origin", "main", timeout=30) is None
        tried, checked = now, checked if failing else now
        write_json_atomic(state_file, {"tried": tried, "checked": checked})
    log = git(repo, "log", "--format=%s", "HEAD..origin/main")
    # commits of its own, or edited files: the two things update.sh won't install over
    own = log is not None and (git(repo, "merge-base", "--is-ancestor", "HEAD", "origin/main") is None
                               or bool(git(repo, "status", "--porcelain", "--untracked-files=no")))
    lines = [x[:160] for x in (log or "").split("\n") if x]
    return {"checked": checked or None, "failing": failing, "count": len(lines), "changes": lines[:SHOWN], "own": own}
