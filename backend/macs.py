#!/usr/bin/env python3
"""macs.py: which Macs are on this Darkbloom account, and what each one earned (2026-12-23).

Nothing is installed on the other Macs. Darkbloom's earnings feed puts a provider_id on every model
job, and the public /v1/stats list has the same ID with the Mac's chip, memory, status and model.

The ID is a session's, not a Mac's: it changes when Darkbloom reconnects (about a third of the network
in 6 h, measured 2026-12-23). requests_served on the public list is the Mac's lifetime count: it never
fell for a Mac that kept its ID, and carries on from about the same number under a new one. So a new ID
belongs to the Mac with the same hardware whose old ID is gone and whose count is just below it. This
Mac's own ID is in Darkbloom's daemon-state.json, so that one needs no guessing.

Sandbox jobs have a blank ID: the account gives their total, not which Mac ran them. Pay we can't place
is shown as such, so the parts always add up to the account's total.

macs.json keeps what was learned. Run `python3 macs.py` to list the Macs, and name them in
settings.json: "macs": {"mac-2": "Rack left"}. Two entries with the same name are one Mac."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jobs_db                                                     # noqa: E402
import settings                                                    # noqa: E402
from dashlib import read_json, write_json_atomic                   # noqa: E402

SHOW_S = 7 * 86400        # a Mac not seen and not paid for this long is left off the pages
WAIT_S = 1800             # how long a new ID waits when its likely Mac still shows under the old one
MAX_IDS = 2000


def state_path():
    return os.path.join(settings.dash_dir(), "macs.json")


def load(path=None):
    s = read_json(path or state_path(), None)
    ok = isinstance(s, dict) and isinstance(s.get("macs"), list)
    macs = [m for m in s["macs"] if isinstance(m, dict) and isinstance(m.get("ids"), list) and isinstance(m.get("key"), str)] if ok else []
    return {"at": s.get("at") if ok else None, "macs": macs, "waiting": s.get("waiting") if ok and isinstance(s.get("waiting"), dict) else {}}


def own_id(path=None):
    """This Mac's current ID, or None (Darkbloom not installed, or its state file changed shape)."""
    d = read_json(path or os.path.join(settings.home(), ".darkbloom/daemon-state.json"), None)
    for k in ("trust", "authorization", "session_id"):
        d = d.get(k) if isinstance(d, dict) else None
    return d if isinstance(d, str) and d.strip() else None


def _hw(p):
    return [p.get("chip"), p.get("machine_model"), p.get("memory_gb"), p.get("gpu_cores")]


def _count(p):
    v = p.get("requests_served")
    return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0


def _see(m, pid, p, now):
    if pid not in m["ids"]:
        m["ids"] = (m["ids"] + [pid])[-MAX_IDS:]
    if p:
        m.update(hw=_hw(p), served=_count(p), seen=now, status=p.get("status"), model=p.get("current_model") or None)


def update(state, account_ids, stats, now, own=None):
    """The state with this run's IDs placed. account_ids: every ID the account's jobs carry."""
    online = {p["id"]: p for p in (stats or {}).get("providers") or [] if isinstance(p, dict) and isinstance(p.get("id"), str) and p["id"]}
    macs = [dict(m, ids=list(m["ids"])) for m in state["macs"]]
    waiting, away = {}, now - (state.get("at") or now)
    if not online:                             # the list didn't load: learn nothing, forget nothing
        return dict(state, macs=macs)
    whose = {i: m for m in macs for i in m["ids"]}

    def new_mac(pid, p):
        used = {m["key"] for m in macs}
        k = next("mac-%d" % n for n in range(1, len(macs) + 2) if "mac-%d" % n not in used)
        m = {"key": k, "ids": [], "first": now}
        macs.append(m)
        _see(m, pid, p, now)
        whose[pid] = m

    for m in macs:
        cur = [i for i in m["ids"] if i in online]
        if cur:
            _see(m, cur[-1], online[cur[-1]], now)
        else:
            m.update(status=None, model=None)
    # this Mac: certain, whatever the counts say
    local = next((m for m in macs if m.get("local")), None)
    if own and local:
        other = whose.get(own)
        if other is not None and other is not local:
            local["ids"] = (other["ids"] + local["ids"])[-MAX_IDS:]
            macs.remove(other)
            whose.update({i: local for i in other["ids"]})
        if own not in local["ids"] or other is not local:
            _see(local, own, online.get(own), now)
            whose[own] = local
    ids = {i for i in account_ids if isinstance(i, str) and i} | ({own} if own else set())
    fresh = [i for i in sorted(ids) if i not in whose and i in online]
    pairs = []
    for i in fresh:
        for m in macs:
            gap = _count(online[i]) - (m.get("served") or 0)
            room = max(5000, .10 * (m.get("served") or 0)) if away > 3600 else max(1000, .03 * (m.get("served") or 0))
            if m.get("hw") == _hw(online[i]) and 0 <= gap <= room:
                pairs.append((gap, i, m["key"]))
    taken, hold = set(), set()
    for gap, i, key in sorted(pairs):
        m = next(x for x in macs if x["key"] == key)
        if i in whose or key in taken:
            continue
        if m.get("status") is None:
            _see(m, i, online[i], now)
            whose[i] = m
            taken.add(key)
        else:
            hold.add(i)                        # its old ID is still listed: wait for that to go
    for i in fresh:
        if i in whose:
            continue
        since = state["waiting"].get(i, now)
        if i in hold and now - since < WAIT_S:
            waiting[i] = since
        else:
            new_mac(i, online[i])
    if own and not any(m.get("local") for m in macs) and own in whose:
        whose[own]["local"] = True
    return {"at": now, "macs": macs, "waiting": waiting}


def hardware(m):
    chip, _, mem, _ = (m.get("hw") or [None] * 4)
    return " · ".join(x for x in [str(chip).replace("Apple ", "", 1) if chip else "", "%d GB" % mem if isinstance(mem, (int, float)) else ""] if x) or "Mac"


def named(macs, names=None, local_name=None):
    """[(name, [macs])] in the order they were found. The same name twice is the same Mac."""
    names = settings.get("macs") if names is None else names
    out, plain = [], {}
    for m in macs:
        given = names.get(m["key"]) or next((n for k, n in names.items() if len(k) >= 8 and any(i.startswith(k) for i in m["ids"])), None)
        given = given or (local_name or settings.name() if m.get("local") else None)
        if given:
            same = next((o for o in out if o[0] == given), None)
            if same:
                same[1].append(m)
                continue
            out.append([given, [m]])
        else:
            hw = hardware(m).replace(" · ", " ")
            plain[hw] = plain.get(hw, 0) + 1
            out.append([hw if plain[hw] == 1 else "%s (%d)" % (hw, plain[hw]), [m]])
    return out


def view(con, now, state, names=None, local_name=None):
    """What the pages show, or None with fewer than two Macs. Amounts are whole micro-dollars, so
    Macs + Sandbox + rewards + not placed is the account's total exactly."""
    groups = named(state["macs"], names, local_name)
    if len(groups) < 2:
        return None
    lt = time.localtime(now)
    day0 = int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)))
    where = {i: n for n, ms in groups for m in ms for i in m["ids"]}
    spans = ("today", day0), ("last24", now - 86400), ("last7", now - 7 * 86400)
    zero = lambda: {s: {"micro": 0, "jobs": 0} for s, _ in spans}
    pay, last = {}, {}
    for s, frm in spans:
        for pid, kind, micro, n, t in con.execute(
                "SELECT provider_id, CASE WHEN model LIKE 'sandbox%' THEN 'sandbox' WHEN model = 'base_reward' THEN 'reward' ELSE 'model' END AS k, "
                "SUM(amount_micro_usd), COUNT(*), MAX(t) FROM jobs WHERE t >= ? GROUP BY 1, 2", (frm,)):
            k = (("mac", where[pid]) if pid in where else ("sandbox",) if kind == "sandbox" else ("reward",) if kind == "reward" else ("unplaced",))
            c = pay.setdefault(k, zero())[s]
            c["micro"] += micro or 0
            c["jobs"] += n
            last[k] = max(last.get(k, 0), int(t or 0))
    macs = []
    for n, ms in groups:
        newest, k = max(ms, key=lambda m: m.get("seen") or 0), ("mac", n)
        if max(newest.get("seen") or 0, last.get(k, 0)) < now - SHOW_S:
            continue
        macs.append({"key": newest["key"], "name": n, "hardware": hardware(newest), "local": any(m.get("local") for m in ms),
                     "status": newest.get("status"), "model": newest.get("model"), "seen": newest.get("seen"),
                     "last_job": last.get(k) or None, "pay": pay.pop(k, zero())})
    # a Mac no longer shown still earned what it earned
    extra = pay.setdefault(("unplaced",), zero())
    for k in [k for k in pay if k[0] == "mac"]:
        for s, c in pay.pop(k).items():
            extra[s]["micro"] += c["micro"]
            extra[s]["jobs"] += c["jobs"]
    if len(macs) < 2:
        return None
    return {"at": state["at"], "macs": macs, "sandbox": pay.get(("sandbox",), zero()), "reward": pay.get(("reward",), zero()), "unplaced": extra}


def names_by_id():
    return {i: n for n, ms in named(load()["macs"]) for m in ms for i in m["ids"]}


def refresh(stats, now, path=None):
    """The collector's step: read the account's IDs, place them, save. Returns the new state."""
    con = jobs_db.connect()
    try:
        ids = [r[0] for r in con.execute("SELECT DISTINCT provider_id FROM jobs WHERE t >= ? AND provider_id != ''", (now - 35 * 86400,))]
    finally:
        con.close()
    s = update(load(path), ids, stats, now, own_id())
    write_json_atomic(path or state_path(), s)
    return s


def current(now, con=None):
    s = load()
    if len(s["macs"]) < 2:
        return None
    own = con is None
    con = con or jobs_db.connect()
    try:
        return view(con, now, s)
    finally:
        if own:
            con.close()


def main():
    s = load()
    if not s["macs"]:
        print("No Macs found yet. They appear after their next paid model job.")
    for n, ms in named(s["macs"]):
        for m in ms:
            print("%-6s %-22s %-17s %-10s ID %s  %s jobs ever  %s%s" % (
                m["key"], n, hardware(m), m.get("status") or "not listed", m["ids"][-1][:8] if m["ids"] else "?", m.get("served") if m.get("served") is not None else "?",
                m.get("model") or "", "  (this Mac)" if m.get("local") else ""))
    if len(s["macs"]) > 1:
        print("\nWhich is which? Run this on each Mac and match the first 8 characters with the ID above:\n"
              "  jq -r .trust.authorization.session_id ~/.darkbloom/daemon-state.json")
        print('Then name them in settings.json: "macs": %s' % json.dumps({m["key"]: "Name" for m in s["macs"] if not m.get("local")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
