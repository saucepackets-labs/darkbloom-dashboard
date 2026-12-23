#!/usr/bin/env python3
"""Tests for jobs_db.py. Run: python3 -m unittest test_jobs_db (or python3 test_jobs_db.py).
Uses a throwaway database; never touches ~/darkbloom-dash."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402,F401
import jobs_db  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def row(i, model, usd_micro, created, job_id="j", p=10, c=5):
    r = {"id": i, "model": model, "amount_micro_usd": usd_micro, "prompt_tokens": p,
         "completion_tokens": c, "created_at": created}
    if job_id:
        r["job_id"] = "%s%d" % (job_id, i)
    return r


ROWS = [
    row(1, "gemma-4-26b-qat-4bit", 7, "2026-11-02T21:31:10.358439Z", job_id=None),   # oldest: no job_id
    row(2, "base_reward", 1000, "2026-11-03T00:00:00Z"),
    row(3, "sandbox:macos-arm64-12cpu-32gb", 820000, "2026-11-10T15:00:00.5Z"),
    row(5, "gemma-4-26b-qat-4bit", 49, "2026-11-12T23:05:27.419429Z"),
    row(4, "sandbox:linux-arm64-8cpu-32gb", 13400, "2026-11-12T23:05:30Z"),          # id order != time order
]


class JobsDbTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "t.db")
        self.con = jobs_db.connect(self.path)
        jobs_db.import_rows(self.con, ROWS)

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def test_shape_match_finds_payment_without_the_id(self):
        # Darkbloom 0.10.23: served jobs carry a new hash ID; match by model + tokens + time.
        shapes = jobs_db.paid_shapes(self.con, 0)
        t = jobs_db.epoch("2026-11-12T23:05:27.419429Z")
        g = "gemma-4-26b-qat-4bit"
        self.assertTrue(jobs_db.shape_paid(shapes, g, t + 0.6, 10, 5))       # pay record ~0.5 s before completion
        self.assertTrue(jobs_db.shape_paid(shapes, g, int(t), 10, 5))        # unpaid record rounds down to the second
        self.assertFalse(jobs_db.shape_paid(shapes, g, t + 10, 10, 5))       # too far apart
        self.assertFalse(jobs_db.shape_paid(shapes, g, t, 11, 5))            # different tokens
        self.assertFalse(jobs_db.shape_paid(shapes, "other", t, 10, 5))      # different model
        self.assertFalse(jobs_db.shape_paid(shapes, g, None, 10, 5))
        self.assertFalse(jobs_db.shape_paid(jobs_db.paid_shapes(self.con, t + 60), g, t, 10, 5))   # outside window

    def test_epoch_drops_fractions_like_jq(self):
        self.assertEqual(jobs_db.epoch("2026-11-12T23:05:27.419429Z"), jobs_db.epoch("2026-11-12T23:05:27Z"))
        self.assertEqual(jobs_db.iso(jobs_db.epoch("2026-11-12T23:05:27Z")), "2026-11-12T23:05:27Z")

    def test_import_is_an_upsert_and_keeps_job_id(self):
        again = jobs_db.import_rows(self.con, [dict(ROWS[3], amount_micro_usd=50), {**ROWS[0]}])
        self.assertEqual(again, {"added": 0, "updated": 2, "skipped": 0})
        # a later copy without job_id must not erase one we have
        r = dict(ROWS[3]); del r["job_id"]
        jobs_db.import_rows(self.con, [r])
        out = {x["id"]: x for x in jobs_db.export(self.con)}
        self.assertEqual(out[5]["job_id"], "j5")
        self.assertEqual(out[5]["amount_micro_usd"], 49)
        self.assertNotIn("job_id", out[1])          # missing stays missing, like jobs.json

    def test_saves_which_provider_earned_it(self):
        pid = lambda i: self.con.execute("SELECT provider_id FROM jobs WHERE id = ?", (i,)).fetchone()[0]
        self.assertIsNone(pid(5))
        jobs_db.import_rows(self.con, [dict(ROWS[3], provider_id="mac-1"), dict(ROWS[2], provider_id=7)])
        self.assertEqual((pid(5), pid(3)), ("mac-1", None))
        jobs_db.import_rows(self.con, [ROWS[3]])                 # a copy without it doesn't erase it
        self.assertEqual(pid(5), "mac-1")

    def test_older_database_gains_the_provider_column(self):
        p = os.path.join(self.tmp.name, "old.db")
        old = sqlite3.connect(p)
        old.executescript(jobs_db.SCHEMA.replace(",              -- created_at as", "               -- created_at as")
                          .replace("  provider_id TEXT              -- which provider earned it (each Mac has one for model jobs, one for Sandbox)\n", ""))
        self.assertNotIn("provider_id", [r[1] for r in old.execute("PRAGMA table_info(jobs)")])
        old.execute("INSERT INTO jobs VALUES (1, 'a', 'm', 5, 1, 1, '2026-11-02T21:31:10Z', 1.0)")
        old.commit(); old.close()
        for _ in range(2):                                       # the second open must be harmless
            con = jobs_db.connect(p)
            self.assertEqual(con.execute("SELECT amount_micro_usd, provider_id FROM jobs").fetchall(), [(5, None)])
            con.close()

    def test_import_skips_incomplete_rows(self):
        self.assertEqual(jobs_db.import_rows(self.con, [{"id": 9}, {"model": "x"}]), {"added": 0, "updated": 0, "skipped": 2})

    def test_export_is_in_id_order_with_jobs_json_fields(self):
        out = jobs_db.export(self.con)
        self.assertEqual([r["id"] for r in out], [1, 2, 3, 4, 5])
        self.assertEqual(list(out[1].keys()), list(jobs_db.FIELDS))

    def test_export_filters(self):
        since = jobs_db.epoch("2026-11-10T00:00:00Z")
        self.assertEqual([r["id"] for r in jobs_db.export(self.con, since=since)], [3, 4, 5])
        self.assertEqual([r["id"] for r in jobs_db.export(self.con, prefix="sandbox:")], [3, 4])
        self.assertEqual([r["id"] for r in jobs_db.export(self.con, no_base_reward=True)], [1, 3, 4, 5])
        self.assertEqual([r["id"] for r in jobs_db.export(self.con, with_job_id=True)], [2, 3, 4, 5])

    def test_compact_export_is_sorted_by_time(self):
        out = jobs_db.export(self.con, compact=True)
        self.assertEqual([r[0] for r in out], sorted(r[0] for r in out))
        self.assertEqual(out[-1], [int(jobs_db.epoch("2026-11-12T23:05:30Z")), "sandbox:linux-arm64-8cpu-32gb", 13400, 5, 10])

    def test_totals(self):
        t = jobs_db.totals(self.con)
        self.assertEqual(t["jobs"], 5)
        self.assertAlmostEqual(t["usd"], (7 + 1000 + 820000 + 49 + 13400) / 1e6)
        self.assertEqual(t["first_job"], int(jobs_db.epoch("2026-11-02T21:31:10Z")))
        self.assertEqual(t["models"], sorted(t["models"]))
        gemma = [b for b in t["by_model"] if b["model"] == "gemma-4-26b-qat-4bit"][0]
        self.assertEqual(gemma["jobs"], 2)

    def test_last(self):
        self.assertEqual(jobs_db.last(self.con), int(jobs_db.epoch("2026-11-12T23:05:30Z")))
        by = jobs_db.last(self.con, no_base_reward=True, by_model=True)
        self.assertNotIn("base_reward", by)
        self.assertEqual(by["gemma-4-26b-qat-4bit"], int(jobs_db.epoch("2026-11-12T23:05:27Z")))
        self.assertEqual(jobs_db.last_since(self.con, jobs_db.epoch("2026-11-12T00:00:00Z")), "2026-11-12T23:05:30Z")
        self.assertIsNone(jobs_db.last_since(self.con, jobs_db.epoch("2026-11-13T00:00:00Z")))

    def test_empty_database(self):
        con = jobs_db.connect(os.path.join(self.tmp.name, "empty.db"))
        self.assertEqual(jobs_db.totals(con), {"usd": 0.0, "jobs": 0, "first_job": None, "by_model": [], "models": []})
        self.assertEqual(jobs_db.last(con), 0)
        self.assertEqual(jobs_db.export(con), [])
        con.close()

    def test_served_history_is_kept_and_pruned(self):
        h = lambda i, t: {"id": "s%d" % i, "model": "gemma", "completedAt": t, "sessionStartedAt": 1.5, "inputTokens": 10,
                          "outputTokens": 5, "cachedInputTokens": 0, "reasoningTokens": 0, "exact": True}
        # Darkbloom's file keeps only its newest jobs; each run's copy adds to ours
        self.assertEqual(jobs_db.import_served(self.con, [h(1, 100.0), h(2, 200.0)]), 2)
        self.assertEqual(jobs_db.import_served(self.con, [h(2, 200.0), h(3, 300.5)]), 1)        # s2 already kept
        out = jobs_db.served(self.con)
        self.assertEqual([x["id"] for x in out], ["s1", "s2", "s3"])
        self.assertEqual(out[0], h(1, 100.0))                                                  # same shape as the file
        self.assertEqual([x["id"] for x in jobs_db.served(self.con, since=200)], ["s2", "s3"])
        # older than keep_since is dropped; bad rows are skipped
        jobs_db.import_served(self.con, [{"id": "x"}, {"completedAt": 5}, "junk", h(4, 400.0)], keep_since=250)
        self.assertEqual([x["id"] for x in jobs_db.served(self.con)], ["s3", "s4"])

    def test_bad_rows_are_skipped_not_fatal(self):
        # QA 2026-11-12: one odd row used to stop the whole batch (and freeze the dashboard)
        bad = [dict(ROWS[3], id=50, amount_micro_usd="1.5"), dict(ROWS[3], id=51, amount_micro_usd="abc"),
               dict(ROWS[3], id="x1"), dict(ROWS[3], id=53, created_at="12 Nov 2026"), dict(ROWS[3], id=54, created_at=1794520000),
               dict(ROWS[3], id=55, model=None), None, "junk",
               dict(ROWS[3], id=60, created_at="2026-11-13T01:40:00"),            # no zone: UTC
               dict(ROWS[3], id=61, created_at="2026-11-13T01:40:00.5+00:00"),
               dict(ROWS[3], id=62, created_at="2026-11-13 01:40:00Z"),
               dict(ROWS[3], id=63, amount_micro_usd=7.0)]
        r = jobs_db.import_rows(self.con, bad)
        self.assertEqual((r["added"], r["skipped"]), (4, 8))
        stored = {x["id"]: x["created_at"] for x in jobs_db.export(self.con) if x["id"] >= 60}
        self.assertEqual(stored, {60: "2026-11-13T01:40:00Z", 61: "2026-11-13T01:40:00.5Z", 62: "2026-11-13T01:40:00Z", 63: "2026-11-12T23:05:27.419429Z"})

    def test_missing_amount_never_overwrites(self):
        jobs_db.import_rows(self.con, [dict(ROWS[3], amount_micro_usd=None)])
        self.assertEqual([x["amount_micro_usd"] for x in jobs_db.export(self.con) if x["id"] == 5], [49])

    def test_future_rows_ignored_by_last(self):
        jobs_db.import_rows(self.con, [dict(ROWS[3], id=99, created_at="2030-01-01T00:00:00Z")])
        now = jobs_db.epoch("2026-11-13T00:00:00Z")
        self.assertEqual(jobs_db.last(self.con, upto=now), int(jobs_db.epoch("2026-11-12T23:05:30Z")))
        self.assertEqual(jobs_db.last(self.con), int(jobs_db.epoch("2030-01-01T00:00:00Z")))

    def test_summaries(self):
        t0, n, total, ids = jobs_db.paid_summary(self.con, 0)
        self.assertEqual((n, total, ids), (4, 820000 + 49 + 13400 + 1000, {"j2", "j3", "j4", "j5"}))
        self.assertEqual(jobs_db.sum_since(self.con, 0, prefix="sandbox:"), (2, 833400))

    def test_db_path_follows_dash_dir(self):
        saved = {k: os.environ.pop(k, None) for k in ("JOBS_DB", "DASH_DIR", "DIR")}
        try:
            os.environ["DASH_DIR"] = "/tmp/some-copy"
            self.assertEqual(jobs_db.db_path(), "/tmp/some-copy/darkbloom.db")
        finally:
            os.environ.pop("DASH_DIR", None)
            for k, v in saved.items():
                if v is not None:
                    os.environ[k] = v

    def test_command_line(self):
        api = os.path.join(self.tmp.name, "api.json")
        with open(api, "w") as f:
            json.dump({"earnings": [row(6, "gemma-4-26b-qat-4bit", 60, "2026-11-13T01:00:00Z")]}, f)
        env = dict(os.environ, JOBS_DB=self.path)
        run = lambda *a: subprocess.run([sys.executable, os.path.join(testenv.CODE, "jobs_db.py")] + list(a),
                                        env=env, capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(run("import", api)), {"added": 1, "updated": 0, "skipped": 0})
        self.assertEqual(json.loads(run("count"))["jobs"], 6)
        self.assertEqual([r["id"] for r in json.loads(run("export", "--prefix", "sandbox:"))], [3, 4])
        self.assertEqual(run("last-since", str(jobs_db.epoch("2026-11-13T00:00:00Z"))).strip(), "2026-11-13T01:00:00Z")


if __name__ == "__main__":
    unittest.main()
