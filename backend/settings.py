#!/usr/bin/env python3
"""settings.py: what's different from one Mac to the next, in one file (2026-12-23).

~/darkbloom-dash/settings.json holds it, and git ignores that file. Everything has a default, and the
defaults are the safe choice: watch only, nobody let in from outside, no extras. The chip, memory,
name and the Sandbox add-on are found on the Mac itself unless the file says otherwise.

  name            shown in the header and on Home, e.g. "Studio"
  address         where the dashboard is opened from other devices, e.g. "https://my-mac.example.ts.net/"
  users           Tailscale logins that may open it (added to the old control-users file)
  local_view      open it on this Mac itself without a login (http://localhost:8790), looking only
  web_dir         where the page files go
  service_prefix  start of the names of its background jobs
  leaderboard_name  your own name on Darkbloom's leaderboard; followed on Earnings with leaderboard_label
  chip, memory_gb, sandbox   override what was found
  drives          [{"key": "external" | "sandbox_ssd", "name", "path", "use", "model"}]
  macs            names for the account's other Macs, {"mac-2": "Rack left"}; `python3 macs.py` lists them
  addons          each off unless given:
    control       true: the buttons work and our watchdog may restart Darkbloom
    ups           {"max_watts": 900}: reads ups.json, written by a separate UPS script
    backups       {"log": "~/Backups/receive.log", "items": [{"name", "prefix"}]}
    helper        {"name": "..."}: an agent that uses agent-gate.sh over SSH

Shell scripts read one value with: python3 settings.py get addons.control
Prices are in goals.json: python3 settings.py goal kwh_rate 0.15   (what a kWh costs you)
"""
import json
import os
import re
import subprocess
import sys

DEFAULTS = {"name": None, "address": None, "users": [], "local_view": True, "web_dir": None, "service_prefix": "dev.darkbloom-dash",
            "leaderboard_name": None, "leaderboard_label": "You", "chip": None, "memory_gb": None, "sandbox": None, "drives": [], "macs": {}, "addons": {}}
TYPES = {"name": str, "address": str, "users": list, "local_view": bool, "web_dir": str, "service_prefix": str, "leaderboard_name": str,
         "leaderboard_label": str, "chip": str, "memory_gb": (int, float), "sandbox": bool, "drives": list, "macs": dict, "addons": dict}
ADDONS = {"control": bool, "ups": dict, "backups": dict, "helper": dict}
DRIVE_KEYS = ("external", "sandbox_ssd")       # diskwrites.py's keys
GOAL_DEFAULTS = {"studio_price": None, "second_mac_price": None, "watts": 150, "kwh_rate": 0.15}
GOALS = tuple(GOAL_DEFAULTS)
_cache = {"key": None, "val": None}
_found = {}


def home():
    return os.path.expanduser("~")


def dash_dir():
    return os.environ.get("DASH_DIR") or os.path.join(home(), "darkbloom-dash")


def path():
    return os.environ.get("DASH_SETTINGS") or os.path.join(dash_dir(), "settings.json")


def _is(v, t):
    return isinstance(v, t) and (t is bool or not isinstance(v, bool))


def check(raw):
    """(settings, problems): the defaults with every usable value from raw laid over them. A value of
    the wrong kind is left at its default and named, so a typo can't switch something on."""
    out, bad = {k: (list(v) if isinstance(v, list) else dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS.items()}, []
    if not isinstance(raw, dict):
        return out, ["it isn't a list of settings"]
    for k, v in raw.items():
        if k not in DEFAULTS:
            bad.append("unknown setting: %s" % k)
        elif v is None:
            pass
        elif not _is(v, TYPES[k]):
            bad.append(k)
        else:
            out[k] = v
    if [u for u in out["users"] if not isinstance(u, str) or not u.strip()]:
        bad.append("users")
        out["users"] = [u for u in out["users"] if isinstance(u, str) and u.strip()]
    if out["address"] and not out["address"].startswith(("https://", "http://")):
        bad.append("address")
        out["address"] = None
    drives = [d for d in out["drives"] if isinstance(d, dict) and d.get("key") in DRIVE_KEYS and isinstance(d.get("path"), str)
              and os.path.isabs(d["path"]) and isinstance(d.get("name"), str)]
    if len(drives) != len(out["drives"]):
        bad.append("drives")
        out["drives"] = drives
    names = {k: v.strip() for k, v in out["macs"].items() if isinstance(v, str) and v.strip()}
    if len(names) != len(out["macs"]):
        bad.append("macs")
    out["macs"] = names
    addons = {}
    for k, v in out["addons"].items():
        if k not in ADDONS:
            bad.append("unknown add-on: %s" % k)
        elif v is False or v is None:
            pass
        elif not _is(v, ADDONS[k]):
            bad.append("addons.%s" % k)
        else:
            addons[k] = v
    if "ups" in addons and not (_is(addons["ups"].get("max_watts"), (int, float)) and addons["ups"]["max_watts"] > 0):
        bad.append("addons.ups.max_watts")
        addons["ups"] = dict(addons["ups"], max_watts=None)
    if "backups" in addons:
        b = addons["backups"]
        items = b.get("items") if isinstance(b.get("items"), list) else []
        good = [i for i in items if isinstance(i, dict) and isinstance(i.get("name"), str) and isinstance(i.get("prefix"), str) and i["prefix"]]
        if not isinstance(b.get("log"), str) or not good or len(good) != len(items):
            bad.append("addons.backups")
        if isinstance(b.get("log"), str) and good:
            addons["backups"] = {"log": os.path.expanduser(b["log"]), "items": good}
        else:
            del addons["backups"]
    if "helper" in addons and not isinstance(addons["helper"].get("name"), str):
        bad.append("addons.helper")
        addons["helper"] = {"name": "Helper"}
    out["addons"] = addons
    return out, bad


def _load():
    p = path()
    try:
        st = os.stat(p)
        key = (p, st.st_mtime_ns, st.st_size)
    except OSError:
        key = (p, None, None)
    if _cache["key"] != key:
        raw, why = {}, None
        if key[1] is not None:
            try:
                with open(p, encoding="utf-8") as f:
                    raw = json.load(f)
            except (OSError, ValueError, RecursionError) as e:
                why = "it can't be read (%s)" % str(e)[:80]
        val, bad = check(raw)
        _cache.update(key=key, val=(val, why or ("check: " + ", ".join(bad) if bad else None)))
    return _cache["val"]


def get(key):
    return _load()[0][key]


def problem():
    """What's wrong with settings.json, or None. A Mac without the file is fine: it runs on defaults."""
    return _load()[1]


def addon(name):
    """The add-on's settings, or None when it's off."""
    return get("addons").get(name) or None


# ---------- found on the Mac ----------
def _once(key, fn):
    if key not in _found:
        _found[key] = fn()
    return _found[key]


def _out(args):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        return ""


def name():
    return get("name") or _once("name", lambda: _out(["/usr/sbin/scutil", "--get", "ComputerName"])) or "Mac"


def chip():
    """As Darkbloom's network list writes it, e.g. "Apple M5 Max"."""
    return get("chip") or _once("chip", lambda: _out(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"])) or "Apple silicon"


def memory_gb():
    def read():
        try:
            return round(int(_out(["/usr/sbin/sysctl", "-n", "hw.memsize"])) / 2 ** 30)
        except ValueError:
            return None
    return get("memory_gb") or _once("memory", read)


def has_sandbox():
    v = get("sandbox")
    return v if v is not None else os.path.isdir(os.path.join(home(), "DarkbloomSandbox"))


def drive(key):
    return next((d for d in get("drives") if d["key"] == key), None)


def web_dir():
    return os.environ.get("DASH_WEB") or os.path.expanduser(get("web_dir") or os.path.join(dash_dir(), "site"))


def manager():
    """Who may restart Darkbloom and reload models: "ours" (our watchdog), "bloomgauge", or "off" when the
    control add-on isn't on. Every action checks this, so a Mac that only watches never acts."""
    if addon("control") is not True:
        return "off"
    try:
        with open(os.path.join(dash_dir(), "manager")) as f:
            return "".join(f.read().split()) or "ours"
    except OSError:
        return "ours"


def say(text):
    """Text written for "the Studio", with this Mac's own name when that isn't it."""
    n = name()
    return text if n == "Studio" else re.sub(r"\b[Tt](?:he|his) Studio\b", lambda _: n, text)


def for_page():
    """What the pages need to know about this Mac. No logins and no paths: every viewer gets this."""
    ups = addon("ups")
    c, m = chip().replace("Apple ", "", 1), memory_gb()
    return {"name": name(), "chip": chip(), "hardware": c + (" · %d GB" % m if m else ""), "address": get("address"),
            "sandbox": has_sandbox(), "leaderboardLabel": get("leaderboard_label"),
            "drives": [{"key": d["key"], "name": d["name"], "use": d.get("use") if isinstance(d.get("use"), str) else ""} for d in get("drives")],
            "addons": {"control": addon("control") is True, "ups": {"max_watts": ups.get("max_watts")} if ups else False,
                       "backups": bool(addon("backups")), "helper": bool(addon("helper"))}}


def set_goal(key, val):
    """One number in goals.json, which the collector and a helper agent share. Nothing else in it changes."""
    try:
        n = float(val)
        ok = key in GOALS and 0 <= n < 1e6
    except ValueError:
        ok = False
    if not ok:
        print("usage: settings.py goal <%s> <number>" % "|".join(GOALS), file=sys.stderr)
        return 2
    p, goals = os.path.join(dash_dir(), "goals.json"), dict(GOAL_DEFAULTS)
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                goals.update(json.load(f))
        except (OSError, ValueError, TypeError) as e:
            print("goals.json can't be read, so it was left alone: %s" % e, file=sys.stderr)
            return 1
    goals[key] = int(n) if n == int(n) else n
    with open(p + ".new", "w", encoding="utf-8") as f:
        json.dump(goals, f, indent=2)
    os.replace(p + ".new", p)
    print("%s = %s" % (key, goals[key]))
    return 0


def main(argv):
    if len(argv) == 2 and argv[0] == "get":
        if argv[1] == "web_dir":
            v = web_dir()
        else:
            v = _load()[0]
            for k in argv[1].split("."):
                v = v.get(k) if isinstance(v, dict) else None
        print("" if v is None else v if isinstance(v, str) else json.dumps(v))
        return 0
    if argv == ["check"]:
        print(problem() or "settings.json is fine" if os.path.exists(path()) else "no settings.json: running on the defaults (watch only)")
        return 1 if problem() else 0
    if len(argv) == 3 and argv[0] == "goal":
        return set_goal(argv[1], argv[2])
    print("usage: settings.py get <setting> | check | goal <%s> <number>" % "|".join(GOALS), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
