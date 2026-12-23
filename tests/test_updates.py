"""updates.py against real throwaway repositories."""
import json
import os
import subprocess
import tempfile
import unittest

import testenv  # noqa: F401
import updates

NOW = 1798040000


def sh(cwd, *a):
    subprocess.run(["/usr/bin/git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a], cwd=cwd, check=True, capture_output=True)


class Updates(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.src, self.mac, self.state = (os.path.join(t.name, n) for n in ("src", "mac", "updates.json"))
        os.mkdir(self.src)
        sh(self.src, "init", "-q", "-b", "main")
        self.commit("First")
        sh(t.name, "clone", "-q", self.src, self.mac)

    def commit(self, msg):
        sh(self.src, "commit", "-q", "--allow-empty", "-m", msg)

    def at(self, s):
        return updates.current(NOW + s, self.state, self.mac)

    def test_new_version_and_after_the_update(self):
        self.assertEqual(self.at(0), {"checked": NOW, "failing": False, "count": 0, "changes": [], "own": False})
        self.commit("Second")
        self.commit("Third")
        self.assertEqual(self.at(3600)["count"], 0)                  # GitHub isn't asked again yet
        u = self.at(6 * 3600)
        self.assertEqual((u["count"], u["changes"], u["checked"]), (2, ["Third", "Second"], NOW + 6 * 3600))
        sh(self.mac, "reset", "-q", "--hard", "origin/main")         # what update.sh does
        self.assertEqual(self.at(6 * 3600 + 300)["count"], 0)

    def test_it_installs_nothing(self):
        before = updates.git(self.mac, "rev-parse", "HEAD")
        self.commit("Second")
        self.assertEqual(self.at(0)["count"], 1)
        self.assertEqual(updates.git(self.mac, "rev-parse", "HEAD"), before)

    def test_github_not_answering(self):
        self.at(0)
        os.rename(self.src, self.src + "-gone")
        u = self.at(6 * 3600)
        self.assertEqual((u["failing"], u["checked"]), (True, NOW))
        os.rename(self.src + "-gone", self.src)
        self.assertTrue(self.at(6 * 3600 + 600)["failing"])          # tries again after an hour
        self.assertFalse(self.at(7 * 3600)["failing"])

    def test_changes_made_on_this_mac(self):
        with open(os.path.join(self.src, "a"), "w") as f:
            f.write("1")
        sh(self.src, "add", "a")
        self.commit("With a file")
        sh(self.mac, "pull", "-q")
        with open(os.path.join(self.mac, "sounds.mp3"), "w") as f:      # a new file beside the code isn't in the way
            f.write("x")
        self.assertFalse(self.at(0)["own"])
        with open(os.path.join(self.mac, "a"), "w") as f:
            f.write("mine")
        self.assertTrue(self.at(300)["own"])
        sh(self.mac, "commit", "-qam", "My sounds")
        self.commit("Fourth")
        u = self.at(6 * 3600)
        self.assertEqual((u["own"], u["changes"]), (True, ["Fourth"]))

    def test_not_during_an_update(self):
        os.mkdir(os.path.join(self.mac, ".git", "dash-update.lock"))
        self.assertIsNone(self.at(0)["checked"])
        self.assertFalse(os.path.exists(self.state))

    def test_rewritten_history_damaged_state_and_no_clone(self):
        sh(self.src, "commit", "-q", "--amend", "--allow-empty", "-m", "Other")
        self.assertTrue(self.at(0)["own"])                           # update.sh would refuse it too
        for bad in ("{", "[1]", json.dumps({"tried": "x", "checked": True}), json.dumps({"tried": NOW * 2})):
            with open(self.state, "w") as f:
                f.write(bad)
            self.assertEqual(self.at(0)["checked"], NOW, bad)
        self.assertIsNone(updates.current(NOW, self.state, os.path.dirname(self.state)))


if __name__ == "__main__":
    unittest.main()
