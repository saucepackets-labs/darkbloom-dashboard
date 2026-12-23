#!/usr/bin/env python3
"""Tests for settings.py, and for a Mac with no settings at all: it only watches. Run: python3 -m unittest test_settings"""
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import testenv  # noqa: E402,F401
import advisor  # noqa: E402
import collect  # noqa: E402
import settings  # noqa: E402


class Base(unittest.TestCase):
    def use(self, body):
        """Run on this settings file (a dict, raw text, or None for no file)."""
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        p = os.path.join(d.name, "settings.json")
        if body is not None:
            with open(p, "w") as f:
                f.write(body if isinstance(body, str) else json.dumps(body))
        m = mock.patch.dict(os.environ, DASH_SETTINGS=p, DASH_DIR=d.name)
        m.start()
        self.addCleanup(m.stop)
        return d.name


class Settings(Base):
    def test_no_file_is_watch_only_and_not_a_problem(self):
        self.use(None)
        self.assertIsNone(settings.problem())
        self.assertEqual((settings.manager(), settings.get("users"), settings.get("drives")), ("off", [], []))
        p = settings.for_page()
        self.assertEqual(p["addons"], {"control": False, "ups": False, "backups": False, "helper": False})
        self.assertTrue(p["name"] and p["hardware"])

    def test_a_broken_file_turns_everything_off_and_says_so(self):
        for body in ("{", "[]", '"x"', "[" * 30000):
            d = self.use(body)
            with open(os.path.join(d, "manager"), "w") as f:
                f.write("ours")
            self.assertEqual(settings.manager(), "off", body[:9])
            self.assertTrue(settings.problem(), body[:9])

    def test_a_typo_cannot_switch_control_on(self):
        for v in ("true", 1, "yes", {"on": True}, [True], False, None):
            self.use({"addons": {"control": v}})
            self.assertEqual(settings.manager(), "off", v)
        self.use({"addons": {"control": True}})
        self.assertEqual(settings.manager(), "ours")

    def test_wrong_kinds_are_named_and_left_at_their_default(self):
        self.use({"name": 5, "users": ["a@b", 3, ""], "address": "javascript:alert(1)", "local_view": "no", "nmae": "x", "memory_gb": True,
                  "drives": [{"key": "external", "name": "A", "path": "/Volumes/A"}, {"key": "x"}, {"key": "external", "name": "B", "path": "../b"}],
                  "addons": {"ups": {}, "backups": {"log": "x", "items": []}, "helper": {}, "extra": True}})
        self.assertEqual((settings.get("users"), settings.get("address"), settings.get("local_view")), (["a@b"], None, True))
        self.assertEqual([d["name"] for d in settings.get("drives")], ["A"])
        self.assertIsNone(settings.addon("backups"))
        for k in ("name", "users", "address", "local_view", "nmae", "memory_gb", "drives", "addons.ups.max_watts", "addons.backups", "addons.helper", "extra"):
            self.assertIn(k, settings.problem())

    def test_a_change_is_picked_up_without_a_restart(self):
        d = self.use({"name": "One"})
        self.assertEqual(settings.name(), "One")
        with open(os.path.join(d, "settings.json"), "w") as f:
            f.write('{"name": "Another"}')
        self.assertEqual(settings.name(), "Another")

    def test_the_page_never_gets_logins_or_paths(self):
        t = json.dumps(settings.for_page())
        for secret in ("owner@example.com", "/Volumes", "receive.log", "example-otter"):
            self.assertNotIn(secret, t)

    def test_shell_scripts_read_one_value(self):
        get = lambda k: subprocess.run([sys.executable, os.path.join(testenv.CODE, "settings.py"), "get", k], capture_output=True, text=True).stdout.strip()
        self.assertEqual([get(k) for k in ("addons.control", "service_prefix", "addons.nope", "nope.deeper")], ["true", "dev.example", "", ""])


class OnlyWatching(Base):
    """A Mac without the control add-on must never restart Darkbloom or load a model."""

    def test_watchdog_and_repairs_do_nothing(self):
        kw = dict(held_busy_pct=90, held_known=True)
        args = (0, True, True, True, 9999, [{"model": "m", "idle_min": 999, "busy": 50}], 0, 120, 360)
        now = 1.8e9
        self.assertTrue(collect.watchdog_decision(now, "ours", *args, **kw)[1])
        for m in ("off", "", "anything"):
            self.assertEqual(collect.watchdog_decision(now, m, *args, **kw)[1], False, m)
            self.assertEqual(collect.repair_decision(m, 0, False, True, True, ["m"], []), "", m)

    def test_checks_for_missing_parts_stay_away(self):
        self.use({"sandbox": False})
        now = int(time.time())
        st = "Daemon: running (pid 1, up 1h)\nTraffic: eligible for coordinator work\nWarm models: gemma-4-26b-qat-4bit\n"
        out = advisor.build(now, st, "off", True, "manual", None, "", {"jobs_10m": 1, "jobs_60m": 9, "last_job_at": now, "started_at": now - 99}, None, None,
                            {"t": now, "status": "OB", "charge": 50}, {"state": "not installed"}, [], None, None, [], [])
        ids = {c["id"] for c in out["why"]["checks"]}
        self.assertFalse(ids & {"ups", "sandbox", "sandbox_down", "sandbox_pay", "managers", "settings"}, ids)

    def test_a_settings_problem_is_a_check(self):
        self.use("{")
        out = advisor.build(int(time.time()), "", "off", False, "", None, "", {"jobs_10m": 0, "jobs_60m": 0, "last_job_at": None, "started_at": None}, None, None, None, None,
                            [], None, None, [], [])
        self.assertIn("settings", {c["id"] for c in out["why"]["checks"]})


class FirstMinutes(Base):
    def test_a_new_install_is_not_called_stuck(self):
        self.use({"sandbox": False})
        now = int(time.time())
        st = "Daemon: running (pid 1, up 1h)\nTraffic: eligible for coordinator work\nWarm models: gemma-4-26b-qat-4bit\n"
        for last, want in ((None, ("info", "No jobs seen yet")), (now - 7200, ("warn", "No jobs in the last 10 min"))):
            out = advisor.build(now, st, "off", True, "manual", None, "", {"jobs_10m": 0, "jobs_60m": 0, "last_job_at": last, "started_at": now - 9999}, None, None,
                                None, {"state": "not installed"}, [], None, None, [], [])
            self.assertEqual([(c["level"], c["label"]) for c in out["why"]["checks"] if c["id"] == "jobs"], [want])


    def test_pay_from_before_the_install_is_not_missed(self):
        import collect
        with mock.patch.object(collect.jobs_db, "connect"), mock.patch.object(collect, "ours_counted", return_value=(1000, 5000000)):
            tot = {"count": 90000, "micro_usd": 450000000}
            note = {"at": 7, "jobs": 89000, "micro_usd": 445000000}
            self.assertEqual(collect.pay_before_install({}, tot, 7), (True, note))
            self.assertEqual(collect.pay_before_install({}, None, 7), (True, None))                       # no answer yet: next time
            self.assertEqual(collect.pay_before_install({"new_install": True, "before_install": None}, tot, 7), (True, note))
            self.assertEqual(collect.pay_before_install({"new_install": True, "before_install": note}, dict(tot, count=99000), 9), (True, note))
            self.assertEqual(collect.pay_before_install({"at": 1, "jobs_max": 5}, tot, 7), (False, None))  # an older install keeps its check

    def test_the_install_note_survives_the_whole_run(self):       # run() once reused the name
        import inspect
        import re
        import collect
        body = inspect.getsource(collect.run)
        for n in ("new_install", "before_install"):
            self.assertEqual(len(re.findall(r"(?m)^\s*(?:\w+, *)*%s\b[^=\n(]*=[^=]" % n, body)), 1, n)

    def test_no_switch_line_is_not_a_switch(self):
        self.use({"sandbox": False})
        for extra, want in (("", 0), ("Model switch: loading x\n", 1), ("Model switch: serving; 0 unfinished\n", 0)):
            st = "Daemon: running (pid 1, up 1h)\nTraffic: eligible for coordinator work\nWarm models: gemma-4-26b-qat-4bit\n" + extra
            out = advisor.build(int(time.time()), st, "off", True, "manual", None, "", {"jobs_10m": 1, "jobs_60m": 1, "last_job_at": int(time.time()), "started_at": 1}, None, None,
                                None, {"state": "not installed"}, [], None, None, [], [])
            self.assertEqual(len([c for c in out["why"]["checks"] if c["id"] == "switch"]), want, extra)

    def test_no_sandbox_is_not_a_stopped_helper(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(advisor, "DIR", d):
            p = os.path.join(d, "agent-sessions.json")
            open(p, "w").close()
            os.utime(p, (1, 1))
            for has, n in ((True, 1), (False, 0)):
                self.use({"sandbox": has})
                self.assertEqual(len(advisor.helper_staleness(int(time.time()))), n)

    def test_words_name_this_mac_and_a_watcher_is_not_told_to_act(self):
        c = {"level": "warn", "label": "The Studio is offline", "detail": "d", "fix": "Restart the Studio soon."}
        self.use({"name": "Attic Mac"})
        w = advisor.worded(c, "off")
        self.assertEqual(w["label"], "Attic Mac is offline")
        self.assertEqual(w["fix"], "For whoever manages this Mac (the dashboard only watches): Restart Attic Mac soon.")
        self.assertEqual(advisor.worded(c, "ours")["fix"], "Restart Attic Mac soon.")
        self.assertNotIn("sandbox-reenroll.sh", advisor.reenroll())
        self.use({"name": "Studio", "addons": {"control": True}})
        self.assertEqual(advisor.worded(c, "ours"), c)
        self.assertIn("sandbox-reenroll.sh", advisor.reenroll())


class Install(Base):
    def test_every_backend_script_can_be_run(self):               # patterns failed: "Permission denied"
        for n in os.listdir(testenv.CODE):
            if n.endswith(".sh"):
                self.assertTrue(os.access(os.path.join(testenv.CODE, n), os.X_OK), n)

    def test_installer_fills_in_the_jobs(self):
        d = os.path.realpath(self.use({"service_prefix": "dev.sample", "web_dir": None}))
        for n in ("backend/settings.py", "install.sh", "uninstall.sh", "backend/launchd", "frontend/dist"):
            os.makedirs(os.path.dirname(os.path.join(d, n)), exist_ok=True)
            subprocess.run(["cp", "-R", os.path.join(testenv.ROOT, n), os.path.join(d, n)], check=True)
        calls, fake = os.path.join(d, "calls"), os.path.join(d, "launchctl")
        with open(fake, "w") as f:
            f.write('#!/bin/bash\necho "$*" >> "%s"\n' % calls)
        os.chmod(fake, 0o755)
        env = dict(os.environ, INSTALL_DIR=d, INSTALL_AGENTS=os.path.join(d, "agents"), INSTALL_LAUNCHCTL=fake, INSTALL_SKIP_CHECK="1")
        for _ in range(2):                             # a second run replaces, never doubles
            p = subprocess.run(["bash", os.path.join(d, "install.sh")], env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(p.returncode, 0, p.stderr)
        jobs = sorted(os.listdir(os.path.join(d, "agents")))
        self.assertEqual(jobs, ["dev.sample.darkbloom-dash.plist", "dev.sample.darkbloom-nethealth.plist", "dev.sample.darkbloom-server.plist"])
        for j in jobs:
            with open(os.path.join(d, "agents", j), "rb") as f:
                x = plistlib.load(f)
            self.assertEqual(x["Label"] + ".plist", j)
            self.assertNotIn("@", json.dumps(x))
        self.assertEqual(os.stat(os.path.join(d, "site")).st_mode & 0o777, 0o700)
        self.assertTrue(os.path.exists(os.path.join(d, "site/app/index.html")))
        p = subprocess.run(["bash", os.path.join(d, "uninstall.sh")], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual((p.returncode, os.listdir(os.path.join(d, "agents"))), (0, []), p.stderr)
        self.assertTrue(os.path.exists(os.path.join(d, "settings.json")))          # settings and data stay

    def test_installer_makes_settings_once(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        for n in ("backend/settings.py", "install.sh", "backend/launchd", "frontend/dist"):
            os.makedirs(os.path.dirname(os.path.join(d, n)), exist_ok=True)
            subprocess.run(["cp", "-R", os.path.join(testenv.ROOT, n), os.path.join(d, n)], check=True)
        env = {k: v for k, v in os.environ.items() if k not in ("DASH_SETTINGS", "DASH_WEB", "DASH_DIR")}
        env.update(INSTALL_DIR=d, INSTALL_AGENTS=os.path.join(d, "agents"), INSTALL_LAUNCHCTL="/usr/bin/true", INSTALL_SKIP_CHECK="1")
        go = lambda *a: subprocess.run(["bash", os.path.join(d, "install.sh")] + list(a), env=env, capture_output=True, text=True, timeout=60)  # noqa: E731
        p = go("--name", 'Rack "A"', "--kwh", "0.21")
        self.assertEqual(p.returncode, 0, p.stderr)
        read = lambda n: json.load(open(os.path.join(d, n)))  # noqa: E731
        self.assertEqual((read("settings.json"), read("goals.json")["kwh_rate"]), ({"name": 'Rack "A"'}, 0.21))
        self.assertEqual(os.stat(os.path.join(d, "settings.json")).st_mode & 0o777, 0o600)
        self.assertEqual(go("--name", "Other").returncode, 0)
        self.assertEqual(read("settings.json"), {"name": 'Rack "A"'})              # a second run keeps them
        self.assertEqual((go("--kwh", "lots").returncode, go("--nmae", "x").returncode), (1, 1))
        with open(os.path.join(d, "settings.json"), "w") as f:
            f.write("{")
        self.assertIn("settings.json needs fixing", go().stderr)

    def test_installer_only_works_from_its_folder(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        p = subprocess.run(["bash", os.path.join(testenv.ROOT, "install.sh")], env=dict(os.environ, INSTALL_DIR=d, INSTALL_AGENTS=d, INSTALL_LAUNCHCTL="/usr/bin/false"),
                           capture_output=True, text=True, timeout=60)
        self.assertEqual((p.returncode, os.listdir(d)), (1, []))
        self.assertIn("has to be in", p.stderr)


class Doctor(Base):
    def test_says_what_is_missing(self):
        self.use({"sandbox": False})
        import doctor
        with mock.patch.object(settings, "home", lambda: "/nowhere"), mock.patch.object(doctor, "in_use", lambda: False):
            rows = {n: s for s, n, _ in doctor.before()}
        self.assertEqual((rows["Darkbloom is installed"], rows["Darkbloom has a sign-in"], rows["settings.json"], rows["Port 8790 is free"]), ("NO", "NO", "ok", "ok"))

    def test_old_figures_are_a_problem(self):
        d = self.use({"sandbox": False})
        import doctor
        now = int(time.time())
        with mock.patch.object(doctor, "DIR", d), mock.patch.object(doctor, "job_loaded", lambda j: True), \
                mock.patch.object(doctor.urllib.request, "urlopen", side_effect=OSError):
            for age, want in ((60, "ok"), (4000, "NO")):
                with open(os.path.join(d, "data.json"), "w") as f:
                    json.dump({"updated": now - age, "earnings_ok": True}, f)
                rows = {n: s for s, n, _ in doctor.after(now)}
                self.assertEqual((rows["Figures are fresh"], rows["Pay can be read"], rows["The dashboard answers"]), (want, "ok", "NO"))


class Goals(Base):
    def test_sets_one_number(self):
        d = self.use({})
        with mock.patch.dict(os.environ, {"DASH_DIR": d}):
            with open(os.path.join(d, "goals.json"), "w") as f:
                f.write('{"studio_price": 10, "benchmark": {"x": 1}}')
            with mock.patch("builtins.print"):
                got = [settings.main(["goal", *a]) for a in (("kwh_rate", "0.3"), ("nope", "1"), ("watts", "nan"), ("watts", "-1"))]
            self.assertEqual(got, [0, 2, 2, 2])
            with open(os.path.join(d, "goals.json")) as f:
                g = json.load(f)
        self.assertEqual((g["studio_price"], g["kwh_rate"], g["benchmark"], g["watts"]), (10, 0.3, {"x": 1}, 150))


if __name__ == "__main__":
    unittest.main()
