#!/usr/bin/env python3
"""Tests for changes.py (the change log and update checks).
Run: python3 -m unittest test_changes. Each test works in its own temp folder with made-up
status.txt / sandbox.json / daemon-state.json; sw_vers, the boot time, the clock and the job
database are passed in, so nothing on the Mac is read."""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402,F401
import changes  # noqa: E402

NOW = 1794530000
PAID = time.strftime("%Y-%m-%dT%H:%M:%S.123456Z", time.gmtime(NOW - 60))   # pay a minute ago
BOOT = "1794448641"
HOST = "11111111-2222-4333-8444-555555555555"
SB_OK = {"state": "ready", "accepting": True, "version": "1.3.10", "host_id": HOST, "detail": "Ready for jobs"}
DS_OK = {"version": "0.10.12", "written_at": NOW, "coordinator_connection": {"connected": True},
         "trust": {"status": "online", "trust_level": "hardware"}, "warm_models": ["gemma"],
         "slots": [{"prefix_cache_state": "ready"}], "addon_hold": {"holds": []}}


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="test_changes_")
        self.ds_path = os.path.join(self.d, "daemon-state.json")
        self.lastpay = ""
        # a log that isn't empty (no backfill) and an empty check list (no seeding)
        self.write("changes.jsonl", '{"t":1794000000,"kind":"restart","from":null,"to":null,"detail":null}\n')
        self.write("release-checks.json", "[]\n")
        self.set(status="darkbloom 0.10.12\nDaemon: running", sandbox=SB_OK, ds=DS_OK)
        self.write("changes-state.json", json.dumps(
            {"t": NOW - 300, "macos": "27.2.1", "darkbloom": "0.10.12", "addon": "1.3.10", "host": HOST, "boot": BOOT,
             "sbstate": "ready", "sbok": "true", "accepting": "true", "down_since": None}))

    def tearDown(self):
        shutil.rmtree(self.d)

    def write(self, name, text):
        with open(os.path.join(self.d, name), "w") as f:
            f.write(text)

    def read(self, name):
        with open(os.path.join(self.d, name)) as f:
            return f.read()

    def set(self, status=None, sandbox=None, ds=None):
        if status is not None:
            self.write("status.txt", status)
        if sandbox is not None:
            self.write("sandbox.json", json.dumps(sandbox))
        if ds is not None:
            self.write("daemon-state.json", json.dumps(ds))

    def go(self, now=NOW, macos="27.2.1", boot=BOOT):
        before = len(self.log())
        changes.run(self.d, now, macos, boot, self.ds_path, lastpay_fn=lambda since: self.lastpay)
        return self.log()[before:]

    def log(self):
        return [json.loads(l) for l in self.read("changes.jsonl").splitlines() if l.strip()]

    def state(self):
        return json.loads(self.read("changes-state.json"))

    def rc(self):
        return json.loads(self.read("release-checks.json"))


class Events(Base):
    def test_no_change_no_events(self):
        self.assertEqual(self.go(), [])
        self.assertEqual(self.rc(), [])
        s = self.state()
        self.assertEqual(s["t"], NOW)
        self.assertEqual(s["macos"], "27.2.1")
        self.assertEqual(s["boot"], BOOT)          # strings, as the jq version stored them
        self.assertEqual(s["sbok"], "true")
        self.assertIsNone(s["down_since"])

    def test_macos_update(self):
        ev = self.go(macos="27.3")
        self.assertEqual(ev, [{"t": NOW, "kind": "macos", "from": "27.2.1", "to": "27.3", "detail": None}])
        self.assertEqual(self.rc()[-1]["kind"], "macos")
        self.assertEqual(self.rc()[-1]["status"], "checking")
        self.assertEqual(self.state()["macos"], "27.3")

    def test_darkbloom_update(self):
        self.set(status="darkbloom 0.10.13\n")
        ev = self.go()
        self.assertEqual([(e["kind"], e["from"], e["to"]) for e in ev], [("darkbloom", "0.10.12", "0.10.13")])
        c = self.rc()[-1]
        self.assertEqual((c["kind"], c["from"], c["to"], c["started"], c["status"]), ("darkbloom", "0.10.12", "0.10.13", NOW, "checking"))

    def test_addon_update(self):
        self.set(sandbox=dict(SB_OK, version="1.3.11"))
        ev = self.go()
        self.assertEqual([(e["kind"], e["from"], e["to"]) for e in ev], [("addon", "1.3.10", "1.3.11")])
        self.assertEqual(self.rc()[-1]["kind"], "addon")

    def test_host_change_has_no_check(self):
        self.set(sandbox=dict(SB_OK, host_id="new-host"))
        ev = self.go()
        self.assertEqual(ev, [{"t": NOW, "kind": "host", "from": HOST, "to": "new-host", "detail": "Sandbox enrolled as a new host"}])
        self.assertEqual(self.rc(), [])

    def test_new_check_supersedes_open_one_of_same_kind(self):
        self.write("release-checks.json", json.dumps([
            {"t": NOW - 900, "kind": "darkbloom", "from": "0.10.11", "to": "0.10.12", "started": NOW - 900, "status": "checking", "links": {}},
            {"t": NOW - 900, "kind": "addon", "from": "1.3.9", "to": "1.3.10", "started": NOW - 900, "status": "checking", "links": {}}]))
        self.set(status="darkbloom 0.10.13")
        self.lastpay = PAID
        self.go()
        rc = self.rc()
        self.assertEqual([(c["kind"], c["status"]) for c in rc],
                         [("darkbloom", "superseded"), ("addon", "passed"), ("darkbloom", "checking")])
        # the new check waits: Darkbloom still reports 0.10.12, and no pay since it started
        self.assertEqual(rc[-1]["links"]["version"], {"ok": False, "why": "Running 0.10.12, not 0.10.13"})
        self.assertEqual(rc[-1]["links"]["paid"]["ok"], None)

    def test_restart(self):
        ev = self.go(boot=str(NOW - 120))
        self.assertEqual(ev, [{"t": NOW - 120, "kind": "restart", "from": None, "to": None, "detail": "offline about 4 min"}])
        self.assertEqual(self.state()["boot"], str(NOW - 120))

    def test_small_boot_drift_is_not_a_restart(self):
        self.assertEqual(self.go(boot=str(int(BOOT) + 60)), [])

    def test_sandbox_down_then_up(self):
        self.set(sandbox=dict(SB_OK, state="error", detail="App Attest key unusable"))
        ev = self.go()
        self.assertEqual(ev, [{"t": NOW, "kind": "sandbox_down", "from": "ready", "to": "error", "detail": "App Attest key unusable"}])
        s = self.state()
        self.assertEqual((s["sbok"], s["down_since"]), ("false", str(NOW)))
        self.assertEqual(self.go(now=NOW + 300), [])                       # still down: no repeat
        self.assertEqual(self.state()["down_since"], str(NOW))
        self.set(sandbox=SB_OK)
        ev = self.go(now=NOW + 25 * 60 + 30)
        self.assertEqual(ev, [{"t": NOW + 1530, "kind": "sandbox_up", "from": "error", "to": "ready", "detail": "down 25 min"}])
        self.assertIsNone(self.state()["down_since"])

    def test_paused_and_resumed(self):
        # sandbox.json has accepting as a real boolean; pausing and resuming are logged
        # (the jq version read false as missing and never logged them; fixed 2026-11-12)
        self.set(sandbox=dict(SB_OK, accepting=False))
        self.assertEqual(self.go(), [{"t": NOW, "kind": "paused", "from": None, "to": None, "detail": "Sandbox paused (no new jobs)"}])
        self.assertEqual(self.state()["accepting"], "false")
        self.assertEqual(self.go(now=NOW + 300), [])                    # once only
        self.set(sandbox=SB_OK)
        ev = self.go(now=NOW + 600)
        self.assertEqual(ev, [{"t": NOW + 600, "kind": "resumed", "from": None, "to": None, "detail": "Sandbox resumed"}])
        self.set(sandbox=dict(SB_OK, accepting=None))                  # a missing reading keeps the last one
        self.assertEqual(self.go(now=NOW + 900), [])
        self.assertEqual(self.state()["accepting"], "true")

    def test_missing_readings_keep_previous_values(self):
        self.set(status="nothing here", sandbox=None)
        self.write("sandbox.json", "null\n")
        self.assertEqual(self.go(macos="", boot=""), [])
        s = self.state()
        self.assertEqual({k: s[k] for k in ("macos", "darkbloom", "addon", "host", "boot", "sbstate", "sbok", "accepting")},
                         {"macos": "27.2.1", "darkbloom": "0.10.12", "addon": "1.3.10", "host": HOST, "boot": BOOT,
                          "sbstate": "ready", "sbok": "true", "accepting": "true"})
        self.assertEqual(s["t"], NOW)

    def test_first_run_logs_nothing(self):
        os.remove(os.path.join(self.d, "changes-state.json"))
        self.assertEqual(self.go(macos="99.0"), [])
        self.assertEqual(self.state()["macos"], "99.0")


class Checks(Base):
    def start(self, kind="darkbloom", to="0.10.12", started=NOW - 600, status="checking", **extra):
        c = dict({"t": started, "kind": kind, "from": "0.10.11", "to": to, "started": started, "status": status, "links": {}}, **extra)
        self.write("release-checks.json", json.dumps([c]))

    def test_passes_when_all_links_ok_and_paid(self):
        self.start()
        self.lastpay = PAID   # after started
        self.go()
        c = self.rc()[0]
        self.assertEqual(c["status"], "passed")
        self.assertEqual(c["passed_at"], NOW)
        self.assertTrue(all(l["ok"] is True for l in c["links"].values()))
        self.assertEqual(list(c["links"]), ["version", "running", "connected", "authorized", "model", "cache", "sandbox", "paid"])

    def test_waits_inside_the_window(self):
        self.start()
        self.go()
        c = self.rc()[0]
        self.assertEqual(c["status"], "checking")
        self.assertEqual(c["links"]["paid"], {"ok": None, "why": "No pay since the update"})
        self.assertEqual(c["checked"], NOW)

    def test_fails_after_window_once_then_fixed(self):
        self.start(started=NOW - 4000)
        self.set(ds=dict(DS_OK, slots=[{"prefix_cache_state": "unavailable", "prefix_cache_reason": "disk full"}]))
        self.lastpay = PAID
        ev = self.go()
        self.assertEqual(ev, [{"t": NOW, "kind": "check_failed", "from": "darkbloom", "to": "0.10.12",
                               "detail": "SSD cache unavailable: disk full"}])
        c = self.rc()[0]
        self.assertEqual((c["status"], c["failed_at"]), ("failed", NOW))
        self.assertNotIn("new_failure", c)
        self.assertEqual(self.go(now=NOW + 300), [])                       # logged once only
        self.assertEqual(self.rc()[0]["status"], "failed")
        self.set(ds=dict(DS_OK, written_at=NOW + 600))
        self.go(now=NOW + 600)
        c = self.rc()[0]
        self.assertEqual((c["status"], c["fixed_at"], c["failed_at"]), ("fixed", NOW + 600, NOW))

    def test_no_pay_after_window_fails(self):
        self.start(started=NOW - 4000)
        ev = self.go()
        self.assertEqual(ev[0]["detail"], "No pay since the update")

    def test_sandbox_hold_is_cant_tell_not_failure(self):
        self.start(started=NOW - 4000)
        self.set(ds=dict(DS_OK, warm_models=[], addon_hold={"holds": [{"job": 1}]}))
        self.lastpay = PAID
        self.assertEqual(self.go(), [])
        c = self.rc()[0]
        self.assertEqual(c["status"], "checking")
        self.assertEqual(c["links"]["model"], {"ok": None, "why": "Sandbox job holding the model"})
        self.assertEqual(c["links"]["cache"], {"ok": None, "why": "Sandbox job holding the model"})

    def test_broken_links_explain_why(self):
        self.start(kind="addon", to="1.3.11", started=NOW - 4000)
        self.set(sandbox=dict(SB_OK, state="error", detail="App Attest key unusable"),
                 ds={"version": "0.10.11", "written_at": NOW - 1000, "trust": {"status": "offline", "reason": "attestation expired"}})
        ev = self.go()
        c = self.rc()[0]
        L = c["links"]
        self.assertEqual(L["version"]["why"], "Sandbox add-on is 1.3.10, not 1.3.11")
        self.assertEqual(L["running"]["why"], "Darkbloom isn't running (no fresh state)")
        self.assertEqual(L["connected"]["why"], "Not connected to Darkbloom's coordinator")
        self.assertEqual(L["authorized"]["why"], "Not authorized to serve (attestation expired)")
        self.assertEqual(L["model"], {"ok": False, "why": "No model loaded"})
        self.assertEqual(L["cache"], {"ok": None, "why": "No model slot yet"})
        self.assertEqual(L["sandbox"]["why"], "Sandbox can't take jobs (App Attest key unusable)")
        self.assertEqual([e["kind"] for e in ev], ["sandbox_down", "check_failed"])
        self.assertEqual(ev[1]["detail"].count("; "), 6)

    def test_expires_after_max(self):
        self.start(started=NOW - 90000)
        self.go()
        c = self.rc()[0]
        self.assertEqual((c["status"], c["closed"]), ("unclear", True))

    def test_failed_check_closes_after_max(self):
        # a failed check closes after a day: it stops being re-checked and stops holding the
        # pay lookup back to its start (it stayed open for ever before 2026-11-12)
        self.start(started=NOW - 4000)
        self.go()
        self.assertEqual(self.rc()[0]["status"], "failed")
        self.go(now=NOW - 4000 + 90000)
        c = self.rc()[0]
        self.assertEqual((c["status"], c["closed"]), ("failed", True))
        checked = c["checked"]
        self.set(ds=dict(DS_OK, written_at=NOW + 90000))                  # everything fine again
        self.lastpay = PAID
        self.go(now=NOW + 90000)
        c = self.rc()[0]
        self.assertEqual((c["status"], c["checked"]), ("failed", checked))  # left alone once closed
        import changes
        self.assertFalse(changes.is_open(c))

    def test_first_run_seeds_recent_updates(self):
        os.remove(os.path.join(self.d, "release-checks.json"))
        self.write("changes.jsonl", "".join(json.dumps(e) + "\n" for e in [
            {"t": NOW - 90000, "kind": "darkbloom", "from": "a", "to": "b", "detail": None},   # too old
            {"t": NOW - 5000, "kind": "darkbloom", "from": "b", "to": "c", "detail": None},
            {"t": NOW - 4000, "kind": "darkbloom", "from": "c", "to": "d", "detail": None},
            {"t": NOW - 4500, "kind": "addon", "from": "1", "to": "2", "detail": None},
            {"t": NOW - 100, "kind": "host", "from": "x", "to": "y", "detail": None}]))
        os.remove(os.path.join(self.d, "changes-state.json"))
        self.go()
        rc = self.rc()
        self.assertEqual([(c["kind"], c["to"], c["started"], c["late"]) for c in rc], [("addon", "2", NOW, True), ("darkbloom", "d", NOW, True)])

    def test_backfill_when_log_empty(self):
        self.write("changes.jsonl", "")
        self.write("versions.json", json.dumps([{"v": "0.10.7", "from": 1793747845}, {"v": "0.10.8", "from": 1793825860}]))
        self.go()
        log = self.log()
        self.assertEqual(len(log), 2)
        self.assertEqual(log[0], {"t": 1793747845, "kind": "darkbloom", "from": None, "to": "0.10.7", "detail": None})
        self.assertEqual([e["t"] for e in log], sorted(e["t"] for e in log))


class Parsing(unittest.TestCase):
    def test_boot(self):
        self.assertEqual(changes.parse_boot("{ sec = 1794448641, usec = 499877 } Wed Nov 11 19:57:21 2026\n"), "1794448641")

    def test_dbver(self):
        self.assertEqual(changes.parse_dbver("Daemon: x\ndarkbloom 0.10.12\ndarkbloom 0.9\n"), "0.10.12")
        self.assertEqual(changes.parse_dbver("darkbloom 0.10.12 (beta)\n"), "")


if __name__ == "__main__":
    unittest.main()
