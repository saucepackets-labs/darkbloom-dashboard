#!/usr/bin/env python3
"""Tests for pages.py. Run: python3 -m unittest test_pages

The snapshot test feeds pages.py a real (trimmed) set of inputs saved in fixtures/pages/in
and compares each page with what the old jq program in pages.sh produced for the same
inputs at the same moment (fixtures/pages/expected, made 2026-11-12 on the Studio)."""
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import testenv  # noqa: E402,F401
FIX = os.path.join(HERE, "fixtures", "pages")


def load(path):
    with open(path) as f:
        return json.load(f)


def same(a, b, path=""):
    """First difference between two JSON values (5 == 5.0, floats to ~1e-9), or None."""
    import math
    if isinstance(a, bool) or isinstance(b, bool):
        return None if a is b else path
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return None if math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12) else path
    if isinstance(a, dict) and isinstance(b, dict):
        if set(a) != set(b):
            return path + " keys %s" % sorted(set(a) ^ set(b))
        for k in a:
            d = same(a[k], b[k], path + "." + k)
            if d:
                return d
        return None
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return path + " length %d vs %d" % (len(a), len(b))
        for i, (x, y) in enumerate(zip(a, b)):
            d = same(x, y, "%s[%d]" % (path, i))
            if d:
                return d
        return None
    return None if a == b else path


class Snapshot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        meta = load(os.path.join(FIX, "meta.json"))
        cls.old_tz = os.environ.get("TZ")
        os.environ["TZ"] = meta["tz"]          # days and hours are the Studio's local time
        time.tzset()
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ["DASH_DIR"] = os.path.join(FIX, "in")
        os.environ["DASH_WEB"] = cls.tmp.name
        for m in ("dashlib", "pages"):
            sys.modules.pop(m, None)
        import pages
        cls.pages = pages
        web_unpaid = os.path.join(FIX, "in", "web", "unpaid.json")
        os.makedirs(cls.tmp.name, exist_ok=True)
        with open(web_unpaid) as s, open(os.path.join(cls.tmp.name, "unpaid.json"), "w") as d:
            d.write(s.read())
        os.environ["PAGES_NOW"] = str(meta["now"])
        os.environ["PAGES_NO_FETCH"] = "1"     # build only: never download into the fixture
        pages.main()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()
        for k in ("DASH_DIR", "DASH_WEB", "PAGES_NOW", "PAGES_NO_FETCH"):
            os.environ.pop(k, None)
        if cls.old_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = cls.old_tz
        time.tzset()
        sys.modules.pop("pages", None)
        sys.modules.pop("dashlib", None)

    def test_sandbox_pay_by_type_and_hour_add_up(self):               # 2026-12-23
        s = load(os.path.join(self.tmp.name, "data", "sandbox.json"))
        total = sum(t["usd"] for t in s["by_type"])
        self.assertAlmostEqual(sum(h["macos"] + h["linux"] for h in s["by_hour"]) * s["by_days"], total, delta=0.02)
        self.assertEqual(len(s["by_hour"]), 24)

    def test_every_page_matches_the_jq_output(self):
        for p in self.pages.PAGES:
            with self.subTest(page=p):
                got = load(os.path.join(self.tmp.name, "data", p + ".json"))
                want = load(os.path.join(FIX, "expected", p + ".json"))
                self.assertIsNone(same(want, got), "first difference in %s.json" % p)


class Pieces(unittest.TestCase):
    def setUp(self):
        import pages
        self.pages = pages

    # Yield per model (2026-12-09): what an average loaded Mac earned per hour over 24 h: the
    # model's tokens at list price ÷ every Mac-hour it was loaded (avg loaded Macs x sampled
    # hours). Not per_machine_day: that leaves out the quiet hours Darkbloom doesn't publish
    # (review: 2.2x too high for Nemotron 3.5 Super, 2.7x for Bonsai 2 9B).
    Q4 = {"input_price": 24000, "output_price": 144000}

    def _mm(self, model="qwen4-35b-a3b", tin=240_000_000, tout=120_000_000, loaded=10, hours=24, demand_hours=24, **extra):
        return dict({"model": model, "demand": {"input_tokens": tin, "output_tokens": tout, "published_hours": demand_hours},
                     "supply": {"avg_loaded_machines": loaded, "sampled_hours": hours}}, **extra)

    # Recent pace for Home (2026-12-09): payoff at the last 30 days' pace, and this week vs last.
    NOW = 1796840000
    def _days(self, *spans):
        """spans: (days_ago_from, days_ago_to, usd_per_day) -> one job row per day, at noon of that day."""
        rows = []
        for a, b, usd in spans:
            for d in range(b, a):
                rows.append([self.NOW - d * 86400 - 3600, "qwen4-35b-a3b", int(usd * 1e6)])
        return sorted(rows)

    def test_pace_30_days(self):
        J = self._days((40, 30, 20), (30, 0, 3))
        p = self.pages.pace(J, self.NOW, self.NOW - 40 * 86400, 4000, 290)
        self.assertEqual(p["per_day_30d"], 3.0)
        self.assertEqual(p["days_left_30d"], round((4000 - 290) / 3))

    def test_pace_short_history(self):
        J = self._days((5, 0, 2))
        self.assertEqual(self.pages.pace(J, self.NOW, self.NOW - 5 * 86400, 4000, 10)["per_day_30d"], 2.0)

    def test_pace_no_recent_pay(self):
        J = self._days((60, 40, 5))
        p = self.pages.pace(J, self.NOW, self.NOW - 60 * 86400, 4000, 100)
        self.assertEqual(p["per_day_30d"], 0)
        self.assertIsNone(p["days_left_30d"])

    def test_pace_week_change(self):
        J = self._days((14, 7, 17 / 7), (7, 0, 2))
        p = self.pages.pace(J, self.NOW, self.NOW - 30 * 86400, 4000, 100)
        self.assertEqual((round(p["last7"], 2), round(p["prev7"], 2), p["week_pct"]), (14.0, 17.0, -18))

    def test_pace_first_week(self):
        self.assertIsNone(self.pages.pace(self._days((10, 0, 2)), self.NOW, self.NOW - 10 * 86400, 4000, 20)["week_pct"])
        self.assertIsNone(self.pages.pace(self._days((7, 0, 2)), self.NOW, self.NOW - 20 * 86400, 4000, 20)["week_pct"])

    # Payoff headline on the last 7 days (2026-12-09)
    def test_pace_7_days(self):
        J = self._days((30, 7, 5), (7, 0, 2))
        p = self.pages.pace(J, self.NOW, self.NOW - 30 * 86400, 4000, 290)
        self.assertEqual(p["per_day_7d"], 2.0)
        self.assertEqual(p["days_left_7d"], 1855)

    def test_pace_7_days_young_account(self):
        p = self.pages.pace(self._days((3, 0, 4)), self.NOW, self.NOW - 3 * 86400, 4000, 12)
        self.assertEqual(p["per_day_7d"], 4.0)     # 3 days of history: divide by 3, not 7

    def test_pace_7_days_no_pay(self):
        p = self.pages.pace(self._days((30, 10, 5)), self.NOW, self.NOW - 30 * 86400, 4000, 100)
        self.assertEqual(p["per_day_7d"], 0)
        self.assertIsNone(p["days_left_7d"])

    # The 7-day tile's sparkline (2026-12-09): the last n days, oldest first, gaps as 0.
    def test_last_days_fills_gaps(self):
        daily = [{"day": "2026-12-06", "total": 2.0}, {"day": "2026-12-08", "total": 3.5}]
        self.assertEqual(self.pages.last_days(daily, "2026-12-09", 4),
                         [{"day": "2026-12-06", "total": 2.0}, {"day": "2026-12-07", "total": 0},
                          {"day": "2026-12-08", "total": 3.5}, {"day": "2026-12-09", "total": 0}])

    def test_last_days_bad_today(self):
        self.assertEqual(self.pages.last_days([], "not a day"), [])
        self.assertEqual(self.pages.last_days([], None), [])

    def test_pace_history_days(self):
        p = self.pages.pace(self._days((3, 0, 4)), self.NOW, self.NOW - 3 * 86400, 4000, 12)
        self.assertEqual(p["history_days"], 3.0)

    def test_last_days_ends_today(self):
        rows = self.pages.last_days([], "2026-12-09")
        self.assertEqual((len(rows), rows[-1]["day"], rows[0]["day"]), (14, "2026-12-09", "2026-11-26"))

    def test_home_benchmark_must_be_number(self):
        self.assertIsNone(self.pages.bench_ok({"usd_per_hour": "x"}))
        self.assertIsNone(self.pages.bench_ok({"usd_per_hour": 0}))
        self.assertIsNone(self.pages.bench_ok(None))
        b = {"usd_per_hour": 0.085, "label": "Best model on an M5 Max"}
        self.assertEqual(self.pages.bench_ok(b), b)

    def test_yield_per_mac_hour(self):
        self.assertEqual(self.pages.model_yield(self._mm(), {"qwen4-35b-a3b": self.Q4}), 0.096)   # 23.04 / 240

    def test_yield_matches_a_variant_price(self):
        prices = {"gemma-4-26b-qat-4bit": {"input_price": 1, "output_price": 1},
                  "gemma-4-26b-8bit": {"input_price": 44550, "output_price": 163350}}
        self.assertEqual(self.pages.model_yield(self._mm("gemma-4-26b", tin=0), prices), 0.0817)   # "-8bit" sorts first

    def test_yield_exact_id_wins(self):
        prices = {"gemma-4-26b": {"input_price": 44550, "output_price": 163350},
                  "gemma-4-26b-8bit": {"input_price": 1, "output_price": 1}}
        self.assertEqual(self.pages.model_yield(self._mm("gemma-4-26b", tin=0), prices), 0.0817)

    def test_yield_counts_every_loaded_hour(self):
        """Nemotron 3.5 Super in the fixture: 10 published hours of 24, 26 Macs loaded."""
        mm = next(m for m in load(os.path.join(FIX, "in", "network", "models.json"))["models"]
                  if m["model"] == "nvidia-nemotron-3.5-super")
        P = {"nvidia-nemotron-3.5-super": {"input_price": 60000, "output_price": 350000}}
        d, sup, pmd = mm["demand"], mm["supply"], mm["per_machine_day"]
        want = round((d["input_tokens"] * 60000 + d["output_tokens"] * 350000) / 1e12
                     / (sup["avg_loaded_machines"] * sup["sampled_hours"]), 4)
        self.assertEqual(self.pages.model_yield(mm, P), want)
        old = (pmd["input_tokens"] * 60000 + pmd["output_tokens"] * 350000) / 1e12 / 24
        self.assertGreater(old / want, 2)            # the per_machine_day figure overstated it

    def test_busy_hours_yield_only_when_hours_are_missing(self):
        """For a model with unpublished hours, also the pay per Mac-hour in its published (busy)
        hours, as an upper bound: Qwen 4 had 6 of 24 hours and was ramping up (2026-12-09)."""
        P = {"qwen4-35b-a3b": self.Q4}
        pmd = {"input_tokens": 24_000_000, "output_tokens": 12_000_000}
        self.assertEqual(self.pages.model_yield_busy(self._mm(per_machine_day=pmd, demand_hours=6), P), 0.096)
        self.assertIsNone(self.pages.model_yield_busy(self._mm(per_machine_day=pmd), P))   # all 24 published
        self.assertIsNone(self.pages.model_yield_busy(self._mm(demand_hours=6), P))       # no per_machine_day

    # Deferred minors (2026-12-09): the price follows the variant most Macs run, a variant row can
    # use its base model's price, and active per warm Mac counts every variant.
    def test_yield_prefers_the_busiest_variants_price(self):
        prices = {"gemma-4-26b-8bit": {"input_price": 1, "output_price": 1},
                  "gemma-4-26b-qat-4bit": {"input_price": 44550, "output_price": 163350}}
        self.assertEqual(self.pages.model_yield(self._mm("gemma-4-26b", tin=0), prices, prefer="gemma-4-26b-qat-4bit"), 0.0817)
        self.assertEqual(self.pages.model_yield_busy(self._mm("gemma-4-26b", tin=0, demand_hours=6,
                         per_machine_day={"input_tokens": 0, "output_tokens": 12_000_000}), prices, prefer="gemma-4-26b-qat-4bit"), 0.0817)

    def test_variant_row_uses_base_price(self):
        prices = {"gemma-4-26b": {"input_price": 44550, "output_price": 163350}}
        self.assertEqual(self.pages.model_yield(self._mm("gemma-4-26b-8bit", tin=0), prices), 0.0817)

    def test_active_per_warm_counts_every_variant(self):
        self.assertEqual(self.pages.act_per_warm([{"warm_providers": 70, "active_requests": 140},
                                                  {"warm_providers": 30, "active_requests": 0}]), 1.4)
        self.assertIsNone(self.pages.act_per_warm([]))

    def test_yield_without_price(self):
        self.assertIsNone(self.pages.model_yield(self._mm(), {}))

    def test_yield_bad_shapes(self):
        P = {"qwen4-35b-a3b": self.Q4}
        for mm in (self._mm(loaded=0), self._mm(hours=0), self._mm(loaded=None),
                   {"model": "qwen4-35b-a3b", "demand": None, "supply": {"avg_loaded_machines": 1, "sampled_hours": 24}},
                   {"model": "qwen4-35b-a3b", "demand": {"input_tokens": 1, "output_tokens": 1}},
                   self._mm(tout="x"), self._mm(model=5), {"demand": {}, "supply": {}}):
            self.assertIsNone(self.pages.model_yield(mm, P), mm)
        self.assertIsNone(self.pages.model_yield(self._mm(), {"qwen4-35b-a3b": {"output_price": "x"}}))

    def test_active_per_warm_zero_warm(self):
        self.assertIsNone(self.pages.act_per_warm({"warm_providers": 0, "active_requests": 5}))
        self.assertIsNone(self.pages.act_per_warm(None))
        self.assertIsNone(self.pages.act_per_warm({"active_requests": 5}))
        self.assertEqual(self.pages.act_per_warm({"warm_providers": 71, "active_requests": 198}), 2.79)

    def test_srcsplit(self):
        rows = [[0, "sandbox:linux-arm64-4cpu-16gb", 10000], [0, "gemma-4-26b-qat-4bit", 50],
                [0, "gemma-4-26b-qat-4bit", 50], [0, "base_reward", 1000]]
        self.assertEqual(self.pages.srcsplit(rows),
                         {"sandbox": 0.01, "inference": 0.0001, "reward": 0.001, "sandbox_jobs": 1, "inference_jobs": 2, "total": 0.0111})
        self.assertEqual(self.pages.srcsplit([])["total"], 0)

    def test_day_details(self):
        import datetime
        t = datetime.datetime(2026, 11, 13, 15, 20).timestamp()  # local 3 pm
        rows = [[t, "sandbox:macos-arm64-12cpu-32gb", 500000], [t + 60, "sandbox:macos-arm64-12cpu-32gb", 250000],
                [t, "gemma-4-26b-qat-4bit", 50], [t + 3600, "base_reward", 1000],
                [datetime.datetime(2026, 11, 14, 0, 5).timestamp(), "gemma-4-26b-qat-4bit", 70]]
        d = self.pages.day_details(rows)
        self.assertEqual(sorted(d), ["2026-11-13", "2026-11-14"])
        day13 = d["2026-11-13"]
        self.assertEqual(len(day13["hours"]), 24)
        self.assertEqual(day13["hours"][15], [0.0001, 0.75, 0])
        self.assertEqual(day13["hours"][16], [0, 0, 0.001])
        self.assertEqual(day13["models"][0], {"model": "sandbox:macos-arm64-12cpu-32gb", "source": "sandbox", "jobs": 2, "usd": 0.75})
        self.assertEqual([m["model"] for m in day13["models"]], ["sandbox:macos-arm64-12cpu-32gb", "base_reward", "gemma-4-26b-qat-4bit"])
        self.assertEqual(d["2026-11-14"]["hours"][0], [0.0001, 0, 0])
        self.assertEqual(self.pages.day_details([]), {})

    def test_actions_from_log(self):
        with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False) as f:
            f.write("2026-11-04 15:21:50 me@github (dashboard): quiet 1 min\n"
                    "2026-11-04 15:21:50 me@github (dashboard): quiet 1 min -> ok\n"
                    "2026-11-11 20:20:29 denied GET /api/live from owner@example.com (127.0.0.1)\n"
                    "2026-11-12 09:00:00 me@github (dashboard): restart -> failed: busy\n")
        try:
            a = self.pages.actions_from_log(f.name)
        finally:
            os.unlink(f.name)
        self.assertEqual([x["what"] for x in a], ["restart", "quiet 1 min"])     # newest first
        self.assertEqual(a[0]["result"], "failed: busy")
        self.assertEqual(self.pages.actions_from_log("/nonexistent"), [])


class QAFixes(unittest.TestCase):
    """Found in QA on 2026-11-12: one bad value anywhere used to stop all seven page files."""

    @classmethod
    def setUpClass(cls):
        cls.old_tz = os.environ.get("TZ")
        os.environ["TZ"] = "America/Chicago"
        time.tzset()
        import pages
        cls.pages = pages
        cls.D = load(os.path.join(FIX, "in", "data.json"))
        cls.now = load(os.path.join(FIX, "meta.json"))["now"]

    @classmethod
    def tearDownClass(cls):
        if cls.old_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = cls.old_tz
        time.tzset()

    def build(self, D=None, **over):
        p = self.pages
        i = dict(p.EMPTY, **over)
        i = p.clean_inputs(i)
        return p.build(self.now, D or self.D, i["sj"], i["up"], i["pw"], i["bal"], i["vers"], i["ags"], i["chg"], i["rc"],
                       i["nh"], i["net"], i["rel"], i["pend"], i["actions"])

    def test_bad_shapes_are_cleaned_not_fatal(self):
        out = self.build(sj=[{"worker": "w", "end": None}, {"worker": "x", "end": "soon"}, None, {"worker": "y", "end": 5, "start": "a"}],
                         up={"not": "a list"}, pw=[{"t": None, "load": 1}, {"t": 1, "load": "x"}], bal=[1, 2],
                         vers={"v": "x"}, ags=[None, {"minutes": "5", "usd": None}], chg=[None, {"t": "yesterday"}, {"t": 1, "kind": "x"}],
                         rc={"a": 1}, nh=[1], net={"totals": [], "series": None, "models": {"models": [None, {"model": None}]},
                                                 "capacity": {"models": [None]}, "sandbox": {"last_24h": {"wall_seconds": 10}}},
                         rel={"v": 1}, pend=[None, {"topic": 5}])
        self.assertEqual(sorted(out), sorted(self.pages.PAGES))

    def test_zero_studio_price(self):
        D = dict(self.D, goals=dict(self.D.get("goals") or {}, studio_price=0))
        P = self.build(D)["home"]["payoff"]                      # no price: no payoff, and nothing breaks
        self.assertEqual((P["price"], P["pct"], P["days_left"], P["pace"]["days_left_7d"]), (None, None, None, None))
        self.assertGreater(P["pace"]["per_day_7d"], 0)

    def test_yesterday_across_a_clock_change(self):
        import datetime
        # 2026-11-01 23:30 local: the day before is Oct 31 (now - 24 h would also be Nov 1)
        t = int(time.mktime((2026, 11, 1, 23, 30, 0, 0, 0, -1)))
        D = dict(self.D, jobs=[[t - 3600, "gemma-4-26b-qat-4bit", 100, 1, 1]])
        p = self.pages
        out = p.build(t, D, [], [], [], {}, [], [], [], [], None, p.EMPTY["net"], [], [], [])
        self.assertEqual(out["home"]["today"]["inference_jobs"], 1)
        self.assertEqual(out["home"]["yesterday"].get("total", 0), 0)
        self.assertEqual((datetime.date(2026, 11, 1) - datetime.timedelta(days=1)).isoformat(), "2026-10-31")

    def test_first_week_pace(self):
        D = dict(self.D, totals=dict(self.D["totals"], first_job=self.now - 2 * 86400))
        out = self.build(D)
        self.assertAlmostEqual(out["home"]["payoff"]["per_day_7d"], round(out["home"]["last7"]["total"] / 2, 2), places=2)

    def test_stale_advisor_is_flagged(self):
        adv = dict(self.D.get("advisor") or {}, now=dict((self.D.get("advisor") or {}).get("now") or {}, updated=self.now - 3600))
        out = self.build(dict(self.D, advisor=adv))
        self.assertIn("stale_advisor", [p["id"] for p in out["home"]["problems"]])


class Fetchers(unittest.TestCase):
    def setUp(self):
        import pages
        self.pages = pages

    def test_sandbox_jobs_from_the_agent_log(self):
        log = ["darkbloom-sandbox info worker_started allocation_id=w1 profile=linux_arm64 slot=0",
               'darkbloom-sandbox info worker_diagnostic worker=w1 line={"event":"vm_started","at":100.5}',
               'darkbloom-sandbox info worker_diagnostic worker=w1 line={"event":"job_started","at":110}',
               'darkbloom-sandbox info worker_diagnostic worker=w1 line={"event":"job_finished","at":400.25}',
               'darkbloom-sandbox info worker_diagnostic worker=w2 line={"event":"job_started","at":500}',     # not finished: left out
               'darkbloom-sandbox info worker_diagnostic worker=w3 line={"event":"job_finished","at":300}']
        rows = self.pages.sandbox_jobs_from_log(log)
        self.assertEqual(sorted(rows, key=lambda r: r["worker"]),
                         [{"worker": "w1", "profile": "linux_arm64", "vm": 100.5, "start": 110, "end": 400.25},
                          {"worker": "w3", "profile": "", "vm": None, "start": None, "end": 300}])
        # the copy we already had wins, and the list is in finishing order
        merged = self.pages.merge_sandbox_jobs([{"worker": "w1", "profile": "old", "vm": None, "start": None, "end": 400.25}], rows)
        self.assertEqual([(r["worker"], r["profile"]) for r in merged], [("w3", ""), ("w1", "old")])

    def test_release_highlights(self):
        body = "Intro\n\n## What's new\n### Faster loads\n### Install notes\n### Sandbox fixes\n## Upgrade\n### Not this"
        self.assertEqual(self.pages.release_highlights(body), ["Faster loads", "Sandbox fixes"])
        self.assertEqual(self.pages.release_highlights(None), [])
        # no "What's new": like the jq, it starts after the first blank line
        self.assertEqual(self.pages.release_highlights("a\n\n### One\n## End\n### Two"), ["One"])

    def test_changelog_highlights(self):
        log = ("# Changelog\n\n## v0.10.16 — candidate (unpublished)\n### Upgrade and rollout notes\n- x\n"
               "### Gemma 4 26B: faster decode\n- y\n### Faster Qwen 3.6 decoding\n\n## v0.10.15\n### Older change\n"
               "## v0.10.160\n### Wrong version\n")
        self.assertEqual(self.pages.changelog_highlights(log, "0.10.16"), ["Gemma 4 26B: faster decode", "Faster Qwen 3.6 decoding"])
        self.assertEqual(self.pages.changelog_highlights(log, "0.10.15"), ["Older change"])
        self.assertEqual(self.pages.changelog_highlights(log, "0.10.9"), [])
        self.assertEqual(self.pages.changelog_highlights(None, "0.10.16"), [])



class ControlModels(unittest.TestCase):
    def test_control_model_names(self):
        # Control's model picker labels: the models downloaded on the Studio (handover, 2026-12-09).
        import pages
        with mock.patch.object(pages.dashlib, "downloaded_models", return_value=["gemma-4-26b-qat-4bit", "qwen4-35b-a3b", "thinkingmachines/Inkling-2-Mini"]):
            got = pages.control_models()
        self.assertEqual(got, {"gemma-4-26b-qat-4bit": "Gemma 4 26B", "qwen4-35b-a3b": "Qwen 4 35B",
                                                "thinkingmachines/Inkling-2-Mini": "Inkling 2 Mini"})

if __name__ == "__main__":
    unittest.main()


# The System page's prompt-cache line (2026-12-09): how many served jobs read cached tokens
class CacheHits(unittest.TestCase):
    NOW = 1796860000

    @classmethod
    def setUpClass(cls):
        global pages
        import pages

    def row(self, ago, inp, cached, model="qwen4-35b-a3b"):
        return {"completedAt": self.NOW - ago, "inputTokens": inp, "cachedInputTokens": cached, "model": model}

    def test_counts_last_24h(self):
        rows = [self.row(60, 1000, 0), self.row(120, 2000, 1500), self.row(90000, 5000, 5000)]
        h = pages.cache_hits(rows, self.NOW)
        self.assertEqual((h["jobs"], h["hit_jobs"], h["cached_tokens"], h["input_tokens"]), (2, 1, 1500, 3000))
        self.assertEqual(h["pct"], 50.0)
        self.assertEqual(h["hours"], 24)

    def test_none_cached(self):
        h = pages.cache_hits([self.row(60, 700, 0), self.row(70, 300, None)], self.NOW)
        self.assertEqual((h["jobs"], h["hit_jobs"], h["pct"]), (2, 0, 0.0))

    def test_no_jobs(self):
        self.assertIsNone(pages.cache_hits([], self.NOW))
        self.assertIsNone(pages.cache_hits([self.row(90000, 10, 0)], self.NOW))

    def test_odd_rows_skipped(self):
        h = pages.cache_hits([None, "x", {"completedAt": None}, self.row(60, "7", True), self.row(60, 100, 40)], self.NOW)
        self.assertEqual((h["jobs"], h["hit_jobs"], h["cached_tokens"]), (2, 1, 40))


class HomePick(unittest.TestCase):
    """Home's "our pick" line (2026-12-09): only when the pick isn't what's loaded."""

    @classmethod
    def setUpClass(cls):
        global pages
        import pages

    EST = [{"model": "gemma-4-26b-qat-4bit", "usd_per_hour": 0.084888}, {"model": "qwen4-35b-a3b", "usd_per_hour": 0.078388}]

    def test_pick_differs(self):
        p = pages.home_pick({"pick": "gemma-4-26b-qat-4bit", "expected": 0.09}, self.EST, ["qwen4-35b-a3b"])
        self.assertEqual(p, {"model": "gemma-4-26b-qat-4bit", "name": "Gemma 4 26B", "usd_h": 0.0849,
                             "serving": [{"model": "qwen4-35b-a3b", "name": "Qwen 4 35B", "usd_h": 0.0784}]})

    def test_pick_already_loaded_or_missing(self):
        self.assertIsNone(pages.home_pick({"pick": "qwen4-35b-a3b"}, self.EST, ["qwen4-35b-a3b"]))
        self.assertIsNone(pages.home_pick({}, self.EST, ["qwen4-35b-a3b"]))
        self.assertIsNone(pages.home_pick(None, None, None))

    def test_no_estimate_uses_expected(self):
        p = pages.home_pick({"pick": "gemma-4-26b-qat-4bit", "expected": 0.09}, [], [])
        self.assertEqual((p["usd_h"], p["serving"]), (0.09, []))


class ConsoleDemand(unittest.TestCase):
    """What Darkbloom's console Network page shows per model (2026-12-09): its 7-day status and
    the share of requests that found every Mac busy, plus the last published hour."""

    @classmethod
    def setUpClass(cls):
        global pages
        import pages

    def test_week_view(self):
        mm7 = {"model": "qwen4-35b-a3b", "status": "needs_machines",
               "demand": {"requests": 172163, "turned_away": {"no_free_machine": 4995, "too_slow": 1989}}}
        self.assertEqual(pages.week_view(mm7), {"status_7d": "needs_machines", "no_mac_7d_pct": 2.9})
        self.assertEqual(pages.week_view({"status": "balanced", "demand": {"requests": 0}}), {"status_7d": "balanced", "no_mac_7d_pct": None})
        self.assertEqual(pages.week_view(None), {"status_7d": None, "no_mac_7d_pct": None})

    def test_last_hour(self):
        mm = {"time_series": [
            {"timestamp": "2026-12-09T20:00:00Z", "demand": {"requests": 19433, "turned_away": {"no_free_machine": 400, "too_slow": 96}}},
            {"timestamp": "2026-12-10T01:00:00Z", "demand": {"requests": 8600, "turned_away": {"no_free_machine": 20, "timed_out": 6}}},
            {"timestamp": "2026-12-10T02:00:00Z", "demand": None}]}
        self.assertEqual(pages.last_hour(mm), {"t": 1796864400, "requests": 8600, "away": 26, "away_pct": 0.3})
        self.assertIsNone(pages.last_hour({"time_series": [{"timestamp": "x", "demand": None}]}))
        self.assertIsNone(pages.last_hour({}))
