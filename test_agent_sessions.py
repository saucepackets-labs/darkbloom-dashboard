#!/usr/bin/env python3
"""Tests for agent_sessions.py. Run: python3 -m unittest test_agent_sessions

Most tests feed build() and the small parsers made-up log lines, pay rows and snapshots.
The snapshot test runs main() on a real, trimmed set of inputs (fixtures/agent_sessions,
2026-11-12: Studio data with model names and times only, plus one made-up open session)
and compares with what the old agent-sessions.sh wrote for the same inputs at the same
moment: byte for byte."""
import importlib
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import testenv  # noqa: E402,F401
import agent_sessions as A  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "agent_sessions")
NOW = 1794600000
X = {"alloc": "as-aa", "session": "sbx-11"}


def snap(t, open_=(X,), free=0, running=0, total=1):
    return {"t": t, "open": list(open_), "macos_free": free, "macos_total": total, "linux_free": 1,
            "jobs_running": running, "accepting": True}


def pay(t, usd, alloc="as-aa", session="sbx-11", model="sandbox:mac-c4-m8"):
    return {"session": session, "alloc": alloc, "t": t, "usd": usd, "model": model}


def run(snaps=(), pays=(), old=(), hist=(), loads=(), ci=(), buckets=(), share=0.05, ci_avg=0.5, now=NOW):
    return A.build(now, list(old), list(snaps), list(pays), [{"completedAt": t} for t in hist], list(loads),
                   list(ci), {"series": {"hourly": {"buckets": list(buckets)}}}, share, ci_avg)


class Logs(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "log")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, txt):
        with open(self.path, "w") as f:
            f.write(txt)

    def test_tail_like_tail(self):
        self.write("".join("line %d\n" % i for i in range(10)))
        self.assertEqual(A.tail_lines(self.path, 3), ["line 7", "line 8", "line 9"])
        self.assertEqual(A.tail_lines(self.path, 3, chunk=4), ["line 7", "line 8", "line 9"])
        self.assertEqual(len(A.tail_lines(self.path, 400, chunk=5)), 10)

    def test_tail_without_final_newline_and_blank_lines(self):
        self.write("a\n\nb\nc")
        self.assertEqual(A.tail_lines(self.path, 3, chunk=2), ["", "b", "c"])
        self.assertEqual(A.tail_lines(self.path, 9), ["a", "", "b", "c"])

    def test_tail_grep(self):
        self.write("".join(("x Weight hash for %d\n" % i) if i % 3 == 0 else "other\n" for i in range(30)))
        got = A.tail_lines(self.path, 4, "Weight hash for", chunk=7)
        self.assertEqual(got, ["x Weight hash for %d" % i for i in (18, 21, 24, 27)])

    def test_tail_missing_file(self):
        self.assertEqual(A.tail_lines(self.path + "-nope", 10), [])

    def test_open_sessions(self):
        lines = ["darkbloom-sandbox info agent_session_worker_started allocation_id=as-1 session_id=sbx-1 vcpus=4",
                 "darkbloom-sandbox info agent_session_worker_started allocation_id=as-2 session_id=sbx-2",
                 "darkbloom-sandbox info agent_session_worker_exited allocation_id=as-1 code=0",
                 "darkbloom-sandbox info agent_session_worker_started allocation_id=as-3",   # no session_id
                 "darkbloom-sandbox info unrelated allocation_id=as-9 session_id=sbx-9"]
        self.assertEqual(A.open_sessions(lines), [{"alloc": "as-2", "session": "sbx-2"},
                                                  {"alloc": "as-3", "session": "darkbloom-sandbox"}])

    def test_model_loads(self):
        lines = ["2026-11-12T15:35:59-0600 info darkbloom.WeightHasher: Weight hash for a",
                 "2026-11-12T21:35:59+0000 info Weight hash for b",       # same moment
                 "2026-11-12T15:40:00-0600 info Weight hash for c",
                 "garbage Weight hash for d"]
        self.assertEqual(A.model_loads(lines), [1794519359, 1794519600])


class Pay(unittest.TestCase):
    ROWS = [
        {"id": 1, "job_id": "sandbox:sbx_sbx-ab12.as-cd34", "model": "sandbox:mac-c4-m8", "amount_micro_usd": 266510,
         "created_at": "2026-11-10T00:02:44.691104Z"},
        {"id": 2, "job_id": "sandbox:sbx_sbx-ab12.as-cd34.2", "model": "sandbox:mac-c4-m8", "amount_micro_usd": 127219,
         "created_at": "2026-11-10T00:26:58Z"},
        {"id": 3, "job_id": "sandbox:job-123", "model": "sandbox:macos-arm64-12cpu-32gb", "amount_micro_usd": 500000,
         "created_at": "2026-11-10T01:00:00.5Z"},
        {"id": 4, "model": "sandbox:linux-arm64-4cpu-16gb", "amount_micro_usd": 100000, "created_at": "2026-11-10T01:00:00Z"},
    ]

    def test_payments(self):
        self.assertEqual(A.payments(self.ROWS), [
            {"session": "sbx-ab12", "alloc": "as-cd34", "t": 1794268964, "usd": 0.26651, "model": "sandbox:mac-c4-m8"},
            {"session": "sbx-ab12", "alloc": "as-cd34", "t": 1794270418, "usd": 0.127219, "model": "sandbox:mac-c4-m8"}])

    def test_bad_time_drops_all(self):
        rows = self.ROWS + [dict(self.ROWS[0], created_at="yesterday")]
        self.assertEqual(A.payments(rows), [])

    def test_ci_avg(self):
        self.assertEqual(A.ci_avg_pay(self.ROWS), 0.5)
        rows = [{"model": A.CI_MODEL, "amount_micro_usd": 1000000}] * 10 + [{"model": A.CI_MODEL, "amount_micro_usd": 400000}] * 50
        self.assertAlmostEqual(A.ci_avg_pay(rows), 0.4)          # only the last 50
        self.assertEqual(A.ci_avg_pay([]), 0.5)

    def test_share(self):
        now = 1794270000
        rows = [{"model": "sandbox:macos-arm64-12cpu-32gb", "created_at": "2026-11-10T00:00:00Z"},
                {"model": "sandbox:macos-arm64-8cpu-16gb", "created_at": "2026-11-10T00:00:00Z"},
                {"model": "sandbox:linux-arm64-4cpu-16gb", "created_at": "2026-11-10T00:00:00Z"},
                {"model": "sandbox:macos-arm64-12cpu-32gb", "created_at": "2026-11-01T00:00:00Z"}]   # too old
        self.assertEqual(A.our_share(rows, {"last_24h": {"jobs": 40}}, now), 0.05)
        self.assertEqual(A.our_share(rows, {"last_24h": {"jobs": 0}}, now), 0)
        self.assertEqual(A.our_share(rows, None, now), 0)


class Build(unittest.TestCase):
    def test_open_session_starts_at_last_model_job(self):
        t0 = NOW - 600
        out = run(snaps=[snap(t0), snap(NOW)], hist=[t0 - 2000, t0 - 400.5, t0 + 10], pays=[pay(NOW - 100, 0.12345)])
        self.assertEqual(len(out), 1)
        o = out[0]
        self.assertTrue(o["open"])
        self.assertEqual(o["start"], t0 - 400.5)
        self.assertEqual(o["start_how"], "last model job")
        self.assertIsNone(o["end"])
        self.assertEqual(o["minutes"], 17)                       # (NOW - start) / 60 = 16.675
        self.assertEqual(o["usd"], 0.1235)                       # 4 places, halves up
        self.assertEqual(o["usd_per_hour"], 0.44)              # 0.12345 over 1000.5 s
        self.assertEqual(o["snapshots"], 2)
        self.assertEqual(o["slot_free_min"], 0)
        self.assertEqual(o["blocks"], "yes")

    def test_not_open_when_newest_snapshot_is_stale(self):
        out = run(snaps=[snap(NOW - 31)])
        self.assertFalse(out[0]["open"])
        self.assertEqual(out[0]["end"], NOW - 31 + 150)          # no model reload: last seen + 150 s

    def test_closed_session_ends_at_model_reload(self):
        t0 = NOW - 3000
        out = run(snaps=[snap(t0), snap(t0 + 300)], loads=[t0 + 100, t0 + 300 + 400, t0 + 300 + 800])
        o = out[0]
        self.assertFalse(o["open"])
        self.assertEqual(o["start"], t0 - 150)                   # no model job: first seen - 150 s
        self.assertEqual(o["start_how"], "first seen")
        self.assertEqual(o["end"], t0 + 700)
        self.assertEqual(o["minutes"], 14)
        self.assertEqual(o["usd_per_hour"], 0)                   # over 5 min, nothing paid

    def test_before_tracking_uses_gap_before_first_payment(self):
        tp = NOW - 50000
        out = run(pays=[pay(tp + 600, 0.2), pay(tp, 0.3)], hist=[tp - 7 * 3600, tp - 5 * 3600, tp + 100],
                  loads=[tp + 600 + 300])
        o = out[0]
        self.assertEqual(o["start"], tp - 5 * 3600)
        self.assertEqual(o["start_how"], "model-job gap (before tracking)")
        self.assertEqual(o["end"], tp + 900)                     # reload within 15 min of the last payment
        self.assertEqual(o["pay_times"], [tp, tp + 600])         # sorted by time
        self.assertEqual(o["usd"], 0.5)
        self.assertEqual(o["snapshots"], 0)
        self.assertIsNone(o["slot_free_min"])
        self.assertEqual(o["blocks"], "unknown")

    def test_unknown_without_anything(self):
        o = run(pays=[pay(NOW - 50000, 0.0058)])[0]
        self.assertEqual((o["start"], o["end"], o["minutes"], o["start_how"]), (None, None, None, "unknown"))
        self.assertIsNone(o["ci_during"])
        self.assertIsNone(o["net_macos_jobs"])

    def test_previous_values_win(self):
        prev = {"alloc": "as-aa", "start": 123, "start_how": "last model job", "end": 456, "slot_free_min": 1,
                "macos_slots": 2, "ci_during": 3, "net_macos_jobs": 7, "share_pct": 10, "ci_avg_usd": 0.6}
        o = run(old=[prev], pays=[pay(NOW - 50000, 0.1)], share=0.9, ci_avg=0.9)[0]
        self.assertEqual((o["start"], o["end"], o["start_how"]), (123, 456, "last model job"))
        self.assertEqual((o["slot_free_min"], o["macos_slots"]), (1, 2))
        self.assertEqual(o["ci_during"], 0)                     # recomputed (0 is a value in jq), not 3
        self.assertEqual((o["share_pct"], o["ci_avg_usd"]), (10, 0.6))
        self.assertEqual(o["net_macos_jobs"], 7)                 # nothing new from the network: keep the old count
        self.assertEqual(o["expected_ci_jobs"], 0.7)
        self.assertEqual(o["expected_ci_usd"], 0.42)

    def test_open_session_figures_follow_the_network(self):
        # while a session is open its share and CI average are recomputed each run; once it
        # ends they're kept (until 2026-11-12 they froze at the first run that saw it)
        prev = {"alloc": "as-aa", "share_pct": 10, "ci_avg_usd": 0.6}
        o = run(old=[prev], snaps=[snap(NOW - 300), snap(NOW)], share=0.9, ci_avg=0.9)[0]
        self.assertTrue(o["open"])
        self.assertEqual((o["share_pct"], o["ci_avg_usd"]), (90, 0.9))
        o = run(old=[prev], snaps=[snap(NOW - 300)], share=0.9, ci_avg=0.9)[0]
        self.assertFalse(o["open"])
        self.assertEqual((o["share_pct"], o["ci_avg_usd"]), (10, 0.6))

    def test_slot_free_ignores_snapshots_with_ci_running(self):
        out = run(snaps=[snap(NOW - 900, free=0, running=1), snap(NOW - 600, free=1), snap(NOW - 300, free=1)])
        self.assertEqual(out[0]["slot_free_min"], 1)
        self.assertEqual(out[0]["blocks"], "no")
        self.assertEqual(out[0]["macos_slots"], 1)

    def test_ci_jobs_during_mean_it_does_not_block(self):
        t0 = NOW - 3000
        ci = [{"vm": t0 - 500, "start": t0 - 499, "end": t0 - 400},      # before
              {"vm": t0 + 100, "start": t0 + 101, "end": t0 + 200},      # during
              {"start": t0 + 300, "end": t0 + 350},                      # during, no vm time
              {"vm": NOW + 10, "end": NOW + 20}]                         # after
        o = run(snaps=[snap(t0), snap(t0 + 600)], ci=ci)[0]
        self.assertEqual(o["ci_during"], 2)
        self.assertEqual(o["slot_free_min"], 0)
        self.assertEqual(o["blocks"], "no")

    def test_network_jobs_prorated_by_hour(self):
        t0 = 1794596400                                           # on the hour
        buckets = [{"start": t0 - 3600, "macos_jobs": 100}, {"start": t0, "macos_jobs": 12}, {"start": t0 + 3600, "macos_jobs": 30}]
        # session from t0 + 1800 - 150 to the reload at t0 + 3600 + 899
        o = run(snaps=[snap(t0 + 1800), snap(t0 + 3600)], loads=[t0 + 3600 + 899], buckets=buckets, share=0.05, ci_avg=0.537,
                now=t0 + 9000)[0]
        self.assertEqual((o["start"], o["end"]), (t0 + 1650, t0 + 4499))
        # 1950 s of the 12-job hour + 899 s of the 30-job hour = 6.5 + 7.49 = 13.99
        self.assertEqual(o["net_macos_jobs"], 14)
        self.assertEqual(o["share_pct"], 5)
        self.assertEqual(o["ci_avg_usd"], 0.54)
        self.assertEqual(o["expected_ci_jobs"], 0.7)
        self.assertEqual(o["expected_ci_usd"], 0.38)
        # a reload exactly 15 min after the last snapshot is too late (strict <): last seen + 150 s
        o = run(snaps=[snap(t0 + 1800), snap(t0 + 3600)], loads=[t0 + 3600 + 900], now=t0 + 9000)[0]
        self.assertEqual(o["end"], t0 + 3750)

    def test_sessions_sorted_by_start_and_listed_once(self):
        Y = {"alloc": "as-bb", "session": "sbx-22"}
        out = run(snaps=[snap(NOW - 5000, open_=[Y]), snap(NOW - 900)],
                  pays=[pay(NOW - 4000, 0.1, alloc="as-bb", session="sbx-other"), pay(NOW - 99999, 0.1, alloc="as-cc")])
        self.assertEqual([o["alloc"] for o in out], ["as-cc", "as-bb", "as-aa"])   # no start first, then by start
        self.assertEqual(out[1]["session"], "sbx-22")                              # snapshot's name wins

    def test_keep_recent(self):
        snaps = [snap(NOW - 61 * 86400), snap(NOW - 60 * 86400), snap(NOW - 59 * 86400)]
        self.assertEqual([z["t"] for z in A.keep_recent(snaps, NOW)], [NOW - 59 * 86400])

    def test_snapshot_line(self):
        sb = {"state": "ready", "accepting": True, "slots": {"macos": {"free": 0, "total": 1}, "linux": {"free": 1, "total": 1}}}
        self.assertEqual(A.dumps(A.snapshot(NOW, [X], sb)),
                         '{"t":%d,"open":[{"alloc":"as-aa","session":"sbx-11"}],"macos_free":0,"macos_total":1,'
                         '"linux_free":1,"jobs_running":0,"accepting":true}' % NOW)
        self.assertEqual(A.snapshot(NOW, [X], None)["macos_free"], None)

    def test_numbers_print_like_jq(self):
        self.assertEqual(A.dumps({"a": 0.0, "b": 5.9, "c": [2.0, 1794360499.587702]}),
                         '{"a":0,"b":5.9,"c":[2,1794360499.587702]}')


class Snapshot(unittest.TestCase):
    """main() on the trimmed real inputs; must equal what agent-sessions.sh wrote."""

    def test_same_as_old_script(self):
        with open(os.path.join(FIX, "meta.json")) as f:
            meta = json.load(f)
        tmp = tempfile.TemporaryDirectory()
        saved = {k: os.environ.get(k) for k in ("TZ", "DASH_DIR", "JOBS_DB", "AGENT_SESSIONS_NOW", "SANDBOX_AGENT_LOG",
                                                "PROVIDER_LOG", "USAGE_HISTORY")}
        try:
            d = os.path.join(tmp.name, "dash")
            shutil.copytree(os.path.join(FIX, "in"), d)
            logs = os.path.join(FIX, "logs")
            os.environ.update({"TZ": meta["tz"], "DASH_DIR": d, "JOBS_DB": os.path.join(tmp.name, "jobs.db"),
                               "AGENT_SESSIONS_NOW": str(meta["now"]), "SANDBOX_AGENT_LOG": os.path.join(logs, "agent.log"),
                               "PROVIDER_LOG": os.path.join(logs, "provider.log"),
                               "USAGE_HISTORY": os.path.join(logs, "usage-history.json")})
            time.tzset()
            import dashlib
            import jobs_db
            importlib.reload(dashlib)
            mod = importlib.reload(A)
            con = jobs_db.connect()
            with open(os.path.join(d, "pays.json")) as f:
                jobs_db.import_rows(con, json.load(f))
            con.close()
            self.assertEqual(mod.main(), 0)
            for name in ("agent-sessions.json", "agent-snapshots.jsonl"):
                with open(os.path.join(d, name)) as f1, open(os.path.join(FIX, "expected", name)) as f2:
                    self.assertEqual(f1.read(), f2.read(), name)
            self.assertFalse(os.path.exists(os.path.join(d, "collect.err")))
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            time.tzset()
            import dashlib
            importlib.reload(dashlib)
            importlib.reload(A)
            tmp.cleanup()


class SnapshotWithoutSandboxJson(unittest.TestCase):
    def test_open_session_is_recorded_even_without_sandbox_json(self):
        tmp = tempfile.TemporaryDirectory()
        keys = ("DASH_DIR", "JOBS_DB", "AGENT_SESSIONS_NOW", "SANDBOX_AGENT_LOG", "PROVIDER_LOG", "USAGE_HISTORY")
        saved = {k: os.environ.get(k) for k in keys}
        try:
            d = os.path.join(tmp.name, "dash"); os.makedirs(os.path.join(d, "network"))
            log = os.path.join(tmp.name, "agent.log")
            with open(log, "w") as f:
                f.write("darkbloom-sandbox info agent_session_worker_started allocation_id=as-bb session=sbx-22 x=1\n")
            for name, body in (("sandbox-jobs.json", "[]"), ("network/sandbox.json", "{}")):
                with open(os.path.join(d, name), "w") as f:
                    f.write(body)
            hist = os.path.join(tmp.name, "usage.json")
            with open(hist, "w") as f:
                f.write("[]")
            os.environ.update({"DASH_DIR": d, "JOBS_DB": os.path.join(tmp.name, "j.db"), "AGENT_SESSIONS_NOW": str(NOW),
                               "SANDBOX_AGENT_LOG": log, "PROVIDER_LOG": os.path.join(tmp.name, "none.log"), "USAGE_HISTORY": hist})
            import dashlib
            importlib.reload(dashlib)
            mod = importlib.reload(A)
            mod.main()                                        # no sandbox.json at all
            with open(os.path.join(d, "agent-snapshots.jsonl")) as f:
                snaps = [json.loads(l) for l in f if l.strip()]
            self.assertEqual(len(snaps), 1)
            self.assertEqual((snaps[0]["t"], snaps[0]["macos_free"]), (NOW, None))
            self.assertEqual([o.get("alloc") for o in snaps[0]["open"]], ["as-bb"])
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            import dashlib
            importlib.reload(dashlib)
            importlib.reload(A)
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
