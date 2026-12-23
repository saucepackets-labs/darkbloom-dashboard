#!/usr/bin/env python3
"""Tests for insights.py. Run: python3 -m unittest test_insights

Most tests feed build() small made-up inputs (build() is pure; times are UTC here).
The snapshot tests feed it a real, trimmed set of inputs saved in fixtures/insights/in
(every 120th job of 15 days, status/network history cut to the fields used, unpaid jobs
without ids) and compare with what the old jq program in insights.sh produced for the same
inputs at the same moment (fixtures/insights/expected, made 2026-11-12 on the Studio). Its
estimates were redone 2026-12-23, when old, Sandbox and one-sample readings stopped counting."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import testenv  # noqa: E402,F401
import insights  # noqa: E402
import jobs_db  # noqa: E402
from test_pages import same  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "insights")
# Fixture model ids (the test data predates Qwen 4; 2026-12-09 the real list changed).
GEMMA, QWEN = "gemma-4-26b-qat-4bit", "EigenLabs/Qwen3.8-27B-4bit-mtp"


class Candidates(unittest.TestCase):
    def test_candidates_are_the_downloaded_models(self):
        # Our pick compares these (plus whatever is loaded): the models on the Studio's disk.
        self.assertEqual(insights.candidates(), [])        # no models.json here: nothing is guessed
NEMO = "example/Other-Model"           # a third candidate for the made-up scenarios
CANDS = [GEMMA, NEMO, QWEN]
SNAPSHOT_CANDS = ["gemma-4-26b-qat-4bit", "nvidia-nemotron-3.5-super", "EigenLabs/Qwen3.8-27B-4bit-mtp"]  # as on 2026-11-12
NOW = 1794520000 + 1600           # 44 min 40 s into the hour
H = NOW // 3600
_old_tz = None


def setUpModule():
    global _old_tz
    _old_tz = os.environ.get("TZ")
    os.environ["TZ"] = "UTC"
    time.tzset()


def tearDownModule():
    if _old_tz is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = _old_tz
    time.tzset()


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%S.123456Z", time.gmtime(t))


def job(t, usd, model=GEMMA):
    return {"id": t, "model": model, "amount_micro_usd": round(usd * 1e6), "created_at": iso(t)}


def checks(h, warm, n=12, running=None):
    """n 5-minute status checks in hour h; the first `running` (default all) are running."""
    running = n if running is None else running
    return [{"t": h * 3600 + 300 * i, "running": i < running, "warm": warm} for i in range(n)]


def scenario():
    """8 served Gemma hours (H-8 .. H-1) paying $0.1 .. $0.8, Gemma loaded now."""
    st, jobs, nh = [], [], []
    for i in range(1, 9):
        h = H - 9 + i
        st += checks(h, [GEMMA])
        jobs.append(job(h * 3600 + 60, 0.1 * i))
        g = [1, 10, 2.4] if i <= 4 else [8, 10, 2.4]          # quiet network the first 4 hours, busy after
        nh.append({"t": h * 3600 + 100, "m": {GEMMA: g, NEMO: [1, 10, 4.8]}})
    st += checks(H, [GEMMA], n=3)
    nh.append({"t": NOW - 10, "m": {GEMMA: [1, 10, 2.4], NEMO: [1, 10, 4.8]}})
    return jobs, st, nh


def build(jobs=(), st=(), nh=(), up=(), el=(), events=(), now=NOW, **kw):
    kw.setdefault("cands", CANDS)
    return insights.build(now, list(jobs), list(st), list(nh), list(up), list(el), list(events), **kw)


def est(out, m):
    return next(e for e in out["estimates"] if e["model"] == m)


def hour(out, h):
    return next(x for d in out["days"] for x in d["hours"] if x["t"] == h * 3600)


class Estimates(unittest.TestCase):
    def test_sources_and_order(self):
        out = build(*scenario(), minband=4)
        g = est(out, GEMMA)
        # the network is quiet now, and 4 of Gemma's hours were quiet too: only those count
        self.assertEqual((g["source"], g["confidence"], g["band"], g["hours"]), ("this Studio", "good", "low", 4))
        self.assertEqual((g["usd_per_hour"], g["low"], g["high"]), (0.25, 0.1, 0.3))
        self.assertTrue(g["loaded"])
        self.assertEqual(g["network_busy_pct"], 10)
        # scale: $3.60 over 8 hours vs the network's $0.80 -> 4.5, capped at 4
        self.assertEqual(out["scale"], 4)
        n = est(out, NEMO)
        self.assertEqual((n["source"], n["confidence"], n["scale"], n["hours"]), ("network, scaled to you", "fair", 4, 0))
        self.assertEqual((n["usd_per_hour"], n["low"], n["high"]), (0.8, 0.4, 1.2))
        self.assertFalse(n["loaded"])
        q = est(out, QWEN)
        self.assertEqual((q["source"], q["usd_per_hour"], q["network_busy_pct"]), ("no data", None, 0))
        self.assertNotIn("low", q)
        self.assertEqual([e["model"] for e in out["estimates"]], [NEMO, GEMMA, QWEN])

    def test_all_hours_when_the_band_is_thin(self):
        jobs, st, nh = scenario()
        nh[-1] = {"t": NOW - 10, "m": {GEMMA: [5, 10, 2.4]}}       # medium now: no medium hours in the past
        g = est(build(jobs, st, nh), GEMMA)
        self.assertEqual((g["band"], g["hours"], g["usd_per_hour"], g["low"], g["high"]), ("all", 8, 0.45, 0.1, 0.7))

    def test_one_odd_sample_doesnt_move_the_load(self):               # audit, 2026-12-23
        jobs, st, nh = scenario()
        nh = nh[:-1] + [{"t": NOW - 300 * i, "m": {GEMMA: [1, 10, 2.4]}} for i in range(11, 0, -1)] + [{"t": NOW - 10, "m": {GEMMA: [9, 10, 2.4]}}]
        g = est(build(jobs, st, nh, minband=4), GEMMA)
        self.assertEqual((g["band"], g["network_busy_pct"]), ("low", 17))

    def test_old_and_sandbox_hours_dont_count(self):                  # audit, 2026-12-23
        jobs, st, nh = scenario()
        old = [dict(x, t=x["t"] - 8 * 86400) for x in st]
        g = est(build(jobs, old, nh), GEMMA)
        self.assertEqual((g["tested"], g["last_run"], g["source"]), (False, old[-1]["t"], "network"))
        held = [dict(x, sandbox=1 if x["t"] < (H - 5) * 3600 else 0) for x in st]
        g = est(build(jobs, held, nh), GEMMA)
        self.assertEqual((g["tested"], g["hours"]), (False, 5))
        self.assertTrue(est(build(jobs, st, nh), GEMMA)["tested"])

    def test_network_rough_without_a_scale(self):
        out = build(*scenario(), minown=20)
        self.assertIsNone(out["scale"])
        g = est(out, GEMMA)
        self.assertEqual((g["source"], g["confidence"], g["usd_per_hour"], g["low"], g["high"]), ("network", "rough", 0.1, 0.025, 0.2))
        self.assertNotIn("scale", g)

    def test_loaded_models_join_the_candidates(self):
        jobs, st, nh = scenario()
        st += checks(H, ["other/Model-X"], n=3)
        out = build(jobs, st, nh)
        self.assertIn("other/Model-X", [e["model"] for e in out["estimates"]])

    def test_base_reward_is_not_model_pay(self):
        jobs, st, nh = scenario()
        jobs.append(job((H - 1) * 3600 + 120, 5, "base_reward"))
        out = build(jobs, st, nh)
        self.assertEqual(hour(out, H - 1)["usd"], 0.8)
        self.assertEqual(hour(out, H - 1)["by"], {GEMMA: 0.8})


class ServedHours(unittest.TestCase):
    def test_online_and_warm_need_most_checks(self):
        st = (checks(H - 5, [GEMMA], n=2)                                        # too few checks
              + checks(H - 4, [GEMMA], n=4, running=2)                           # half running: online
              + checks(H - 3, [GEMMA], n=4, running=1)                           # mostly down
              + [dict(x, warm=[GEMMA] if i < 2 else [NEMO] if i == 2 else None)  # Gemma in 2 of 4
                 for i, x in enumerate(checks(H - 2, [], n=4))])
        out = build(st=st)
        self.assertEqual([hour(out, H - k)["online"] for k in (6, 5, 4, 3, 2)], [None, False, True, False, True])
        self.assertEqual(hour(out, H - 2)["warm"], [GEMMA])
        self.assertEqual(hour(out, H - 6)["warm"], [])

    def test_old_rows_are_ignored(self):
        old = H - 15 * 24 - 2
        out = build(st=checks(old, [GEMMA]), jobs=[job(old * 3600 + 60, 1)])
        self.assertEqual(out["scores"]["online_hours_7d"], 0)
        self.assertEqual(sum(d["usd"] for d in out["days"]), 0)


class Pulse(unittest.TestCase):
    def test_learning_without_history(self):
        p = build()["pulse"]
        self.assertEqual(p, {"last_60_min": 0, "usual": 0, "basis": "any hour", "ratio": None, "rating": "Learning"})

    def test_any_hour_and_ratings(self):
        jobs, st, nh = scenario()
        p = build(jobs, st, nh)["pulse"]
        # median of $0.1 .. $0.8 (the lower middle, like jq's pct(0.5)); nothing in the last 60 min
        self.assertEqual((p["usual"], p["basis"], p["last_60_min"], p["ratio"], p["rating"]), (0.4, "any hour", 0, 0, "Quiet"))
        for usd, rating in ((0.2, "Slow"), (0.4, "Normal"), (0.6, "Busy"), (0.8, "On fire")):
            p = build(jobs + [job(NOW - 100, usd)], st, nh)["pulse"]
            self.assertEqual(p["rating"], rating, usd)
        self.assertEqual(build(jobs + [job(NOW - 100, 0.2)], st, nh)["pulse"]["ratio"], 0.5)

    def test_same_hour_of_day(self):
        st, jobs = [], []
        for d, usd in ((1, 1.0), (2, 2.0), (3, 3.0)):
            st += checks(H - 24 * d, [GEMMA])
            jobs.append(job((H - 24 * d) * 3600 + 60, usd))
        st += checks(H - 1, [GEMMA])
        jobs.append(job((H - 1) * 3600 + 60, 50))
        p = build(jobs, st)["pulse"]
        self.assertEqual((p["basis"], p["usual"]), ("this hour of day", 2.0))


class Days(unittest.TestCase):
    def test_replay(self):
        jobs, st, nh = scenario()
        jobs.append(job((H - 1) * 3600 + 200, 0.05, NEMO))
        up = [{"model": GEMMA, "completed_at": (H - 2) * 3600 + 5, "expected": None},
              {"model": GEMMA, "completed_at": (H - 2) * 3600 + 9, "expected": 0.001}]
        out = build(jobs, st, nh, up)
        hours = [x for d in out["days"] for x in d["hours"]]
        self.assertEqual(len(hours), 14 * 24)
        self.assertEqual(hours[-1]["t"], H * 3600)
        self.assertEqual([d["day"] for d in out["days"]], sorted(d["day"] for d in out["days"]))
        x = hour(out, H - 1)
        self.assertEqual((x["usd"], x["jobs"], x["online"], x["warm"]), (0.85, 2, True, [GEMMA]))
        self.assertEqual(x["by"], {GEMMA: 0.8, NEMO: 0.05})
        self.assertEqual(x["hour"], int(time.strftime("%H", time.gmtime((H - 1) * 3600))))
        self.assertNotIn("day", x)
        self.assertEqual((hour(out, H - 2)["unpaid"], hour(out, H - 2)["unpaid_expected"]), (2, 1))
        today = out["days"][-1]
        self.assertEqual(today["usd"], round(sum(x["usd"] for x in today["hours"]), 6))
        self.assertEqual(sum(d["unpaid"] for d in out["days"]), 2)


class Scores(unittest.TestCase):
    def test_work_and_estimate_checks(self):
        jobs, st, nh = scenario()
        st += checks(H - 30, [GEMMA], n=12, running=0)
        el = [{"h": H - 1, "model": GEMMA, "usd_per_hour": 0.8, "low": 0.5, "high": 1},    # paid 0.8: in range
              {"h": H - 2, "model": GEMMA, "usd_per_hour": 0.2, "low": 0.1, "high": 0.3},  # paid 0.7: neither
              {"h": H - 30, "model": GEMMA, "usd_per_hour": 1, "low": 0, "high": 2},       # offline hour
              {"h": H - 200, "model": GEMMA, "usd_per_hour": 1, "low": 0, "high": 2},      # too old
              {"h": H, "model": GEMMA, "usd_per_hour": 1, "low": 0, "high": 2}]            # not over yet
        s = build(jobs, st, nh, el=el)["scores"]
        self.assertEqual(s, {"online_hours_7d": 8, "hours_with_work_7d": 8, "work_pct_7d": 100, "estimates_checked": 2,
                             "in_range_pct": 50, "within_2x_pct": 50})

    def test_nothing_to_score(self):
        s = build()["scores"]
        self.assertEqual((s["work_pct_7d"], s["in_range_pct"], s["within_2x_pct"], s["estimates_checked"]), (None, None, None, 0))


class Events(unittest.TestCase):
    def test_unique_sorted_recent(self):
        t = H * 3600 - 100
        ev = [{"t": t, "kind": "start"}, {"t": 5, "kind": "boot"}, {"t": t, "kind": "restart"}, {"t": t, "kind": "restart"},
              {"t": None, "kind": "repair"}]
        self.assertEqual(build(events=ev)["events"], [{"t": t, "kind": "restart"}, {"t": t, "kind": "start"}])

    def test_collect(self):
        d = tempfile.mkdtemp()
        try:
            def w(name, text):
                with open(os.path.join(d, name), "w") as f:
                    f.write(text)
            w("watchdog.log", '{"t":100,"why":"x"}\n')
            w("switcher.log", '{"t":200,"dry":true}\n{"t":300,"to":"m"}\n')
            w("agent-switches.log", "400\nnot a time\n")
            w("agent-restart.t", "500\n")
            w("hist.json", json.dumps([{"sessionStartedAt": 600.7}, {"sessionStartedAt": 600.2}, {"sessionStartedAt": 700.1}]))
            ev = insights.collect_events(d, hist=os.path.join(d, "hist.json"),
                                         boottime="{ sec = 800, usec = 499877 } Wed Nov 11 19:57:21 2026")
            self.assertEqual(ev, [{"t": 100, "kind": "restart"}, {"t": 300, "kind": "switch"}, {"t": 400, "kind": "switch"},
                                  {"t": 500, "kind": "restart"}, {"t": 600, "kind": "start"}, {"t": 700, "kind": "start"},
                                  {"t": 800, "kind": "boot"}])
            # one bad session start and jq gave no starts at all
            w("hist.json", json.dumps([{"sessionStartedAt": 600.7}, {"sessionStartedAt": None}]))
            ev = insights.collect_events(d, hist=os.path.join(d, "hist.json"), boottime="")
            self.assertNotIn("start", [e["kind"] for e in ev])
        finally:
            shutil.rmtree(d)


class Helpers(unittest.TestCase):
    def test_ts_matches_epoch_iso(self):
        for s in ("2026-11-12T23:05:27.419429Z", "2026-03-08T08:00:00Z", "2024-02-29T23:59:59.9Z"):
            self.assertEqual(insights.ts(s), insights.epoch_iso(s))

    def test_pct_and_jqnum(self):
        self.assertEqual(insights.pct([5, 1, 4, 2, 3], 0.9), 4)        # floor((n-1) * p), like the jq
        self.assertIsNone(insights.pct([], 0.5))
        self.assertEqual(json.dumps(insights.jqnum({"a": [0.0, 1.5, 3.0]})), '{"a": [0, 1.5, 3]}')

    def test_log_entries(self):
        out = build(*scenario(), minband=4)
        self.assertEqual(insights.log_entries(out, H),
                         [{"h": H, "model": GEMMA, "usd_per_hour": 0.25, "low": 0.1, "high": 0.3, "source": "this Studio"}])


class Snapshot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(FIX, "meta.json")) as f:
            cls.meta = json.load(f)
        os.environ["TZ"] = cls.meta["tz"]          # days and hours are the Studio's local time
        time.tzset()
        IN = os.path.join(FIX, "in")
        with open(os.path.join(IN, "jobs.json")) as f:
            cls.jobs = [{"id": i, "model": m, "amount_micro_usd": a, "created_at": c} for i, m, a, c in json.load(f)]
        with open(os.path.join(IN, "events.json")) as f:
            cls.events = json.load(f)

    @classmethod
    def tearDownClass(cls):
        os.environ["TZ"] = "UTC"
        time.tzset()

    def expected(self, name):
        with open(os.path.join(FIX, "expected", name)) as f:
            return f.read()

    def test_build_matches_the_jq_output(self):
        IN = os.path.join(FIX, "in")
        rd = lambda n: insights.read_jsonl(os.path.join(IN, n))
        out = insights.build(self.meta["now"], self.jobs, rd("status.jsonl"), rd("network-history.jsonl"),
                             insights.read_json(os.path.join(IN, "unpaid-jobs.json")), rd("estimates-log.jsonl")[-2000:],
                             self.events, cands=SNAPSHOT_CANDS)
        self.assertIsNone(same(json.loads(self.expected("insights.json")), out))

    def test_main_writes_the_same_files(self):
        d = tempfile.mkdtemp()
        try:
            for n in os.listdir(os.path.join(FIX, "in")):
                shutil.copy(os.path.join(FIX, "in", n), d)
            con = jobs_db.connect(os.path.join(d, "darkbloom.db"))
            jobs_db.import_rows(con, self.jobs)
            con.close()
            env = {"JOBS_DB": os.path.join(d, "darkbloom.db"), "INSIGHTS_NOW": str(self.meta["now"])}
            with mock.patch.dict(os.environ, env), mock.patch.object(insights, "DIR", d), \
                    mock.patch.object(insights, "OUT", os.path.join(d, "insights.json")), \
                    mock.patch.object(insights, "ESTLOG", os.path.join(d, "estimates-log.jsonl")), \
                    mock.patch.object(insights, "collect_events", lambda: self.events), \
                    mock.patch.object(insights, "CANDIDATES", SNAPSHOT_CANDS):
                self.assertEqual(insights.main(), 0)
                with open(os.path.join(d, "insights.json")) as f:
                    self.assertIsNone(same(json.loads(self.expected("insights.json")), json.load(f)))
                with open(os.path.join(d, "estimates-log.jsonl")) as f:
                    self.assertEqual(f.read(), self.expected("estimates-log.jsonl"))   # byte for byte
                # a second run in the same hour logs nothing more
                self.assertEqual(insights.main(), 0)
                with open(os.path.join(d, "estimates-log.jsonl")) as f:
                    self.assertEqual(f.read(), self.expected("estimates-log.jsonl"))
                # no unpaid-jobs record: still runs, with no unpaid jobs (it used to stop; 2026-11-12)
                os.remove(os.path.join(d, "unpaid-jobs.json"))
                self.assertEqual(insights.main(), 0)
                with open(os.path.join(d, "insights.json")) as f:
                    out = json.load(f)
                self.assertEqual(sum(day.get("unpaid", 0) for day in out["days"]), 0)
                self.assertTrue(out["estimates"])
        finally:
            shutil.rmtree(d)


class CleanHistory(unittest.TestCase):
    def test_text_counts_are_dropped(self):
        rows = [{"t": 1, "m": {"g": [3, 40, 0.5], "bad": ["3", 40, 0.5], "short": [1]}}, {"t": "x", "m": {}}, {"m": {}}]
        self.assertEqual(insights.clean_network_history(rows), [{"t": 1, "m": {"g": [3, 40, 0.5]}}])


if __name__ == "__main__":
    unittest.main()
