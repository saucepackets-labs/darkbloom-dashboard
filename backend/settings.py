#!/usr/bin/env python3
"""settings.py: what's different from one Mac to the next, in one file (2026-12-23).

~/darkbloom-dash/settings.json holds it, and git ignores that file. Everything has a default, and the
defaults are the safe choice: watch only, nobody let in from outside, no extras. The chip, memory,
name and the Sandbox add-on are found on the Mac itself unless the file says otherwise.

  name            shown in the header and on Home, e.g. "Studio"
  address         where the dashboard is opened from other devices, e.g. "https://my-mac.example.ts.net/"
  users           Tailscale logins that may open it (added to the old control-users file)
  local_view      open it on this Mac itself without a login (http://localhost:8790); no Control there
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
Names and prices can also be changed on the System page (editable and save_page, below).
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


def found_name():
    return _once("name", lambda: _out(["/usr/sbin/scutil", "--get", "ComputerName"])) or "Mac"


def name():
    return get("name") or found_name()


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


def _read(p, base):
    """A JSON object over base. A missing file is just base; one that can't be read raises, so it's never overwritten."""
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            got = json.load(f)
        if not isinstance(got, dict):
            raise TypeError("%s isn't a list of settings" % os.path.basename(p))
        base.update(got)
    return base


def _write(p, val):
    """Whole or not at all, and readable by this user only."""
    with open(os.open(p + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(val, f, indent=2, ensure_ascii=False)
    os.replace(p + ".new", p)


def goals_path():
    return os.path.join(dash_dir(), "goals.json")


def save_goals(new):
    """These values in goals.json, which the collector and a helper agent share. Nothing else in it changes."""
    goals = _read(goals_path(), dict(GOAL_DEFAULTS))
    goals.update({k: int(n) if isinstance(n, float) and n == int(n) else n for k, n in new.items()})
    _write(goals_path(), goals)
    return goals


# ---------- what the pages may edit ----------
# Only what changes how things look. Who may open the dashboard, its address, folders and add-ons stay
# in the file: everyone who may look can save these, and must not be able to let anyone in or switch Control on.
PAGE_PRICES = {"studio_price": 1e6, "second_mac_price": 1e6, "kwh_rate": 10}     # each below this
PAGE_NAMES = ("name", "leaderboard_name", "leaderboard_label")


def editable():
    """The values the pages' Settings form starts from."""
    goals, s = _read(goals_path(), dict(GOAL_DEFAULTS)), _load()[0]
    b = goals.get("benchmark") if isinstance(goals.get("benchmark"), dict) else {}
    return dict({k: goals.get(k) for k in PAGE_PRICES}, **{k: s[k] for k in PAGE_NAMES}, found_name=found_name(),
                benchmark={"usd_per_hour": b.get("usd_per_hour"), "label": b.get("label")},
                macs=s["macs"], drives={d["key"]: d["name"] for d in s["drives"]})


def _num(v, below):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < below


def _text(v, most=40):
    if not isinstance(v, str) or len(v.strip()) > most or not v.isprintable():
        raise ValueError("A name can be up to %d characters, on one line." % most)
    return v.strip()


def save_page(body):
    """Save what the form sent, all of it or nothing. ValueError says what's wrong with it, for the person."""
    if not body:
        raise ValueError("There was nothing to save.")
    goals, raw = {}, _read(path(), {})
    now, touched = check(raw)[0], False
    for k, v in body.items():
        if k in PAGE_PRICES:
            if not _num(v, PAGE_PRICES[k]):
                raise ValueError("The electricity price is in dollars per kWh, like 0.15." if k == "kwh_rate" else "That price can't be used.")
            goals[k] = v
        elif k == "benchmark" and isinstance(v, dict) and set(v) == {"usd_per_hour", "label"}:
            if not _num(v["usd_per_hour"], 1000):
                raise ValueError("The benchmark is in dollars per hour, like 0.085.")
            goals[k] = {"usd_per_hour": v["usd_per_hour"], "label": _text(v["label"], 80)}
        elif k in PAGE_NAMES:
            raw[k], touched = _text(v) or None, True
        elif k == "macs" and isinstance(v, dict):
            names = dict(now["macs"])
            for key, n in v.items():
                n = _text(n)
                if not re.fullmatch(r"mac-[0-9]{1,4}", key):
                    raise ValueError("That Mac isn't known.")
                # entries sharing a name are one Mac with an old ID (macs.py): they're renamed together
                same = [x for x in names if key in names and names[x] == names[key]] or [key]
                for x in same:
                    names.pop(x, None)
                    if n:
                        names[x] = n
            raw[k], touched = names, True
        elif k == "drives" and isinstance(v, dict):
            for key, n in v.items():
                d = next((d for d in raw.get("drives") or [] if isinstance(d, dict) and d.get("key") == key), None)
                if not d or not _text(n):
                    raise ValueError("A drive needs a name.")
                d["name"], touched = _text(n), True
        else:
            raise ValueError("That can't be changed here.")
    if "macs" in body or "name" in body:
        # two Macs with one name would be shown, and paid, as one (entries that shared a name before are one Mac)
        new, old = check(raw)[0], now["macs"]
        mine, was = new["name"] or found_name(), now["name"] or found_name()
        changed = [k for k, n in new["macs"].items() if old.get(k) != n]
        group = lambda k: old.get(k) or k
        if any(n == new["macs"][k] and group(o) != group(k) for k in changed for o, n in new["macs"].items()) \
                or any(new["macs"][k] == mine for k in changed) or (mine != was and mine in new["macs"].values()):
            raise ValueError("Two Macs can't have the same name.")
    if "benchmark" in goals:
        old = _read(goals_path(), {}).get("benchmark")
        if isinstance(old, dict) and {x: old.get(x) for x in goals["benchmark"]} == goals["benchmark"]:
            del goals["benchmark"]             # unchanged: keep where it came from
    if goals:
        save_goals(goals)
    if touched:
        _write(path(), raw)
    return editable()


def set_goal(key, val):
    try:
        n = float(val)
        ok = key in GOALS and 0 <= n < 1e6
    except ValueError:
        ok = False
    if not ok:
        print("usage: settings.py goal <%s> <number>" % "|".join(GOALS), file=sys.stderr)
        return 2
    try:
        goals = save_goals({key: n})
    except (OSError, ValueError, TypeError) as e:
        print("goals.json can't be read, so it was left alone: %s" % e, file=sys.stderr)
        return 1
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
