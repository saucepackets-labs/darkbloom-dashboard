"""dashlib.py: small helpers shared by the dashboard's Python scripts (2026-11-12).

The scripts were ported from jq, and the dashboard expects exactly the numbers jq produced,
so a few jq behaviours are copied here on purpose:
  - jq's `round` rounds halves away from zero (Python's round() rounds halves to even);
  - jq's `a // b` falls back on null *and* false (not on 0 or "");
  - in jq only null and false are falsy (0, "" and [] are true);
  - jq's max_by keeps the last of equal items, min_by the first.
Standard library only (Python 3.9 on the Studio).
"""
import calendar
import json
import math
import os
import re
import sqlite3
import time
import urllib.parse

HOME = os.path.expanduser("~")
DIR = os.environ.get("DASH_DIR", os.path.join(HOME, "darkbloom-dash"))


# ---------- jq semantics ----------
def truthy(x):
    return x is not None and x is not False


def alt(*xs):
    """jq's `a // b // c`: the first value that isn't null or false (else the last one)."""
    for x in xs[:-1]:
        if truthy(x):
            return x
    return xs[-1]


def jround(x):
    """jq's round: halves away from zero. Returns an int like jq prints."""
    if x is None:
        return None
    return int(math.copysign(math.floor(abs(x) + 0.5), x))


def rn(x, digits):
    """jq's `. * 10^d | round / 10^d`."""
    if x is None:
        return None
    f = 10 ** digits
    return jround(x * f) / f


def r2(x): return rn(x, 2)
def r3(x): return rn(x, 3)
def r4(x): return rn(x, 4)
def r1(x): return rn(x, 1)


def g(obj, *path, default=None):
    """jq's `.a.b[0]`: null when anything along the way is missing or null."""
    for k in path:
        if obj is None:
            return default
        if isinstance(k, int):
            if not isinstance(obj, list) or not (-len(obj) <= k < len(obj)):
                return default
            obj = obj[k]
        else:
            obj = obj.get(k) if isinstance(obj, dict) else None
    return default if obj is None else obj


def max_by(items, key):
    """jq's max_by: the last item with the largest key, or None for an empty list."""
    best = None
    for it in items:
        if best is None or key(it) >= key(best):
            best = it
    return best


def min_by(items, key):
    """jq's min_by: the first item with the smallest key."""
    best = None
    for it in items:
        if best is None or key(it) < key(best):
            best = it
    return best


def group_by(items, key):
    """jq's group_by: groups in key order (stable within each group)."""
    out = {}
    for it in items:
        out.setdefault(key(it), []).append(it)
    return [out[k] for k in sorted(out, key=_sort_key)]


def _sort_key(k):
    # jq orders null < false < true < numbers < strings; enough for the keys used here
    if k is None:
        return (0, 0)
    if isinstance(k, bool):
        return (1, int(k))
    if isinstance(k, (int, float)):
        return (2, k)
    return (3, k)


def jkey(k):
    """A key the way jq's from_entries / tostring writes it."""
    if isinstance(k, str):
        return k
    if isinstance(k, float) and k.is_integer():
        return str(int(k))
    return json.dumps(k)


def jsum(xs):
    """jq's `add` over numbers: null for an empty list."""
    xs = list(xs)
    return sum(xs) if xs else None


# ---------- time ----------
def local(fmt, t):
    return time.strftime(fmt, time.localtime(t))


def day(t):
    return local("%Y-%m-%d", t)


_ISO = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(?:\.\d+)?(?:Z|[+-]00:?00)?$")


def epoch_iso(s):
    """jq's `sub("\\.[0-9]+Z$"; "Z") | fromdate` (and fromdateiso8601): UTC ISO time to epoch
    seconds, fractions of a second dropped. Also takes +00:00 or no zone (both UTC), which
    Darkbloom's feeds sometimes send; anything else raises ValueError."""
    m = _ISO.match(s) if isinstance(s, str) else None
    if not m:
        raise ValueError("not an ISO UTC time: %r" % (s,))
    return calendar.timegm(time.strptime(m.group(1) + "T" + m.group(2), "%Y-%m-%dT%H:%M:%S"))


def mins(s):
    """advisor's mins(): "12 min", "3 h 5 min", "4 days"."""
    m = math.floor(s / 60)
    if m < 60:
        return "%d min" % m
    if m < 2880:
        return "%d h %d min" % (m // 60, m % 60)
    return "%d days" % (m // 1440)


# ---------- files ----------
def load_usage_history(path):
    """Darkbloom's local job history, oldest first. Up to 0.10.x it was the JSON list at `path`
    (~/.darkbloom/usage-history.json); 0.11.0 (2026-12-21) moved it to usage-history.sqlite3
    beside it, one JSON record per row with the same fields. Reads whichever was written last, so
    a rollback works too. Opened read-only: the file is Darkbloom's. Raises if neither can be
    read; None for an empty JSON file."""
    db = os.path.splitext(path)[0] + ".sqlite3"

    def written(*files):
        return max([os.path.getmtime(f) for f in files if os.path.exists(f)], default=0)
    if os.path.exists(db) and written(db, db + "-wal") >= written(path):
        con = sqlite3.connect("file:%s?mode=ro" % urllib.parse.quote(db), uri=True, timeout=5)
        try:
            return [json.loads(r[0]) for r in con.execute("SELECT record FROM usage ORDER BY sequence")]
        finally:
            con.close()
    with open(path) as f:
        txt = f.read()
    return json.loads(txt) if txt.strip() else None


def read_usage_history(path, default=None):
    """load_usage_history, with `default` when it can't be read."""
    try:
        return load_usage_history(path)
    except (OSError, ValueError, TypeError, sqlite3.Error):
        return default


def read_json(path, default=None):
    try:
        with open(path) as f:
            txt = f.read()
        return json.loads(txt) if txt.strip() else default
    except (OSError, ValueError):
        return default


# The models downloaded on the Studio: collect.py saves `darkbloom models list --all --json` to
# models.json every run, and Control, the gate, our pick and the picker labels read it, so a model
# downloaded or removed shows up within 5 minutes (2026-12-09). None until the first save.
FALLBACK_MODELS = []
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")


def _ids(x):
    if not isinstance(x, list) or not x or not all(isinstance(m, str) and _MODEL_ID.fullmatch(m) for m in x):
        return []
    return x


def parse_models_list(txt):
    """Model ids from `darkbloom models list --all --json`, sorted; [] if it isn't that."""
    try:
        d = json.loads(txt)
    except (ValueError, TypeError):
        return []
    ms = d.get("models") if isinstance(d, dict) else None
    return sorted(_ids([m.get("id") if isinstance(m, dict) else None for m in ms] if isinstance(ms, list) else []))


def downloaded_models(dir=None):
    """The downloaded models from models.json, or FALLBACK_MODELS if it's missing or garbled."""
    d = read_json(os.path.join(dir or DIR, "models.json"), None)
    return list(_ids(d.get("models") if isinstance(d, dict) else None) or FALLBACK_MODELS)


def read_jsonl(path):
    """Every line of a JSON-lines file that is a JSON object. Lines that aren't (a half-written
    line, a stray null or number) are skipped: one used to stop the collector for days."""
    out = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        v = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(v, dict):
                        out.append(v)
    except OSError:
        pass
    return out


def write_json_atomic(path, obj, pretty=False):
    tmp = path + ".new"
    with open(tmp, "w") as f:
        if pretty:
            json.dump(obj, f, indent=2, ensure_ascii=False)
        else:
            json.dump(obj, f, separators=(",", ":"), ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


# ---------- model names ----------
# The advisor's short table (kept as it was in advisor.sh).
SHORT_ADVISOR = {"gemma-4-26b-qat-4bit": "Gemma 4 26B", "nvidia-nemotron-3.5-super": "Nemotron 3.5 Super",
                 "EigenLabs/Qwen3.8-27B-4bit-mtp": "Qwen 3.8 27B", "Qwen3.5-9B": "Qwen 3.5 9B", "gpt-oss-20b": "GPT-OSS 20B",
                 "qwen3.6-35b-a3b-vl-mtp-mxfp8": "Qwen 3.6 35B", "qwen4-35b-a3b": "Qwen 4 35B",
                 "thinkingmachines/Inkling-2-Mini": "Inkling 2 Mini"}
# The pages' table (pages.sh), a superset.
SHORT_PAGES = dict(SHORT_ADVISOR, **{
    "nvidia-nemotron-3.5-lightning": "Nemotron 3.5 Lightning", "ternary-bonsai-2-27b": "Bonsai 2 27B",
    "qwen3.5-35b-a3b": "Qwen 3.5 35B", "base_reward": "Base reward", "gemma-4-26b": "Gemma 4 26B",
    "gemma-4-26b-8bit": "Gemma 4 26B (8-bit)", "mimo-v2.6-flash-mopd": "MiMo V2.6 Flash", "glm-5.3-flash": "GLM 5.3 Flash",
    "EigenLabs/Ternary-Bonsai-2-9B-MLX-2bit": "Bonsai 2 9B", "sandbox:macos-arm64-12cpu-32gb": "Sandbox · macOS",
    "sandbox:linux-arm64-4cpu-16gb": "Sandbox · Linux"})
AGENT_RE = re.compile(r"^sandbox:mac-c[0-9]+-m[0-9]+$")


def combo(m):
    """BloomGauge names a served pair '@combo:["EigenLabs/Qwen3.8-27B-4bit-mtp","gemma-4-26b-qat-4bit"]'
    (2026-11-17); the models in it as a list, or None when m isn't a pair."""
    if not isinstance(m, str) or not m.startswith("@combo:"):
        return None
    try:
        v = json.loads(m[len("@combo:"):])
    except ValueError:
        return None
    return [x for x in v if isinstance(x, str)] if isinstance(v, list) else None


def short_advisor(m):
    if m is None:
        return None
    if combo(m) is not None:
        return " + ".join(short_advisor(x) for x in combo(m))
    return SHORT_ADVISOR.get(m) or re.sub(r"^.*/", "", m)


# Darkbloom's catalog names (`darkbloom models catalog --json`, display_name, 2026-12-09). BloomGauge
# writes them into its reasons ("Holding your pick Qwen: Qwen4 35B A3B"), which put a second name for
# a model next to ours; plain() swaps them for ours.
CATALOG_NAMES = {
    "Qwen: Qwen4 35B A3B": "qwen4-35b-a3b", "Thinking Machines: Inkling 2 Mini": "thinkingmachines/Inkling-2-Mini",
    "NVIDIA: Nemotron 3.5 Super": "nvidia-nemotron-3.5-super", "Z.ai: GLM-5.3-Flash": "glm-5.3-flash",
    "Xiaomi: MiMo-V2.6-Flash": "mimo-v2.6-flash-mopd", "Gemma 4 26B 8-bit (rollback)": "gemma-4-26b-8bit",
    "Qwen 3.6 35B A3B": "qwen3.6-35b-a3b-vl-mtp-mxfp8", "Qwen3.5 35B A3B": "qwen3.5-35b-a3b",
    "PrismML Bonsai 2 27B": "ternary-bonsai-2-27b", "Ternary Bonsai 2 9B": "EigenLabs/Ternary-Bonsai-2-9B-MLX-2bit",
    "GPT-OSS 20B": "gpt-oss-20b",
}


def plain(text):
    """Text from BloomGauge with Darkbloom's catalog model names replaced by the dashboard's."""
    if not isinstance(text, str):
        return text
    for name in sorted(CATALOG_NAMES, key=len, reverse=True):
        if name in text:
            text = text.replace(name, short(CATALOG_NAMES[name]))
    return text


def short(m):
    if m is None:
        return None
    if combo(m) is not None:
        return " + ".join(short(x) for x in combo(m))
    if m in SHORT_PAGES:
        return SHORT_PAGES[m]
    if AGENT_RE.match(m):
        return "Sandbox · agent session (%s vCPU)" % re.search(r"c([0-9]+)", m).group(1)
    return re.sub(r"^.*/", "", m)


def src(m):
    if m.startswith("sandbox"):
        return "sandbox"
    if m == "base_reward":
        return "reward"
    return "inference"
