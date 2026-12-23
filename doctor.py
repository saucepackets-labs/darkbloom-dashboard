#!/usr/bin/env python3
"""doctor.py: is everything the dashboard needs here, and is it working? It only looks.

    python3 ~/darkbloom-dash/doctor.py            every check
    python3 ~/darkbloom-dash/doctor.py before     only what must be there before installing
    python3 ~/darkbloom-dash/doctor.py --json     the same, for an agent

Each line is ok, NO (needs fixing, with how) or note (worth knowing). It ends with 1 when a line says NO."""
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend"))
import settings  # noqa: E402

DIR = settings.dash_dir()
JOBS = ("darkbloom-dash", "darkbloom-nethealth", "darkbloom-server")
URL = "http://127.0.0.1:8790/"
NEW = 900                       # figures older than this mean the collector isn't running


def run(*args):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=20)
        return p.returncode, p.stdout
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def in_use():
    with socket.socket() as s:
        s.settimeout(2)
        return s.connect_ex(("127.0.0.1", 8790)) == 0


def job_loaded(job):
    return run("launchctl", "print", "gui/%d/%s.%s" % (os.getuid(), settings.get("service_prefix"), job))[0] == 0


def before():
    dark = os.path.join(settings.home(), ".darkbloom")
    why = settings.problem()
    return [
        ("ok" if platform.machine() == "arm64" else "NO", "Apple silicon Mac", "Darkbloom needs one"),
        ("ok" if shutil.which("jq", path="/usr/bin:/opt/homebrew/bin:/usr/local/bin") else "NO", "jq is installed",
         "It comes with macOS 15 and later. On an older one: brew install jq"),
        ("ok" if os.access(os.path.join(dark, "bin/darkbloom"), os.X_OK) else "NO", "Darkbloom is installed",
         "Install it for this user first (%s/bin/darkbloom is missing)" % dark),
        ("ok" if os.access(os.path.join(dark, "auth_token"), os.R_OK) else "NO", "Darkbloom has a sign-in",
         "Run darkbloom login as this user, so the dashboard can read the account's pay"),
        ("NO" if why else "ok", "settings.json", "Fix %s: %s" % (settings.path(), why)),
        ("NO" if in_use() and not job_loaded("darkbloom-server") else "ok", "Port 8790 is free",
         "Another program uses it and has to stop first (the port can't be changed). To find it: lsof -nP -iTCP:8790 -sTCP:LISTEN"),
    ]


def after(now):
    out = [("ok" if job_loaded(j) else "NO", "Background job %s" % j, "Run %s/install.sh. The jobs run while this user is logged in" % DIR) for j in JOBS]
    try:
        with urllib.request.urlopen(URL, timeout=10) as r:
            code = r.status
    except urllib.error.HTTPError as e:
        code = e.code
    except OSError:
        code = None
    out.append(("ok" if code in (200, 403) else "NO", "The dashboard answers", "It gave %s. See %s/server.err" % (code or "no answer", DIR)))
    if code == 403:
        out.append(("note", "This Mac itself can't open it", "local_view is false in settings.json, so only the logins under \"users\" can, over Tailscale"))
    try:
        with open(os.path.join(DIR, "data.json"), encoding="utf-8") as f:
            d = json.load(f)
        age = now - d["updated"]
    except (OSError, ValueError, KeyError, TypeError):
        d, age = {}, None
    out.append(("ok" if age is not None and age < NEW else "NO", "Figures are fresh",
                "None yet: the first take a minute or two. After that, see %s/collect.err" % DIR if age is None
                else "The last are %d min old. See %s/collect.err" % (age // 60, DIR)))
    if d:
        out.append(("ok" if d.get("earnings_ok") else "NO", "Pay can be read",
                    "Darkbloom refused or didn't answer. If it lasts, run darkbloom login as this user"))
    try:
        import macs
        found = macs.load().get("macs") or []
    except Exception:
        found = []
    out.append(("note", "%d Mac%s found on the account" % (len(found), "" if len(found) == 1 else "s"),
                "One is found after its first paid model job. List them: python3 %s/backend/macs.py" % DIR))
    return out


def main(argv):
    if [a for a in argv if a not in ("before", "--json")]:
        print(__doc__, file=sys.stderr)
        return 2
    rows = before() + ([] if "before" in argv else after(int(time.time())))
    if "--json" in argv:
        print(json.dumps([{"level": s, "check": n, "help": h if s != "ok" else None} for s, n, h in rows], indent=1))
    else:
        for s, n, h in rows:
            print("%-4s  %s%s" % (s, n, "" if s == "ok" else ": " + h))
    return 1 if any(s == "NO" for s, _, _ in rows) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
