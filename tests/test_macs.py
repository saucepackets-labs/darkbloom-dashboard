"""macs.py: finding an account's Macs and splitting its pay, on made-up Macs."""
import testenv  # noqa: F401
import json
import os
import tempfile
import time
import unittest
from unittest import mock

import jobs_db
import macs

NOW = int(time.mktime((2026, 12, 23, 15, 0, 0, 0, 0, -1)))


def prov(pid, count, chip="Apple M5 Max", mem=128, model="qwen4-35b-a3b", status="serving"):
    return {"id": pid, "chip": chip, "machine_model": "Mac17,14", "memory_gb": mem, "gpu_cores": 40, "requests_served": count,
            "current_model": model, "status": status}


def stats(*p):
    # strangers on the network, same hardware: never ours, whatever their count
    return {"providers": list(p) + [prov("stranger-1", 1010), prov("stranger-2", 500000), dict(prov("", 5), id="")]}


def run(steps, own=None):
    s, t, seen = {"at": None, "macs": [], "waiting": {}}, NOW, set()
    for ids, st in steps:
        seen |= set(ids)
        s = macs.update(s, seen, st, t, own)
        t += 300
    return s


class Finding(unittest.TestCase):
    def test_one_two_and_six(self):
        for n in (1, 2, 6):
            ps = [prov("id-%d" % i, 1000 * i) for i in range(n)]
            s = run([([p["id"] for p in ps], stats(*ps))])
            self.assertEqual(len(s["macs"]), n)
            self.assertEqual(len({m["key"] for m in s["macs"]}), n)

    def test_a_restart_is_the_same_mac(self):
        s = run([(["a1", "b1"], stats(prov("a1", 1000), prov("b1", 90000))), ([], stats(prov("b1", 90010))),
                 (["a2"], stats(prov("a2", 1004), prov("b1", 90020)))])
        self.assertEqual([m["ids"] for m in s["macs"]], [["a1", "a2"], ["b1"]])
        self.assertEqual(s["macs"][0]["served"], 1004)

    def test_identical_macs_restarting_together_keep_apart(self):
        s = run([(["a1", "b1", "c1"], stats(prov("a1", 40000), prov("b1", 40900), prov("c1", 90000))),
                 (["x", "y", "z"], stats(prov("z", 40003), prov("x", 90001), prov("y", 40902)))])
        self.assertEqual([m["ids"] for m in s["macs"]], [["a1", "z"], ["b1", "y"], ["c1", "x"]])

    def test_a_new_mac_is_new(self):
        first = (["a1"], stats(prov("a1", 40000)))
        for p in (prov("n", 3), prov("n", 400000), prov("n", 40001, mem=256), prov("n", 40001, chip="Apple M4 Max")):
            self.assertEqual(len(run([first, (["n"], stats(p))])["macs"]), 2, p)

    def test_old_id_still_listed_waits(self):
        a = (["a1"], stats(prov("a1", 40000)))
        both = (["a2"], stats(prov("a1", 40000), prov("a2", 40005)))
        s = run([a, both])
        self.assertEqual((len(s["macs"]), list(s["waiting"])), (1, ["a2"]))
        s = run([a, both, ([], stats(prov("a2", 40009)))])
        self.assertEqual([m["ids"] for m in s["macs"]], [["a1", "a2"]])
        # both really there: a second Mac, after half an hour
        self.assertEqual(len(run([a] + [both] * 8)["macs"]), 2)

    def test_list_not_loading_changes_nothing(self):
        s = run([(["a1"], stats(prov("a1", 40000)))])
        for bad in (None, {}, {"providers": []}, {"providers": [None, 3]}):
            self.assertEqual(macs.update(s, {"a1", "a2"}, bad, NOW + 600)["macs"], s["macs"])

    def test_this_mac_needs_no_guessing(self):
        s = run([(["a1", "b1"], stats(prov("a1", 40000), prov("b1", 90000)))], own="a1")
        self.assertEqual([bool(m.get("local")) for m in s["macs"]], [True, False])
        # its count fits nothing, but Darkbloom's own file says it's this Mac
        s = macs.update(s, {"a1", "b1", "a2"}, stats(prov("a2", 7), prov("b1", 90001)), NOW + 300, "a2")
        self.assertEqual([m["ids"] for m in s["macs"]], [["a1", "a2"], ["b1"]])
        # found as its own Mac before the file was read: joined
        s = run([(["a1", "b1"], stats(prov("a1", 40000), prov("b1", 90000)))], own="a1")
        s = macs.update(s, {"a1", "b1", "z"}, stats(prov("z", 7), prov("b1", 90001)), NOW + 300, None)
        self.assertEqual(len(s["macs"]), 3)
        s = macs.update(s, {"a1", "b1", "z"}, stats(prov("z", 8), prov("b1", 90001)), NOW + 600, "z")
        self.assertEqual(sorted(sorted(m["ids"]) for m in s["macs"]), [["a1", "z"], ["b1"]])

    def test_own_id(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.json")
            for raw, want in (({"trust": {"authorization": {"session_id": "abc"}}}, "abc"), ({"trust": None}, None), ([], None), ({"trust": {"authorization": {"session_id": 5}}}, None)):
                with open(p, "w") as f:
                    json.dump(raw, f)
                self.assertEqual(macs.own_id(p), want)
            self.assertIsNone(macs.own_id(p + "x"))

    def test_names(self):
        s = run([(["a1", "bbbbbbbb-1", "c1"], stats(prov("a1", 1), prov("bbbbbbbb-1", 90000), prov("c1", 200000)))], own="a1")
        f = lambda names: [n for n, _ in macs.named(s["macs"], names, "Studio")]
        self.assertEqual(f({}), ["Studio", "M5 Max 128 GB", "M5 Max 128 GB (2)"])
        self.assertEqual(f({"bbbbbbbb": "Rack", s["macs"][2]["key"]: "Desk"}), ["Studio", "Rack", "Desk"])
        self.assertEqual(f({"mac-2": "Rack", "mac-3": "Rack"}), ["Studio", "Rack"])


class Pay(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, "darkbloom.db")
        self.con = jobs_db.connect(self.db)
        self.addCleanup(self.con.close)
        self.n = 0

    def job(self, pid, micro, ago=60, model="qwen4-35b-a3b", job_id=None):
        self.n += 1
        self.con.execute("INSERT INTO jobs (id, job_id, model, amount_micro_usd, created_at, t, provider_id) VALUES (?,?,?,?,?,?,?)",
                         (self.n, job_id or "j%d" % self.n, model, micro, jobs_db.iso(NOW - ago), NOW - ago, pid))
        self.con.commit()

    def fill(self, n):
        s = run([(["id-%d" % i for i in range(n)], stats(*[prov("id-%d" % i, 1000 + 50000 * i) for i in range(n)]))], own="id-0")
        for i in range(n):
            for k in range(3 + i):
                self.job("id-%d" % i, 333 + 7 * i + k, ago=60 + 40000 * k)
        for k in range(4):
            self.job("", 70001 + k, model="sandbox:linux-arm64-4c", job_id="sandbox:sbx_r%d" % k)
        self.job(None, 91, model="base_reward")
        self.job("unknown-id", 17)
        self.job(None, 19)
        return s

    def test_adds_up_to_the_micro_dollar(self):
        for n in (3, 6):
            with self.subTest(n):
                self.setUp()
                s = self.fill(n)
                v = macs.view(self.con, NOW, s, {}, "Studio")
                self.assertEqual(len(v["macs"]), n)
                for span, since in (("last24", NOW - 86400), ("last7", NOW - 7 * 86400)):
                    parts = [m["pay"][span] for m in v["macs"]] + [v[k][span] for k in ("sandbox", "reward", "unplaced")]
                    want = self.con.execute("SELECT SUM(amount_micro_usd), COUNT(*) FROM jobs WHERE t >= ?", (since,)).fetchone()
                    self.assertEqual((sum(p["micro"] for p in parts), sum(p["jobs"] for p in parts)), want)
                self.assertEqual(v["unplaced"]["last24"], {"micro": 36, "jobs": 2})
                self.assertEqual(v["sandbox"]["last24"]["jobs"], 4)

    def test_one_mac_shows_nothing_new(self):
        s = self.fill(1)
        self.assertIsNone(macs.view(self.con, NOW, s, {}, "Studio"))

    def test_a_mac_dropping_out(self):
        s = self.fill(3)
        s = macs.update(s, set(), stats(prov("id-0", 1001), prov("id-1", 51001)), NOW + 300, "id-0")
        m = macs.view(self.con, NOW + 300, s, {}, "Studio")["macs"][2]
        self.assertEqual((m["status"], m["model"], m["seen"]), (None, None, NOW))
        self.assertGreater(m["pay"]["last24"]["micro"], 0)
        # gone for over a week: off the list, its pay still counted
        later = NOW + 8 * 86400
        s = macs.update(s, set(), stats(prov("id-0", 1001), prov("id-1", 51001)), later, "id-0")
        self.assertEqual(len(macs.view(self.con, later, s, {}, "Studio")["macs"]), 2)

    def write(self, s):
        for f, v in (("macs.json", s), ("sandbox-receipts.json", {"r1": {"t": NOW}})):
            with open(os.path.join(self.tmp.name, f), "w") as fh:
                json.dump(v, fh)

    def test_this_macs_own_jobs(self):
        s = self.fill(3)
        self.write(s)
        con = jobs_db.connect(self.db, this_mac=True)
        rows = jobs_db.export(con, compact=True)
        con.close()
        # its 3 model jobs, the one Sandbox job in its own log, the reward and the two with no known Mac
        self.assertEqual(len(rows), 3 + 1 + 1 + 2)
        self.assertEqual(len(jobs_db.export(self.con, compact=True)), self.n)

    def test_one_mac_hides_nothing(self):
        s = self.fill(1)
        self.write(s)
        for text in (None, "{", '{"macs": 5}'):
            if text is not None:
                with open(os.path.join(self.tmp.name, "macs.json"), "w") as f:
                    f.write(text)
            con = jobs_db.connect(self.db, this_mac=True)
            self.assertEqual(len(jobs_db.export(con, compact=True)), self.n)
            con.close()

    def test_refresh_saves(self):
        self.fill(1)
        p = os.path.join(self.tmp.name, "macs.json")
        with mock.patch.dict(os.environ, JOBS_DB=self.db), mock.patch.object(macs, "own_id", return_value="id-0"):
            macs.refresh(stats(prov("id-0", 5)), NOW, p)
        self.assertTrue(macs.load(p)["macs"][0]["local"])


if __name__ == "__main__":
    unittest.main()
