"""sandbox_pay.py: receipts in the add-on's log against payments."""
import json
import os
import sqlite3
import tempfile
import unittest
from unittest import mock

import testenv  # noqa: F401
import sandbox_pay as sp

NOW = 1798050000
P = "darkbloom-sandbox info "


def job(w, attempt, t, secs=60, profile="macos_arm64"):
    return [P + "worker_started allocation_id=%s profile=%s slot=0" % (w, profile),
            P + 'worker_diagnostic worker=%s line={"event":"job_started","at":%s}' % (w, t - secs),
            P + 'worker_diagnostic worker=%s line={"event":"job_finished","at":%s}' % (w, t),
            P + "receipt_asserted attempt_id=%s bytes=257" % attempt,
            P + "receipt_asserted attempt_id=%s bytes=258" % attempt]


class SandboxPay(unittest.TestCase):
    def test_receipts_take_the_job_before_them(self):
        r = sp.receipts(job("w1", "a-1", NOW - 9000) + job("w2", "a-2", NOW - 8000, 30, "linux_arm64"))
        self.assertEqual(r, {"a-1": {"t": NOW - 9000, "start": NOW - 9060, "profile": "macos_arm64"},
                             "a-2": {"t": NOW - 8000, "start": NOW - 8030, "profile": "linux_arm64"}})

    def test_receipt_with_no_job_before_it_is_skipped(self):
        self.assertEqual(sp.receipts([P + "receipt_asserted attempt_id=a-1 bytes=257"]), {})

    def test_a_job_counts_as_unpaid_after_two_hours(self):
        recs = {"old": {"t": NOW - 7300}, "new": {"t": NOW - 7100}, "paid": {"t": NOW - 9000}, "before": {"t": NOW - 99999}}
        s = sp.summary(recs, {"paid"}, NOW, since=NOW - 90000)
        self.assertEqual((s["checked"], s["unpaid_24h"], s["waiting"], [x["id"] for x in s["unpaid"]]), (2, 1, 1, ["old"]))

    def test_kept_after_the_log_rotates_and_dropped_when_old(self):
        m = sp.merge({"a": {"t": NOW - 86400}, "b": {"t": NOW - 40 * 86400}, "bad": 3}, {"c": {"t": NOW}}, NOW)
        self.assertEqual(sorted(m), ["a", "c"])

    def test_check(self):
        s = lambda c, u, at=NOW: {"at": at, "checked_24h": c, "unpaid_24h": u}
        self.assertEqual(sp.check(s(30, 0), NOW)["level"], "ok")
        self.assertEqual(sp.check(s(30, 1), NOW)["level"], "ok")
        self.assertEqual(sp.check(s(3, 2), NOW)["level"], "warn")
        self.assertIsNone(sp.check(s(0, 0), NOW))
        self.assertIsNone(sp.check(s(3, 3, NOW - 7200), NOW))          # an old answer says nothing about now
        self.assertIsNone(sp.check(s(3, 3), NOW, earnings_ok=False))   # no pay data at all is another check's news
        self.assertIsNone(sp.check(None, NOW))

    def test_run(self):
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "agent.log")
            with open(log, "w") as f:
                f.write("\n".join(job("w1", "a-1", NOW - 9000) + job("w2", "a-2", NOW - 8000)) + "\n")
            con = sqlite3.connect(":memory:")
            con.execute("CREATE TABLE jobs (job_id TEXT, model TEXT, t REAL)")
            con.execute("INSERT INTO jobs VALUES ('sandbox:sbx_a-1', 'sandbox:macos-arm64-4cpu-8gb', ?)", (NOW - 8990 - 100,))
            with mock.patch.object(sp, "DIR", d), mock.patch.object(sp, "LOG", log):
                out = sp.run(NOW, con)
                os.remove(log)
                self.assertEqual(sp.run(NOW, con), out)            # the kept receipts answer without the log
            self.assertEqual([x["id"] for x in out["unpaid"]], ["a-2"])
            with open(os.path.join(d, "sandbox-pay.json")) as f:
                self.assertEqual(json.load(f), out)
            con.close()


if __name__ == "__main__":
    unittest.main()
