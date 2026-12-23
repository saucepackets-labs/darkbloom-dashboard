#!/usr/bin/env python3
"""diskwrites.py: how much the Studio writes to its SSDs, and how much of it is Darkbloom.
Run by collect.py every 5 minutes (2026-11-12; idea from BloomGauge's disk_writes.py).

Why: SSDs wear out with writes, and a Mac's internal SSD can't be replaced. Darkbloom's prompt cache
can write hundreds of GB a day. This keeps the numbers so the dashboard can show GB per day for each
drive and for Darkbloom and the Sandbox add-on.

Read-only, no admin rights:
- each drive's lifetime "Bytes (Write)" counter since boot, from the I/O Registry
  (`ioreg -a -r -c IOBlockStorageDriver`). Which counter is which disk: their read+write totals
  match `iostat -d -I` per disk; `diskutil list internal|external physical` says which disks
  are internal and external;
- each process's lifetime bytes written (proc_pid_rusage, like BloomGauge), for the processes
  named darkbloom and darkbloom-sandbox.

Writes $DIR/disk-writes.jsonl, one reading per run: {t, boot, internal, external, names, procs}; kept
8 days. summary() turns it into GB written per day (a restart resets the counters; that step
is skipped).
"""
import ctypes
import json
import os
import plistlib
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import settings  # noqa: E402
from dashlib import DIR, read_jsonl  # noqa: E402

LOG = os.path.join(DIR, "disk-writes.jsonl")
KEEP = 8 * 86400
PROCS = ("darkbloom", "darkbloom-sandbox")


def sandbox_media():
    """The Sandbox's own external SSD, by the model name in settings.py's drives, because diskN numbers
    change after a replug or restart. Its writes go under "sandbox_ssd"; every other external disk
    stays "external"."""
    m = (settings.drive("sandbox_ssd") or {}).get("model")
    return m if isinstance(m, str) and m else None


def _run(args):
    try:
        return subprocess.run(args, capture_output=True, timeout=20).stdout
    except Exception:
        return b""


def driver_stats():
    """[(bytes read, bytes written)] for every block storage driver that has written anything."""
    try:
        d = plistlib.loads(_run(["/usr/sbin/ioreg", "-a", "-r", "-c", "IOBlockStorageDriver"]))
    except Exception:
        return []
    out = []
    for drv in d if isinstance(d, list) else []:
        st = drv.get("Statistics") or {}
        if st.get("Bytes (Write)"):
            out.append((int(st.get("Bytes (Read)", 0)), int(st["Bytes (Write)"])))
    return out


def whole_disks(kind):
    try:
        return plistlib.loads(_run(["/usr/sbin/diskutil", "list", "-plist", kind, "physical"])).get("WholeDisks", [])
    except Exception:
        return []


def media_names(disks):
    """{disk: model name} from `diskutil info -plist`, e.g. {"disk4": "Samsung SSD 9100 PRO 2TB"}."""
    out = {}
    for d in disks:
        try:
            out[d] = plistlib.loads(_run(["/usr/sbin/diskutil", "info", "-plist", d])).get("MediaName", "")
        except Exception:
            pass
    return out


def iostat_mb(disks):
    """Total MiB transferred per disk since boot, from `iostat -d -I`."""
    if not disks:
        return {}
    lines = _run(["/usr/sbin/iostat", "-d", "-I"] + list(disks)).decode(errors="replace").splitlines()
    if len(lines) < 3:
        return {}
    names = lines[0].split()
    vals = lines[-1].split()
    out = {}
    for i, n in enumerate(names):
        try:
            out[n] = float(vals[i * 3 + 2])
        except (IndexError, ValueError):
            pass
    return out


def match(drivers, mb):
    """Which driver counter belongs to which disk: the one whose read+write total is closest to
    the disk's iostat total (within 2%). Returns {disk: bytes written}."""
    out, used = {}, set()
    for disk, m in sorted(mb.items(), key=lambda kv: -kv[1]):
        total = m * 1048576
        best = min((i for i in range(len(drivers)) if i not in used), key=lambda i: abs(sum(drivers[i]) - total), default=None)
        if best is not None and total > 0 and abs(sum(drivers[best]) - total) <= 0.02 * total:
            out[disk] = drivers[best][1]
            used.add(best)
    return out


class _RU(ctypes.Structure):
    _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [(n, ctypes.c_uint64) for n in (
        "user", "system", "pkg_idle", "int_wkups", "pageins", "wired", "resident", "phys", "proc_start", "proc_exit",
        "child_user", "child_system", "child_pkg_idle", "child_wkups", "child_pageins", "child_elapsed",
        "diskio_read", "diskio_written")]


def process_writes():
    """{name: {"pid": pid, "written": bytes}} for the Darkbloom processes (rusage_info_v2)."""
    try:
        lib = ctypes.CDLL("/usr/lib/libproc.dylib")
        lib.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
    except OSError:
        return {}
    out = {}
    for line in _run(["/bin/ps", "-axo", "pid=,comm="]).decode(errors="replace").splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        name = parts[1].rsplit("/", 1)[-1]
        if name in PROCS:
            ru = _RU()
            if lib.proc_pid_rusage(int(parts[0]), 2, ctypes.byref(ru)) == 0:
                prev = out.get(name)
                if not prev or ru.diskio_written > prev["written"]:
                    out[name] = {"pid": int(parts[0]), "written": int(ru.diskio_written)}
    return out


def boot_time():
    m = re.search(rb"sec = (\d+)", _run(["/usr/sbin/sysctl", "-n", "kern.boottime"]))
    return int(m.group(1)) if m else None


def reading(now=None):
    drivers = driver_stats()
    internal, external = whole_disks("internal"), whole_disks("external")
    per = match(drivers, iostat_mb(internal + external))
    return {"t": int(now or time.time()), "boot": boot_time(),
            "internal": sum(per.get(d, 0) for d in internal) if any(d in per for d in internal) else None,
            "external": {d: per[d] for d in external if d in per},
            "names": media_names(external),
            "procs": process_writes()}


def record(now=None):
    r = reading(now)
    rows = [x for x in read_jsonl(LOG) if x.get("t", 0) >= r["t"] - KEEP] + [r]
    with open(LOG + ".new", "w") as f:
        f.write("".join(json.dumps(x, separators=(",", ":")) + "\n" for x in rows))
    os.replace(LOG + ".new", LOG)
    return r


def _steps(rows):
    """Bytes written between consecutive readings, per counter. A restart (boot changed) or a new
    process (pid changed) resets a counter, so that step counts nothing."""
    media = sandbox_media()
    for a, b in zip(rows, rows[1:]):
        if a.get("boot") != b.get("boot"):
            continue
        d = {"t": b["t"]}
        if a.get("internal") is not None and b.get("internal") is not None and b["internal"] >= a["internal"]:
            d["internal"] = b["internal"] - a["internal"]
        ext = sb = 0
        na, nb = a.get("names") or {}, b.get("names") or {}
        for disk, v in (b.get("external") or {}).items():
            pv = (a.get("external") or {}).get(disk)
            if pv is None or v < pv or (disk in na and na[disk] != nb.get(disk)):
                continue                       # new disk, reset counter, or the number now names another drive
            if media and nb.get(disk, "").startswith(media):
                sb += v - pv
            else:
                ext += v - pv
        d["external"] = ext
        d["sandbox_ssd"] = sb
        for name in PROCS:
            pa, pb = (a.get("procs") or {}).get(name), (b.get("procs") or {}).get(name)
            if pa and pb and pa["pid"] == pb["pid"] and pb["written"] >= pa["written"]:
                d[name] = pb["written"] - pa["written"]
        yield d


def summary(rows, now):
    """GB written in the last 24 h (with the hours actually covered) and per local day."""
    steps = list(_steps(sorted(rows, key=lambda x: x.get("t", 0))))
    keys = ("internal", "external", "sandbox_ssd") + PROCS
    last = [s for s in steps if s["t"] >= now - 86400]
    gb = lambda xs, k: round(sum(s.get(k, 0) for s in xs) / 1e9, 1)
    covered = round(min(24, (now - min((s["t"] for s in last), default=now)) / 3600 + (5 / 60 if last else 0)), 1)
    days = {}
    for s in steps:
        days.setdefault(time.strftime("%Y-%m-%d", time.localtime(s["t"])), []).append(s)
    return {"last24": {k: gb(last, k) for k in keys}, "hours": covered,
            "per_day": {k: (round(gb(last, k) * 24 / covered, 1) if covered >= 1 else None) for k in keys},
            "days": [dict({"day": d}, **{k: gb(v, k) for k in keys}) for d, v in sorted(days.items())][-7:],
            "latest": rows[-1] if rows else None}


if __name__ == "__main__":
    print(json.dumps(record(), indent=2))
