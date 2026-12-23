#!/usr/bin/env python3
"""Tests for collect.py's pieces. Run: python3 -m unittest test_collect
The whole run is checked against the old collect.sh by replaying recorded answers ;
these cover the rules one at a time with made-up inputs."""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402,F401
import collect  # noqa: E402

NOW = 1794520000
NEMO, QWEN = "nvidia-nemotron-3.5-super", "EigenLabs/Qwen3.8-27B-4bit-mtp"
CANDS = [NEMO, QWEN]


class Network(unittest.TestCase):
    def test_network_view(self):
        stats = {"model_earnings": {"models": [{"id": "g", "earnings_micro_usd": "7000000"}]},
                 "models": [{"id": "g", "providers": 10}, {"id": "x", "providers": 0}, {"id": "y", "providers": None}],
                 "providers": [{"current_model": "g", "status": "serving"}, {"current_model": "g", "status": "idle"},
                               {"current_model": None, "status": "serving"}]}
        self.assertEqual(collect._network(stats),
                         [{"model": "g", "providers": 10, "serving": 1, "per_mac_day": 0.1},
                          {"model": "x", "providers": 0, "serving": 0, "per_mac_day": 0},
                          {"model": "y", "providers": 0, "serving": 0, "per_mac_day": 0}])       # a missing count reads as 0
        self.assertEqual(collect._network({"providers": []}), [])


class LiveCapacity(unittest.TestCase):
    """Darkbloom's live running/warm counts per model, recorded with each sample (2026-12-09):
    a Mac's single current model undercounted warm Macs (Qwen 4: 42 vs Darkbloom's 80)."""

    CAP = json.dumps({"models": [{"id": "qwen4-35b-a3b", "running_providers": 25, "warm_providers": 80},
                                 {"id": "gemma-4-26b-qat-4bit", "running_providers": 45, "warm_providers": 447},
                                 {"id": "gemma-4-26b-qat-4bit-mlx", "running_providers": 1, "warm_providers": 3},
                                 {"id": "bad", "running_providers": "x", "warm_providers": 3}, None]})

    def test_counts_by_model(self):
        cap = collect._capacity(self.CAP)
        self.assertEqual(collect._cap_for(cap, "qwen4-35b-a3b"), [25, 80])
        self.assertEqual(collect._cap_for(cap, "gemma-4-26b"), [45, 447])      # a short id takes the biggest variant
        self.assertIsNone(collect._cap_for(cap, "bad"))
        self.assertIsNone(collect._cap_for(cap, "missing"))

    def test_unreadable_feed(self):
        for t in (None, "", "not json", "[]", '{"models": 5}'):
            self.assertEqual(collect._capacity(t), {}, t)


class PayFeed(unittest.TestCase):
    def test_remembers_when_pay_last_arrived(self):
        s = collect.earnings_state(None, True, None, NOW)
        self.assertEqual(s, {"ok_at": NOW, "problem": None})
        s = collect.earnings_state(s, False, "refused", NOW + 300)
        s = collect.earnings_state(s, False, "refused", NOW + 600)
        self.assertEqual(s, {"ok_at": NOW, "problem": "refused"})
        self.assertEqual(collect.earnings_state(s, True, None, NOW + 900), {"ok_at": NOW + 900, "problem": None})
        self.assertEqual(collect.earnings_state({"ok_at": "x"}, False, None, NOW)["ok_at"], NOW)

    def test_says_why(self):
        try:
            for code, want in ((401, "refused"), (403, "refused"), (503, "Darkbloom answered HTTP 503"), (None, "Darkbloom didn't answer")):
                collect.HTTP_STATUS["earnings.json"] = code
                self.assertEqual(collect.earnings_problem(None, None), want)
        finally:
            collect.HTTP_STATUS.clear()
        self.assertIn("changed", collect.earnings_problem("{}", {}))


class Switcher(unittest.TestCase):
    def status(self, warm_since):
        # newest last; the second model loaded at warm_since
        return [{"t": NOW - 3600 * 5, "warm": ["gemma"]}, {"t": warm_since, "warm": ["gemma", NEMO]}, {"t": NOW, "warm": ["gemma", NEMO]}]

    def run_sw(self, scores, log=(), warm="gemma, " + NEMO, warm_since=NOW - 3 * 3600):
        return collect._switcher(NOW, warm, CANDS, 1.5, 120.0, 4, [{"scores": scores}], list(log), self.status(warm_since))

    def test_holds_when_already_best(self):
        sw = self.run_sw({NEMO: 0.3, QWEN: 0.1})
        self.assertEqual((sw["action"], sw["why"], sw["loaded_min"]), ("hold", NEMO + " is already the best", 180))

    def test_needs_a_clear_win(self):
        self.assertEqual(self.run_sw({NEMO: 0.2, QWEN: 0.25})["why"], QWEN + " isn't 1.5x better than " + NEMO)
        sw = self.run_sw({NEMO: 0.2, QWEN: 0.5})
        self.assertEqual((sw["action"], sw["why"]), ("switch", QWEN + " pays 0.5/Mac/day vs " + NEMO + " 0.2"))

    def test_dwell_and_daily_limit(self):
        self.assertEqual(self.run_sw({NEMO: 0.2, QWEN: 0.5}, warm_since=NOW - 1800)["why"], NEMO + " loaded 30 min; minimum is 120")
        log = [{"t": NOW - 1000 * i, "dry": False} for i in range(4)] + [{"t": NOW, "dry": True}]
        sw = self.run_sw({NEMO: 0.2, QWEN: 0.5}, log=log)
        self.assertEqual((sw["why"], sw["switches_24h"], sw["last"]["t"]), ("already switched 4 times in 24 h", 4, NOW - 3000))

    def test_nothing_loaded(self):
        sw = self.run_sw({NEMO: 0.2}, warm="gemma")
        self.assertEqual((sw["current"], sw["action"], sw["loaded_min"]), ("", "switch", 0))


class Leaderboard(unittest.TestCase):
    def test_board(self):
        body = '{"updated_at": "x", "entries": [{"rank": 1, "pseudonym": "a", "earnings_micro_usd": 2000000, "work_earnings_micro_usd": 1500000, "reward_earnings_micro_usd": 500000}]}'
        b = collect._leaderboard(body, "24h")
        self.assertEqual(b["top"], [{"rank": 1, "name": "a", "usd": 2.0, "work": 1.5, "reward": 0.5}])
        self.assertEqual(b["cutoff"], {"rank": 1, "usd": 2.0})

    def test_bad_answers_are_skipped(self):
        for body in (None, "", "nope", '{"entries": "x"}', '{"entries": []}',
                     '{"entries": [{"rank": 1, "earnings_micro_usd": null}]}'):
            self.assertIsNone(collect._leaderboard(body, "7d"), body)


class Homelab(unittest.TestCase):
    def test_backups_and_bloom(self):
        today = collect.local("%Y-%m-%d", __import__("time").time())
        rx = ["2026-11-10 03:00:01 received nas-2026-11-10.tgz  12M",
              "2026-11-11 03:00:01 received nas-2026-11-11.tgz  13M",
              "2026-11-11 03:05:00 received pi-2026-11-11.tgz 1.1M"]
        gate = [today + " 09:00:00 status", today + " 09:05:00 refused restart", "2026-11-01 10:00:00 status"]
        bk = {"log": "x", "items": [{"name": "NAS", "prefix": "nas-"}, {"name": "Pi", "prefix": "pi-"}, {"name": "New", "prefix": "none-"}]}
        h = collect._homelab(bk, rx, {"name": "Bloom"}, gate)
        self.assertEqual(h["backups"][0], {"name": "NAS", "at": "2026-11-11 03:00:01", "file": "nas-2026-11-11.tgz", "size": "13M"})
        self.assertEqual(h["backups"][1]["size"], "1.1M")
        self.assertEqual(h["backups"][2], {"name": "New"})
        self.assertEqual((h["helper"]["today"], h["helper"]["refused_today"], h["helper"]["last"]["what"]), (2, 1, "status"))
        self.assertEqual(collect._homelab(None, rx, None, gate), {"backups": [], "helper": None})       # both off


class Watchdog(unittest.TestCase):
    def call(self, manager="ours", sandbox_jobs=0, running=True, eligible=True, earn_ok=True, idle_min=3, stalled=(), last_restart=0):
        return collect.watchdog_decision(NOW, manager, sandbox_jobs, running, eligible, earn_ok, idle_min, list(stalled), last_restart)

    def test_stands_down(self):
        self.assertEqual(self.call(sandbox_jobs=1), ("skip: 1 Darkbloom Sandbox job(s) running; inference is paused on purpose", False))
        self.assertEqual(self.call(manager="bloomgauge", idle_min=500), ("standing down: BloomGauge manages Darkbloom", False))
        self.assertEqual(self.call(eligible=False, idle_min=500)[1], False)
        self.assertEqual(self.call(earn_ok=False, idle_min=500), ("skip: couldn't read earnings", False))

    def test_ok(self):
        self.assertEqual(self.call(), ("ok: last paid job 3 min ago, no stuck models", False))

    def test_restarts_when_stalled_unless_it_just_did(self):
        self.assertEqual(self.call(idle_min=125), ("restart: no paid jobs for 125 min", True))
        self.assertEqual(self.call(idle_min=125, last_restart=NOW - 3600),
                         ("skip: no paid jobs for 125 min, but already restarted within 360 min", False))
        stuck = [{"model": "gemma", "idle_min": 40, "busy": 12}]
        self.assertEqual(self.call(stalled=stuck), ("restart: gemma: no jobs for 40 min while 12 Macs serve it", True))

    def test_watchdog_skips_demand_dip(self):
        # 2026-12-09 ~6 AM: Qwen 4 had 7 of 58 Macs busy network-wide; a restart can't bring jobs back.
        dip = collect.watchdog_decision(NOW, "ours", 0, True, True, True, 150, [], 0, held_busy_pct=12)
        self.assertEqual(dip, ("skip: no paid jobs for 150 min, but only 12% of this model's Macs are busy "
                               "(low demand; a restart won't help)", False))
        self.assertEqual(collect.watchdog_decision(NOW, "ours", 0, True, True, True, 150, [], 0, held_busy_pct=40),
                         ("restart: no paid jobs for 150 min", True))
        self.assertEqual(collect.watchdog_decision(NOW, "ours", 0, True, True, True, 150, [], 0, held_busy_pct=None),
                         ("restart: no paid jobs for 150 min", True))

    def test_held_busy_pct(self):
        net = [{"model": "qwen4-35b-a3b", "providers": 58, "serving": 7, "per_mac_day": 1},
               {"model": "gemma-4-26b-qat-4bit", "providers": 400, "serving": 100, "per_mac_day": 1},
               {"model": "x", "providers": 0, "serving": 0, "per_mac_day": 0}]
        self.assertEqual(collect.held_busy_pct(net, ["qwen4-35b-a3b"]), 12)
        self.assertEqual(collect.held_busy_pct(net, ["qwen4-35b-a3b", "gemma-4-26b-qat-4bit"]), 25)
        self.assertIsNone(collect.held_busy_pct(net, ["x"]))              # no providers: unknown
        self.assertIsNone(collect.held_busy_pct(net, ["missing"]))
        self.assertIsNone(collect.held_busy_pct(None, ["qwen4-35b-a3b"]))


class Repairs(unittest.TestCase):
    G = collect.GEMMA_ID
    Q = "qwen4-35b-a3b"

    def call(self, manager="ours", sandbox_jobs=0, switching=False, running=True, not_serving=False, held=None, last3=None):
        held = held if held is not None else [self.G]
        last3 = last3 if last3 is not None else [{"warm": list(held)}] * 3
        return collect.repair_decision(manager, sandbox_jobs, switching, running, not_serving, held, last3)

    def test_nothing_to_do(self):
        self.assertEqual(self.call(), "")
        self.assertEqual(self.call(held=[self.Q]), "")

    def test_reloads(self):
        self.assertEqual(self.call(not_serving=True), "Darkbloom was refusing new work after an unfinished switch")
        missing = [{"running": True, "warm": []}, {"running": True, "warm": ["other"]}, {"running": True, "warm": None}]
        self.assertEqual(self.call(last3=missing), "Gemma 4 26B wasn't loaded for 10+ min")
        self.assertEqual(self.call(last3=missing[:2]), "")                   # needs 3 checks (~10 min)

    def test_repair_held_missing(self):
        # Handover 2026-12-09: the model the owner chose, not Gemma, is what must stay loaded.
        up = {"running": True, "sandbox": 0}
        self.assertEqual(self.call(held=[self.Q], last3=[dict(up, warm=[])] * 3), "Qwen 4 35B wasn't loaded for 10+ min")
        self.assertEqual(self.call(held=[self.Q], last3=[dict(up, warm=[self.G])] * 3), "Qwen 4 35B wasn't loaded for 10+ min")

    def test_repair_no_held_list(self):
        self.assertEqual(self.call(held=[], last3=[{"warm": []}] * 3), "")
        self.assertEqual(self.call(held=[], not_serving=True), "")          # can't tell what to reload

    def test_repair_waits_after_sandbox(self):
        missing = [{"warm": []}] * 3
        self.assertEqual(self.call(held=[self.Q], sandbox_jobs=1, last3=missing), "")
        self.assertEqual(self.call(held=[self.Q], last3=[{"warm": []}, {"warm": []}, {"warm": [self.Q]}]), "")

    def test_stands_down(self):
        missing = [{"warm": []}] * 3
        for kw in ({"sandbox_jobs": 1}, {"manager": "bloomgauge"}, {"switching": True}, {"running": False}):
            self.assertEqual(self.call(last3=missing, not_serving=True, **kw), "", kw)


class ReviewFixes(unittest.TestCase):
    """Final review of the handover, 2026-12-09."""
    Q = "qwen4-35b-a3b"

    def test_repair_ignores_sandbox_and_down_rows(self):          # C1
        r = lambda last3: collect.repair_decision("ours", 0, False, True, False, [self.Q], last3)
        self.assertEqual(r([{"sandbox": 1, "running": True, "warm": []}] * 2 + [{"sandbox": 0, "running": True, "warm": []}]), "")
        self.assertEqual(r([{"sandbox": 0, "running": False, "warm": []}] * 2 + [{"sandbox": 0, "running": True, "warm": []}]), "")
        self.assertEqual(r([{"sandbox": 0, "running": True, "warm": []}] * 3), "Qwen 4 35B wasn't loaded for 10+ min")

    def test_dip_also_covers_a_stalled_model(self):               # I1
        stuck = [{"model": self.Q, "idle_min": 190, "busy": 7}]
        why, restart = collect.watchdog_decision(NOW, "ours", 0, True, True, True, 190, stuck, 0, held_busy_pct=12)
        self.assertFalse(restart)
        self.assertIn("only 12% of this model's Macs are busy", why)

    def test_no_restart_without_held_list(self):                  # I2
        self.assertEqual(collect.watchdog_decision(NOW, "ours", 0, True, True, True, 500, [], 0, held_known=False),
                         ("skip: can't tell which models you chose (Darkbloom's enabled list is unreadable)", False))

    def test_sandbox_hold_counts_as_a_job(self):                   # I3
        hold = ["Daemon: running", "Not serving: held by add-on io.darkbloom.sandbox (job assigned)"]
        self.assertEqual(collect.sandbox_jobs_from(None, hold), 1)
        self.assertEqual(collect.sandbox_jobs_from({"active": False, "jobs_running": 0}, hold), 1)
        self.assertEqual(collect.sandbox_jobs_from({"active": False, "jobs_running": 2}, []), 2)
        self.assertEqual(collect.sandbox_jobs_from({"active": True, "jobs_running": 0}, []), 1)
        self.assertEqual(collect.sandbox_jobs_from(None, ["Daemon: running"]), 0)

    def test_sandbox_hold_is_not_an_unfinished_switch(self):       # I3
        self.assertFalse(collect.refusing_work(["Not serving: held by add-on io.darkbloom.sandbox (job assigned)"]))
        self.assertTrue(collect.refusing_work(["Not serving: switching models"]))


class HeldModels(unittest.TestCase):
    def test_held_models_parse(self):
        self.assertEqual(collect.held_models("qwen4-35b-a3b"), ["qwen4-35b-a3b"])
        self.assertEqual(collect.held_models("gemma-4-26b-qat-4bit, thinkingmachines/Inkling-2-Mini"),
                         ["gemma-4-26b-qat-4bit", "thinkingmachines/Inkling-2-Mini"])
        for v in ("", "none", "auto-select", None, "two words"):
            self.assertEqual(collect.held_models(v), [], v)


class QAFixes(unittest.TestCase):
    """Found in QA on 2026-11-12."""

    def test_odd_stats_entries(self):
        stats = {"models": [None, {"id": "g", "providers": "12"}, {"id": None}], "providers": [None, 5, {"current_model": "g", "status": "serving"}],
                 "model_earnings": {"models": [None, {"id": "g", "earnings_micro_usd": "x"}]}}
        self.assertEqual(collect._network(stats), [{"model": "g", "providers": 0, "serving": 1, "per_mac_day": 0}])

    def test_leaderboard_with_null_entries(self):
        body = '{"entries": [null, {"rank": 1, "pseudonym": "a", "earnings_micro_usd": 1000000, "work_earnings_micro_usd": 1000000, "reward_earnings_micro_usd": 0}]}'
        self.assertEqual(collect._leaderboard(body, "7d")["cutoff"], {"rank": 1, "usd": 1.0})
        self.assertIsNone(collect._leaderboard('{"entries": [null]}', "7d"))

    def test_garbled_status_lines_skipped(self):
        lines = ['{"t":17945', 'null', '5', '{"t": 100, "warm": []}', '{"no_t": 1}', '{"t": 200, "warm": ["g"]}']
        self.assertEqual([x["t"] for x in collect.dict_lines(lines)], [100, 200])

    def test_damaged_state_file_left_alone(self):
        import tempfile
        d = tempfile.mkdtemp()
        p = os.path.join(d, "unpaid-jobs.json")
        with open(p, "w") as f:
            f.write('[{"id": "a", "completed_at": 1')                # cut off mid-write
        v, ok = collect.load_state(p, [], list)
        self.assertEqual((v, ok), ([], False))
        with open(p) as f:
            self.assertEqual(f.read(), '[{"id": "a", "completed_at": 1')   # not replaced with []
        with open(p, "w") as f:
            f.write('{"not": "a list"}')
        self.assertEqual(collect.load_state(p, [], list), ([], False))
        os.remove(p)
        self.assertEqual(collect.load_state(p, [], list), ([], True))     # missing: the default, written
        with open(p) as f:
            self.assertEqual(f.read().strip(), "[]")

    def test_status_lines_without_a_number_time(self):
        import tempfile
        d = tempfile.mkdtemp()
        p = os.path.join(d, "status.jsonl")
        with open(p, "w") as f:
            f.write('{"t": 100, "warm": []}\n{}\n{"warm": ["x"]}\n{"t": "1794", "warm": ["y"]}\n{"t": 300, "warm": ["g"]}\n')
        e = os.path.join(d, "none.jsonl")
        self.assertIn(300, collect._disruptions(e, e, e, p))

    def test_no_jobs_yet_is_not_a_stall(self):
        why, restart = collect.watchdog_decision(NOW, "ours", 0, True, True, True, 0, [], 0)
        self.assertEqual((why, restart), ("ok: last paid job 0 min ago, no stuck models", False))

    def test_lock_taken_over_from_a_dead_run(self):
        import tempfile, subprocess
        d = tempfile.mkdtemp()
        saved_P, saved_run = collect.P, collect.run
        collect.P = lambda *n: os.path.join(d, *n)
        collect.run = lambda: 7
        try:
            os.mkdir(os.path.join(d, ".collect.lock"))
            dead = subprocess.Popen(["true"]); dead.wait()
            with open(os.path.join(d, ".collect.lock", "pid"), "w") as f:
                f.write(str(dead.pid))
            self.assertEqual(collect.main(), 7)                          # took it over and ran
            self.assertFalse(os.path.exists(os.path.join(d, ".collect.lock")))
            os.mkdir(os.path.join(d, ".collect.lock"))
            with open(os.path.join(d, ".collect.lock", "pid"), "w") as f:
                f.write(str(os.getpid()))                                # held by a live process
            self.assertEqual(collect.main(), 0)                          # skipped, lock untouched
            self.assertTrue(os.path.exists(os.path.join(d, ".collect.lock", "pid")))
        finally:
            collect.P, collect.run = saved_P, saved_run


class Small(unittest.TestCase):
    def test_warm_streak(self):
        r = [{"warm": ["a", "b"]}, {"warm": ["a", "b"]}, {"warm": ["a"]}, {"warm": None}]
        self.assertEqual(collect.warm_streak_start(r, "b"), 2)
        self.assertEqual(collect.warm_streak_start(r, "a"), 3)        # a null warm list counts as not warm
        self.assertEqual(collect.warm_streak_start(r[:2], "a"), 2)

    def test_status_parsing(self):
        st = "darkbloom 0.10.12\nWarm models: a, b\nTraffic: eligible"
        self.assertEqual(collect.status_line(st, "Warm models"), "a, b")
        self.assertEqual(collect.status_line(st, "Missing"), "")
        self.assertEqual(collect.warm_list("none loaded"), [])
        self.assertEqual(collect.jtext(5.0), "5")


if __name__ == "__main__":
    unittest.main()


class UnpaidRecord(unittest.TestCase):
    def test_no_daily_copies(self):
        # 2026-12-09: no more daily copies of unpaid-jobs.json in backups/ (the record
        # itself stays; it's written only after it reads fine).
        with open(collect.__file__) as f:
            src = f.read()
        self.assertNotIn("unpaid-jobs-%s.json", src)
        self.assertNotIn('P("backups"', src)
