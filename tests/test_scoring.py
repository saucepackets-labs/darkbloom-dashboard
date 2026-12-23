#!/usr/bin/env python3
"""Tests for scoring.py. Run: python3 -m unittest test_scoring"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402,F401
import scoring  # noqa: E402

G, Q = "gemma-4-26b-qat-4bit", "EigenLabs/Qwen3.8-27B-4bit-mtp"


class Load(unittest.TestCase):
    def setUp(self):
        self.old_tz = os.environ.get("TZ")
        os.environ["TZ"] = "America/Chicago"
        time.tzset()

    def tearDown(self):
        if self.old_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = self.old_tz
        time.tzset()

    def test_now_vs_usual(self):
        now = int(time.mktime((2026, 11, 17, 15, 30, 0, 0, 0, -1)))
        rows = []
        # a week of samples: Gemma 10% busy at every hour, Qwen 20%; a tiny model under 5 Macs
        for t in range(now - 7 * 86400, now - 600, 300):
            rows.append({"t": t, "m": {G: [10, 100, 0.1], Q: [20, 100, 0.1], "tiny": [1, 2, 0]}})
        rows.append({"t": now, "m": {G: [30, 100, 0.1], Q: [10, 100, 0.1], "tiny": [1, 2, 0]}})
        v = scoring.load_view(rows, now, mine=(Q,))
        self.assertEqual([m["model"] for m in v["models"]], [Q, G])      # mine first, tiny left out
        g = v["models"][1]
        self.assertEqual((g["now"], g["usual"], g["ratio"], g["level"]), (0.3, 0.1, 3.0, "Very busy"))
        q = v["models"][0]
        self.assertEqual((q["ratio"], q["level"]), (0.5, "Quiet"))
        self.assertEqual(len(g["day"]), 24)
        self.assertEqual(g["day"][0]["usual"], 0.1)
        self.assertEqual((g["avg_24h"], q["avg_7d"], g["pay"], g["pay_7d"]), (0.1007, 0.2, 0.1, 0.1))
        self.assertEqual(scoring.load_view([], now)["models"], [])

    def test_tiny_share_is_mostly_idle(self):
        now = int(time.mktime((2026, 11, 18, 15, 0, 0, 0, 0, -1)))
        rows = [{"t": t, "m": {G: [9, 1000, 0.07]}} for t in range(now - 7 * 86400, now - 600, 300)]
        rows.append({"t": now, "m": {G: [25, 1000, 0.22]}})          # 2.5% busy, usual 0.9%
        g = scoring.load_view(rows, now)["models"][0]
        self.assertEqual((g["ratio"], g["level"]), (2.5, "Mostly idle"))         # usual floored at 1%

    def test_new_model_counts_its_hours(self):
        # Qwen 4 joined the network on 2026-12-09: a few hours of samples among a week of Gemma
        now = int(time.mktime((2026, 12, 9, 4, 0, 0, 0, 0, -1)))
        rows = [{"t": t, "m": {G: [10, 100, 0.1]}} for t in range(now - 7 * 86400, now - 10 * 3600, 300)]
        rows += [{"t": t, "m": {G: [10, 100, 0.1], "qwen4-35b-a3b": [49, 55, 0.06]}} for t in range(now - 10 * 3600, now + 1, 300)]
        v = {m["model"]: m for m in scoring.load_view(rows, now)["models"]}
        self.assertEqual(v["qwen4-35b-a3b"]["hours_seen"], 11)
        self.assertGreaterEqual(v[G]["hours_seen"], 168)
        self.assertIsNone(v["qwen4-35b-a3b"]["usual"])

    def test_one_day_is_not_a_usual(self):
        # Qwen 4's 8 PM "usual" was its rollout evening (0 busy on ~20 Macs), so 29% read "Very busy"
        # at 29x usual (2026-12-09). An hour's usual needs samples from 2 or more days.
        now = int(time.mktime((2026, 12, 9, 20, 45, 0, 0, 0, -1)))
        rows = [{"t": t, "m": {Q: [0, 20, 0.0]}} for t in range(now - 86400 - 2700, now - 86400 + 900, 300)]
        rows += [{"t": t, "m": {Q: [25, 87, 0.21]}} for t in range(now - 3 * 3600, now + 1, 300)]
        q = scoring.load_view(rows, now, mine=(Q,))["models"][0]
        self.assertEqual((q["usual"], q["ratio"], q["level"]), (None, None, None))
        self.assertTrue(all(d["usual"] is None for d in q["day"]))

    def test_busy_share_of_warm_macs(self):
        # 2026-12-09: "Busy now" divided by Macs offering a model (Qwen 4: 25 of 89) while
        # Darkbloom's 24 h figure divides by warm Macs. Rows carrying Darkbloom's live
        # [running, warm] (values 4 and 5) use them; older rows, and the 4-value rows of that
        # evening (a Mac's single current model, which undercounted warm Macs), are left out.
        now = int(time.mktime((2026, 12, 9, 21, 0, 0, 0, 0, -1)))
        rows = [{"t": t, "m": {Q: [10, 100, 0.1]}} for t in range(now - 3 * 86400, now - 2 * 86400 - 7200, 300)]
        rows += [{"t": t, "m": {Q: [10, 100, 0.1, 20]}} for t in range(now - 2 * 86400 - 7200, now - 2 * 86400 - 3600, 300)]
        rows += [{"t": t, "m": {Q: [12, 120, 0.1, 20, 80]}} for t in range(now - 2 * 86400 - 3600, now + 1, 300)]
        q = scoring.load_view(rows, now, mine=(Q,))["models"][0]
        self.assertEqual((q["now"], q["busy"], q["loaded"], q["usual"], q["level"]), (0.25, 20, 80, 0.25, "Normal"))
        self.assertEqual(q["avg_7d"], 0.25)
        self.assertEqual(q["macs"], 120)

    def test_old_rows_only_keep_offering_share(self):
        now = int(time.mktime((2026, 12, 9, 21, 0, 0, 0, 0, -1)))
        q = scoring.load_view([{"t": now, "m": {Q: [10, 100, 0.1]}}], now, mine=(Q,))["models"][0]
        self.assertEqual((q["now"], q["loaded"]), (0.1, None))

    def test_levels(self):
        self.assertEqual([scoring.level(x) for x in (None, 0.5, 1.0, 2.0, 4.0)], [None, "Quiet", "Normal", "Busy", "Very busy"])
        self.assertEqual(scoring.level(4.0, 0.02), "Mostly idle")


class Picks(unittest.TestCase):
    def test_scores_only_side_by_side_hours(self):
        h1, h2, h3, h4 = 36000, 39600, 43200, 46800
        st = []
        for t in range(h1, h1 + 3600, 300):        # both loaded: scored
            st.append({"t": t, "warm": [G, Q], "sandbox": 0})
        for t in range(h2, h2 + 3600, 300):        # one model only: left out
            st.append({"t": t, "warm": [G], "sandbox": 0})
        for t in range(h3, h3 + 3600, 300):        # both loaded but Sandbox half the hour: left out
            st.append({"t": t, "warm": [G, Q], "sandbox": 1 if t < h3 + 1800 else 0})
        for t in range(h4, h4 + 3600, 300):        # both loaded: scored, our pick right
            st.append({"t": t, "warm": [G, Q], "sandbox": 0})
        sh = [{"t": t, "pick": Q} for t in range(h1, h4 + 3600, 300)]
        pay = {(h1, G): 0.10, (h1, Q): 0.02, (h4, G): 0.01, (h4, Q): 0.05}
        v = scoring.pick_view(st, sh, pay, now=h4 + 7200, candidates={G, Q})
        self.assertEqual((v["scored"], v["right"], v["right_pct"]), (2, 1, 50))
        self.assertEqual(v["hours"][0]["t"], h4)                          # newest first
        self.assertEqual(v["hours"][1]["best"], G)
        self.assertEqual(v["hours"][1]["cost"], 0.08)
        self.assertEqual(v["cost_per_hour"], 0.04)
        # the running hour isn't scored
        self.assertEqual(scoring.pick_view(st, sh, pay, now=h4 + 600, candidates={G, Q})["scored"], 1)
        self.assertIsNone(scoring.pick_view([], [], {}, now=h4)["right_pct"])


if __name__ == "__main__":
    unittest.main()
