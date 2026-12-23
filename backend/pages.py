#!/usr/bin/env python3
"""pages.py: the dashboard's seven page files (home, earnings, sandbox, market, control,
system, news) in the web folder's data/. Run by collect.py every 5 minutes. Python port of
pages.sh (2026-11-12; same output): first it gathers what the pages need (fetch()), then
build() turns it all into the page files.

fetch(): Sandbox jobs from the agent log (the log rotates, so we keep our own copy), power
and balance history, when each Darkbloom version was installed, Darkbloom's GitHub releases
and pending changes (every 30 min), and the public network feeds behind the console's
Network stats page. A failed fetch keeps the last good copy. PAGES_NO_FETCH=1 skips it.

Money sources: "sandbox" (paid CI jobs), "inference" (model jobs), "reward" (base rewards).
Days and hours are the Studio's local time. PAGES_NOW overrides the clock (testing);
DASH_DIR and DASH_WEB override the folders.
"""
import json
import subprocess
import math
import os
import re
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dashlib  # noqa: E402
import settings  # noqa: E402
from dashlib import (DIR, alt, truthy, g, jround, r1, r2, r4, max_by, min_by, group_by, jkey, jsum,  # noqa: E402
                     day, local, epoch_iso, read_json, read_jsonl, write_json_atomic, short, plain, src)

WEB = settings.web_dir()
OUT = os.path.join(WEB, "data")
PAGES = ("home", "earnings", "sandbox", "market", "control", "system", "news")
BLANK = {"sandbox": 0, "inference": 0, "reward": 0, "total": 0, "sandbox_jobs": 0, "inference_jobs": 0}
SBX = re.compile(r"sandbox|\bCI\b|runner", re.I)
ACTION = re.compile(r"^(?P<at>\S+ \S+) (?P<by>\S+) \(dashboard\): (?P<what>.*) -> (?P<result>.*)$")


# ---------- fetch: what the pages need, kept in DIR ----------
GH = "https://api.github.com/repos/Layr-Labs/d-inference"
RAW = "https://raw.githubusercontent.com/Layr-Labs/d-inference"
CONSOLE = "https://console.darkbloom.dev/api/"
NET_FEEDS = (("network/totals?window=24h", "totals"), ("network/series?window=24h", "series"), ("network/models?window=24h", "models"),
             ("network/models?window=7d", "models7d"),
             ("models/capacity", "capacity"), ("sandbox/public-stats", "sandbox"))
SBLOG = os.path.join(os.path.expanduser("~"), "DarkbloomSandbox/agent/agent.log")
REC = os.path.join(os.path.expanduser("~"), ".darkbloom/recovery")


def _get(url, timeout, headers=None):
    try:
        req = urllib.request.Request(url, headers=dict(headers or {}, **{"User-Agent": "studio-dashboard"}))
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except Exception:
        return None


def _num(s):
    try:
        return int(s)
    except ValueError:
        return float(s)


def sandbox_jobs_from_log(lines):
    """One row per VM from the agent log: worker id, profile, VM start, job start, job end."""
    prof, vm, st, fin = {}, {}, {}, {}
    for l in lines:
        f = l.split()
        if " worker_started " in l:
            w = p = ""
            for x in f:
                if x.startswith("allocation_id="):
                    w = x[14:]
                if x.startswith("profile="):
                    p = x[8:]
            if w:
                prof[w] = p
        if " worker_diagnostic " in l:
            m = re.search(r'"event":"(vm_started|job_started|job_finished)"', l)
            if not m:
                continue
            w = ""
            for x in f:
                if x.startswith("worker="):
                    w = x[7:]
            ev = l.split('"event":"', 1)[1].split('"', 1)[0]
            if '"at":' not in l:
                continue
            at = re.split(r"[,}]", l.rsplit('"at":', 1)[1], 1)[0].strip()
            try:
                float(at)
            except ValueError:
                continue                          # "at":null or junk: no time, skip the line
            {"vm_started": vm, "job_started": st}.get(ev, fin)[w] = at
    return [{"worker": w, "profile": prof.get(w, ""), "vm": _num(vm[w]) if vm.get(w) else None,
             "start": _num(st[w]) if st.get(w) else None, "end": _num(fin[w])} for w in fin]


def clean_sandbox_jobs(rows):
    """Only rows a page can use: a worker id and a numeric end (start and vm numeric or null).
    A bad one used to stop all seven page files, for good (the merge keeps the first copy)."""
    ok = lambda x: x is None or (isinstance(x, (int, float)) and not isinstance(x, bool))
    return [x for x in rows if isinstance(x, dict) and isinstance(x.get("worker"), str)
            and isinstance(x.get("end"), (int, float)) and not isinstance(x.get("end"), bool) and ok(x.get("start")) and ok(x.get("vm"))]


def merge_sandbox_jobs(old, new):
    """jq's ($old + new) | unique_by(.worker) | sort_by(.end): the first copy of a worker wins."""
    first = {}
    for x in old + new:
        first.setdefault(x["worker"], x)
    return sorted((first[k] for k in sorted(first)), key=lambda x: x["end"])


def release_highlights(body):
    """The "### " headings under "What's new" in a release, minus the boilerplate sections.
    Kept exactly as the jq did it (with no "What's new" heading it starts after the first blank line)."""
    l = (body or "").split("\n")
    target = next((x for x in l if re.search(r"^## What.s new", x)), "")
    i = l.index(target) if target in l else None
    if i is None:
        return []
    rest = l[i + 1:]
    stop = next((x for x in rest if re.search(r"^## ", x)), "")
    j = rest.index(stop) if stop in rest else None
    if j is not None:
        rest = rest[:j]
    hs = [x[4:] for x in rest if x.startswith("### ")]
    return [h for h in hs if not re.search(r"^(Upgrade|Install|Known|Rollout|Notes)", h, re.I)]


def changelog_highlights(text, ver):
    """The "### " headings of one version's section ("## v0.10.16 ...") in CHANGELOG.md.
    From 0.10.14 the GitHub release notes have no "What's new" and point here instead. (2026-11-20)"""
    l = (text or "").split("\n")
    i = next((k for k, x in enumerate(l) if re.match(r"^## v?%s(\s|$)" % re.escape(ver), x)), None)
    if i is None:
        return []
    hs = []
    for x in l[i + 1:]:
        if x.startswith("## "):
            break
        if x.startswith("### "):
            hs.append(x[4:].strip())
    return [h for h in hs if not re.search(r"^(Upgrade|Install|Known|Rollout|Notes)", h, re.I)]


def fetch(now, D):
    os.makedirs(DIR, exist_ok=True)
    # 1. Sandbox jobs from the agent log (the log rotates, so keep our own copy).
    sbj = os.path.join(DIR, "sandbox-jobs.json")
    old = read_json(sbj, None) if os.path.exists(sbj) and os.path.getsize(sbj) else []
    if not isinstance(old, list):
        # damaged: leave it for a person to look at; rewriting it from the agent log alone
        # would quietly drop most of the CI history (QA 2026-11-12: 393 rows down to 113)
        sys.stderr.write("pages.py: sandbox-jobs.json unreadable, left as it is\n")
    else:
        try:
            with open(SBLOG) as f:
                rows = sandbox_jobs_from_log(f.read().splitlines())
            write_json_atomic(sbj, merge_sandbox_jobs(clean_sandbox_jobs(old), rows))
        except OSError:
            pass
    # 2. Power: the UPS load reading every run, last 7 days. Everything on the
    #    UPS's battery outlets counts, so it's slightly more than the Studio alone.
    power = os.path.join(DIR, "power-history.jsonl")
    ups = read_json(os.path.join(DIR, "ups.json")) if settings.addon("ups") else None
    #    Since 2026-11-30 also the Studio's own power (SMC total system power, via soc_temp.py):
    #    "mac_w". The UPS figure also counts everything else on the battery outlets.
    #    And its hottest chip sensor, "chip_c" (2026-12-23).
    mac_w = chip_c = None
    try:
        sens = json.loads(subprocess.run(["/usr/bin/python3", os.path.join(os.path.dirname(os.path.abspath(__file__)), "soc_temp.py")],
                                         capture_output=True, text=True, timeout=15).stdout or "{}")
        mac_w = sens.get("power_w") if _is_num(sens.get("power_w")) and sens.get("power_w") > 0 else None
        die = [v for k, v in (sens.get("temps") or {}).items() if k.startswith("PMU tdie") and _is_num(v)]
        chip_c = max(die) if die else None
    except Exception:
        mac_w = None
    if isinstance(ups, dict) and isinstance(ups.get("load"), (int, float)) and not isinstance(ups.get("load"), bool) and ups["load"] >= 0:
        row = {"t": ups.get("t"), "load": ups["load"]}
        if mac_w is not None:
            row["mac_w"] = mac_w
        if chip_c is not None:
            row["chip_c"] = chip_c
        with open(power, "a") as f:
            f.write(json.dumps(row, separators=(",", ":")) + "\n")
    elif mac_w is not None:
        with open(power, "a") as f:
            f.write(json.dumps(dict({"t": now, "mac_w": mac_w}, **({"chip_c": chip_c} if chip_c is not None else {})), separators=(",", ":")) + "\n")
    lines = read_lines(power)
    if len(lines) > 2100:
        with open(power + ".new", "w") as f:
            f.write("".join(x + "\n" for x in lines[-2016:]))
        os.replace(power + ".new", power)
    if not os.path.exists(power):
        open(power, "w").close()
    #    Balance: one value per day (the latest), to chart it and spot withdrawals.
    balf = os.path.join(DIR, "balance-history.json")
    bal = read_json(balf, {})
    bal = bal if isinstance(bal, dict) else {}      # a wrong shape stopped fetch() every run (QA 2026-11-12)
    bal[day(now)] = g(D, "balance", "balance_usd")
    write_json_atomic(balf, bal)
    #    Darkbloom versions: when each one was installed. Seeded from the updater's records
    #    (~/.darkbloom/recovery: state.json = current, predecessor = the one before, each with
    #    its install time); a new version is added with its real install time.
    versf = os.path.join(DIR, "versions.json")
    vers = read_json(versf)
    vers = [v for v in vers if isinstance(v, dict) and isinstance(v.get("v"), str) and _is_num(v.get("from"))] if isinstance(vers, list) else None
    vers = vers or []
    for rec in (g(read_json(os.path.join(REC, "predecessor/manifest.json")), "release"), g(read_json(os.path.join(REC, "state.json")), "current")):
        if truthy(rec) and isinstance(rec, dict) and rec.get("installed_at") is not None:
            r = {"v": rec.get("version"), "from": math.floor(rec["installed_at"])}
            if not any(v["v"] == r["v"] for v in vers):
                vers = sorted(vers + [r], key=lambda v: v["from"])
    cur = D.get("darkbloom_version") or ""
    if cur and not any(v["v"] == cur for v in vers):
        vers = vers + [{"v": cur, "from": now}]
    write_json_atomic(versf, vers)
    # 3. News: Darkbloom's public GitHub releases and the changes waiting for the next release
    #    (changelog.d, one "### Topic" file per change). Every 30 min; GitHub's public API
    #    allows 60 calls an hour without a login.
    news = os.path.join(DIR, "news")
    os.makedirs(news, exist_ok=True)
    relf, pendf = os.path.join(news, "releases.json"), os.path.join(news, "pending.json")
    if not read_lines(relf) or time.time() - os.stat(relf).st_mtime > 30 * 60:
        body = _get(GH + "/releases?per_page=8", 20, {"Accept": "application/vnd.github+json"})
        try:
            rel = json.loads(body) if body else None
        except ValueError:
            rel = None
        if isinstance(rel, list):
            # Headings already found (from either source) are kept, so each CHANGELOG.md (~1 MB,
            # raw.githubusercontent.com, outside the API's 60/hour) is fetched once per release.
            prev = read_json(relf, None) if read_lines(relf) else None
            known = {x.get("v"): x.get("highlights") for x in prev if isinstance(x, dict)} if isinstance(prev, list) else {}

            def highlights(r, v):
                hs = release_highlights(r.get("body"))
                if hs:
                    return hs
                if isinstance(known.get(v), list) and known[v]:
                    return known[v]
                return changelog_highlights(_get(RAW + "/%s/CHANGELOG.md" % r["tag_name"], 30), v)
            try:
                out = []
                for r in rel:
                    v = r["tag_name"][1:] if r["tag_name"].startswith("v") else r["tag_name"]
                    out.append({"v": v, "name": r.get("name"), "url": r.get("html_url"), "published": epoch_iso(r["published_at"]),
                                "highlights": highlights(r, v)})
                write_json_atomic(relf, out)
            except (KeyError, TypeError, ValueError):
                pass
        body = _get(GH + "/contents/changelog.d", 20)
        try:
            files = json.loads(body) if body else None
        except ValueError:
            files = None
        if isinstance(files, list):
            out = []
            for x in files:
                name = x.get("name") or ""
                if name.endswith(".md") and name != "README.md":
                    t = _get(x.get("download_url") or "", 10) or ""
                    topic = next((l[4:] for l in t.split("\n") if l.startswith("### ")), "")
                    if topic:
                        out.append({"file": name, "topic": topic})
            write_json_atomic(pendf, out, pretty=True)
    for f in (relf, pendf):
        if not read_lines(f):
            write_json_atomic(f, [])
    # 3b. Public list prices per model (api.darkbloom.dev/v1/pricing, no sign-in), every 6 hours.
    #     Shown on the Network page with each model's network pay per Mac per day (2026-11-30).
    pf = os.path.join(DIR, "network", "pricing.json")
    os.makedirs(os.path.dirname(pf), exist_ok=True)
    if not os.path.exists(pf) or now - os.path.getmtime(pf) > 6 * 3600:
        body = _get("https://api.darkbloom.dev/v1/pricing", 20)
        try:
            if body and isinstance(json.loads(body).get("prices"), list):
                with open(pf + ".new", "w") as f:
                    f.write(body)
                os.replace(pf + ".new", pf)
        except (ValueError, AttributeError):
            pass
    # 4. The whole network, from the public feeds behind the console's Network stats page
    #    (console.darkbloom.dev/stats). No sign-in needed. A failed fetch keeps the last copy.
    net = os.path.join(DIR, "network")
    os.makedirs(net, exist_ok=True)
    for path, name in NET_FEEDS:
        out = os.path.join(net, name + ".json")
        body = _get(CONSOLE + path, 20)
        try:
            ok = isinstance(json.loads(body), dict) if body else False
        except ValueError:
            ok = False
        if ok:
            with open(out + ".new", "w") as f:
                f.write(body)
            os.replace(out + ".new", out)
        if not read_lines(out):
            write_json_atomic(out, {})


def read_lines(path):
    try:
        with open(path) as f:
            return [l for l in f.read().splitlines() if l.strip()]
    except OSError:
        return []


def pill_and_problems(checks):
    """The status pill and the problem list from the advisor's checks (shared with server.py)."""
    problems = [c for c in checks if c.get("level") in ("warn", "bad")]
    if not problems:
        pill = {"level": "ok", "text": "All good"}
    elif any(p.get("level") == "bad" for p in problems):
        pill = {"level": "bad", "text": [p for p in problems if p.get("level") == "bad"][0].get("label")}
    else:
        pill = {"level": "warn", "text": problems[0].get("label")}
    return pill, [{k: p.get(k) for k in ("id", "label", "detail", "fix", "level")} for p in problems]


def home_sandbox(SB):
    """Home's "Right now" Sandbox line from sandbox.json (shared with server.py)."""
    SB = SB or {}
    active, running = alt(SB.get("active"), False), alt(SB.get("jobs_running"), 0)
    return {"state": SB.get("state"), "running": 1 if truthy(active) and running == 0 else running,
            "starting": truthy(active) and running == 0 and not truthy(alt(SB.get("agent_session"), False)),
            "agent": alt(SB.get("agent_session"), False), "accepting": SB.get("accepting")}


# Tiny jobs: model jobs that pay next to nothing (BloomGauge's tiny_jobs.py: 2 micro-dollars or
# less; on Oct 23 Gemma got 1-token jobs at 30-80% of its jobs an hour). They add to the job
# count, not to pay, so the Earnings page counts them apart. (2026-11-12)
TINY_MICRO_USD = 2


def tiny_split(rows):
    """{jobs, tiny, tiny_pct, tiny_usd, real_jobs} for the model jobs among compact job rows."""
    inf = [r for r in rows if src(r[1]) == "inference"]
    tiny = [r for r in inf if r[2] <= TINY_MICRO_USD]
    return {"jobs": len(inf), "tiny": len(tiny), "real_jobs": len(inf) - len(tiny),
            "tiny_pct": r1(len(tiny) / len(inf) * 100) if inf else None,
            "tiny_usd": r4(sum(r[2] for r in tiny) / 1e6)}


def _ts_ok(x):
    try:
        epoch_iso(x)
        return True
    except (ValueError, TypeError):
        return False


def money(rows):
    return alt(jsum(r[2] for r in rows), 0) / 1e6


def pace(J, now, first, price, earned):
    """Home's recent pace (2026-12-09): pay per day over the last 30 days (or the days there are)
    and payoff at that pace; the since-Sandbox average said 13 months while the recent pace meant
    years. Plus the last 7 days against the 7 before, once there are 14 days of history."""
    age = (now - first) if isinstance(first, (int, float)) and not isinstance(first, bool) else 30 * 86400
    days = min(30, max(1, age / 86400))
    per_day = money([r for r in J if r[0] >= now - 30 * 86400]) / days
    last7 = money([r for r in J if r[0] >= now - 7 * 86400])
    prev7 = money([r for r in J if now - 14 * 86400 <= r[0] < now - 7 * 86400])
    per7 = last7 / min(7, max(1, age / 86400))   # the payoff headline since 2026-12-09
    return {"per_day_30d": round(per_day, 2),
            "days_left_30d": round((price - earned) / per_day) if price and per_day > 0 else None,
            "per_day_7d": round(per7, 2), "history_days": round(age / 86400, 1),
            "days_left_7d": round((price - earned) / per7) if price and per7 > 0 else None,
            "last7": round(last7, 4), "prev7": round(prev7, 4),
            "week_pct": round((last7 - prev7) / prev7 * 100) if age >= 14 * 86400 and prev7 > 0 else None}


def last_days(daily, today, n=14):
    """The last n days' totals ending today, oldest first; days without jobs are 0 (2026-12-09)."""
    import datetime as _dt
    by = {d.get("day"): d.get("total") or 0 for d in daily or [] if isinstance(d, dict)}
    try:
        end = _dt.date.fromisoformat(today)
    except (TypeError, ValueError):
        return []
    days = [(end - _dt.timedelta(days=i)).isoformat() for i in range(n - 1, -1, -1)]
    return [{"day": d, "total": by.get(d, 0)} for d in days]


def bench_ok(b):
    """goals.json's benchmark, only when its rate is a positive number."""
    v = b.get("usd_per_hour") if isinstance(b, dict) else None
    return b if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else None


def srcsplit(rows):
    """Pay and job counts by source for a list of compact job rows [t, model, micro_usd, ...]."""
    by = {"sandbox": [], "inference": [], "reward": []}
    for r in rows:
        by[src(r[1])].append(r)
    o = {"sandbox": r4(money(by["sandbox"])), "inference": r4(money(by["inference"])), "reward": r4(money(by["reward"])),
         "sandbox_jobs": len(by["sandbox"]), "inference_jobs": len(by["inference"])}
    o["total"] = r4(o["sandbox"] + o["inference"] + o["reward"])
    return o


def day_details(rows):
    """Per calendar day, for the Earnings page's earning-days calendar: pay by hour of the day
    as [inference, sandbox, reward] (24 entries, local time) and pay and jobs by model, biggest
    first. Rows are compact job rows [t, model, micro_usd, ...]."""
    import datetime as _dt
    out = {}
    for r in rows:
        d = out.setdefault(day(r[0]), {"hours": [[0, 0, 0] for _ in range(24)], "models": {}})
        usd = (r[2] or 0) / 1e6
        d["hours"][_dt.datetime.fromtimestamp(r[0]).hour][("inference", "sandbox", "reward").index(src(r[1]))] += usd
        m = d["models"].setdefault(r[1], [0, 0])
        m[0] += 1
        m[1] += usd
    for d in out.values():
        d["hours"] = [[r4(x) for x in h] for h in d["hours"]]
        d["models"] = [{"model": k, "source": src(k), "jobs": v[0], "usd": r4(v[1])}
                       for k, v in sorted(d["models"].items(), key=lambda kv: -kv[1][1])]
    return out


def actions_from_log(path):
    """The last dashboard actions (control.log) for the Control page, newest first."""
    try:
        with open(path) as f:
            lines = f.read().splitlines()[-40:]
    except OSError:
        return []
    lines = [l for l in lines if " -> " in l][-12:]
    out = [m.groupdict() for m in (ACTION.match(l) for l in lines) if m]
    return out[::-1]


def model_yield(mm, prices, prefer=None):
    """What an average loaded Mac earned per hour on a model over Darkbloom's last 24 h: the
    model's tokens at list price (micro-dollars per 1M) ÷ every Mac-hour it was loaded (average
    loaded Macs x sampled hours). The price is the model's own, else the first variant's in sorted
    order. None if anything is missing. (2026-12-09: the "active per warm Mac x price" yield on
    another fleet's dashboard ranked Bonsai 2 27B high while it earned ~$0.0075 per Mac-hour.
    per_machine_day isn't used: it leaves out the quiet hours Darkbloom doesn't publish, 2-3x
    too high for models with few published hours.)"""
    m = mm.get("model") if isinstance(mm, dict) else None
    d = mm.get("demand") if isinstance(mm, dict) else None
    sup = mm.get("supply") if isinstance(mm, dict) else None
    if not isinstance(m, str) or not m or not isinstance(d, dict) or not isinstance(sup, dict) or not isinstance(prices, dict):
        return None
    p = _price_for(m, prices, prefer)
    if not p:
        return None
    tin, tout = d.get("input_tokens", 0), d.get("output_tokens")
    pin, pout = p.get("input_price", 0), p.get("output_price")
    loaded, hours = sup.get("avg_loaded_machines"), sup.get("sampled_hours")
    if not all(_is_num(v) for v in (tin, tout, pin, pout, loaded, hours)) or loaded <= 0 or hours <= 0:
        return None
    return round((tin * pin + tout * pout) / 1e12 / (loaded * hours), 4)


def _price_for(m, prices, prefer=None):
    """The list price for a network model id: the variant most Macs run (prefer, the capacity
    entry's id) first, then the id itself, then the first variant in sorted order, then a base
    model's price for an id that is itself a variant (longest base first). (2026-12-09)"""
    keys = [k for k in prices if isinstance(k, str)]
    pid = (prefer if isinstance(prefer, str) and prefer in prices else
           m if m in prices else
           next((k for k in sorted(keys) if k.startswith(m + "-")), None) or
           next((k for k in sorted(keys, key=len, reverse=True) if m.startswith(k + "-")), None))
    p = prices.get(pid) if pid else None
    return p if isinstance(p, dict) else None


def model_yield_busy(mm, prices, prefer=None):
    """Pay per Mac-hour in a model's published (busy) hours only, from per_machine_day, and only
    when Darkbloom left some hours out: an upper bound beside model_yield for a model that is new
    or ramping up (Qwen 4: $0.045 over the day, ~$0.10 in its 6 published hours, 2026-12-09)."""
    if not isinstance(mm, dict) or not isinstance(prices, dict):
        return None
    m, d, sup, pm = mm.get("model"), mm.get("demand"), mm.get("supply"), mm.get("per_machine_day")
    if not isinstance(m, str) or not all(isinstance(x, dict) for x in (d, sup, pm)):
        return None
    pub, samp = d.get("published_hours"), sup.get("sampled_hours")
    if not (_is_num(pub) and _is_num(samp) and pub < samp):
        return None
    p = _price_for(m, prices, prefer)
    if not p:
        return None
    tin, tout, pin, pout = pm.get("input_tokens", 0), pm.get("output_tokens"), p.get("input_price", 0), p.get("output_price")
    if not all(_is_num(v) for v in (tin, tout, pin, pout)):
        return None
    return round((tin * pin + tout * pout) / 1e12 / 24, 4)


def act_per_warm(caps):
    """Active requests per warm Mac right now (capacity feed), across every variant of the model
    when given a list (2026-12-09: it used to count only the variant with most warm Macs), or None."""
    caps = [c for c in (caps if isinstance(caps, list) else [caps]) if isinstance(c, dict)
            and _is_num(c.get("warm_providers")) and _is_num(c.get("active_requests"))]
    w, a = sum(c["warm_providers"] for c in caps), sum(c["active_requests"] for c in caps)
    return round(a / w, 2) if caps and w > 0 else None


def control_models():
    """Labels for Control's model picker: the models downloaded on the Studio (dashlib.downloaded_models)."""
    return {m: short(m) for m in dashlib.downloaded_models()}


def _isnum(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def week_view(mm7):
    """A model's 7-day figures as Darkbloom's console Network page shows them (2026-12-09): its
    status and the share of requests that found every Mac busy (turned away: no free machine)."""
    m = mm7 if isinstance(mm7, dict) else {}
    d = m.get("demand") if isinstance(m.get("demand"), dict) else {}
    req, ta = d.get("requests"), d.get("turned_away") if isinstance(d.get("turned_away"), dict) else {}
    nf = ta.get("no_free_machine", 0)
    return {"status_7d": m.get("status") if isinstance(m.get("status"), str) else None,
            "no_mac_7d_pct": r1(100 * nf / req) if _isnum(req) and req > 0 and _isnum(nf) else None}


def last_hour(mm):
    """The latest hour Darkbloom published demand for (it skips some hours): {t, requests, away,
    away_pct}, every turn-away reason counted, or None (2026-12-09)."""
    import calendar
    for b in reversed(mm.get("time_series") or [] if isinstance(mm, dict) else []):
        d = b.get("demand") if isinstance(b, dict) else None
        if not (isinstance(d, dict) and _isnum(d.get("requests")) and d["requests"] > 0):
            continue
        try:
            t = calendar.timegm(time.strptime(b["timestamp"], "%Y-%m-%dT%H:%M:%SZ"))
        except (KeyError, TypeError, ValueError):
            continue
        away = sum(v for v in (d.get("turned_away") or {}).values() if _isnum(v)) if isinstance(d.get("turned_away"), dict) else 0
        return {"t": t, "requests": d["requests"], "away": away, "away_pct": r1(100 * away / d["requests"])}
    return None


def home_pick(shadow, estimates, loaded):
    """Home's "our pick" line (2026-12-09): the advisor's pick when it isn't loaded, with this
    Studio's estimated pay per hour for it and for what is loaded. None when nothing to suggest.
    Advice only: nothing switches on its own."""
    pick = (shadow or {}).get("pick") if isinstance(shadow, dict) else None
    loaded = [x for x in (loaded or []) if isinstance(x, str)]
    if not isinstance(pick, str) or not pick or pick in loaded:
        return None
    est = {e["model"]: e.get("usd_per_hour") for e in (estimates or []) if isinstance(e, dict) and isinstance(e.get("model"), str)}
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    rate = est.get(pick) if num(est.get(pick)) else shadow.get("expected")
    return {"model": pick, "name": short(pick), "usd_h": r4(rate) if num(rate) else None,
            "serving": [{"model": m, "name": short(m), "usd_h": r4(est[m]) if num(est.get(m)) else None} for m in loaded]}


def cache_hits(rows, now, hours=24):
    """The System page's prompt-cache line (2026-12-09): of the jobs this Mac served in the last
    `hours` (the served table), how many read cached prompt tokens, and the cached share of input
    tokens. None when no job was served then."""
    num = lambda v: v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0
    since = now - hours * 3600
    rs = [r for r in rows if isinstance(r, dict) and isinstance(r.get("completedAt"), (int, float)) and r["completedAt"] >= since]
    if not rs:
        return None
    cached = sum(num(r.get("cachedInputTokens")) for r in rs)
    inp = sum(num(r.get("inputTokens")) for r in rs)
    return {"hours": hours, "jobs": len(rs), "hit_jobs": sum(1 for r in rs if num(r.get("cachedInputTokens")) > 0),
            "cached_tokens": cached, "input_tokens": inp, "pct": round(100.0 * cached / inp, 1) if inp else 0.0}


def build(now, D, sj, up, pw, bal, vers, ags, chg, rc, nh, net, rel, pend, actions):
    J = alt(D.get("jobs"), [])
    # Several Macs on the account: money is the account's, but figures about this Mac use its own jobs.
    MANY = D.get("macs") if isinstance(D.get("macs"), dict) else None
    JM = D["jobs_mine"] if MANY and isinstance(D.get("jobs_mine"), list) else J
    SBMINE = {(r[0], r[1], r[2]) for r in JM if src(r[1]) == "sandbox"} if JM is not J else None
    today = day(now)
    # yesterday as a calendar day (now - 24 h is wrong for an hour around a clock change)
    import datetime as _dt
    yday = (_dt.date.fromtimestamp(now) - _dt.timedelta(days=1)).isoformat()
    hour0 = now - now % 3600
    J31 = [r for r in J if r[0] >= now - 31 * 86400]
    daily = [dict({"day": grp[0][5]}, **srcsplit(grp)) for grp in group_by([r[:5] + [day(r[0])] for r in J31], lambda r: r[5])]
    byday = {d["day"]: d for d in daily}
    hours24 = [hour0 - i * 3600 for i in range(23, -1, -1)]
    hours168 = [hour0 - i * 3600 for i in range(167, -1, -1)]
    byhour = {jkey(grp[0][0] - grp[0][0] % 3600): srcsplit(grp)
              for grp in group_by([r for r in J if r[0] >= hour0 - 167 * 3600], lambda r: r[0] - r[0] % 3600)}
    H = {"h24": [dict({"t": h}, **byhour.get(jkey(h), BLANK)) for h in hours24],
         "h168": [dict({"t": h}, **byhour.get(jkey(h), BLANK)) for h in hours168]}
    last7 = srcsplit([r for r in J if r[0] >= now - 7 * 86400])
    last24 = srcsplit([r for r in J if r[0] >= now - 86400])
    last60 = srcsplit([r for r in J if r[0] >= now - 3600])
    earned = alt(g(D, "totals", "usd"), 0)
    price = g(D, "goals", "studio_price")
    price = price if isinstance(price, (int, float)) and not isinstance(price, bool) and price > 0 else None   # 0 used to stop every page; no price, no payoff
    first = g(D, "totals", "first_job")
    # in the first week, divide by the days there are, not 7 (the pace was understated)
    days7 = min(7, max(1, (now - first) / 86400)) if isinstance(first, (int, float)) else 7
    per_day7 = last7["total"] / days7
    N = alt(g(D, "advisor", "now"), {})
    W = alt(g(D, "advisor", "why"), {"checks": []})
    SB = alt(D.get("sandbox"), {})
    pill, problems = pill_and_problems(W.get("checks", []))
    # The advisor can't report that it has stopped: notice it here (QA 2026-11-12).
    adv_at = g(D, "advisor", "now", "updated")
    if isinstance(adv_at, (int, float)) and now - adv_at > 1200:
        problems = problems + [{"id": "stale_advisor", "label": "Status checks aren't updating", "level": "warn",
                                "detail": "The advisor last ran %d min ago, so these checks may be out of date." % ((now - adv_at) // 60),
                                "fix": settings.say("See ~/darkbloom-dash/collect.err on the Studio for why.")}]
        if pill["level"] == "ok":
            pill = {"level": "warn", "text": "Status checks aren't updating"}
    SJ = [dict(x, dur=(x["end"] - x["start"]) if truthy(x.get("start")) else None,
               busy=x["end"] - alt(x.get("vm"), x.get("start"), x["end"])) for x in sj]
    # Pair each Sandbox payment with the job that finished closest to it (within 30 min).
    # Agent sessions are paid separately and are not CI jobs; keep them out of the CI stats.
    AGS = alt(ags, [])
    agent_t = set(t for a in AGS for t in (a.get("pay_times") or []))
    # every Sandbox payment (data.json keeps them all; the 35-day job list would make these
    # numbers drift once Sandbox is older than that)
    SB_ALL = D.get("sandbox_jobs_all") if isinstance(D.get("sandbox_jobs_all"), list) else None
    SP = [r for r in (SB_ALL if SB_ALL is not None else J) if src(r[1]) == "sandbox" and r[0] not in agent_t]
    SBPAY = []
    for p in SP:
        m = None if SBMINE is not None and (p[0], p[1], p[2]) not in SBMINE else min_by([x for x in SJ if abs(x["end"] - p[0]) < 1800], lambda x: abs(x["end"] - p[0]))
        SBPAY.append({"t": p[0], "model": p[1], "name": short(p[1]), "usd": r4(p[2] / 1e6),
                      "dur": alt(g(m, "dur"), None), "busy": alt(g(m, "busy"), None)})
    EST = alt(g(D, "insights", "estimates"), [])
    loaded_est = [e for e in EST if truthy(e.get("loaded"))]
    # During a Sandbox job no model is loaded, so the loaded model's estimate is missing and the
    # Sandbox page compared against $0 (2026-11-16): fall back to the enabled model's estimate.
    enabled_est = [e for e in EST if e.get("model") in alt(D.get("enabled"), [])]
    inf_rate = alt(g(loaded_est, 0, "usd_per_hour"), N.get("expected_per_hour") or None,
                   g(enabled_est, 0, "usd_per_hour"), 0)
    SBP = [x for x in SBPAY if x["busy"] is not None]
    sb_rate = (sum(x["usd"] for x in SBP) / (sum(x["busy"] for x in SBP) / 3600)) if SBP else None
    U = alt(up, [])
    Uunexpl = [x for x in U if g(x, 4) is None and g(x, 5) is None]
    # Power: UPS load % of what the UPS can deliver (settings.py). Cost at the electricity rate in goals (USD per kWh).
    rate = g(D, "goals", "kwh_rate")
    rate = rate if _is_num(rate) and rate >= 0 else 0.15          # text here used to stop every page
    w_pct = ((settings.addon("ups") or {}).get("max_watts") or 0) / 100     # watts per % of UPS load; 0 without the add-on
    P24 = [x for x in pw if w_pct and x.get("t", 0) >= now - 86400 and x.get("load") is not None]
    ups_load = g(D, "ups", "load")
    ups_load = ups_load if w_pct and _is_num(ups_load) and ups_load >= 0 else None
    ups24 = (sum(x["load"] for x in P24) / len(P24) * w_pct) if P24 else (ups_load * w_pct if truthy(ups_load) else None)
    # The Studio's own power (SMC) once there's at least an hour of it (12 samples); until then
    # the whole-UPS figure, which also counts everything else on it (2026-11-30).
    M24 = [x["mac_w"] for x in pw if x.get("t", 0) >= now - 86400 and _is_num(x.get("mac_w"))]
    mac_src = len(M24) >= 12
    w24 = (sum(M24) / len(M24)) if mac_src else ups24
    mac_now = next((x["mac_w"] for x in reversed(pw) if _is_num(x.get("mac_w")) and x.get("t", 0) >= now - 900), None)
    wnow = mac_now if mac_src and mac_now is not None else (ups_load * w_pct if truthy(ups_load) else None)
    pw7 = [x for x in pw if x.get("t", 0) >= now - 7 * 86400]
    mine24 = last24["total"] if JM is J else money([r for r in JM if r[0] >= now - 86400])
    power = {"watts_now": jround(wnow) if wnow is not None else None,
             "watts_avg24": jround(w24) if truthy(alt(w24, None)) else None,
             "source": "studio" if mac_src else "ups",
             "ups_watts_now": jround(ups_load * w_pct) if truthy(ups_load) else None,
             "ups_watts_avg24": jround(ups24) if truthy(alt(ups24, None)) else None,
             "rate": rate, "cost_hour": r4(alt(w24, 0) / 1000 * rate), "cost_day": r2(alt(w24, 0) / 1000 * rate * 24),
             "pay_hour_24h": r4(mine24 / 24), "profit_hour_24h": r4(mine24 / 24 - alt(w24, 0) / 1000 * rate),
             "samples": len(M24) if mac_src else len(P24),
             "history": [dict({"t": x.get("t"), "w": x["load"] * w_pct if w_pct and _is_num(x.get("load")) else None, "mac_w": x.get("mac_w")},
                              **({"chip_c": x["chip_c"]} if _is_num(x.get("chip_c")) else {}))
                         for x in pw7[::6]]}
    # When the Studio earns: average pay per hour of the day, over the last 14 days with jobs.
    hd = min(14, math.ceil((now - alt(g(D, "totals", "first_job"), now)) / 86400))
    if hd < 1:
        hd = 1
    hod = {}
    for grp in group_by([r[:5] + [int(local("%H", r[0]))] for r in J if r[0] >= now - hd * 86400], lambda r: r[5]):
        s = srcsplit(grp)
        hod[jkey(grp[0][5])] = {k: (None if "jobs" in k else (v / hd if isinstance(v, (int, float)) and not isinstance(v, bool) else v))
                                for k, v in s.items()}
    by_hour = [dict({"hour": h}, **hod.get(str(h), BLANK)) for h in range(24)]
    # Uptime over the status samples (5 min apart, about 2 days).
    S0 = alt(D.get("status"), [])
    ns = len(S0)

    def in_sandbox(t):
        return any((alt(x.get("vm"), x.get("start"), x["end"]) - 120) <= t <= (x["end"] + 120) for x in SJ)
    if ns > 0:
        uptime = {"window_h": jround((S0[-1]["t"] - S0[0]["t"]) / 3600),
                  "running_pct": jround(sum(1 for x in S0 if truthy(x.get("running"))) / ns * 100),
                  "earning_pct": jround(sum(1 for x in S0 if truthy(x.get("running")) and
                                            ((truthy(x.get("eligible")) and len(x.get("warm") or []) > 0) or in_sandbox(x["t"]))) / ns * 100),
                  "sandbox_pct": jround(sum(1 for x in S0 if in_sandbox(x["t"])) / ns * 100)}
    else:
        uptime = None
    # Pay per hour for each Darkbloom version (model jobs and Sandbox separately).
    V = vers or []
    versions = []
    for i, v in enumerate(V):
        to = alt(g(V, i + 1, "from"), now)
        rows = [r for r in JM if v["from"] <= r[0] < to]
        h = (to - v["from"]) / 3600
        sbh = alt(jsum(alt(x.get("busy"), 0) for x in SJ if v["from"] <= x["end"] < to), 0) / 3600
        inf = [r for r in rows if src(r[1]) == "inference"]
        versions.append({"v": v.get("v"), "from": v["from"], "to": to, "hours": jround(h), "current": to == now,
                         "sandbox_hours": r1(sbh),
                         # model-job pay per hour when no Sandbox job was running (a fair comparison across versions)
                         "inference_per_free_hour": r4(money(inf) / (h - sbh)) if (h - sbh) > 0 else None,
                         "inference_per_hour": r4(money(inf) / h) if h > 0 else None,
                         "jobs_per_hour": jround(len(inf) / h) if h > 0 else None,
                         "sandbox_per_hour": r4(money([r for r in rows if src(r[1]) == "sandbox"]) / h) if h > 0 else None})

    # ---------- home ----------
    sbera = None
    SS = D.get("since_sandbox") if isinstance(D.get("since_sandbox"), dict) else None
    if SBPAY:
        s = SBPAY[0]["t"]
        days = max((now - s) / 86400, 1)        # a day at least: minutes of pay say nothing about a day's
        # all pay since the first Sandbox job, from the database when collect.py gave it
        usd = SS["usd"] if SS and SS.get("since") == s and isinstance(SS.get("usd"), (int, float)) else money([r for r in J if r[0] >= s])
        sbera = {"since": s, "days": r1(days), "per_day": r2(usd / days),
                 "days_left": jround((price - earned) / (usd / days)) if price and usd > 0 else None}
    best = max_by(daily, lambda d: d["total"])
    home = {"updated": D.get("updated"), "pill": pill, **({"macs": MANY} if MANY else {}),
            "problems": problems,
            "now": {"model": [short(x) for x in alt(N.get("loaded"), [])], "running": N.get("running"), "eligible": N.get("eligible"),
                    "sandbox": home_sandbox(SB),
                    "jobs_10m": N.get("jobs_10m"), "jobs_60m": N.get("jobs_60m"), "manager": N.get("manager"),
                    "version": N.get("version"), "uptime": N.get("uptime"), "pulse": N.get("pulse"), "last_hour": last60},
            "today": byday.get(today, BLANK), "yesterday": byday.get(yday, {"total": 0}),
            "hourly": H["h24"], "last7": last7, "last24": last24, "balance": D.get("balance"),
            "payoff": {"price": price, "earned": r2(earned), "pct": r1(earned / price * 100) if price else None,
                       "per_day_7d": r2(per_day7), "days_left": jround((price - earned) / per_day7) if price and per_day7 > 0 else None,
                       "best_day": {"day": g(best, "day"), "total": g(best, "total")},
                       # Pace since Sandbox jobs started (the Studio earns very differently since then).
                       "sandbox_era": sbera,
                       # Payoff at the last 30 days' pace and this week vs last (2026-12-09)
                       "pace": pace(J, now, first, price, earned)},
            "benchmark": bench_ok(g(D, "goals", "benchmark")),
            "daily14": last_days(daily, today),
            "second_mac": {"price": g(D, "goals", "second_mac_price")},
            "power": {k: v for k, v in power.items() if k != "history"},
            # newest job the collector counted (the live view adds pay after this, so nothing counts twice)
            "pay_through": alt(max((r[0] for r in J if r[0] <= now + 300), default=None), 0)}

    # ---------- earnings ----------
    totals = dict(D.get("totals") or {})
    totals["by_model"] = sorted([dict(b, name=short(b["model"]), source=src(b["model"]), usd=r4(b["usd"])) for b in totals.get("by_model") or []],
                                key=lambda b: -b["usd"])
    lb = alt(D.get("leaderboard"), {})
    earnings = {"updated": D.get("updated"), "daily": daily, "day_detail": day_details(J31),
        # same cut as home's: the live view adds pay after this (2026-11-16)
        "pay_through": alt(max((r[0] for r in J if r[0] <= now + 300), default=None), 0), "hourly7d": H["h168"], "last7": last7, "last24": last24,
                "totals": totals, "balance": D.get("balance"),
                "leaderboard": {k: {"updated_at": g(v, "updated_at"), "cutoff": g(v, "cutoff"),
                                    "top": [dict(t, mine=bool(settings.get("leaderboard_name")) and t.get("name") == settings.get("leaderboard_name")) for t in (g(v, "top") or [])]} for k, v in lb.items()},
                "unpaid": {"audit": D.get("audit"), "count_30d": len(U), "unexplained_30d": len(Uunexpl),
                           "recent": [{"t": g(x, 0), "model": short(g(x, 1)), "tokens_in": g(x, 2), "tokens_out": g(x, 3)} for x in Uunexpl[:15]]},
                "goals": D.get("goals"), "by_hour": by_hour, "by_hour_days": hd,
                "tiny": {"threshold_micro_usd": TINY_MICRO_USD, "last24": tiny_split([r for r in J if r[0] >= now - 86400]),
                         "last7": tiny_split([r for r in J if r[0] >= now - 7 * 86400])},
                "balance_history": [{"day": k, "usd": bal[k]} for k in sorted(bal or {})]}

    # ---------- sandbox ----------
    first_sb = SBPAY[0]["t"] if SBPAY else None
    sb_daily = [{"day": grp[0]["day"], "jobs": len(grp), "usd": r2(sum(x["usd"] for x in grp)),
                 "busy_min": jround(sum(alt(x["busy"], 0) for x in grp) / 60)}
                for grp in group_by([dict(x, day=day(x["t"])) for x in SBPAY], lambda x: x["day"])]
    m_ags = [a for a in AGS if a.get("minutes") is not None and a["minutes"] > 0]
    m_min = alt(jsum(a["minutes"] for a in m_ags), 0)
    blocks = {}
    for grp in group_by([a.get("blocks") for a in AGS], lambda b: b):
        blocks[jkey(grp[0]) if grp[0] is not None else "null"] = len(grp)
    changes = []
    cut = alt(first_sb, now) - 3 * 86400
    for c in sorted([c for c in (chg or []) if c.get("t", 0) >= cut], key=lambda c: -c["t"])[:60]:
        b0 = max(alt(first_sb, c["t"]), c["t"] - 3 * 86400)
        bdays = (c["t"] - b0) / 86400
        a1 = min(now, c["t"] + 3 * 86400)
        adays = (a1 - c["t"]) / 86400
        bn = sum(1 for x in SBPAY if b0 <= x["t"] < c["t"])
        an = sum(1 for x in SBPAY if c["t"] <= x["t"] < a1)
        row = dict(c, before_jobs=bn, before_days=r1(bdays), before_per_day=r1(bn / bdays) if bdays >= 0.5 else None,
                   after_jobs=an, after_days=r1(adays), after_per_day=r1(an / adays) if adays >= 1 else None)
        # the update check for this update (changes.sh), if any
        k = [x for x in (rc or []) if x.get("kind") == c.get("kind") and x.get("to") == c.get("to") and x.get("t") == c.get("t")]
        k = k[-1] if k else None
        row["check"] = None if k is None else {
            "status": k.get("status"), "late": alt(k.get("late"), False),
            "broken": [v.get("why") for v in (k.get("links") or {}).values() if v.get("ok") is False],
            "waiting": [n for n, v in (k.get("links") or {}).items() if v.get("ok") is None],
            "at": alt(k.get("fixed_at"), k.get("failed_at"), k.get("passed_at"), k.get("checked"))}
        changes.append(row)
    # Pay by job type and by hour of the day, last 30 days (2026-12-23)
    s30 = [dict(x, os="linux" if "linux" in str(x["model"]) else "macos") for x in SBPAY if x["t"] >= now - 30 * 86400]
    sb_days = max(1, math.ceil((now - s30[0]["t"]) / 86400)) if s30 else 0
    by_type = []
    for o in ("macos", "linux"):
        x = [p for p in s30 if p["os"] == o]
        b = [p for p in x if p["busy"]]
        if x:
            by_type.append({"os": o, "jobs": len(x), "usd": r2(sum(p["usd"] for p in x)), "avg_usd": r4(sum(p["usd"] for p in x) / len(x)),
                            "mid_min": r1(sorted(p["busy"] for p in b)[len(b) // 2] / 60) if b else None,
                            "usd_per_hour": r2(sum(p["usd"] for p in b) / (sum(p["busy"] for p in b) / 3600)) if b else None})
    sb_hours = [{"h": h, "jobs": 0, "macos": 0, "linux": 0} for h in range(24)] if s30 else []
    for p in s30:
        x = sb_hours[int(local("%H", p["t"]))]
        x["jobs"] += 1
        x[p["os"]] += p["usd"]
    for x in sb_hours:                               # an average day
        x.update(jobs=r1(x["jobs"] / sb_days), macos=r4(x["macos"] / sb_days), linux=r4(x["linux"] / sb_days))
    sandbox = {"by_type": by_type, "by_hour": sb_hours, "by_days": sb_days,
               "updated": D.get("updated"), "state": SB, "payments": SBPAY[::-1][:200], "daily": sb_daily,
               "stats": {"jobs": len(SBPAY), "usd": r2(alt(jsum(x["usd"] for x in SBPAY), 0)),
                         "avg_usd": r2(sum(x["usd"] for x in SBPAY) / len(SBPAY)) if SBPAY else None,
                         "avg_min": r1(sum(x["busy"] for x in SBP) / len(SBP) / 60) if SBP else None,
                         "usd_per_busy_hour": r2(sb_rate) if truthy(alt(sb_rate, None)) else None,
                         "inference_usd_per_hour": r4(inf_rate), "first": first_sb},
               "profiles": [{"profile": grp[0].get("profile"), "jobs": len(grp)} for grp in group_by(SJ, lambda x: x.get("profile"))],
               # Agent sessions: what they pay per hour next to CI jobs and model jobs, and whether
               # they hold the macOS slot (blocks: yes / no / unknown).
               "agent_sessions": [{k: v for k, v in a.items() if k != "pay_times"} for a in AGS[::-1][:50]],
               "agent_summary": {"sessions": len(AGS), "usd": r2(alt(jsum(a.get("usd") for a in AGS), 0)),
                                 "minutes": m_min,
                                 "usd_per_hour": r2(sum(a["usd"] for a in m_ags) / (m_min / 60)) if m_min > 0 else None,
                                 "ci_usd_per_hour": r2(sb_rate) if truthy(alt(sb_rate, None)) else None,
                                 "inference_usd_per_hour": r2(inf_rate),
                                 "expected_ci_usd": r2(alt(jsum(alt(a.get("expected_ci_usd"), 0) for a in m_ags), 0)),
                                 "blocks": blocks},
               # Change log (changes.sh): each change with CI jobs per day in the 3 days before and
               # after, so a change that interrupted or slowed Sandbox stands out.
               "changes": changes,
               # "It is not you" outage detector (network-health.sh)
               "network_health": nh}

    # ---------- the whole network (the console Network stats page), and our share of it ----------
    NT, NS, NM, NC, NB = (alt(net.get(k), {}) for k in ("totals", "series", "models", "capacity", "sandbox"))
    CAP = {c["id"]: c for c in alt(NC.get("models"), []) if isinstance(c, dict) and isinstance(c.get("id"), str)}
    NM7 = {m["model"]: m for m in alt(alt(net.get("models7d"), {}).get("models"), []) if isinstance(m, dict) and isinstance(m.get("model"), str)}
    NP = alt(net.get("pricing"), {})
    PRICES = {p["model"]: p for p in alt(NP.get("prices") if isinstance(NP, dict) else None, [])
              if isinstance(p, dict) and isinstance(p.get("model"), str)}
    # our pay per UTC hour (Sandbox) and per 30 min (model jobs), to set beside the network figures
    ourSbH = {jkey(grp[0][0] - grp[0][0] % 3600): {"usd": sum(r[2] for r in grp) / 1e6, "jobs": len(grp)}
              for grp in group_by([r for r in J if r[0] >= now - 49 * 3600 and src(r[1]) == "sandbox"], lambda r: r[0] - r[0] % 3600)}
    ourInf30 = {jkey(grp[0][0] - grp[0][0] % 1800): len(grp)
                for grp in group_by([r for r in J if r[0] >= now - 25 * 3600 and src(r[1]) == "inference"], lambda r: r[0] - r[0] % 1800)}
    # Darkbloom stopped publishing Sandbox pay in this feed on 2026-11-08; keep going without it.
    sbHasPay = g(NB, "earnings", "last_24h_micro_usd") is not None
    sbNet24 = alt(g(NB, "earnings", "last_24h_micro_usd"), 0) / 1e6
    infNet24 = alt(NT.get("work_earnings_micro_usd"), 0) / 1e6
    wall = alt(g(NB, "last_24h", "wall_seconds"), 0)
    nb_jobs24 = alt(g(NB, "last_24h", "jobs"), 0)
    models = []
    for mm in [m for m in alt(NM.get("models"), []) if isinstance(m, dict) and isinstance(m.get("model"), str)]:
        cands = [v for k, v in CAP.items() if k == mm.get("model") or k.startswith(str(mm.get("model")) + "-")]
        cap = max_by(cands, lambda v: alt(v.get("warm_providers"), 0))
        away_d = alt(g(mm, "demand", "turned_away"), {})
        away = alt(jsum(away_d.values()), 0)
        why_away = max_by(list(away_d.items()), lambda kv: kv[1])
        req = alt(g(mm, "demand", "requests"), 0)
        # A new model has fewer than 24 published hours (Qwen 4 had 2 on 2026-12-09), so its
        # "24 h" requests looked small beside the rest; compare by requests per hour instead.
        hrs = g(mm, "demand", "published_hours")
        hrs = hrs if isinstance(hrs, (int, float)) and not isinstance(hrs, bool) and hrs > 0 else None
        models.append({"model": mm.get("model"), "name": short(mm.get("model")), "status": mm.get("status"),
                       "requests": g(mm, "demand", "requests"), "served": g(mm, "demand", "served"),
                       "hours": hrs, "per_hour": jround(req / hrs) if hrs and req > 0 else None,
                       "turned_away_pct": r1(away / mm["demand"]["requests"] * 100) if req > 0 else None,
                       "turned_away_why": why_away[0].replace("_", " ") if why_away and why_away[1] > 0 else None,
                       "machines": jround(alt(g(mm, "supply", "avg_loaded_machines"), 0)),
                       "busy_pct": r1(alt(g(mm, "supply", "busy_share"), 0) * 100),
                       "per_machine_day": jround(alt(g(mm, "per_machine_day", "served_requests"), 0)),
                       "out_tokens_per_machine_day": jround(alt(g(mm, "per_machine_day", "output_tokens"), 0)),
                       "warm_now": alt(g(cap, "warm_providers"), None), "running_now": alt(g(cap, "running_providers"), None),
                       "active_now": alt(g(cap, "active_requests"), None), "queued_now": alt(g(cap, "queued_requests"), None),
                       "ttft_ms": alt(g(cap, "estimated_ttft_ms"), None),
                       "yield_h": model_yield(mm, PRICES, g(cap, "id")), "yield_busy_h": model_yield_busy(mm, PRICES, g(cap, "id")),
                       "act_per_warm": act_per_warm(cands),
                       "yours": any(x.startswith(mm.get("model")) for x in alt(N.get("loaded"), [])),
                       # as Darkbloom's console Network page shows it: 7-day status and requests that
                       # found every Mac busy, and the last hour it published (2026-12-09)
                       **week_view(NM7.get(mm.get("model"))), "last_hour": last_hour(mm)})
    models.sort(key=lambda x: -alt(x["per_hour"], 0))
    whole = {"updated": alt(NB.get("as_of"), None),
             "sandbox": {"macs_online": g(NB, "hosts", "online"), "macs_busy": g(NB, "hosts", "running"),
                         "slots_free": g(NB, "slots", "free"), "slots_total": g(NB, "slots", "total"),
                         "jobs_running": NB.get("jobs_running"), "jobs_24h": g(NB, "last_24h", "jobs"),
                         "ci_hours_24h": jround(wall / 3600),
                         "macos_pct_24h": jround(alt(g(NB, "last_24h", "macos_seconds"), 0) / wall * 100) if wall > 0 else None,
                         "has_pay": sbHasPay, "paid_24h": r2(sbNet24) if sbHasPay else None,
                         "paid_7d": r2(NB["earnings"]["last_7d_micro_usd"] / 1e6) if g(NB, "earnings", "last_7d_micro_usd") is not None else None,
                         "paid_all": r2(NB["earnings"]["all_time_micro_usd"] / 1e6) if g(NB, "earnings", "all_time_micro_usd") is not None else None,
                         "top_projects": alt(NB.get("top_projects_24h"), []),
                         "ours_24h": r2(last24["sandbox"]), "ours_jobs_24h": alt(last24["sandbox_jobs"], 0),
                         "jobs_share_24h": r1(alt(last24["sandbox_jobs"], 0) / NB["last_24h"]["jobs"] * 100) if nb_jobs24 > 0 else None,
                         "share_24h": r1(last24["sandbox"] / sbNet24 * 100) if sbHasPay and sbNet24 > 0 else None,
                         "hourly": [{"t": b.get("start"), "jobs": b.get("jobs"),
                                     "usd": r2(b["earned_micro_usd"] / 1e6) if b.get("earned_micro_usd") is not None else None,
                                     "macs": g(b, "fleet", "hosts_online"), "busy": g(b, "fleet", "hosts_running"),
                                     "ours_usd": r2(alt(g(ourSbH, jkey(b.get("start")), "usd"), 0)),
                                     "ours_jobs": alt(g(ourSbH, jkey(b.get("start")), "jobs"), 0)}
                                    for b in alt(g(NB, "series", "hourly", "buckets"), [])]},
             "inference": {"accounts_24h": NT.get("active_accounts"), "jobs_24h": NT.get("jobs"), "tokens_24h": NT.get("tokens"),
                           "paid_24h": r2(alt(NT.get("earnings_micro_usd"), 0) / 1e6), "work_24h": r2(infNet24),
                           "rewards_24h": r2(alt(NT.get("reward_earnings_micro_usd"), 0) / 1e6),
                           "ours_24h": r4(last24["inference"]),
                           "share_24h": rn2(last24["inference"] / infNet24 * 100) if infNet24 > 0 else None,
                           "jobs_share_24h": rn2(last24["inference_jobs"] / NT["jobs"] * 100) if alt(NT.get("jobs"), 0) > 0 else None,
                           "series": [{"t": t, "requests": s.get("requests"), "ours": ourInf30.get(jkey(t), 0)}
                                      for s in alt(NS.get("time_series"), []) if isinstance(s, dict) and _ts_ok(s.get("timestamp"))
                                      for t in [epoch_iso(s["timestamp"])]],
                           "models": models}}

    # ---------- market ----------
    market = {"updated": D.get("updated"),
              "network": sorted([dict(n, name=short(n["model"]),
                                      busy_pct=jround(n["serving"] / n["providers"] * 100) if n["providers"] > 0 else 0)
                                 for n in (D.get("network") or [])], key=lambda n: -n["providers"]),
              "estimates": [dict(e, name=short(e["model"])) for e in EST],
              "peers": _peers(alt(g(D, "advisor", "peers"), {})),
              "pulse": g(D, "insights", "pulse"), "loaded": [short(x) for x in alt(N.get("loaded"), [])],
              "whole": whole}

    # ---------- control ----------
    sh = dict(alt(g(D, "advisor", "shadow"), {}))
    sh["log"] = [dict(x, pick_name=short(x.get("pick")), bg_name=short(alt(x.get("bg"), ""))) for x in alt(sh.get("log"), [])][::-1]
    sh["pick_name"] = short(alt(sh.get("pick"), ""))
    if truthy(sh.get("bloomgauge")):
        sh["bloomgauge"] = dict(sh["bloomgauge"], name=short(alt(sh["bloomgauge"].get("model"), "")),
                                reason=plain(sh["bloomgauge"].get("reason")))
    sw = D.get("switcher")
    control = {"updated": D.get("updated"), "manager": D.get("manager"), "bloomgauge_mode": D.get("bloomgauge_mode"), "quiet": D.get("quiet"),
               "loaded": [short(x) for x in alt(N.get("loaded"), [])], "enabled": [short(x) for x in alt(D.get("enabled"), [])],
               "shadow": sh,
               "models": control_models(),
               "switcher": {"action": g(sw, "action"), "why": g(sw, "why"), "best": short(alt(g(sw, "best"), ""))},
               "autopilot": D.get("autopilot"), "actions": actions}

    # ---------- system ----------
    S = alt(D.get("status"), [])
    system = {"updated": D.get("updated"), "version": D.get("darkbloom_version"), "uptime": N.get("uptime"), "why": W,
              # sandbox: a Sandbox job was running (model jobs pause on purpose, so "not approved" is expected then)
              "timeline": [{"t": x["t"], "running": x.get("running"), "eligible": x.get("eligible"), "warm": len(x.get("warm") or []),
                            "thermal": x.get("thermal_warning"), "sandbox": in_sandbox(x["t"])} for x in S if x["t"] >= now - 48 * 3600],
              "thermal": g(S, -1, "thermal_warning"),
              "events": alt(g(D, "insights", "events"), [])[-10:][::-1],
              "watchdog": D.get("watchdog"), "ups": D.get("ups"), "homelab": D.get("homelab"), "sandbox": SB, "audit": D.get("audit"),
              "autopilot": D.get("autopilot"), "scores": g(D, "insights", "scores"),
              "availability": uptime, "versions": versions[::-1], "power": power,
              # SSD writes per drive and by Darkbloom (diskwrites.py, via data.json)
              "disk_writes": D.get("disk_writes")}

    # ---------- news (Darkbloom releases on GitHub and the changes waiting for the next one) ----------
    inst = {v["v"]: v["from"] for v in V}
    rel = alt(rel, [])
    news = {"updated": now, "current": D.get("darkbloom_version"), "latest": alt(g(rel, 0, "v"), None),
            "releases": [dict(r, installed_at=alt(inst.get(r.get("v")), None),
                              sandbox_count=sum(1 for h in r.get("highlights") or [] if SBX.search(h)),
                              highlights=[{"text": h, "sandbox": bool(SBX.search(h))} for h in r.get("highlights") or []]) for r in rel],
            "upcoming": [dict(p, sandbox=bool(SBX.search(p.get("topic") or ""))) for p in alt(pend, [])]}

    home["pick"] = home_pick(g(D, "advisor", "shadow"), market.get("estimates"), N.get("loaded"))
    home["news"] = {"current": news["current"], "latest": news["latest"], "latest_at": alt(g(rel, 0, "published"), None),
                    "latest_title": alt(g(rel, 0, "highlights", 0), None), "upcoming": len(alt(pend, []))}
    return {"home": home, "earnings": earnings, "sandbox": sandbox, "market": market, "control": control, "system": system, "news": news}


def rn2(x):
    """jq's `. * 100 | round / 100` (the inference share figures)."""
    return r2(x)


def _peers(p):
    p = dict(p)
    p["by_model"] = [dict(b, name=short(b["model"])) for b in alt(p.get("by_model"), [])]
    return p


def _is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def clean_inputs(i):
    """Each input in the shape build() needs: wrong shapes become empty, bad entries are dropped.
    One bad value in any of these used to stop all seven page files (QA 2026-11-12)."""
    L = lambda x: x if isinstance(x, list) else []
    dicts = lambda x: [v for v in L(x) if isinstance(v, dict)]
    i["sj"] = clean_sandbox_jobs(L(i["sj"]))
    i["up"] = [x for x in L(i["up"]) if isinstance(x, list) and len(x) >= 6 and _is_num(x[0])]
    i["pw"] = [x for x in dicts(i["pw"]) if _is_num(x.get("t")) and _is_num(x.get("load"))]
    i["bal"] = {k: v for k, v in (i["bal"] if isinstance(i["bal"], dict) else {}).items() if v is None or _is_num(v)}
    i["vers"] = [v for v in dicts(i["vers"]) if _is_num(v.get("from")) and isinstance(v.get("v"), str)]
    i["ags"] = [dict(a, minutes=a.get("minutes") if _is_num(a.get("minutes")) else None, usd=a.get("usd") if _is_num(a.get("usd")) else 0,
                     pay_times=[t for t in L(a.get("pay_times")) if _is_num(t)])
                for a in dicts(i["ags"])]
    i["chg"] = [c for c in dicts(i["chg"]) if _is_num(c.get("t"))]
    i["rc"] = dicts(i["rc"])
    i["nh"] = i["nh"] if isinstance(i["nh"], dict) else None
    i["net"] = {k: (v if isinstance(v, dict) else {}) for k, v in i["net"].items()}
    i["rel"] = [dict(r, highlights=[h for h in L(r.get("highlights")) if isinstance(h, str)]) for r in dicts(i["rel"]) if isinstance(r.get("v"), str)]
    i["pend"] = [p for p in dicts(i["pend"]) if isinstance(p.get("topic"), str)]
    return i


OPTIONAL = ("sj", "up", "pw", "bal", "vers", "ags", "chg", "rc", "nh", "net", "rel", "pend", "actions")
EMPTY = {"sj": [], "up": [], "pw": [], "bal": {}, "vers": [], "ags": [], "chg": [], "rc": [], "nh": None,
         "net": {k: {} for k in ("totals", "series", "models", "models7d", "capacity", "sandbox", "pricing")}, "rel": [], "pend": [], "actions": []}


def main():
    D = read_json(os.path.join(DIR, "data.json"))
    if not isinstance(D, dict) or not D:
        return 0
    # one clock: the collector's, when it's recent (pages used to count to a few seconds later)
    upd = D.get("updated")
    now = int(os.environ.get("PAGES_NOW") or (upd if _is_num(upd) and abs(time.time() - upd) < 600 else time.time()))
    if os.environ.get("PAGES_NO_FETCH") != "1":
        try:
            fetch(now, D)
        except Exception as e:
            sys.stderr.write("pages.py: fetch: %r\n" % e)
    rd = lambda *p, d=None: read_json(os.path.join(DIR, *p), d)
    net = {k: rd("network", k + ".json", d={}) for k in ("totals", "series", "models", "models7d", "capacity", "sandbox", "pricing")}
    i = clean_inputs({"sj": rd("sandbox-jobs.json", d=[]), "up": read_json(os.path.join(WEB, "unpaid.json"), []),
                      "pw": read_jsonl(os.path.join(DIR, "power-history.jsonl")), "bal": rd("balance-history.json", d={}),
                      "vers": rd("versions.json", d=[]), "ags": rd("agent-sessions.json", d=[]),
                      "chg": read_jsonl(os.path.join(DIR, "changes.jsonl")), "rc": rd("release-checks.json", d=[]),
                      "nh": rd("network-health.json"), "net": net, "rel": rd("news", "releases.json", d=[]),
                      "pend": rd("news", "pending.json", d=[]), "actions": actions_from_log(os.path.join(DIR, "control.log"))})
    args = lambda x: (now, D, x["sj"], x["up"], x["pw"], x["bal"], x["vers"], x["ags"], x["chg"], x["rc"], x["nh"], x["net"],
                      x["rel"], x["pend"], x["actions"])
    try:
        out = build(*args(i))
    except Exception as e:
        # Something still didn't fit: build the core pages without the optional inputs rather
        # than leave every page frozen, and say what happened.
        sys.stderr.write("pages.py: build failed (%r); built without the optional inputs\n" % e)
        out = build(*args(dict(i, **EMPTY)))
    # Weekday x hour patterns and model prices (patterns.py, 2026-11-30): recomputed at most
    # hourly, in their own guard so a problem here never stops the pages. Skipped for fixture
    # builds (PAGES_NO_FETCH=1), which must not read the live job database.
    out["sandbox"]["pay_check"] = rd("sandbox-pay.json")       # was every finished job paid? (sandbox_pay.py)
    if os.environ.get("PAGES_NO_FETCH") != "1":
        try:
            import patterns
            pc = os.path.join(DIR, "patterns.json")
            P = read_json(pc)
            if not isinstance(P, dict) or now - (P.get("at") or 0) > 3600:
                import jobs_db
                con = jobs_db.connect()
                try:
                    P = patterns.build(now, con, i["sj"], os.path.join(DIR, "network-history.jsonl"),
                                       rd("network", "pricing.json"))
                finally:
                    con.close()
                write_json_atomic(pc, P)
            out["earnings"]["pay_week"] = P.get("pay_week")
            out["market"]["busy_week"] = P.get("busy_week")
            out["market"]["prices"] = P.get("prices")
        except Exception as e:
            sys.stderr.write("pages.py: patterns: %r\n" % e)
        # Model choices scored on this Studio's own pay, and the combo alert (managerscore.py),
        # every 15 min. The advisor reads manager-score.json for its "combo" check.
        try:
            import managerscore
            mf = os.path.join(DIR, "manager-score.json")
            MS = read_json(mf)
            if not os.path.exists(os.path.join(DIR, "network-history.jsonl")):
                pass                               # the first run: nothing to score yet
            elif not isinstance(MS, dict) or now - (MS.get("at") or 0) > 900:
                import jobs_db
                con = jobs_db.connect(this_mac=True)
                try:
                    MS = managerscore.build(now, con, read_jsonl(os.path.join(DIR, "shadow-manager.jsonl")),
                                            os.path.join(DIR, "network-history.jsonl"), i["sj"])
                finally:
                    con.close()
                write_json_atomic(mf, MS)
            out["control"]["manager_score"] = MS
        except Exception as e:
            sys.stderr.write("pages.py: managerscore: %r\n" % e)
        # Prompt-cache hits over the last 6 h: our copy of Darkbloom's job history keeps only that
        # long (collect.py SERVED_KEEP_H)
        try:
            import jobs_db
            con = jobs_db.connect()
            try:
                out["system"]["prompt_cache"] = cache_hits(jobs_db.served(con, since=now - 6 * 3600), now, hours=6)
            finally:
                con.close()
        except Exception as e:
            sys.stderr.write("pages.py: prompt cache: %r\n" % e)
        try:                                     # a newer version of the dashboard on GitHub?
            import updates
            out["system"]["update"] = updates.current(now, os.path.join(DIR, "updates.json"))
        except Exception as e:
            sys.stderr.write("pages.py: updates: %r\n" % e)
    os.makedirs(OUT, exist_ok=True)
    # One file per page (written atomically so a page never reads half a file).
    for p in PAGES:
        write_json_atomic(os.path.join(OUT, p + ".json"), out[p])
    return 0


if __name__ == "__main__":
    sys.exit(main())
