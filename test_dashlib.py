#!/usr/bin/env python3
"""Tests for dashlib.py: the jq behaviours the ports depend on. Run: python3 -m unittest test_dashlib"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import testenv  # noqa: E402,F401
from dashlib import (plain, alt, truthy, jround, r2, r4, g, max_by, min_by, group_by, jkey, jsum,  # noqa: E402
                     short, short_advisor, src, epoch_iso, mins, load_usage_history, read_usage_history)


class UsageHistory(unittest.TestCase):
    """Darkbloom 0.11.0 moved usage-history.json into usage-history.sqlite3 (2026-12-21)."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.json = os.path.join(tmp.name, "usage-history.json")
        self.db = os.path.join(tmp.name, "usage-history.sqlite3")

    def write_db(self, rows):
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE usage (sequence INTEGER PRIMARY KEY, digest TEXT, session REAL, record BLOB)")
        con.executemany("INSERT INTO usage VALUES (?, ?, 1.0, ?)", [(n, str(n), json.dumps(r).encode()) for n, r in rows])
        con.commit()
        con.close()

    def write_json(self, rows):
        with open(self.json, "w") as f:
            json.dump(rows, f)

    def test_json_only(self):
        self.write_json([{"id": "a"}])
        self.assertEqual(read_usage_history(self.json), [{"id": "a"}])

    def test_database_only_oldest_first(self):
        self.write_db([(2, {"id": "b"}), (1, {"id": "a"})])
        self.assertEqual(read_usage_history(self.json), [{"id": "a"}, {"id": "b"}])

    def test_both_uses_the_one_written_last(self):
        self.write_json([{"id": "old"}])
        self.write_db([(1, {"id": "new"})])
        os.utime(self.json, (1000, 1000))
        self.assertEqual(read_usage_history(self.json), [{"id": "new"}])
        os.utime(self.json, (4e9, 4e9))          # after a rollback Darkbloom writes the JSON again
        self.assertEqual(read_usage_history(self.json), [{"id": "old"}])

    def test_missing_or_damaged(self):
        self.assertEqual(read_usage_history(self.json, []), [])
        self.assertRaises(OSError, load_usage_history, self.json)
        with open(self.db, "w") as f:
            f.write("not a database" * 100)
        self.assertIsNone(read_usage_history(self.json))


class JqSemantics(unittest.TestCase):
    def test_round_halves_away_from_zero(self):
        self.assertEqual([jround(x) for x in (0.5, 1.5, 2.5, -0.5, -2.5, 2.4)], [1, 2, 3, -1, -3, 2])
        self.assertEqual(r2(0.125), 0.13)          # Python's round() would give 0.12
        self.assertEqual(r4(0.00005), 0.0001)
        self.assertIsNone(r2(None))

    def test_alternative_and_truthiness(self):
        self.assertEqual(alt(None, 5), 5)
        self.assertEqual(alt(False, 5), 5)
        self.assertEqual(alt(0, 5), 0)              # 0 is not falsy in jq
        self.assertEqual(alt("", 5), "")
        self.assertEqual(alt(None, False, None), None)
        self.assertTrue(truthy(0) and truthy([]) and truthy(""))
        self.assertFalse(truthy(None) or truthy(False))

    def test_path_lookup(self):
        d = {"a": {"b": [1, {"c": 2}]}}
        self.assertEqual(g(d, "a", "b", 1, "c"), 2)
        self.assertEqual(g(d, "a", "b", -2), 1)
        self.assertIsNone(g(d, "a", "x", "y"))
        self.assertIsNone(g(None, "a"))
        self.assertIsNone(g(d, "a", "b", 5))

    def test_max_by_last_min_by_first(self):
        items = [{"k": 1, "n": "a"}, {"k": 3, "n": "b"}, {"k": 3, "n": "c"}, {"k": 1, "n": "d"}]
        self.assertEqual(max_by(items, lambda x: x["k"])["n"], "c")
        self.assertEqual(min_by(items, lambda x: x["k"])["n"], "a")
        self.assertIsNone(max_by([], lambda x: x))

    def test_group_by_sorts_keys_and_keeps_order(self):
        self.assertEqual(group_by([3, 1, 3, 2, 1], lambda x: x), [[1, 1], [2], [3, 3]])
        self.assertEqual(group_by(["b", None, "a"], lambda x: x), [[None], ["a"], ["b"]])

    def test_keys_and_sums(self):
        self.assertEqual(jkey(1794520800), "1794520800")
        self.assertEqual(jkey(3.0), "3")
        self.assertEqual(jkey(None), "null")
        self.assertIsNone(jsum([]))
        self.assertEqual(jsum([1, 2]), 3)


class Names(unittest.TestCase):
    def test_short_names(self):
        self.assertEqual(short("gemma-4-26b-qat-4bit"), "Gemma 4 26B")
        self.assertEqual(short("qwen4-35b-a3b"), "Qwen 4 35B")
        self.assertEqual(plain("Holding your pick Qwen: Qwen4 35B A3B. BloomGauge will not switch away from it."),
                         "Holding your pick Qwen 4 35B. BloomGauge will not switch away from it.")
        self.assertEqual(plain("Thinking Machines: Inkling 2 Mini is Recommended"), "Inkling 2 Mini is Recommended")
        self.assertIsNone(plain(None))
        self.assertEqual(short("sandbox:mac-c8-m16"), "Sandbox · agent session (8 vCPU)")
        self.assertEqual(short("EigenLabs/Something-New"), "Something-New")
        self.assertEqual(short(""), "")
        self.assertEqual(short_advisor("base_reward"), "base_reward")   # the advisor's smaller table
        self.assertEqual(short("base_reward"), "Base reward")

    def test_sources(self):
        self.assertEqual([src(m) for m in ("sandbox:linux-arm64-4cpu-16gb", "base_reward", "gemma-4-26b-qat-4bit")],
                         ["sandbox", "reward", "inference"])


class Time(unittest.TestCase):
    def test_epoch_iso_drops_fractions(self):
        self.assertEqual(epoch_iso("2026-11-12T23:05:27.419429Z"), epoch_iso("2026-11-12T23:05:27Z"))
        self.assertEqual(epoch_iso("1970-01-01T00:01:00Z"), 60)

    def test_mins(self):
        self.assertEqual([mins(s) for s in (59, 600, 3 * 3600 + 300, 3 * 86400)], ["0 min", "10 min", "3 h 5 min", "3 days"])


class ComboNames(unittest.TestCase):
    def test_bloomgauge_pair(self):
        import dashlib
        pair = '@combo:["EigenLabs/Qwen3.8-27B-4bit-mtp","gemma-4-26b-qat-4bit"]'
        self.assertEqual(dashlib.combo(pair), ["EigenLabs/Qwen3.8-27B-4bit-mtp", "gemma-4-26b-qat-4bit"])
        self.assertEqual(dashlib.short(pair), "Qwen 3.8 27B + Gemma 4 26B")
        self.assertIsNone(dashlib.combo("gemma-4-26b-qat-4bit"))
        self.assertIsNone(dashlib.combo("@combo:not json"))
        self.assertEqual(dashlib.short("@combo:not json"), "@combo:not json")



class DownloadedModels(unittest.TestCase):
    """The models on the Studio's disk, saved by collect.py each run (2026-12-09)."""

    @classmethod
    def setUpClass(cls):
        global dashlib
        import dashlib
    FALLBACK = []                 # nothing is guessed (2026-12-23)

    def dir_with(self, body):
        import tempfile
        d = tempfile.mkdtemp()
        if body is not None:
            with open(os.path.join(d, "models.json"), "w") as f:
                f.write(body)
        return d

    def test_from_file(self):
        d = self.dir_with('{"t": 1, "models": ["gemma-4-26b-qat-4bit", "glm-5.3-flash"]}')
        self.assertEqual(dashlib.downloaded_models(d), ["gemma-4-26b-qat-4bit", "glm-5.3-flash"])

    def test_fallback(self):
        for body in (None, "{", "[]", '{"models": []}', '{"models": "x"}', '{"models": ["ok-id", "two words"]}'):
            self.assertEqual(dashlib.downloaded_models(self.dir_with(body)), self.FALLBACK, body)

    def test_parse_models_list(self):
        txt = '{"filteredByConfig": false, "models": [{"id": "qwen4-35b-a3b"}, {"id": "gemma-4-26b-qat-4bit"}, {"id": "thinkingmachines/Inkling-2-Mini"}]}'
        self.assertEqual(dashlib.parse_models_list(txt), ["gemma-4-26b-qat-4bit", "qwen4-35b-a3b", "thinkingmachines/Inkling-2-Mini"])
        for bad in ("", "x", '{"models": []}', '{"models": [{"id": 5}]}', "null"):
            self.assertEqual(dashlib.parse_models_list(bad), [], bad)

if __name__ == "__main__":
    unittest.main()
