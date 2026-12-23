#!/usr/bin/env python3
"""jsondiff.py OLD NEW [--ignore key ...]: compare two JSON files the way the dashboard reads
them. 5 and 5.0 count as equal, and floats equal to ~1e-9 (relative). Prints each difference
with its path; exits 1 if there are any. Used to check each jq-to-Python port (2026-11-12)."""
import json
import math
import sys


def diff(a, b, path, out, ignore):
    if isinstance(a, bool) or isinstance(b, bool):
        if a is not b:
            out.append((path, a, b))
    elif isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if not math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12):
            out.append((path, a, b))
    elif isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k in ignore:
                continue
            if k not in a or k not in b:
                out.append((path + "." + k, a.get(k, "<missing>"), b.get(k, "<missing>")))
            else:
                diff(a[k], b[k], path + "." + k, out, ignore)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append((path + "[len]", len(a), len(b)))
        for i, (x, y) in enumerate(zip(a, b)):
            diff(x, y, "%s[%d]" % (path, i), out, ignore)
    elif a != b:
        out.append((path, a, b))


def main(argv):
    ignore = set()
    files = []
    i = 0
    while i < len(argv):
        if argv[i] == "--ignore":
            ignore.add(argv[i + 1]); i += 2
        else:
            files.append(argv[i]); i += 1
    a, b = (json.load(open(f)) for f in files)
    out = []
    diff(a, b, "", out, ignore)
    for p, x, y in out[:40]:
        print("  %s: %s  ->  %s" % (p or ".", json.dumps(x)[:120], json.dumps(y)[:120]))
    if len(out) > 40:
        print("  ... %d more" % (len(out) - 40))
    return 1 if out else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
