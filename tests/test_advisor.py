#!/usr/bin/env python3
"""Tests for advisor.py's rules (the "Why not earning?" checks and the shadow manager).
Run: python3 -m unittest test_advisor. Inputs are made up; build() is pure, so nothing on
the Mac is read."""
import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402,F401
import advisor  # noqa: E402

NOW = 1794520000
GEMMA = "gemma-4-26b-qat-4bit"
NEMO = "nvidia-nemotron-3.5-super"
STATUS_OK = "\n".join(["darkbloom 0.10.12", "Daemon: running (pid 1, up 2h19m)", "Traffic: eligible",
                       "Warm models: " + GEMMA, "Model switch: serving", "Storage check: passed"])
EST = {"estimates": [{"model": GEMMA, "usd_per_hour": 0.094, "loaded": True},
                     {"model": NEMO, "usd_per_hour": 0.05}], "pulse": {"rating": "Quiet"}}


def run(st=STATUS_OK, recent=None, ins=EST, audit=None, ups=None, sandbox=None, jobs=(), stats=None,
        nh=None, rc=(), log=(), manager="bloomgauge", bg=(True, "best", None), update_op="", sb_net=None):
    recent = recent or {"jobs_10m": 300, "jobs_60m": 2000, "last_job_at": NOW - 5, "started_at": NOW - 8000}
    return advisor.build(NOW, st, manager, bg[0], bg[1], bg[2], update_op, recent, ins, audit, ups,
                         sandbox if sandbox is not None else {"state": "ready", "jobs_running": 0},
                         list(jobs), stats, nh, list(rc), list(log), sb_net=sb_net)


def check(out, cid):
    return next((c for c in out["why"]["checks"] if c["id"] == cid), None)


def sb_net(hourly, running, online=93, as_of=None):
    """network/sandbox.json: hourly job counts ending with the current (partial) hour."""
    as_of = NOW if as_of is None else as_of
    start = (as_of // 3600) * 3600 - 3600 * (len(hourly) - 1)
    return {"as_of": as_of, "hosts": {"online": online, "running": 0}, "jobs_running": running,
            "series": {"hourly": {"buckets": [{"start": start + 3600 * i, "jobs": n} for i, n in enumerate(hourly)]}}}


PLANE = {"state": "error", "detail": "Not connected to the plane (cannot reach the plane); it keeps trying"}


class Why(unittest.TestCase):
    def test_all_good(self):
        out = run()
        self.assertEqual(out["why"]["level"], "ok")
        self.assertEqual(out["why"]["headline"], "Earning normally")
        self.assertEqual(check(out, "jobs")["detail"], "300 in the last 10 min, 2000 in the last hour")
        self.assertEqual(out["now"]["version"], "0.10.12")
        self.assertEqual(out["now"]["uptime"], "2h19m")
        self.assertEqual(out["now"]["expected_per_hour"], 0.094)

    def test_darkbloom_outage_is_not_you(self):
        out = run(nh={"status": "down", "since": NOW - 300, "why": "Darkbloom API answering 503", "code": "503"})
        c = check(out, "network")
        self.assertEqual(c["level"], "warn")
        self.assertTrue(c["detail"].startswith("It's not you: Darkbloom API answering 503 since "))
        self.assertEqual(out["why"]["headline"], "Darkbloom itself is having trouble")

    def test_studio_offline_is_bad(self):
        out = run(nh={"status": "down", "since": NOW - 300, "why": "x", "code": "net"})
        self.assertEqual(check(out, "network")["label"], "The Studio is offline")
        self.assertEqual(out["why"]["level"], "bad")

    def test_sandbox_needs_reenrolling(self):
        out = run(sandbox={"state": "error", "detail": "App Attest key unusable"})
        c = check(out, "sandbox_down")
        self.assertIn("Re-enroll", c["fix"])
        self.assertIn("sandbox-reenroll.sh", c["fix"])
        # the add-on's own advice (2026-12-13): don't remove the Mac or uninstall first
        self.assertNotIn("then run darkbloom sandbox uninstall", c["fix"])
        self.assertNotIn("Remove Mac", c["fix"])
        self.assertEqual(c["detail"], "App Attest key unusable")

    def test_sandbox_waiting_for_approval(self):
        self.assertIn("Approve this Mac", check(run(sandbox={"state": "waiting_approval"}), "sandbox_down")["fix"])
        self.assertIsNone(check(run(sandbox={"state": "running", "jobs_running": 1}), "sandbox_down"))

    def test_failed_update_check(self):
        rc = [{"t": NOW - 4000, "kind": "darkbloom", "to": "0.10.12", "started": NOW - 4000, "status": "failed",
               "links": {"cache": {"ok": False, "why": "SSD cache unavailable: unsafe_path"}, "paid": {"ok": True}}}]
        c = check(run(rc=rc), "update_check")
        self.assertEqual(c["label"], "Update to Darkbloom 0.10.12 didn't check out")
        self.assertIn("Cache SSD", c["fix"])
        # a closed failure, or one older than a day, is no longer raised
        self.assertIsNone(check(run(rc=[dict(rc[0], closed=True)]), "update_check"))
        self.assertIsNone(check(run(rc=[dict(rc[0], t=NOW - 90000)]), "update_check"))

    def test_failed_macos_update_points_at_reenroll_script(self):
        rc = [{"t": NOW - 4000, "kind": "macos", "to": "27.3", "started": NOW - 4000, "status": "failed",
               "links": {"sandbox": {"ok": False, "why": "Sandbox: error"}}}]
        c = check(run(rc=rc), "update_check")
        self.assertIn("sandbox-reenroll.sh", c["fix"])
        self.assertNotIn("Remove Mac", c["fix"])
        self.assertNotIn("darkbloom sandbox uninstall", c["fix"])

    def test_update_still_checking(self):
        rc = [{"t": NOW - 1000, "kind": "addon", "to": "1.3.10", "started": NOW - 1000, "status": "checking",
               "links": {"version": {"ok": True}, "paid": {"ok": None}}}]
        c = check(run(rc=rc), "update_check")
        self.assertEqual((c["level"], c["detail"]), ("info", "waiting on paid"))
        self.assertIsNone(check(run(rc=[dict(rc[0], started=NOW - 100)]), "update_check"))   # too early to say

    def test_sandbox_job_pauses_model_work(self):
        st = STATUS_OK.replace("Traffic: eligible", "Traffic: paused").replace("Warm models: " + GEMMA, "Warm models: none loaded")
        out = run(st=st, sandbox={"state": "running", "jobs_running": 1, "active": True})
        self.assertEqual(check(out, "approved")["label"], "Model jobs paused for Sandbox")
        self.assertEqual(check(out, "loaded")["level"], "info")
        self.assertIsNone(check(out, "jobs"))
        self.assertEqual(out["why"]["headline"], "Running a Sandbox job")

    def test_no_jobs_while_others_busy_is_bad(self):
        stats = {"models": [{"id": GEMMA, "providers": 40}],
                 "providers": [{"current_model": GEMMA, "status": "serving"}] * 3}
        out = run(recent={"jobs_10m": 0, "jobs_60m": 4, "last_job_at": NOW - 1800, "started_at": NOW - 9000}, stats=stats)
        c = check(out, "jobs")
        self.assertEqual(c["level"], "bad")
        self.assertEqual(c["detail"], "Last job 30 min ago. Network: Gemma 4 26B: 3 of 40 Macs busy")

    def test_a_quiet_model_is_not_stuck(self):
        # 2026-11-14: 2 of 48 Macs busy used to say "may be stuck, restart"
        stats = {"models": [{"id": GEMMA, "providers": 48}],
                 "providers": [{"current_model": GEMMA, "status": "serving"}] * 2}
        out = run(recent={"jobs_10m": 0, "jobs_60m": 4, "last_job_at": NOW - 720, "started_at": NOW - 9000, "last_model": GEMMA}, stats=stats)
        c = check(out, "jobs")
        self.assertEqual(c["level"], "warn")
        self.assertNotIn("restart", c["fix"].lower())

    def test_demand_drop_on_a_small_model_is_not_stuck(self):
        # 2026-12-09: Qwen 4 went from 53 to 7 of 58 Macs busy; 12 quiet minutes said "restart"
        Q4 = "qwen4-35b-a3b"
        st = STATUS_OK.replace("Warm models: " + GEMMA, "Warm models: " + Q4).replace(GEMMA, Q4)
        stats = {"models": [{"id": Q4, "providers": 58}],
                 "providers": [{"current_model": Q4, "status": "serving"}] * 7}
        rec = {"jobs_10m": 0, "jobs_60m": 9, "last_job_at": NOW - 720, "started_at": NOW - 9000, "last_model": Q4}
        c = check(run(st=st, recent=rec, stats=stats), "jobs")
        self.assertEqual(c["level"], "warn")
        self.assertNotIn("restart", c["fix"].lower())
        # the same quiet network after 30 minutes without a job does count as stuck
        c = check(run(st=st, recent=dict(rec, last_job_at=NOW - 1900), stats=stats), "jobs")
        self.assertEqual(c["level"], "bad")

    def test_no_jobs_yet_after_a_model_switch(self):
        stats = {"models": [{"id": GEMMA, "providers": 48}],
                 "providers": [{"current_model": GEMMA, "status": "serving"}] * 2}
        out = run(recent={"jobs_10m": 0, "jobs_60m": 30, "last_job_at": NOW - 720, "started_at": NOW - 9000,
                          "last_model": "nvidia-nemotron-3.5-super"}, stats=stats)
        c = check(out, "jobs")
        self.assertEqual((c["level"], c["label"]), ("warn", "No jobs yet on the new model"))
        self.assertIn("Switching back", c["fix"])
        self.assertNotIn("restart", c["fix"].lower())

    def test_fresh_status_from_daemon_state(self):
        import advisor
        now = 1794725968
        d = {"written_at": now - 2, "warm_models": [], "load_transition_active": False,
             "addon_hold": {"holds": [{"addon": "io.darkbloom.sandbox", "state": "held", "since_ms": (now - 60) * 1000,
                                       "lease_expires_at_ms": (now + 50) * 1000}]}}
        st = advisor.fresh_status(STATUS_OK, d, now)
        self.assertEqual(advisor.status_line(st, "Warm models"), "none loaded")
        self.assertTrue(advisor.status_line(st, "Not serving").startswith("held by add-on io.darkbloom.sandbox: held since "))
        # the hold ended: the old line goes, the model shows as loaded again
        st2 = advisor.fresh_status(st, dict(d, warm_models=[GEMMA], addon_hold={"holds": []}), now)
        self.assertEqual(advisor.status_line(st2, "Not serving"), "")
        self.assertEqual(advisor.status_line(st2, "Warm models"), GEMMA)
        # a stale or missing file changes nothing
        self.assertEqual(advisor.fresh_status(STATUS_OK, dict(d, written_at=now - 120), now), STATUS_OK)
        self.assertEqual(advisor.fresh_status(STATUS_OK, None, now), STATUS_OK)
        st3 = advisor.fresh_status(STATUS_OK, dict(d, load_transition_active=True, addon_hold={"holds": []}), now)
        self.assertEqual(advisor.status_line(st3, "Model loading"), "yes")

    def test_just_released_hold_is_not_a_refusal(self):
        import advisor
        now = 1794725968
        old = STATUS_OK.replace("Traffic: eligible", "Traffic: paused").replace("Warm models: " + GEMMA, "Warm models: none loaded") + \
            "\nNot serving: held by add-on io.darkbloom.sandbox: held since 2026-11-16T01:08:43Z; lease expires in 40s."
        st = advisor.fresh_status(old, {"written_at": now, "warm_models": [], "addon_hold": {"holds": []}}, now)
        self.assertEqual(advisor.status_line(st, "Sandbox hold just ended"), "yes")
        out = run(st=st, sandbox={"state": "ready", "jobs_running": 0, "active": False})
        self.assertEqual((check(out, "approved")["level"], check(out, "approved")["label"]), ("ok", "Resuming after the Sandbox job"))

    def test_model_reloading_after_sandbox_is_not_bad(self):
        st = STATUS_OK.replace("Warm models: " + GEMMA, "Warm models: none loaded")
        out = run(st=st, sandbox={"state": "ready", "jobs_running": 0, "active": False, "ended_at": NOW - 90})
        self.assertEqual((check(out, "loaded")["level"], check(out, "loaded")["label"]), ("info", "Model reloads after the Sandbox job"))
        out = run(st=st + "\nModel loading: yes", sandbox={"state": "ready", "jobs_running": 0, "active": False})
        self.assertEqual(check(out, "loaded")["label"], "Loading the model")
        out = run(st=st, sandbox={"state": "ready", "jobs_running": 0, "active": False, "ended_at": NOW - 3600})
        self.assertEqual(check(out, "loaded")["level"], "bad")       # still unloaded long after: real

    def test_refusal_reasons(self):
        busy = STATUS_OK.replace("Traffic: eligible", "Traffic: NOT receiving coordinator work: the coordinator is not routing "
                                 "work here: App Attest verification did not complete (verifier_busy)\n  → fix: the coordinator "
                                 "retries on its own; if it persists, run `darkbloom update` and then `darkbloom restart`")
        c = check(run(st=busy), "approved")
        self.assertEqual((c["level"], c["label"]), ("bad", "Waiting on Darkbloom's App Attest check"))
        self.assertIn("(verifier_busy)", c["detail"])
        self.assertNotIn("macOS", c["fix"])
        other = STATUS_OK.replace("Traffic: eligible", "Traffic: NOT receiving coordinator work: something new\n  → fix: try this")
        self.assertEqual(check(run(st=other), "approved")["fix"], "Try this")           # Darkbloom's own advice
        plain = STATUS_OK.replace("Traffic: eligible", "Traffic: NOT receiving coordinator work")
        self.assertIn("macOS approval prompt", check(run(st=plain), "approved")["fix"])

    def test_reconnect_is_not_a_refusal(self):
        new = lambda ago: STATUS_OK.replace("Traffic: eligible", "Traffic: not yet eligible (connected %s ago; registration 5 since "
                                            "the provider started; not authorized so far: app_attest_qualification_required)" % ago)
        c = check(run(st=new("21s")), "approved")
        self.assertEqual((c["level"], c["label"]), ("info", "Reconnecting to Darkbloom"))
        self.assertIn("21s ago", c["detail"])
        self.assertIn("app_attest_qualification_required", c["detail"])
        self.assertNotIn("macOS", c["fix"])
        c = check(run(st=new("25m")), "approved")
        self.assertEqual((c["level"], c["label"]), ("bad", "Not approved since reconnecting"))
        self.assertIn("25 min ago", c["detail"])

    def test_network_wide_drop(self):
        T0 = NOW - 3 * 3600
        def rows(auth_at):
            return [{"t": T0 + k * 300, "m": {}, "n": [1650, auth_at(k)]} for k in range(37)]
        # steady 1,650 for 2 h, then down to 860 at 9:41-like, recovering to 1,440 (87%)
        steady = lambda k: 1650 if k < 25 else {25: 1200, 26: 860, 27: 900, 28: 1100}.get(k, 1440 if k < 33 else 1640)
        fl = advisor.fleet(rows(steady), T0 + 30 * 300)
        self.assertEqual((fl["what"], fl["before"], fl["lowest"], fl["now"], fl["since"]),
                         ("Macs authorized for work", 1650, 860, 1440, T0 + 25 * 300))
        self.assertIsNone(fl.get("ended"))                       # 87% isn't back yet (90%, twice)
        out = run(nh=None)
        self.assertIsNone(check(out, "fleet"))
        out = advisor.build(T0 + 26 * 300, STATUS_OK, "bloomgauge", True, "best", None, "", 
                            {"jobs_10m": 1, "jobs_60m": 1, "last_job_at": NOW, "started_at": NOW - 9000}, EST, None, None,
                            {"state": "ready", "jobs_running": 0}, [], None, None, [], [], None, rows(steady)[:27])
        c = check(out, "fleet")
        self.assertEqual((c["level"], c["label"]), ("warn", "Darkbloom network problem"))
        self.assertIn("1,650 before, 860 at the lowest", c["detail"])
        self.assertIn("(52% back)", c["detail"])
        # back to 1,640: a recovered note for 30 minutes, then nothing
        fl = advisor.fleet(rows(steady), T0 + 36 * 300)
        self.assertEqual(fl["ended"], T0 + 34 * 300)
        self.assertIsNone(advisor.fleet(rows(steady) + [{"t": T0 + k * 300, "m": {}, "n": [1650, 1650]} for k in range(37, 50)],
                                        T0 + 49 * 300))

    def test_network_small_dips_are_ignored(self):
        T0 = NOW - 3 * 3600
        wiggle = [{"t": T0 + k * 300, "m": {}, "n": [1650, 1650 - (k % 3) * 60 - (300 if k == 30 else 0)]} for k in range(37)]
        self.assertIsNone(advisor.fleet(wiggle, T0 + 36 * 300))      # one reading at ~0.78: a blip
        self.assertIsNone(advisor.fleet([{"t": NOW, "m": {}}], NOW))   # old rows without counts
        few = [{"t": NOW - k * 300, "m": {}, "n": [60, 60 if k else 10]} for k in range(30)][::-1]
        self.assertIsNone(advisor.fleet(few, NOW))                    # under 100 Macs: not judged

    def test_darkbloom_down(self):
        out = run(st="Daemon: stopped")
        self.assertEqual(out["why"]["headline"], "Darkbloom isn't running")
        self.assertIsNone(check(out, "approved"))

    def test_unpaid_ups_cache_managers(self):
        out = run(audit={"unexplained_pct": 7.5, "unexplained": 12, "checked": 160},
                  ups={"status": "OB DISCHRG", "charge": 80, "runtime": 1500},
                  st=STATUS_OK.replace("Storage check: passed", "Storage check: failed (volume missing)"),
                  manager="ours")
        self.assertEqual(check(out, "unpaid")["detail"], "7.5% of jobs in the last 2 h had no payment (12 jobs)")
        self.assertEqual(check(out, "ups")["detail"], "UPS 80%, about 25 min left")
        self.assertEqual(check(out, "cache")["level"], "warn")
        self.assertEqual(check(out, "managers")["label"], "BloomGauge is open too")
        self.assertEqual(check(run(manager="ours", bg=(True, "manual", None)), "managers")["level"], "warn")
        self.assertIsNone(check(run(manager="ours", bg=(False, "", None)), "managers"))
        self.assertEqual(check(run(manager="bloomgauge", bg=(False, "", None)), "managers")["label"], "Nobody is managing")

    def test_paid_light_is_green_only_after_a_real_check(self):
        iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
        ok = {"unexplained_pct": 0, "unexplained": 0, "checked": 900, "at": NOW - 300}
        self.assertEqual(check(run(audit=ok), "unpaid")["level"], "ok")
        c = check(run(audit=dict(ok, at=NOW - 7200)), "unpaid")
        self.assertEqual((c["level"], c["label"]), ("info", "Pay hasn't been checked lately"))
        c = check(run(audit=dict(ok, checked=0)), "unpaid")
        self.assertEqual((c["level"], c["label"]), ("info", "No recent jobs to check"))
        # paid jobs but none in Darkbloom's own log: the check is broken (its log moved 2026-12-21)
        paid = [{"model": GEMMA, "amount_micro_usd": 100, "created_at": iso(NOW - 3600)}] * 25
        self.assertEqual(check(run(audit=dict(ok, checked=0), jobs=paid), "unpaid")["level"], "warn")
        other = [{"model": m, "amount_micro_usd": 100, "created_at": iso(NOW - 3600)} for m in ("base_reward", "sandbox:linux")] * 25
        self.assertEqual(check(run(audit=dict(ok, checked=0), jobs=other), "unpaid")["level"], "info")

    def test_pay_data_that_stops_arriving(self):
        f = lambda ago, problem: advisor.pay_feed_check({"ok_at": NOW - ago, "problem": problem}, NOW)
        self.assertIsNone(advisor.pay_feed_check(None, NOW))
        self.assertIsNone(f(9000, None))
        self.assertIsNone(f(600, "Darkbloom didn't answer"))                    # a blip
        self.assertEqual(f(1200, "Darkbloom didn't answer")["level"], "info")
        self.assertEqual(f(2700, "Darkbloom didn't answer")["level"], "warn")
        c = f(1200, "refused")
        self.assertEqual((c["id"], c["level"]), ("pay_gap", "warn"))
        self.assertIn("darkbloom login", c["fix"])
        self.assertEqual(f(1200, "the job database couldn't be written (disk full)")["level"], "warn")

    def test_audit_says_how_far_back_it_looked(self):
        # Darkbloom keeps only ~1.7 h of local history, so the audit reports what it covered
        out = run(audit={"unexplained_pct": 1.2, "unexplained": 2, "checked": 900, "window_min": 74})
        self.assertEqual(check(out, "unpaid")["detail"], "1.2% unpaid in the last 1 h 14 min")
        self.assertEqual(advisor.audit_window({"window_min": 120}), "2 h")
        self.assertEqual(advisor.audit_window({}), "2 h")
        self.assertEqual(advisor.audit_window({"window_min": 45}), "45 min")

    def test_paid_last_hour_skips_base_rewards(self):
        iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))
        jobs = [{"model": GEMMA, "amount_micro_usd": 50000, "created_at": iso(NOW - 60)},
                {"model": "base_reward", "amount_micro_usd": 999999, "created_at": iso(NOW - 60)},
                {"model": GEMMA, "amount_micro_usd": 70000, "created_at": iso(NOW - 4000)}]
        self.assertEqual(run(jobs=jobs)["now"]["paid_60m"], 0.05)


class PipelineHealth(unittest.TestCase):
    def test_pipeline_problems_are_checks(self):
        h = {"db_problem": "The job history database can't be read (file is not a database)",
             "pay_gap": {"jobs": 412, "usd": 0.0137}, "stale": ["insights"]}
        out = advisor.build(NOW, STATUS_OK, "bloomgauge", True, "best", None, "", {"jobs_10m": 1, "jobs_60m": 9, "last_job_at": NOW, "started_at": NOW - 9000},
                            EST, None, None, {"state": "ready", "jobs_running": 0}, [], None, None, [], [], h)
        ids = [c["id"] for c in out["why"]["checks"]]
        self.assertEqual([i for i in ids if i in ("history", "pay_gap", "stale")], ["history", "pay_gap", "stale"])
        gap = [c for c in out["why"]["checks"] if c["id"] == "pay_gap"][0]
        self.assertIn("412 more jobs ($0.014)", gap["detail"])
        self.assertEqual(check(run(), "pay_gap"), None)                         # nothing when healthy

    def test_combo_costing_pay_is_a_check(self):
        h = {"combo": {"since": NOW - 7200, "main": GEMMA, "others": ["thinkingmachines/Inkling-2-Mini"], "hours": 3,
                       "ratio": 1.4, "baseline": 3.2, "pay_h": 0.09, "expected_alone_h": 0.21}}
        out = advisor.build(NOW, STATUS_OK, "bloomgauge", True, "best", None, "", {"jobs_10m": 1, "jobs_60m": 9, "last_job_at": NOW, "started_at": NOW - 9000},
                            EST, None, None, {"state": "ready", "jobs_running": 0}, [], None, None, [], [], h)
        c = check(out, "combo")
        self.assertEqual(c["level"], "warn")
        self.assertIn("Inkling", c["detail"]); self.assertIn("3 model hours", c["detail"])
        self.assertIn("On Control, switch to Gemma 4 26B alone", c["fix"])
        self.assertEqual(check(run(), "combo"), None)                           # nothing without an alert

    def test_null_stats_entries_and_odd_ups(self):
        out = run(stats={"providers": [None, {"current_model": GEMMA, "status": "serving", "chip": "Apple M5 Max"}], "models": [None, 3]},
                  ups={"status": 5, "runtime": "x"})
        self.assertIsNone(check(out, "ups"))
        out = run(stats={"providers": None}, ups={"status": "OB", "runtime": "x", "charge": 80})
        self.assertIn("about 0 min left", check(out, "ups")["detail"])
        self.assertIsNotNone(run(stats=[1, 2], ups=["x"]))

    def test_unpaid_record_problem_is_a_check(self):
        out = advisor.build(NOW, STATUS_OK, "bloomgauge", True, "best", None, "", {"jobs_10m": 1, "jobs_60m": 9, "last_job_at": NOW, "started_at": NOW - 9000},
                            EST, None, None, {"state": "ready", "jobs_running": 0}, [], None, None, [], [],
                            {"unpaid_problem": "The unpaid-jobs record can't be read"})
        self.assertEqual(check(out, "unpaid_record")["level"], "warn")

    def test_odd_sandbox_state_and_checks_file(self):
        out = run(sandbox={"state": 5, "jobs_running": 0}, rc={"not": "a list"})
        self.assertEqual(check(out, "sandbox_down")["detail"], "Sandbox state: 5")


class Shadow(unittest.TestCase):
    def test_keeps_the_best_model(self):
        s = run()["shadow"]
        self.assertEqual(s["pick"], GEMMA)
        self.assertEqual(s["why"], "Gemma 4 26B already pays most (~$0.094/h)")

    def test_switches_only_for_a_clear_win(self):
        ins = {"estimates": [{"model": GEMMA, "usd_per_hour": 0.094}, {"model": NEMO, "usd_per_hour": 0.11}]}
        s = run(ins=ins)["shadow"]
        self.assertEqual(s["pick"], GEMMA)
        self.assertIn("isn't clearly better", s["why"])
        ins["estimates"][1]["usd_per_hour"] = 0.2
        s = run(ins=ins)["shadow"]
        self.assertEqual((s["pick"], s["why"]), (NEMO, "switch: Nemotron 3.5 Super ~$0.2/h vs Gemma 4 26B ~$0.094/h"))

    def test_waits_after_a_recent_change(self):
        ins = {"estimates": [{"model": GEMMA, "usd_per_hour": 0.094}, {"model": NEMO, "usd_per_hour": 0.2}]}
        log = [{"t": NOW - 3600, "pick": NEMO}, {"t": NOW - 600, "pick": GEMMA}]
        s = run(ins=ins, log=log)["shadow"]
        self.assertEqual(s["pick"], GEMMA)
        self.assertEqual(s["why"], "would like Nemotron 3.5 Super, but picked Gemma 4 26B only 10 min ago")
        self.assertEqual(s["changes_24h"], 1)

    def test_agreement_with_bloomgauge(self):
        s = run(bg=(True, "best", {"updated": NOW - 5.5, "model": GEMMA, "target": None, "phase": "watching", "reason": "r"}))["shadow"]
        self.assertEqual((s["agree"], s["bloomgauge"]["model"], s["bloomgauge"]["at"]), (True, GEMMA, NOW - 6))
        self.assertEqual(s["agree_pct_24h"], 100)
        self.assertTrue(s["entry"]["same"])                                        # exactly our pick
        s = run(bg=(True, "best", {"updated": NOW, "model": GEMMA, "target": '@combo:["%s","%s"]' % (GEMMA, NEMO), "phase": "watching", "reason": "r"}))["shadow"]
        self.assertEqual((s["entry"]["agree"], s["entry"]["same"]), (True, False))  # a pair that includes ours: agrees, not the same
        # as in the jq version: an empty target is "no pick" (it doesn't fall back to model)
        s = run(bg=(True, "best", {"updated": NOW, "model": GEMMA, "target": "", "phase": "watching", "reason": "r"}))["shadow"]
        self.assertIsNone(s["agree"])

    def test_a_model_not_run_lately_is_never_picked(self):           # audit, 2026-12-23
        ins = {"estimates": [{"model": NEMO, "usd_per_hour": 0.9, "tested": False}, {"model": GEMMA, "usd_per_hour": 0.094, "tested": True}]}
        s = run(ins=ins, log=[{"t": NOW - 90000, "pick": NEMO}])["shadow"]        # nor kept: back to what's loaded
        self.assertEqual(s["pick"], GEMMA)
        self.assertIn("not compared, too few recent hours here: Nemotron 3.5 Super", s["why"])
        ins["estimates"][1]["tested"] = False
        self.assertEqual(run(ins=ins)["shadow"]["why"], "no model has enough recent hours here to compare")

    def test_when_we_manage_the_pick_is_compared_with_what_runs(self):   # 2026-12-23
        s = run(manager="ours", bg=(False, "", {"updated": NOW, "model": NEMO, "target": None}))["shadow"]
        self.assertEqual((s["bloomgauge"], s["entry"]["bg"], s["entry"]["same"]), (None, GEMMA, True))   # BloomGauge's old choice is ignored

    def test_no_estimates(self):
        self.assertEqual(run(ins={})["shadow"]["why"], "no estimates yet")


class Peers(unittest.TestCase):
    def test_macs_like_mine(self):
        p = [{"chip": "Apple M5 Max", "current_model": GEMMA, "status": "serving", "memory_gb": 128},
             {"chip": "Apple M5 Max", "current_model": GEMMA, "status": "idle", "memory_gb": 64},
             {"chip": "Apple M5 Max", "current_model": "", "status": "idle", "memory_gb": 128},
             {"chip": "Apple M3 Ultra", "current_model": GEMMA, "status": "serving", "memory_gb": 512}]
        peers = run(stats={"providers": p})["peers"]
        self.assertEqual((peers["count"], peers["serving"], peers["same_memory"]), (3, 1, 2))
        self.assertEqual(peers["by_model"], [{"model": GEMMA, "macs": 2, "serving": 1}])

    def test_busy_counts_and_every_model_kept(self):
        # "busy" is Darkbloom's other working status; a model with few Max Macs must still be listed
        # so Home can show its share (2026-12-09: Qwen 4 was 7th and dropped off).
        p = [{"chip": "Apple M5 Max", "current_model": f"m{i}", "status": "online"} for i in range(7) for _ in range(7 - i)]
        p += [{"chip": "Apple M5 Max", "current_model": "m6", "status": "busy"}]
        bm = {b["model"]: b for b in run(stats={"providers": p})["peers"]["by_model"]}
        self.assertEqual(len(bm), 7)
        self.assertEqual((bm["m6"]["macs"], bm["m6"]["serving"]), (2, 1))



class SandboxNetwork(unittest.TestCase):
    def test_whole_network_down_is_not_you(self):
        net = sb_net([600, 700, 650, 900, 350, 80, 0], running=0)
        c = check(run(sandbox=PLANE, sb_net=net), "sandbox_down")
        self.assertEqual(c["label"], "Darkbloom's Sandbox server is down")
        self.assertIn("It's not you", c["detail"])
        self.assertIn("93 Macs", c["detail"])
        self.assertIn("Don't run darkbloom sandbox setup", c["fix"])

    def test_stale_stats_after_the_drop_still_count(self):
        net = sb_net([600, 700, 650, 900, 350, 80, 0], running=0, as_of=NOW - 3600)
        c = check(run(sandbox=PLANE, sb_net=net), "sandbox_down")
        self.assertEqual(c["label"], "Darkbloom's Sandbox server is down")
        self.assertIn("stopped updating", c["detail"])

    def test_others_still_busy_means_this_studio(self):
        net = sb_net([600, 700, 650, 900, 700, 650, 300], running=40)
        c = check(run(sandbox=PLANE, sb_net=net), "sandbox_down")
        self.assertEqual(c["label"], "Sandbox can't take jobs")
        self.assertIn("so it's likely this Studio", c["fix"])

    def test_quiet_network_is_not_an_outage(self):
        # a slow night (a few jobs an hour) with nothing running is not "down"
        net = sb_net([10, 5, 8, 3, 6, 4, 0], running=0)
        c = check(run(sandbox=PLANE, sb_net=net), "sandbox_down")
        self.assertEqual(c["label"], "Sandbox can't take jobs")
        self.assertEqual(advisor.sandbox_net(net, NOW)["down"], False)
        self.assertNotIn("Other Macs", c["fix"])   # nothing running elsewhere: don't blame the Studio

    def test_server_down_after_a_quiet_stretch(self):
        # 2026-12-08: hours of 0-25 jobs, then the server died and its stats froze at 0 running.
        # "usual" was under 50, so only the frozen stats show it's Darkbloom's side.
        net = sb_net([75, 0, 1, 25, 0, 67, 0], running=0, as_of=NOW - 3600)
        self.assertEqual(advisor.sandbox_net(net, NOW)["down"], True)
        c = check(run(sandbox=PLANE, sb_net=net), "sandbox_down")
        self.assertEqual(c["label"], "Darkbloom's Sandbox server is down")
        self.assertIn("stopped updating", c["detail"])
        self.assertNotIn("Other Macs", c["fix"])

    def test_approval_and_missing_stats_unchanged(self):
        net = sb_net([600, 700, 650, 900, 350, 80, 0], running=0)
        self.assertIn("Approve this Mac", check(run(sandbox={"state": "waiting_approval"}, sb_net=net), "sandbox_down")["fix"])
        c = check(run(sandbox=PLANE), "sandbox_down")
        self.assertIn("run darkbloom sandbox status on the Studio", c["fix"])
        self.assertNotIn("Other Macs", c["fix"])
        self.assertIsNone(advisor.sandbox_net({"as_of": "x"}, NOW))
        self.assertIsNone(check(run(sb_net=net), "sandbox_down"))

def net_stats(serving, offering=58, model=GEMMA):
    """network stats with `serving` of `offering` Macs serving the model."""
    return {"models": [{"id": model, "providers": offering}],
            "providers": [{"current_model": model, "status": "serving" if i < serving else "idle"} for i in range(offering)]}


class Demand(unittest.TestCase):
    # Health grid (2026-12-09): how busy your model is across the network, as its own check.
    # ok or info only: a quiet network is not a fault.
    def test_demand_busy_network(self):
        c = check(run(stats=net_stats(20)), "demand")
        self.assertEqual(c["level"], "ok")
        self.assertIn("20 of 58 Macs busy", c["detail"])

    def test_demand_quiet_network(self):
        c = check(run(stats=net_stats(3)), "demand")
        self.assertEqual((c["level"], c["label"]), ("info", "Your model is quiet on the network"))

    def test_demand_never_changes_the_pill(self):
        import pages
        self.assertEqual(pages.pill_and_problems(run(stats=net_stats(3))["why"]["checks"])[0]["level"], "ok")

    def test_no_demand_check_without_a_model(self):
        st = STATUS_OK.replace("Warm models: " + GEMMA, "Warm models: none loaded")
        self.assertIsNone(check(run(st=st, stats=net_stats(20)), "demand"))


class HealthGridReview(unittest.TestCase):
    # Fresh review of the health grid (2026-12-09): no light may be green without a reading.
    def test_sandbox_ready_is_a_reading(self):
        c = check(run(sandbox={"state": "ready", "jobs_running": 0}), "sandbox")
        self.assertEqual((c["level"], c["label"]), ("ok", "Sandbox ready"))

    def test_no_sandbox_status_no_sandbox_check(self):
        out = advisor.build(NOW, STATUS_OK, "bloomgauge", True, "best", None, "", {"jobs_10m": 300, "jobs_60m": 2000, "last_job_at": NOW - 5, "started_at": NOW - 8000},
                            EST, None, None, None, [], None, None, [], [])
        self.assertIsNone(check(out, "sandbox"))
        self.assertIsNone(check(run(sandbox={"state": "", "jobs_running": 0}), "sandbox"))   # empty state says nothing

    def test_demand_agrees_with_the_jobs_check(self):
        # 7 of 58 busy and 40 quiet minutes: the jobs check says other Macs are getting jobs
        # (bad, restart); demand must not call the same network quiet.
        recent = {"jobs_10m": 0, "jobs_60m": 0, "last_job_at": NOW - 2400, "started_at": NOW - 8000}
        out = run(stats=net_stats(7), recent=recent)
        self.assertEqual(check(out, "jobs")["level"], "bad")
        self.assertEqual(check(out, "demand")["level"], "ok")

    def test_stale_feeds_are_darkbloom_not_the_dashboard(self):
        h = {"stale": ["Darkbloom's network feeds"]}
        out = advisor.build(NOW, STATUS_OK, "bloomgauge", True, "best", None, "", {"jobs_10m": 1, "jobs_60m": 9, "last_job_at": NOW, "started_at": NOW - 9000},
                            EST, None, None, {"state": "ready", "jobs_running": 0}, [], None, None, [], [], h)
        self.assertIsNone(check(out, "stale"))
        c = check(out, "feeds")
        self.assertEqual((c["level"], c["label"]), ("info", "Darkbloom's public feeds aren't answering"))


class HealthGridMinors(unittest.TestCase):
    # Deferred minors from the health grid review (2026-12-09): Power and Cache drive only
    # green on a reading; demand per model when two are loaded.
    def test_wall_power_is_a_reading(self):
        c = check(run(ups={"t": NOW - 60, "status": "OL", "charge": 100, "runtime": 3175}), "ups")
        self.assertEqual((c["level"], c["label"]), ("ok", "On wall power"))
        self.assertIn("UPS 100%", c["detail"])

    def test_old_or_missing_ups_reading_says_nothing(self):
        self.assertIsNone(check(run(ups={"t": NOW - 3600, "status": "OL", "charge": 100}), "ups"))
        self.assertIsNone(check(run(ups=None), "ups"))

    def test_storage_passed_is_a_reading(self):
        c = check(run(), "cache")                      # STATUS_OK has "Storage check: passed"
        self.assertEqual((c["level"], c["label"]), ("ok", "Cache drive passed Darkbloom's check"))

    def test_no_storage_line_no_cache_check(self):
        st = STATUS_OK.replace("\nStorage check: passed", "")
        self.assertIsNone(check(run(st=st), "cache"))

    # 0.10.24 dropped the storage line from `darkbloom status`; `darkbloom cache status` still
    # prints it, so the light reads that (2026-12-09)
    CACHE_ST = "Cache directory: /Volumes/Cache SSD/provider-cache/darkbloom/kv3\nDaily write limit: 50.0 GB per rolling day\nStorage check: passed"

    def test_storage_from_cache_status(self):
        st = STATUS_OK.replace("\nStorage check: passed", "")
        out = advisor.build(NOW, st, "ours", False, "", None, "", {"jobs_10m": 300, "jobs_60m": 2000, "last_job_at": NOW - 5, "started_at": NOW - 8000},
                            EST, None, None, {"state": "ready", "jobs_running": 0}, [], None, None, [], [], cache_st=self.CACHE_ST)
        self.assertEqual(check(out, "cache")["level"], "ok")

    def test_storage_problem_from_cache_status(self):
        st = STATUS_OK.replace("\nStorage check: passed", "")
        out = advisor.build(NOW, st, "ours", False, "", None, "", {"jobs_10m": 300, "jobs_60m": 2000, "last_job_at": NOW - 5, "started_at": NOW - 8000},
                            EST, None, None, {"state": "ready", "jobs_running": 0}, [], None, None, [], [],
                            cache_st=self.CACHE_ST.replace("passed", "failed (volume missing)"))
        self.assertEqual(check(out, "cache")["level"], "warn")

    def test_status_storage_line_wins(self):
        out = advisor.build(NOW, STATUS_OK, "ours", False, "", None, "", {"jobs_10m": 300, "jobs_60m": 2000, "last_job_at": NOW - 5, "started_at": NOW - 8000},
                            EST, None, None, {"state": "ready", "jobs_running": 0}, [], None, None, [], [],
                            cache_st=self.CACHE_ST.replace("passed", "failed (volume missing)"))
        self.assertEqual(check(out, "cache")["level"], "ok")

    def test_two_models_one_quiet(self):
        st = STATUS_OK.replace("Warm models: " + GEMMA, "Warm models: " + GEMMA + ", " + NEMO)
        stats = net_stats(20)
        q = net_stats(1, offering=30, model=NEMO)
        stats = {"models": stats["models"] + q["models"], "providers": stats["providers"] + q["providers"]}
        c = check(run(st=st, stats=stats), "demand")
        self.assertEqual(c["level"], "info")
        self.assertIn("quiet on Nemotron", c["label"])
        self.assertIn("busy on Gemma", c["label"])


class Staleness(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.d = tempfile.mkdtemp()
        old = advisor.DIR
        advisor.DIR = self.d
        self.addCleanup(setattr, advisor, "DIR", old)

    def test_collector_and_feeds_can_be_stale(self):
        os.makedirs(os.path.join(self.d, "network"))
        for f in ("stats.json", "network/capacity.json"):
            p = os.path.join(self.d, f)
            open(p, "w").write("{}")
            os.utime(p, (NOW - 1500, NOW - 1500))
        got = advisor.helper_staleness(NOW)
        self.assertIn("collector", got)
        self.assertIn("Darkbloom's network feeds", got)

    def test_network_check_can_be_stale(self):
        p = os.path.join(self.d, "network-health.json")
        open(p, "w").write("{}")
        os.utime(p, (NOW - 1500, NOW - 1500))
        self.assertIn("network check", advisor.helper_staleness(NOW))

    def test_missing_feed_file_is_not_stale(self):
        self.assertEqual(advisor.helper_staleness(NOW), [])


class WindowServerLeak(unittest.TestCase):
    """The 2026-12-10 logout: WindowServer killed at ~306k Mach ports after 28 days."""

    def ws_check(self, ws):
        out = advisor.build(NOW, STATUS_OK, "bloomgauge", True, "best", None, "",
                            {"jobs_10m": 300, "jobs_60m": 2000, "last_job_at": NOW - 5, "started_at": NOW - 8000},
                            EST, None, None, {"state": "ready", "jobs_running": 0}, [], None, None, [], [], ws=ws)
        return check(out, "windowserver"), out

    def test_fresh_start_is_healthy(self):
        c, out = self.ws_check({"pid": 9, "first_t": NOW - 600, "first_ports": 2400, "t": NOW, "ports": 2500})
        self.assertEqual(c["level"], "ok")
        self.assertIn("2,500 handles used", c["detail"])
        self.assertNotIn("rate", c["detail"])           # under 6 h of readings: no estimate yet

    def test_restart_advice_mentions_sandbox_reapproval(self):
        c, out = self.ws_check({"pid": 9, "first_t": NOW - 600, "first_ports": 2400, "t": NOW, "ports": 260000})
        self.assertIn("sandbox-reenroll.sh", c["fix"])
        self.assertNotIn("kickstart", c["fix"])

    def test_last_nights_leak_rate_warns_a_week_ahead(self):
        # 7.5 ports a minute, 22 days in: ~240k, about 5.5 days left
        c, out = self.ws_check({"pid": 9, "first_t": NOW - 22 * 86400, "first_ports": 2500, "t": NOW,
                                "ports": 2500 + int(7.5 * 1440 * 22)})
        self.assertEqual(c["level"], "warn")
        self.assertIn("in about 6 days", c["detail"])
        self.assertIn("Restart the Studio", c["fix"])

    def test_near_the_limit_is_bad_and_leads(self):
        c, out = self.ws_check({"pid": 9, "first_t": NOW - 27 * 86400, "first_ports": 2500, "t": NOW, "ports": 296000})
        self.assertEqual(c["level"], "bad")
        self.assertIn("within a day", c["detail"])

    def test_no_reading_adds_no_check(self):
        c, out = self.ws_check(None)
        self.assertIsNone(c)

    def test_reading_resets_on_new_pid(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "ws.json")
            with open(p, "w") as fh:
                json.dump({"pid": 1, "first_t": 5, "first_ports": 100}, fh)
            ws = advisor.windowserver_ports(NOW, path=p)
            if ws:                                     # top found a WindowServer (not on a headless runner)
                self.assertNotEqual(ws["pid"], 1)
                self.assertEqual(ws["first_t"], NOW)


if __name__ == "__main__":
    unittest.main()
