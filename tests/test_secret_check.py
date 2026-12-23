""".githooks against throwaway repositories. The fake secrets are put together here, so this file holds none."""
import os
import secrets
import shutil
import subprocess
import tempfile
import unittest

import testenv  # noqa: F401

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.environ.get("PATH", "") + ":/opt/homebrew/bin:/usr/local/bin"
AT = "@"


@unittest.skipUnless(shutil.which("gitleaks", path=PATH), "gitleaks isn't installed")
class SecretCheck(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.up, self.d = os.path.join(t.name, "up.git"), os.path.join(t.name, "work")
        subprocess.run(["/usr/bin/git", "init", "-q", "--bare", "-b", "main", self.up], check=True)
        subprocess.run(["/usr/bin/git", "init", "-q", "-b", "main", self.d], check=True)
        shutil.copytree(os.path.join(ROOT, ".githooks"), os.path.join(self.d, ".githooks"))
        for f in (".gitleaks.toml", ".gitignore"):
            shutil.copy(os.path.join(ROOT, f), self.d)
        for k, v in (("user.name", "t"), ("user.email", "t" + AT + "example.com"), ("core.hooksPath", ".githooks")):
            self.git("config", k, v)
        with open(os.path.join(self.d, ".git", "private-words"), "w") as f:
            f.write("Zebedee\n\n")
        self.git("remote", "add", "origin", self.up)
        self.git("add", "-A")
        self.ok(self.git("commit", "-qm", "Start"))
        self.ok(self.git("push", "-q", "origin", "main"))

    def git(self, *a, **env):
        return subprocess.run(["/usr/bin/git", *a], cwd=self.d, capture_output=True, text=True, env=dict(os.environ, PATH=PATH, **env))

    def ok(self, r):
        self.assertEqual(r.returncode, 0, r.stderr)

    def put(self, name, text):
        p = os.path.join(self.d, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text + "\n")
        self.git("add", "-f", name)

    def refused(self, name, text):
        self.put(name, text)
        r = self.git("commit", "-qm", "x")
        self.assertNotEqual(r.returncode, 0, "%s was committed" % name)
        self.assertIn("Stopped", r.stderr)
        self.git("rm", "-qf", "--cached", name)
        os.remove(os.path.join(self.d, name))
        return r.stderr

    def test_private_details_are_refused(self):
        tok = secrets.token_hex(16)
        for name, text in (("a.txt", "https://mac.tail" + "ab12cd.ts.net/"), ("b.txt", "ssh me at 10.0" + ".0.77"), ("c.txt", "100.101" + ".2.3"),
                           ("d.txt", "someone" + AT + "gmail.com"), ("e.txt", "https://ntfy" + ".sh/pi-" + tok), ("f.txt", "/api" + "/push/" + tok),
                           ("g.txt", "/Users" + "/alice/x"), ("h.py", 'auth_token = "%s"' % secrets.token_urlsafe(32)),
                           ("i.txt", "-----BEGIN OPENSSH PRIVATE" + " KEY-----\n" + tok * 6 + "\n-----END OPENSSH PRIVATE" + " KEY-----"),
                           ("j.txt", "thanks zebedee"), ("zebedee.txt", "x"), ("a b/k.txt", "ZEBEDEE")):
            with self.subTest(name):
                self.assertNotIn(tok, self.refused("notes/" + name, text))

    def test_ignored_files_cannot_be_forced_in(self):
        for name in ("settings.json", "backend/jobs.db", "x.pem", "id_ed25519", "backend/secrets.json"):
            with self.subTest(name):
                self.assertIn("ignore list", self.refused(name, "x"))

    def test_ordinary_changes_pass(self):
        self.put("docs/ok.txt", "owner" + AT + "example.com git" + AT + "github.com 127.0.0.1 10.5.2 /Users/me/x https://mac.example.ts.net")
        self.ok(self.git("commit", "-qm", "Fine\n\nCo-Authored-By: C <noreply" + AT + "anthropic.com>"))
        self.ok(self.git("push", "-q", "origin", "main"))
        self.git("rm", "-q", "docs/ok.txt")
        self.ok(self.git("commit", "-qm", "Remove it"))
        self.ok(self.git("push", "-q", "origin", "main:refs/heads/new"))
        self.ok(self.git("push", "-q", "origin", ":refs/heads/new"))

    def test_push_catches_what_a_skipped_commit_check_let_in(self):
        def push_refused():
            r = self.git("push", "-q", "origin", "main")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("Stopped", r.stderr)
            self.assertNotEqual(self.git("push", "-q", "origin", "main:refs/heads/other").returncode, 0)
            self.git("reset", "-q", "--hard", "origin/main")
        self.put("docs/s.txt", "someone" + AT + "gmail.com")
        self.git("commit", "-qnm", "x")
        self.git("rm", "-q", "docs/s.txt")
        self.git("commit", "-qnm", "gone again, but still in the history")
        push_refused()
        self.put("docs/s.txt", "zebedee")
        self.git("commit", "-qnm", "x")
        push_refused()
        self.git("commit", "-qn", "--allow-empty", "-m", "For Zebedee")
        push_refused()
        self.git("commit", "-qn", "--allow-empty", "-m", "x", GIT_AUTHOR_EMAIL="someone" + AT + "gmail.com")
        push_refused()

    def test_it_refuses_when_it_cannot_check(self):
        os.remove(os.path.join(self.d, ".gitleaks.toml"))
        self.git("reset", "-q")
        self.put("fine.txt", "x")
        self.assertNotEqual(self.git("commit", "-qm", "x").returncode, 0)


if __name__ == "__main__":
    unittest.main()
