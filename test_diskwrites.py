#!/usr/bin/env python3
"""Tests for diskwrites.py. Run: python3 -m unittest test_diskwrites (no system commands run)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402,F401
import diskwrites as D  # noqa: E402

GB = 10 ** 9
MiB = 1048576


class Matching(unittest.TestCase):
    def test_counters_matched_to_disks_by_total(self):
        drivers = [(3617 * GB, 1134 * GB), (int(0.4 * GB), 430 * GB)]      # (read, written)
        mb = {"disk0": (3617 + 1134) * GB / MiB, "disk6": 430.4 * GB / MiB}
        self.assertEqual(D.match(drivers, mb), {"disk0": 1134 * GB, "disk6": 430 * GB})

    def test_no_match_when_totals_disagree(self):
        self.assertEqual(D.match([(GB, GB)], {"disk0": 50 * GB / MiB}), {})
        self.assertEqual(D.match([], {"disk0": 1.0}), {})


def row(t, internal, ext, db, db_pid=1, sb=0, boot=100):
    return {"t": t, "boot": boot, "internal": internal * GB, "external": {"disk6": ext * GB},
            "procs": {"darkbloom": {"pid": db_pid, "written": db * GB}, "darkbloom-sandbox": {"pid": 9, "written": sb * GB}}}


class SandboxSSD(unittest.TestCase):
    def test_sandbox_ssd_counted_apart_by_model_name(self):
        names = {"disk6": "500SSD1", "disk4": "Samsung SSD 9100 PRO 2TB"}
        a = {"t": 0, "boot": 1, "internal": 0, "external": {"disk6": 10 * GB, "disk4": 5 * GB}, "names": names, "procs": {}}
        b = {"t": 300, "boot": 1, "internal": 0, "external": {"disk6": 12 * GB, "disk4": 8 * GB}, "names": names, "procs": {}}
        s = list(D._steps([a, b]))[0]
        self.assertEqual((s["external"] / GB, s["sandbox_ssd"] / GB), (2, 3))

    def test_renumbered_disk_is_skipped(self):
        a = {"t": 0, "boot": 1, "external": {"disk4": 5 * GB}, "names": {"disk4": "500SSD1"}, "procs": {}}
        b = {"t": 300, "boot": 1, "external": {"disk4": 9 * GB}, "names": {"disk4": "Samsung SSD 9100 PRO 2TB"}, "procs": {}}
        s = list(D._steps([a, b]))[0]
        self.assertEqual((s["external"], s["sandbox_ssd"]), (0, 0))

    def test_old_rows_without_names_count_as_cache(self):
        s = list(D._steps([row(0, 1, 5, 0), row(300, 1, 7, 0)]))[0]
        self.assertEqual((s["external"] / GB, s["sandbox_ssd"]), (2, 0))


class Rates(unittest.TestCase):
    def test_steps_and_resets(self):
        rows = [row(0, 10, 5, 2), row(300, 12, 6, 3), row(600, 1, 1, 1, boot=200), row(900, 2, 2, 2, boot=200),
                row(1200, 3, 3, 0.5, db_pid=2, boot=200)]
        steps = list(D._steps(rows))
        self.assertEqual([s.get("internal", 0) / GB for s in steps], [2, 1, 1])       # the restart step is skipped
        self.assertEqual([s.get("darkbloom", 0) / GB for s in steps], [1, 1, 0])      # new Darkbloom process: skipped
        self.assertEqual(steps[0]["external"] / GB, 1)

    def test_summary(self):
        now = 1794520000
        rows = [row(now - 6 * 3600 + i * 300, 10 + i, 5 + i * 0.5, 2 + i * 0.4) for i in range(6 * 12 + 1)]
        sm = D.summary(rows, now)
        self.assertEqual(sm["last24"]["internal"], 72.0)
        self.assertEqual(sm["last24"]["external"], 36.0)
        self.assertEqual(sm["hours"], 6.0)
        self.assertEqual(sm["per_day"]["internal"], 288.0)                         # 72 GB in 6 h
        self.assertEqual(sm["per_day"]["darkbloom"], round(28.8 * 4, 1))
        self.assertTrue(sm["days"])
        self.assertEqual(D.summary([], now)["per_day"]["internal"], None)          # under an hour: no rate yet


if __name__ == "__main__":
    unittest.main()
