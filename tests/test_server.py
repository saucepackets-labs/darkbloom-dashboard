#!/usr/bin/env python3
"""Tests for server.py. Run: python3 -m unittest test_server
Starts the server on a free port with a throwaway data folder. Never runs agent-gate.sh: only
actions that are refused before the gate, or that just write the manager file, are posted."""
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.TemporaryDirectory()
DASH, WEB = os.path.join(TMP.name, "dash"), os.path.join(TMP.name, "web")
os.makedirs(DASH); os.makedirs(os.path.join(WEB, "data")); os.makedirs(os.path.join(WEB, "app/assets"))
os.environ.update(DASH_DIR=DASH, DASH_WEB=WEB, JOBS_DB=os.path.join(TMP.name, "j.db"))
sys.path.insert(0, HERE)
import testenv  # noqa: E402,F401
for m in ("dashlib", "server", "advisor", "pages", "collect", "jobs_db"):
    sys.modules.pop(m, None)
import server  # noqa: E402

OWNER = "owner@example.com"
MACBOOK, SERVER = "100.64.0.8", "100.64.0.17"      # a control device, and one that may only look


def setUpModule():
    global SRV, PORT
    # other test modules point these elsewhere when all tests run in one process (update.sh)
    env = mock.patch.dict(os.environ, DASH_DIR=DASH, DASH_WEB=WEB, JOBS_DB=os.path.join(TMP.name, "j.db"))
    env.start()
    unittest.addModuleCleanup(env.stop)
    with open(os.path.join(WEB, "data/home.json"), "w") as f:
        json.dump({"pill": {"level": "ok", "text": "All good"}, "pay_through": 0,
                   "today": {"day": time.strftime("%Y-%m-%d"), "total": 1.0, "sandbox": 0.5, "inference": 0.5, "reward": 0}}, f)
    with open(os.path.join(WEB, "app/index.html"), "w") as f:
        f.write("<!doctype html><title>Studio</title>")
    with open(os.path.join(WEB, "app/assets/index-AB12.js"), "w") as f:
        f.write("console.log(1)")
    with open(os.path.join(WEB, "unpaid.json"), "w") as f:
        f.write("[]")
    with open(os.path.join(DASH, "control-devices"), "w") as f:
        f.write("# may use the buttons\n%s   # MacBook\n" % MACBOOK)
    server.FAST_SEC = 0.2
    server.SBLOG = os.path.join(TMP.name, "agent.log")
    server.USAGE = os.path.join(TMP.name, "usage.json")
    server.DSTATE = os.path.join(TMP.name, "daemon-state-none.json")   # never the real one

    server.TOKEN = os.path.join(TMP.name, "no-token")          # pay polls fail quietly, no network
    server.EARN_URL = "http://127.0.0.1:9/"
    server.B = os.path.join(TMP.name, "no-darkbloom")
    # BloomGauge as "not running", whatever the Mac running the tests has
    server._bg.update(at=time.time() + 10 ** 9, val=(False, "", None))
    SRV = server.Server(("127.0.0.1", 0), server.Handler)
    PORT = SRV.server_address[1]
    threading.Thread(target=SRV.serve_forever, daemon=True).start()
    threading.Thread(target=server._live_loop, daemon=True).start()


def tearDownModule():
    SRV.shutdown()
    SRV.server_close()
    TMP.cleanup()


def req(method, path, user=OWNER, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    h = dict(headers or {})
    if user:
        h["Tailscale-User-Login"] = user
    h.setdefault("X-Forwarded-For", MACBOOK)
    c.request(method, path, body=body, headers=h)
    r = c.getresponse()
    data = r.read()
    c.close()
    return r.status, dict(r.getheaders()), data


def post(action, headers=None, **extra):
    h = {"Content-Type": "application/json", "X-Studio-Control": "1"}
    h.update(headers or {})
    return req("POST", "/api/action", body=json.dumps(dict(action=action, **extra)), headers=h)


class Compression(unittest.TestCase):
    def test_gzip_when_asked(self):
        """Big text goes out gzipped to browsers that accept it, as-is to those that don't."""
        import gzip as gz
        big = "x = 1;\n" * 2000
        with open(os.path.join(WEB, "app/assets/index-GZ01.js"), "w") as f:
            f.write(big)
        st, h, body = req("GET", "/assets/index-GZ01.js", headers={"Accept-Encoding": "gzip, br"})
        self.assertEqual((st, h.get("Content-Encoding"), h.get("Vary")), (200, "gzip", "Accept-Encoding"))
        self.assertEqual(gz.decompress(body).decode(), big)
        self.assertLess(len(body), len(big) / 10)
        st, h, body = req("GET", "/assets/index-GZ01.js")
        self.assertEqual((h.get("Content-Encoding"), body.decode()), (None, big))
        # small answers stay plain; JSON answers are gzipped too
        st, h, body = req("GET", "/api/me", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(h.get("Content-Encoding"), None)
        self.assertTrue(json.loads(body))
        st, h, body = req("GET", "/api/days", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(st, 200)
        self.assertIn("days", json.loads(gz.decompress(body) if h.get("Content-Encoding") == "gzip" else body))


class Scores(unittest.TestCase):
    def test_scores_answer_with_no_history(self):
        st, h, body = req("GET", "/api/scores")
        d = json.loads(body)
        self.assertEqual(st, 200)
        self.assertEqual(d["load"]["models"], [])
        self.assertEqual(d["picks"]["scored"], 0)

    def test_tail_reader(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as f:
            f.write("\n".join(json.dumps({"i": i}) for i in range(100)) + "\nnot json\n[1]\n")
        try:
            self.assertEqual([x["i"] for x in server.read_jsonl_tail(f.name, 5)], [97, 98, 99])
        finally:
            os.unlink(f.name)
        self.assertEqual(server.read_jsonl_tail("/nonexistent", 5), [])


class PageSettings(unittest.TestCase):
    """Names and prices from the pages (2026-12-23): anyone who may look can set them; nothing else opens up."""

    def setUp(self):
        self.G, self.S = os.path.join(DASH, "goals.json"), os.path.join(TMP.name, "page-settings.json")
        self.write(self.G, {"studio_price": 4000, "kwh_rate": 0.15, "benchmark": {"usd_per_hour": 0.085, "label": "Best", "source": "a week"}})
        self.write(self.S, {"name": "Studio", "users": [OWNER], "addons": {"control": True}, "macs": {"mac-2": "Rack", "mac-3": "Rack", "mac-4": "Attic"},
                            "drives": [{"key": "external", "name": "Vault", "path": "/Volumes/Vault"}], "later": 1})
        env = mock.patch.dict(os.environ, DASH_SETTINGS=self.S)
        env.start()
        self.addCleanup(env.stop)
        self.addCleanup(lambda: os.path.exists(self.G) and os.remove(self.G))

    def write(self, p, v):
        with open(p, "w") as f:
            f.write(v if isinstance(v, str) else json.dumps(v))

    def read(self, p):
        with open(p) as f:
            return json.load(f)

    def save(self, body, user=OWNER, **headers):
        h = {"Content-Type": "application/json", "X-Studio-Control": "1", **{k.replace("_", "-"): v for k, v in headers.items()}}
        st, _, b = req("POST", "/api/settings", user=user, body=json.dumps(body), headers=h)
        return st, json.loads(b)

    def test_prices_from_a_look_only_device(self):
        st, _, b = req("GET", "/api/settings", headers={"X-Forwarded-For": SERVER})
        d = json.loads(b)
        self.assertEqual((st, d["studio_price"], d["second_mac_price"], d["name"], d["drives"]), (200, 4000, None, "Studio", {"external": "Vault"}))
        self.assertNotIn("users", d)
        st, d = self.save({"studio_price": 5090.5, "second_mac_price": 0, "kwh_rate": 0.2}, X_Forwarded_For=SERVER)
        self.assertEqual((st, d["studio_price"], d["second_mac_price"], d["kwh_rate"]), (200, 5090.5, 0, 0.2))
        g = self.read(self.G)
        self.assertEqual((g["benchmark"]["source"], g["watts"]), ("a week", 150))

    def test_names_leave_the_rest_alone(self):
        before = self.read(self.S)
        st, d = self.save({"name": " Den \u201cMac\u201d ", "leaderboard_name": "Quiet Otter", "drives": {"external": "Big disk"}, "macs": {"mac-4": "", "mac-5": "Shed"}})
        self.assertEqual((st, d["name"], d["macs"]), (200, "Den \u201cMac\u201d", {"mac-2": "Rack", "mac-3": "Rack", "mac-5": "Shed"}))
        s = self.read(self.S)
        self.assertEqual((s["leaderboard_name"], s["drives"]), ("Quiet Otter", [{"key": "external", "name": "Big disk", "path": "/Volumes/Vault"}]))
        self.assertEqual({k: s[k] for k in ("users", "addons", "later")}, {k: before[k] for k in ("users", "addons", "later")})
        self.assertEqual(os.stat(self.S).st_mode & 0o777, 0o600)
        self.assertIsNone(self.save({"name": ""})[1]["name"])            # back to the Mac's own name

    def test_one_mac_with_an_old_id_is_renamed_whole(self):
        self.assertEqual(self.save({"macs": {"mac-3": "Cellar"}})[1]["macs"], {"mac-2": "Cellar", "mac-3": "Cellar", "mac-4": "Attic"})

    def test_two_macs_cant_share_a_name(self):
        for bad in ({"macs": {"mac-5": "Attic"}}, {"macs": {"mac-4": "Rack"}}, {"macs": {"mac-5": "Studio"}}, {"name": "Attic"}, {"macs": {"mac-6": "New", "mac-7": "New"}}):
            self.assertEqual(self.save(bad), (400, {"error": "Two Macs can't have the same name."}), bad)
        self.assertEqual(self.save({"name": "Studio", "macs": {"mac-2": "Rack", "mac-4": "Attic"}})[0], 200)     # as it was

    def test_benchmark(self):
        self.save({"benchmark": {"usd_per_hour": 0.085, "label": "Best"}, "kwh_rate": 0.3})
        self.assertEqual(self.read(self.G)["benchmark"]["source"], "a week")     # not changed, so it keeps where it came from
        self.save({"benchmark": {"usd_per_hour": 0.1, "label": "Mine"}})
        self.assertEqual(self.read(self.G)["benchmark"], {"usd_per_hour": 0.1, "label": "Mine"})

    def test_works_with_control_off(self):
        self.write(self.S, {"users": [OWNER]})
        self.assertEqual(self.save({"studio_price": 1})[0], 200)
        self.assertEqual(post("refresh")[0], 403)

    def test_one_bad_value_saves_nothing(self):
        before = self.read(self.G), self.read(self.S)
        for bad in ({"studio_price": -1}, {"studio_price": "12"}, {"studio_price": True}, {"studio_price": None}, {"studio_price": 1e6}, {"kwh_rate": 15},
                    {"watts": 5}, {"benchmark": 1}, {"benchmark": {"usd_per_hour": 1}}, {}, [1], {"studio_price": 9, "kwh_rate": float("nan")},
                    {"name": "x" * 41}, {"name": "a\nb"}, {"name": 5}, {"macs": {"../x": "a"}}, {"drives": {"external": ""}}, {"drives": {"other": "x"}},
                    {"studio_price": 9, "users": ["me@evil.example.com"]}, {"addons": {"control": True}}, {"address": "https://evil.example.com"},
                    {"web_dir": "/tmp"}, {"local_view": True}, {"service_prefix": "x"}):
            self.assertEqual(self.save(bad)[0], 400, bad)
        self.assertEqual((self.read(self.G), self.read(self.S)), before)

    def test_only_our_own_page_and_people(self):
        before = self.read(self.G)
        self.assertEqual(self.save({"studio_price": 1}, user="someone@else")[0], 403)
        self.assertEqual(self.save({"studio_price": 1}, user=None)[0], 403)
        self.assertEqual(self.save({"studio_price": 1}, Origin="https://evil.example.com")[0], 403)
        self.assertEqual(self.save({"studio_price": 1}, X_Studio_Control="")[0], 400)
        self.assertEqual(self.save({"studio_price": 1}, Content_Type="text/plain")[0], 400)
        self.assertEqual(self.read(self.G), before)

    def test_files_it_cant_read_are_left_alone(self):
        for p, body in ((self.G, {"studio_price": 1}), (self.S, {"leaderboard_label": "x"})):
            for text in ("{broken", "[1]"):
                self.write(p, text)
                self.assertEqual(self.save(body, user=OWNER)[0] in (403, 500), True, (p, text))
                with open(p) as f:
                    self.assertEqual(f.read(), text)
            self.write(p, {"users": [OWNER]})


class Access(unittest.TestCase):
    def test_only_listed_tailscale_logins(self):
        self.assertEqual(req("GET", "/api/me", user=None)[0], 403)
        self.assertEqual(req("GET", "/api/me", user="someone@else")[0], 403)
        self.assertEqual(req("GET", "/api/me")[0], 200)
        with open(os.path.join(DASH, "control.log")) as f:
            self.assertIn("denied GET /api/me from someone@else", f.read())

    def test_only_control_devices_can_use_the_buttons(self):
        # The owner's servers carry the owner's login too: they can look, not press.
        for ip in (SERVER, "", MACBOOK + ", " + SERVER, SERVER + ", " + MACBOOK):
            h = {"X-Forwarded-For": ip}
            self.assertEqual(req("GET", "/api/me", headers=h)[0], 403, ip)
            self.assertEqual(post("quiet_off", headers=h)[0], 403, ip)
            self.assertEqual(post("restart", headers=h)[0], 403, ip)
            self.assertEqual(req("GET", "/data/home.json", headers=h)[0], 200, ip)      # still readable
        with open(os.path.join(DASH, "control.log")) as f:
            self.assertIn("denied POST /api/action from %s on %s: not a control device" % (OWNER, SERVER), f.read())

    def test_no_device_list_means_no_buttons(self):
        p = os.path.join(DASH, "control-devices")
        os.rename(p, p + ".off")
        try:
            self.assertEqual(req("GET", "/api/me")[0], 403)
            self.assertEqual(post("quiet_off")[0], 403)
        finally:
            os.rename(p + ".off", p)
        self.assertEqual(req("GET", "/api/me")[0], 200)

    def test_old_addresses_redirect_to_root(self):
        # The dashboard lives at "/" since 2026-12-09; the v3, v2 and v1 addresses forward there
        # so saved links and the phone's home-screen icon keep working.
        for p in ("/v3", "/v3/", "/v3/index.html", "/v2/", "/v2/index.html", "/old.html"):
            code, h, _ = req("GET", p)
            self.assertEqual((code, h.get("Location")), (302, "/"), p)

    def test_files(self):
        code, h, body = req("GET", "/data/home.json")
        self.assertEqual((code, h["Cache-Control"]), (200, "no-store"))
        self.assertEqual(json.loads(body)["pill"]["text"], "All good")
        self.assertEqual(req("GET", "/data/secrets.json")[0], 404)
        self.assertEqual(req("GET", "/data/../../etc/passwd")[0], 404)
        for p in ("/", "/index.html"):
            code, h, _ = req("GET", p)
            self.assertEqual((code, h["Content-Type"], h["Cache-Control"]), (200, "text/html; charset=utf-8", "no-store"), p)
        code, h, _ = req("GET", "/assets/index-AB12.js")
        self.assertEqual((code, h["Cache-Control"]), (200, "public, max-age=31536000, immutable"))
        self.assertEqual(req("GET", "/assets/../x.js")[0], 404)
        self.assertEqual(req("GET", "/v3/assets/index-AB12.js")[:2][0], 302)   # everything under /v3/ forwards to "/"
        # Earnings' unpaid-jobs CSV (it used to 404 here: only Apache served the file)
        code, h, body = req("GET", "/unpaid.json")
        self.assertEqual((code, h["Cache-Control"], body), (200, "no-store", b"[]"))
        self.assertEqual(req("GET", "/nope")[0], 404)

    def test_me(self):
        me = json.loads(req("GET", "/api/me")[2])
        self.assertEqual((me["user"], me["manager"], me["busy"]), (OWNER, "ours", False))
        self.assertEqual(me["models"], [])            # no models.json yet: nothing is guessed


class Actions(unittest.TestCase):
    def test_only_our_page_can_post(self):
        self.assertEqual(req("POST", "/api/action", body="{}", headers={"Content-Type": "application/json"})[0], 400)
        self.assertEqual(post("quiet_off", headers={"Content-Type": "text/plain"})[0], 400)
        self.assertEqual(post("quiet_off", headers={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(req("POST", "/api/other", body="{}", headers={"Content-Type": "application/json", "X-Studio-Control": "1"})[0], 404)

    def test_refused_post_leaves_the_connection_usable(self):
        c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
        c.request("POST", "/api/action", body=json.dumps({"action": "restart"}),
                  headers={"Tailscale-User-Login": OWNER, "X-Forwarded-For": MACBOOK, "Content-Type": "application/json", "X-Studio-Control": "1", "Origin": "https://evil.example"})
        r = c.getresponse(); r.read()
        self.assertEqual(r.status, 403)
        c.request("GET", "/api/me", headers={"Tailscale-User-Login": OWNER, "X-Forwarded-For": MACBOOK})      # same connection
        r = c.getresponse()
        self.assertEqual((r.status, json.loads(r.read())["user"]), (200, OWNER))
        c.close()

    def test_refused_before_the_gate(self):
        self.assertEqual(json.loads(post("nonsense")[2])["error"], "unknown action")
        self.assertEqual(post("quiet", minutes=0)[0], 400)
        self.assertEqual(post("quiet", minutes="x")[0], 400)
        self.assertEqual(post("switch", model="not-a-model")[0], 400)
        self.assertEqual(post("switch", model="EigenLabs/Qwen3.8-27B-4bit-mtp")[0], 400)   # deleted 2026-12
        with open(os.path.join(DASH, "manager"), "w") as f:
            f.write("bloomgauge\n")
        try:
            code, _, body = post("restart")
            self.assertEqual(code, 409)
            self.assertIn("BloomGauge manages Darkbloom", json.loads(body)["error"])
        finally:
            os.remove(os.path.join(DASH, "manager"))

    def test_unused_owner_codes_are_dropped(self):                 # audit, 2026-12-23
        p = os.path.join(DASH, "agent-approvals")
        self.addCleanup(lambda: os.path.exists(p) and os.remove(p))
        for outcome in (lambda *a, **k: (False, "refused"), lambda *a, **k: 1 / 0):
            with open(p, "w") as f:
                f.write("APPROVED-1111\nAPPROVED-2222\n")
            with mock.patch.object(server, "owner_code", lambda: "APPROVED-2222"), mock.patch.object(server, "gate", outcome):
                try:
                    server.gate_approved("restart")
                except ZeroDivisionError:
                    pass
            with open(p) as f:
                self.assertEqual(f.read(), "APPROVED-1111\n")          # one the owner made by hand stays

    def test_switch_waits_long_enough(self):                       # I6: one 15-min try + 5-min check, twice (fallback)
        import server
        self.assertGreaterEqual(server.SWITCH_GATE_TIMEOUT, 2 * (900 + 300) + 120)

    def test_models_list(self):
        # The models downloaded on the Studio (collect.py saves models.json), else none.
        import server
        self.assertEqual(server.models(), [])
        p = os.path.join(DASH, "models.json")
        with open(p, "w") as f:
            f.write('{"t": 1, "models": ["gemma-4-26b-qat-4bit"]}')
        self.addCleanup(os.remove, p)
        self.assertEqual(json.loads(req("GET", "/api/me")[2])["models"], ["gemma-4-26b-qat-4bit"])
        self.assertEqual(post("switch", model="qwen4-35b-a3b")[0], 400)     # not downloaded any more

    def test_take_control_back(self):
        self.addCleanup(lambda: os.path.exists(os.path.join(DASH, "manager")) and os.remove(os.path.join(DASH, "manager")))
        self.assertEqual(post("hand_to_bloomgauge")[0], 400)                     # gone since 2026-12-23
        with open(os.path.join(DASH, "manager"), "w") as f:
            f.write("bloomgauge\n")
        job = json.loads(post("take_control")[2])["job"]
        self.assertTrue(job["ok"])
        self.assertNotIn("_long", job)
        self.assertEqual(job["output"], "our watchdog and reloads are back on; models stay as you chose them")
        with open(os.path.join(DASH, "manager")) as f:
            self.assertEqual(f.read(), "ours\n")
        jobs = json.loads(req("GET", "/api/jobs")[2])["jobs"]
        self.assertEqual(jobs[0]["action"], "take control back")       # newest first

    def test_take_control_refused_while_bloomgauge_manages(self):
        saved = dict(server._bg)
        server._bg.update(at=time.time() + 10 ** 9, val=(True, "best", None))
        try:
            code, _, body = post("take_control")
            self.assertEqual(code, 409)
            self.assertIn("Quit BloomGauge on the Studio first", json.loads(body)["error"])
        finally:
            server._bg.update(saved)


class OtherMacs(unittest.TestCase):
    """What settings.json changes about who gets in and what they can do (2026-12-23)."""

    def use(self, **kw):
        with open(os.environ["DASH_SETTINGS"]) as f:
            d = dict(json.load(f), **kw)
        p = os.path.join(TMP.name, "s-%d.json" % time.time_ns())
        with open(p, "w") as f:
            json.dump(d, f)
        m = mock.patch.dict(os.environ, DASH_SETTINGS=p)
        m.start()
        self.addCleanup(m.stop)

    def ask(self, method="GET", path="/", host="localhost:8790", body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
        c.request(method, path, body=body, headers=dict({"Host": host}, **{k.replace("_", "-"): v for k, v in headers.items()}))
        r = c.getresponse()
        out = r.status, r.read().decode()
        c.close()
        return out

    def test_this_mac_can_look_only_when_local_view_is_on(self):
        self.assertEqual(self.ask()[0], 403)
        self.use(local_view=True)
        self.assertEqual(self.ask()[0], 200)
        self.assertEqual(self.ask(path="/data/home.json", host="127.0.0.1:8790")[0], 200)
        # anything that came through a proxy, or another site's name pointed at this Mac, is still refused
        self.assertEqual(self.ask(X_Forwarded_For="100.64.0.9")[0], 403)
        self.assertEqual(self.ask(host="evil.example:8790")[0], 403)
        self.assertEqual(self.ask(host="")[0], 403)
        self.assertEqual(self.ask(Tailscale_User_Login="stranger@example.com")[0], 403)

    def test_this_mac_can_never_act(self):
        self.use(local_view=True)
        self.assertEqual(self.ask(path="/api/me")[0], 403)
        self.assertEqual(self.ask("POST", "/api/action", body='{"action": "restart"}', X_Studio_Control="1", Content_Type="application/json")[0], 403)

    def test_no_actions_without_the_control_addon(self):
        self.assertEqual(req("GET", "/api/me")[0], 200)
        self.use(addons={})
        self.assertEqual(req("GET", "/api/me")[0], 403)
        for a in ("restart", "switch", "quiet", "refresh", "take_control"):
            code, _, body = post(a)
            self.assertEqual((code, json.loads(body)["error"]), (403, "Control is off on this Mac: it's only watched."), a)
        self.assertEqual(req("GET", "/data/home.json")[0], 200)

    def test_nobody_gets_in_without_a_listed_login(self):
        self.use(users=[])
        self.assertEqual(req("GET", "/")[0], 403)

    def test_page_is_told_which_mac_it_is(self):
        old = os.path.join(WEB, "app/index.html")
        with open(old) as f:
            saved = f.read()
        self.addCleanup(lambda: open(old, "w").write(saved))
        with open(old, "w") as f:
            f.write('<title>Studio</title><meta name="dash" content="">')
        self.use(name='A "b" <c>&')
        t = req("GET", "/")[2]
        t = t.decode() if isinstance(t, bytes) else t
        self.assertIn("<title>A &quot;b&quot; &lt;c&gt;&amp;</title>", t)
        self.assertNotIn("<c>", t)
        self.assertNotIn("owner@example.com", t)


class QAFixes(unittest.TestCase):
    """Found in QA on 2026-11-12; each of these was a real problem."""

    def raw(self, data, read=65536):
        import socket
        sk = socket.create_connection(("127.0.0.1", PORT), timeout=5)
        sk.sendall(data)
        out = b""
        try:
            while len(out) < read:
                chunk = sk.recv(65536)
                if not chunk:
                    break
                out += chunk
        except OSError:
            pass
        sk.close()
        return out

    def test_get_body_cannot_smuggle_a_second_request(self):
        inner = json.dumps({"action": "take_control"}).encode()
        smuggled = (b"POST /api/action HTTP/1.1\r\nHost: 127.0.0.1\r\nTailscale-User-Login: " + OWNER.encode() +
                    b"\r\nX-Studio-Control: 1\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(inner) + inner)
        out = self.raw(b"GET /api/me HTTP/1.1\r\nHost: 127.0.0.1\r\nTailscale-User-Login: intruder@x\r\nContent-Length: %d\r\n\r\n" % len(smuggled) + smuggled)
        self.assertIn(b"400", out.split(b"\r\n", 1)[0])
        self.assertNotIn(b"take control", out)
        self.assertFalse(os.path.exists(os.path.join(DASH, "manager")))          # the hidden action never ran

    def test_chunked_bodies_refused(self):
        out = self.raw(b"POST /api/action HTTP/1.1\r\nHost: 127.0.0.1\r\nTailscale-User-Login: " + OWNER.encode() +
                       b"\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0\r\n\r\n")
        self.assertIn(b"400", out.split(b"\r\n", 1)[0])

    def test_odd_bodies_always_answered(self):
        for body in ('{"action":"quiet","minutes":Infinity}', '{"action":"quiet","minutes":1e400}', "[" * 30000,
                     '{"action":"quiet","minutes":true}', '{"action":"quiet","minutes":1.9}', '{"action":"quiet","minutes":"1_0"}'):
            code = req("POST", "/api/action", body=body, headers={"Content-Type": "application/json", "X-Studio-Control": "1"})[0]
            self.assertEqual(code, 400, body[:40])

    def test_origin_must_match_host_and_port(self):
        self.assertTrue(server.same_origin("https://studio.ts.net", "studio.ts.net"))
        self.assertTrue(server.same_origin("https://Studio.ts.net", "STUDIO.ts.net:443"))      # case doesn't matter
        self.assertFalse(server.same_origin("https://studio.ts.net:4444", "studio.ts.net"))
        self.assertFalse(server.same_origin("http://studio.ts.net", "studio.ts.net:443"))
        self.assertFalse(server.same_origin("null", "studio.ts.net"))

    def test_running_restart_is_never_dropped_from_the_list(self):
        import threading as th
        release = th.Event()
        saved = server.gate, server.owner_code
        server.gate = lambda *a, **k: (release.wait(10), (True, "done"))[1]
        server.owner_code = lambda: "APPROVED-0000"
        try:
            self.assertEqual(post("restart")[0], 200)
            for _ in range(16):
                post("take_control"); post("take_control")
                os.path.exists(os.path.join(DASH, "manager")) and os.remove(os.path.join(DASH, "manager"))
            self.assertEqual(post("restart")[0], 409)                          # still running, still counted
        finally:
            release.set()
            server.gate, server.owner_code = saved
            time.sleep(0.3)

    def test_bad_history_files_dont_break_the_live_view(self):
        for content in ('{"a":1}', "[1, null]", '[{"completedAt":"abc"}]', '[{"completedAt":1e309,"outputTokens":"x"}]', "nonsense"):
            with open(server.USAGE, "w") as f:
                f.write(content)
            v = server.live_view()
            self.assertEqual(v["jobs_60m"], 0, content)
            self.assertIn("pay", v)
        with open(os.path.join(WEB, "data/home.json")) as f:
            good = f.read()
        try:
            for content in ("[1]", '{"today":"x","pay_through":"abc"}'):
                with open(os.path.join(WEB, "data/home.json"), "w") as f:
                    f.write(content)
                self.assertIn("today", server.live_pay(int(time.time())))
        finally:
            with open(os.path.join(WEB, "data/home.json"), "w") as f:
                f.write(good)
        os.remove(server.USAGE)

    def test_sandbox_hold_counts_as_starting(self):
        saved = dict(server._st)
        open(server.SBLOG, "w").close()                       # nothing in the agent log yet
        server._sb["ended_at"] = None
        try:
            server._st.update(text="Not serving: held by add-on io.darkbloom.sandbox: draining since 2026-11-13T03:39:44Z; lease expires in 51s.",
                              at=time.time())
            sb = server.sandbox_live(int(time.time()))
            self.assertEqual((sb["running"], sb["starting"], sb["phase"], sb["since"]), (True, True, "draining", 1794541184))
            server._sb["ended_at"] = 1794541356                 # a job ended but the Mac is still held
            sb = server.sandbox_live(int(time.time()))
            self.assertEqual((sb["running"], sb["phase"]), (True, "between"))
            server._sb["ended_at"] = None
            server._st.update(text="Serving: open", at=time.time())
            self.assertFalse(server.sandbox_live(int(time.time()))["running"])
        finally:
            server._st.clear(); server._st.update(saved)

    def test_hold_from_daemon_state(self):
        saved, saved_path = dict(server._st), server.DSTATE
        server.DSTATE = os.path.join(TMP.name, "daemon-state.json")     # never the real file
        open(server.SBLOG, "w").close()
        server._sb["ended_at"] = None
        now = time.time()
        def write(holds, written=now):
            with open(server.DSTATE, "w") as f:
                json.dump({"written_at": written, "addon_hold": {"holds": holds}}, f)
        try:
            server._st.update(text="Serving: open", at=now)       # status is behind: the file wins
            write([{"addon": "io.darkbloom.sandbox", "state": "draining", "since_ms": 1794541184000, "lease_expires_at_ms": (now + 60) * 1000, "hold_id": "a"}])
            sb = server.sandbox_live(int(now))
            self.assertEqual((sb["running"], sb["phase"], sb["since"]), (True, "draining", 1794541184))
            sig = server.hold_signature()
            write([{"addon": "io.darkbloom.sandbox", "state": "held", "since_ms": 1794541184000, "lease_expires_at_ms": (now + 60) * 1000, "hold_id": "a"}])
            self.assertNotEqual(server.hold_signature(), sig)    # the loop wakes on this
            write([])                                             # Darkbloom says: no hold
            self.assertFalse(server.sandbox_live(int(now))["running"])
            write([{"addon": "io.darkbloom.sandbox", "state": "held", "since_ms": 1, "lease_expires_at_ms": (now - 60) * 1000}])
            self.assertFalse(server.sandbox_live(int(now))["running"])   # expired lease
            server._st.update(text="Not serving: held by add-on io.darkbloom.sandbox: held since 2026-11-13T03:39:44Z; lease expires in 51s.", at=now)
            write([], written=now - 120)                          # old file: fall back to status
            self.assertTrue(server.sandbox_live(int(now))["running"])
            for bad in ("[]", "{\"written_at\": \"x\", \"addon_hold\": 5}", "nope"):
                with open(server.DSTATE, "w") as f:
                    f.write(bad)
                self.assertTrue(server.sandbox_live(int(now))["running"])
        finally:
            server._st.clear(); server._st.update(saved)
            try:
                os.remove(server.DSTATE)
            except OSError:
                pass
            server.DSTATE = saved_path

    def test_running_job_wins_over_one_booting(self):
        now = time.time()
        with open(server.SBLOG, "w") as f:
            f.write("darkbloom-sandbox info worker_started allocation_id=mac1 profile=macos_arm64 slot=0\n")
            f.write('darkbloom-sandbox info worker_diagnostic worker=mac1 line={"event":"job_started","at":%.1f}\n' % (now - 300))
            f.write("darkbloom-sandbox info worker_started allocation_id=lin1 profile=linux_arm64 slot=0\n")
        sb = server.sandbox_live(int(now))
        self.assertEqual((sb["running"], sb["starting"], sb["profile"], sb["jobs"]), (True, False, "macos_arm64", 2))
        open(server.SBLOG, "w").close()

    def test_absurd_numbers_rejected(self):
        self.assertEqual([server.num(x) for x in (True, 1e300, float("nan"), "1e308", "12.5", 7)], [0, 0, 0, 0, 12.5, 7])
        with open(server.USAGE, "w") as f:
            json.dump([{"completedAt": time.time() - 30, "outputTokens": 1e308}, {"completedAt": time.time() - 20, "outputTokens": 1e308},
                       {"completedAt": True}], f)
        v = server.live_view()
        self.assertEqual((v["jobs_60m"], max(m["tokens"] for m in v["minutes"])), (2, 0))
        os.remove(server.USAGE)

    def test_connection_cap(self):
        import socket
        saved = server.MAX_CONNECTIONS
        server.MAX_CONNECTIONS = SRV._open + 2
        held = []
        try:
            for _ in range(2):
                sk = socket.create_connection(("127.0.0.1", PORT), timeout=5)
                sk.sendall(b"GET /api/me HTTP/1.1\r\n")            # half a request: holds a slot
                held.append(sk)
            time.sleep(0.3)
            extra = socket.create_connection(("127.0.0.1", PORT), timeout=5)
            extra.sendall(b"GET /api/me HTTP/1.1\r\nHost: x\r\nTailscale-User-Login: " + OWNER.encode() + b"\r\n\r\n")
            try:
                got = extra.recv(100)
            except OSError:
                got = b""
            extra.close()
            self.assertEqual(got, b"")                              # closed at once, no thread started
        finally:
            for sk in held:
                sk.close()
            server.MAX_CONNECTIONS = saved
            time.sleep(0.3)
        self.assertEqual(req("GET", "/api/me")[0], 200)              # back to normal

    def test_viewer_cap(self):
        saved = server.MAX_VIEWERS
        server.MAX_VIEWERS = 0
        try:
            self.assertEqual(req("GET", "/api/stream")[0], 503)
        finally:
            server.MAX_VIEWERS = saved


class Stream(unittest.TestCase):
    def test_live_events(self):
        c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=15)
        c.request("GET", "/api/stream", headers={"Tailscale-User-Login": OWNER})
        r = c.getresponse()
        self.assertEqual((r.status, r.getheader("Content-Type")), (200, "text/event-stream"))
        events, buf, deadline = [], b"", time.time() + 10
        while time.time() < deadline and len(events) < 2:
            buf += r.read1(65536) if hasattr(r, "read1") else r.fp.read1(65536)
            while b"\n\n" in buf:
                block, buf = buf.split(b"\n\n", 1)
                if block.startswith(b"event: live"):
                    events.append(json.loads(block.split(b"data: ", 1)[1]))
        r.close()
        c.close()
        self.assertGreaterEqual(len(events), 2)                      # one right away, then each new view
        v = events[-1]
        for k in ("now", "minutes", "sandbox", "pay", "machine", "status"):
            self.assertIn(k, v)
        self.assertEqual(len(v["minutes"]), 60)
        self.assertIn("sent", v)                                     # the server's clock, for the page
        self.assertIn("totals", v["pay"])                            # every total comes from the job database

    def test_live_once(self):
        v = json.loads(req("GET", "/api/live")[2])
        self.assertIn("sandbox", v)


class Pieces(unittest.TestCase):
    def test_sandbox_from_the_agent_log(self):
        now = int(time.time())
        with open(server.SBLOG, "w") as f:
            f.write("x info worker_started allocation_id=w1 profile=macos_arm64 slot=0\n")
            f.write('x info worker_diagnostic worker=w1 line={"event":"vm_started","at":%d}\n' % (now - 100))
            f.write('x info worker_diagnostic worker=w1 line={"event":"job_started","at":%d}\n' % (now - 60))
        sb = server.sandbox_live(now)
        self.assertEqual((sb["running"], sb["starting"], sb["since"], sb["kind"], sb["profile"]), (True, False, now - 60, "job", "macos_arm64"))
        with open(server.SBLOG, "a") as f:                                  # a second one, still booting
            f.write("x info worker_started allocation_id=w2 profile=linux_arm64 slot=0\n")
        self.assertEqual(server.sandbox_live(now)["list"], [{"os": "linux", "agent": False, "since": None}, {"os": "macos", "agent": False, "since": now - 60}])
        with open(server.SBLOG, "a") as f:
            f.write("x info worker_exited worker=w2\n")
        with open(server.SBLOG, "a") as f:
            f.write('x info worker_diagnostic worker=w1 line={"event":"job_finished","at":%d}\n' % (now - 5))
        sb = server.sandbox_live(now)
        self.assertEqual((sb["running"], sb["ended_at"]), (False, now - 5))
        with open(server.SBLOG, "a") as f:
            f.write("x info agent_session_worker_started allocation_id=as-1 session=s\n")
        sb = server.sandbox_live(now)
        self.assertEqual((sb["running"], sb["kind"]), (True, "agent"))
        os.remove(server.SBLOG)

    def test_drives(self):
        df = ("Filesystem 1024-blocks Used Available Capacity iused ifree %iused Mounted on\n"
              "/dev/disk3s1s1 482797652 12963172 294912000 5% 492854 2951360360 0% /\n"
              "/dev/disk5s1 1953309768 99614720 1853882368 6% 427 18532890040 0% /Volumes/Sandbox SSD\n")
        with mock.patch.object(server, "_cmd", lambda a: df), mock.patch.dict(server._dsk, at=0):
            self.assertEqual(server.drives(), [{"key": "internal", "total_gb": 494, "free_gb": 302}, {"key": "external", "missing": True},
                                               {"key": "sandbox_ssd", "total_gb": 2000, "free_gb": 1898}])
        with mock.patch.object(server, "_cmd", lambda a: ""), mock.patch.dict(server._dsk, at=0):
            self.assertEqual(server.drives(), [])                       # df itself failed: nothing to say, no false alarm

    def test_pay_totals(self):
        now = int(time.time())
        with server.PLOCK:
            server.PAY.clear()
            server.PAY.update({1: (now - 30, "gemma-4-26b-qat-4bit", 100000, 10, 5), 2: (now - 20, "sandbox:linux-arm64-4cpu-16gb", 500000, 0, 0)})
            server._pay.update(ok_at=now, err=None, totals={"today": {"total": 1.6}})
        p = server.live_pay(now)
        self.assertEqual((p["ok"], p["last_10m"], p["rate_10m"]), (True, 0.6, 3.6))
        self.assertEqual(p["today"]["total"], 1.6)                   # from the database totals
        self.assertEqual(p["last_sandbox"]["usd"], 0.5)
        self.assertEqual([x["usd"] for x in p["recent"]], [0.5, 0.1])
        self.assertIsNone(p["last_60m"])                            # less than an hour of pay seen yet
        with server.PLOCK:
            server._pay.update(totals=None)
        self.assertFalse(server.live_pay(now)["ok"])                 # no totals yet: not "ok"
        with server.PLOCK:
            server.PAY.clear()

    def test_db_totals(self):
        import datetime
        import sqlite3
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            con = server.jobs_db.connect(os.path.join(d, "t.db"))
            noon = int(datetime.datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp())
            iso = lambda t: datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            rows = [{"id": 1, "model": "gemma-4-26b-qat-4bit", "amount_micro_usd": 100000, "created_at": iso(noon)},
                    {"id": 2, "model": "sandbox:macos-arm64-12cpu-32gb", "amount_micro_usd": 500000, "created_at": iso(noon + 60)},
                    {"id": 3, "model": "base_reward", "amount_micro_usd": 1000, "created_at": iso(noon + 120)},
                    {"id": 4, "model": "gemma-4-26b-qat-4bit", "amount_micro_usd": 200000, "created_at": iso(noon - 86400)},   # yesterday
                    {"id": 5, "model": "gemma-4-26b-qat-4bit", "amount_micro_usd": 300000, "created_at": iso(noon - 10 * 86400)}]
            server.jobs_db.import_rows(con, rows)
            t = server.db_totals(noon + 600, con)
            self.assertEqual(t["today"], dict(t["today"], sandbox=0.5, inference=0.1, reward=0.001, total=0.601, sandbox_jobs=1, inference_jobs=1))
            self.assertEqual((t["yesterday"]["total"], t["yesterday"]["inference_jobs"]), (0.2, 1))
            self.assertEqual(t["last7"]["total"], 0.801)
            self.assertEqual((t["all"]["total"], t["all"]["jobs"]), (1.101, 5))
            self.assertEqual(len(t["hourly"]), 24)
            self.assertEqual(t["hourly"][-1]["total"], 0.601)        # this hour holds today's three
            con.close()

    def test_models_and_days(self):
        """Each model on its own (2026-11-17): per-model totals, per-model hours, and the
        calendar's day history with every Sandbox slot as one key."""
        import datetime
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            con = server.jobs_db.connect(os.path.join(d, "t.db"))
            server._days.update(key=None, at=0, past={})
            noon = int(datetime.datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp())
            iso = lambda t: datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            G, Q = "gemma-4-26b-qat-4bit", "EigenLabs/Qwen3.8-27B-4bit-mtp"
            rows = [{"id": 1, "model": G, "amount_micro_usd": 100000, "created_at": iso(noon)},
                    {"id": 2, "model": Q, "amount_micro_usd": 40000, "created_at": iso(noon + 30)},
                    {"id": 3, "model": Q, "amount_micro_usd": 20000, "created_at": iso(noon + 40)},
                    {"id": 4, "model": "sandbox:macos-arm64-12cpu-32gb", "amount_micro_usd": 500000, "created_at": iso(noon + 60)},
                    {"id": 5, "model": "sandbox:linux-arm64-8cpu-32gb", "amount_micro_usd": 10000, "created_at": iso(noon + 70)},
                    {"id": 6, "model": "base_reward", "amount_micro_usd": 1000, "created_at": iso(noon + 120)},
                    {"id": 7, "model": G, "amount_micro_usd": 200000, "created_at": iso(noon - 86400)},
                    {"id": 8, "model": "gpt-oss-20b", "amount_micro_usd": 300000, "created_at": iso(noon - 10 * 86400)}]
            server.jobs_db.import_rows(con, rows)
            t = server.db_totals(noon + 600, con)
            m = {r["model"]: r for r in t["models"]}
            self.assertEqual(sorted(m), sorted([G, Q, "gpt-oss-20b"]))          # no Sandbox, no base reward
            self.assertEqual(m[Q]["today"], {"usd": 0.06, "jobs": 2, "serving_min": 10, "per_hour": None})
            self.assertEqual(m[G]["last7"], {"usd": 0.3, "jobs": 2, "tokens_in": 0, "tokens_out": 0, "serving_min": 20, "per_hour": None})   # rows without tokens
            self.assertEqual(m[G]["all"], {"usd": 0.3, "jobs": 2})
            self.assertEqual(m["gpt-oss-20b"]["last7"], {"usd": 0, "jobs": 0, "tokens_in": 0, "tokens_out": 0, "serving_min": 0, "per_hour": None})
            self.assertEqual(m["gpt-oss-20b"]["all"], {"usd": 0.3, "jobs": 1})
            self.assertEqual(m["gpt-oss-20b"]["last_t"], noon - 10 * 86400)
            self.assertEqual(t["models"][0]["model"], G)                        # most paid this week first
            self.assertEqual(t["hourly"][-1]["models"][Q], {"usd": 0.06, "jobs": 2})
            days = server.db_days(noon + 600, con)
            today = datetime.date.fromtimestamp(noon).isoformat()
            self.assertEqual(days[today]["sandbox"], [510000, 2])               # both slots, one key
            self.assertEqual(days[today][Q], [60000, 2])
            self.assertEqual(len(days), 3)
            # per-model series: 24 hourly buckets, the job at noon in its bucket, rates per hour
            sv = server.series_view(noon + 600, "24h", con)
            self.assertEqual((sv["step"], len(sv["rows"])), (3600, 24))
            last = sv["rows"][-1]
            self.assertTrue(last["live"])
            self.assertEqual(last["jobs"], {G: 1, Q: 2})
            self.assertEqual(last["usd_h"][Q], round(0.06 / (600 / 3600), 5))   # 10 minutes in
            self.assertEqual((last["sandbox"], last["sandbox_jobs"], last["reward"], last["total"]), (0.51, 2, 0.001, 0.671))
            self.assertEqual(last["models"][Q], {"usd": 0.06, "jobs": 2})
            self.assertEqual(server.series_view(noon + 600, "nonsense", con)["range"], "24h")
            self.assertEqual(len(server.series_view(noon + 600, "1h", con)["rows"]), 30)
            # end of day: so far, plus the average of the last 7 complete days for the hours left
            server._eod.update(key=None, avg=None)
            e = server.eod_estimate(noon + 600, con, 0.731)
            self.assertEqual(e["days"], 7)
            self.assertGreaterEqual(e["usd"], 0.73)
            con.close()


class TestModelPrices(unittest.TestCase):
    """List price and the 7-day pay check per model (2026-12-09): paid vs the list-price value
    of the tokens served, from network/pricing.json."""
    Q4 = "qwen4-35b-a3b"
    PRICES = {Q4: {"input": 0.024, "output": 0.144}}

    def _totals(self, jobs, prices=None):
        import datetime
        noon = int(datetime.datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp())
        iso = lambda t: datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with tempfile.TemporaryDirectory() as d:
            con = server.jobs_db.connect(os.path.join(d, "t.db"))
            server._days.update(key=None, at=0, past={})
            rows = [dict(j, id=i + 1, created_at=iso(noon + i)) for i, j in enumerate(jobs)]
            server.jobs_db.import_rows(con, rows)
            try:
                return {r["model"]: r for r in server.db_totals(noon + 600, con, self.PRICES if prices is None else prices)["models"]}
            finally:
                con.close()

    def _jobs(self, n, paid, model=Q4, tin=1000, tout=1000):
        return [{"model": model, "amount_micro_usd": paid, "prompt_tokens": tin, "completion_tokens": tout} for _ in range(n)]

    def test_tokens_price_and_check(self):
        m = self._totals(self._jobs(60, 168))[self.Q4]          # 1,000 in + 1,000 out at list = 24 + 144
        self.assertEqual(m["last7"]["tokens_in"], 60000)
        self.assertEqual(m["last7"]["tokens_out"], 60000)
        self.assertEqual(m["price"], {"input": 0.024, "output": 0.144})
        self.assertEqual(m["check"], {"of_list": 1.0, "jobs": 60, "ok": True})

    def test_paycheck_below_list_warns(self):
        m = self._totals(self._jobs(60, 150))[self.Q4]
        self.assertEqual(m["check"]["of_list"], 0.893)
        self.assertFalse(m["check"]["ok"])

    def test_paycheck_above_list_is_ok(self):
        m = self._totals(self._jobs(60, 180))[self.Q4]
        self.assertEqual(m["check"]["of_list"], 1.071)
        self.assertTrue(m["check"]["ok"])

    def test_paycheck_needs_50_jobs(self):
        m = self._totals(self._jobs(49, 168))[self.Q4]
        self.assertIsNone(m["check"])
        self.assertEqual(m["price"], {"input": 0.024, "output": 0.144})

    def test_paycheck_ignores_jobs_without_tokens(self):
        m = self._totals(self._jobs(60, 168) + self._jobs(10, 1000000, tin=None, tout=None))[self.Q4]
        self.assertEqual(m["check"]["of_list"], 1.0)
        self.assertEqual(m["check"]["jobs"], 60)
        self.assertEqual(m["last7"]["jobs"], 70)

    def test_model_without_price(self):
        m = self._totals(self._jobs(60, 168, model="gpt-oss-20b"))["gpt-oss-20b"]
        self.assertIsNone(m["price"])
        self.assertIsNone(m["check"])
        self.assertEqual(m["last7"]["tokens_out"], 60000)

    def test_serving_minutes_per_model(self):
        """Minutes serving = 10-minute blocks with paid jobs, so a model that ran 3 hours can be
        compared per hour with one that ran 30 minutes (Home showed Qwen 4 "paying more" only
        because it had been loaded longer, 2026-12-09)."""
        import datetime
        noon = int(datetime.datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp())
        iso = lambda t: datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        G = "gemma-4-26b-qat-4bit"
        jobs = [(self.Q4, noon - 7200 + i * 600) for i in range(12)]      # 12 blocks: 2 hours
        jobs += [(self.Q4, noon - 7200 + 30)]                              # same block as the first
        jobs += [(G, noon - 1800), (G, noon - 1200), (G, noon - 600)]     # 3 blocks: 30 minutes
        jobs += [(G, noon - 3 * 86400)]                                    # 3 days ago: 7 days only
        with tempfile.TemporaryDirectory() as d:
            con = server.jobs_db.connect(os.path.join(d, "t.db"))
            server._days.update(key=None, at=0, past={})
            server.jobs_db.import_rows(con, [{"id": i + 1, "model": m, "amount_micro_usd": 100, "created_at": iso(t)}
                                             for i, (m, t) in enumerate(jobs)])
            rows = {r["model"]: r for r in server.db_totals(noon + 60, con, {})["models"]}
            con.close()
        self.assertEqual(rows[self.Q4]["today"]["serving_min"], 120)
        self.assertEqual(rows[self.Q4]["last7"]["serving_min"], 120)
        self.assertEqual(rows[G]["today"]["serving_min"], 30)
        self.assertEqual(rows[G]["last7"]["serving_min"], 40)

    def _write_prices(self, path, inp, out=144000, model="qwen4-35b-a3b"):
        with open(path, "w") as f:
            json.dump({"prices": [{"model": model, "input_price": inp, "output_price": out}]}, f)
        os.utime(path, (time.time() + inp, time.time() + inp))    # a new mtime each write

    def test_price_change_is_recorded(self):
        """A changed price is remembered (network/price-changes.json) with when it changed, so the
        pay check doesn't call a week valued at the new price "underpaid". (review, 2026-12-09)"""
        with tempfile.TemporaryDirectory() as d:
            pf, cf = os.path.join(d, "pricing.json"), os.path.join(d, "price-changes.json")
            self._write_prices(pf, 24000)
            self.assertNotIn("changed", server.load_prices(pf, cf)[self.Q4])
            self._write_prices(pf, 30000)
            p = server.load_prices(pf, cf)[self.Q4]
            self.assertEqual(p["input"], 0.03)
            self.assertAlmostEqual(p["changed"], time.time(), delta=5)
            server._prices.update(path=None, mtime=None, prices={})   # as after a restart
            self.assertAlmostEqual(server.load_prices(pf, cf)[self.Q4]["changed"], time.time(), delta=5)

    def test_check_after_price_change_is_not_a_warning(self):
        prices = {self.Q4: {"input": 0.024, "output": 0.144, "changed": time.time() - 86400}}
        m = self._totals(self._jobs(60, 150), prices)[self.Q4]      # 0.893 of the new price
        self.assertEqual(m["check"]["of_list"], 0.893)
        self.assertTrue(m["check"]["ok"])
        self.assertTrue(m["check"]["price_changed"])
        self.assertEqual(m["price"], {"input": 0.024, "output": 0.144})

    def test_old_price_change_no_longer_counts(self):
        prices = {self.Q4: {"input": 0.024, "output": 0.144, "changed": time.time() - 8 * 86400}}
        m = self._totals(self._jobs(60, 150), prices)[self.Q4]
        self.assertFalse(m["check"]["ok"])
        self.assertNotIn("price_changed", m["check"])

    def test_paycheck_too_good_is_flagged(self):
        """Over 120% of list is more likely a wrong price row or a reused model id than a windfall:
        flag it "high" (2026-12-09)."""
        m = self._totals(self._jobs(60, 210))[self.Q4]               # 210 / 168 = 1.25
        self.assertEqual(m["check"]["of_list"], 1.25)
        self.assertFalse(m["check"]["ok"])
        self.assertTrue(m["check"]["high"])

    def test_paycheck_at_120_is_ok(self):
        m = self._totals(self._jobs(60, 201))[self.Q4]               # 201 / 168 = 1.196
        self.assertTrue(m["check"]["ok"])
        self.assertNotIn("high", m["check"])

    def test_paycheck_high_after_price_cut_is_the_change(self):
        prices = {self.Q4: {"input": 0.024, "output": 0.144, "changed": time.time() - 86400}}
        m = self._totals(self._jobs(60, 210), prices)[self.Q4]
        self.assertTrue(m["check"]["ok"])
        self.assertTrue(m["check"]["price_changed"])
        self.assertNotIn("high", m["check"])

    def _serving(self, jobs, now):
        import datetime
        iso = lambda t: datetime.datetime.fromtimestamp(t, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with tempfile.TemporaryDirectory() as d:
            con = server.jobs_db.connect(os.path.join(d, "t.db"))
            server._days.update(key=None, at=0, past={})
            server.jobs_db.import_rows(con, [{"id": i + 1, "model": self.Q4, "amount_micro_usd": usd, "created_at": iso(t)}
                                             for i, (t, usd) in enumerate(jobs)])
            try:
                return {r["model"]: r for r in server.db_totals(now, con, {})["models"]}[self.Q4]
            finally:
                con.close()

    def _noon(self):
        import datetime
        return int(datetime.datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp())

    def test_block_in_progress_counts_elapsed_minutes(self):
        """Early in the day, the 10-minute block still running counted as a whole 10 minutes, so
        one job projected x6 (review, 2026-12-09). Now it counts only the minutes gone by."""
        noon = self._noon()
        m = self._serving([(noon - 1200, 100), (noon - 600, 100), (noon + 30, 100)], noon + 120)
        self.assertEqual(m["today"]["serving_min"], 22)              # 2 whole blocks + 2 minutes

    def test_per_hour_waits_for_30_minutes(self):
        noon = self._noon()
        m = self._serving([(noon - 1200, 100000), (noon - 600, 100000)], noon + 60)     # 20 min
        self.assertIsNone(m["today"]["per_hour"])
        m = self._serving([(noon - 1800 + i * 600, 100000) for i in range(3)], noon + 60)   # 30 min, $0.30
        self.assertEqual(m["today"]["per_hour"], 0.6)
        self.assertEqual(m["last7"]["per_hour"], 0.6)

    def test_load_prices_odd_model_value(self):
        """A model id that isn't text is skipped, never an error that would freeze the pay totals."""
        with tempfile.TemporaryDirectory() as d:
            pf = os.path.join(d, "p.json")
            with open(pf, "w") as f:
                json.dump({"prices": [{"model": ["x"], "input_price": 1, "output_price": 1},
                                      {"model": self.Q4, "input_price": 24000, "output_price": 144000}]}, f)
            self.assertEqual(server.load_prices(pf, os.path.join(d, "c.json")), {self.Q4: {"input": 0.024, "output": 0.144}})

    def test_serving_minutes_count_paid_jobs_only(self):
        rows = self._totals(self._jobs(60, 168) + [{"model": "gpt-oss-20b", "amount_micro_usd": 0,
                                                     "prompt_tokens": 1, "completion_tokens": 1}])
        self.assertEqual(rows["gpt-oss-20b"]["today"]["serving_min"], 0)

    def test_load_prices_missing_or_broken(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(server.load_prices(os.path.join(d, "nope.json"), os.path.join(d, "c.json")), {})
            bad = os.path.join(d, "bad.json")
            with open(bad, "w") as f:
                f.write("not json")
            self.assertEqual(server.load_prices(bad, os.path.join(d, "c.json")), {})
            good = os.path.join(d, "good.json")
            with open(good, "w") as f:
                json.dump({"prices": [{"model": self.Q4, "input_price": 24000, "output_price": 144000}]}, f)
            self.assertEqual(server.load_prices(good, os.path.join(d, "c.json")), {self.Q4: {"input": 0.024, "output": 0.144}})


if __name__ == "__main__":
    unittest.main()


# The live status gives the advisor `darkbloom cache status` too, so Home's Cache drive light
# has a reading when `darkbloom status` prints no storage check (0.10.24; 2026-12-09)
class LiveCacheStatus(unittest.TestCase):
    def test_live_status_passes_cache_status(self):
        import advisor
        seen = {}
        with open(os.path.join(DASH, "cache-status.txt"), "w") as fh:
            fh.write("Cache directory: /Volumes/Cache SSD/x\nStorage check: passed\n")

        def fake_build(*a, **k):
            seen.update(k)
            raise RuntimeError("stop")
        saved = (advisor.build, server.status_text, server.bloomgauge)
        advisor.build, server.status_text, server.bloomgauge = fake_build, (lambda: "Daemon: running"), (lambda *a: (False, "", None))
        try:
            with self.assertRaises(RuntimeError):
                server.live_status(int(time.time()))
        finally:
            advisor.build, server.status_text, server.bloomgauge = saved
            os.remove(os.path.join(DASH, "cache-status.txt"))
        self.assertIn("Storage check: passed", seen.get("cache_st", ""))


class StatusFromCollector(unittest.TestCase):
    """The live view reads the collector's status.txt instead of running `darkbloom status`
    itself (each run leaks WindowServer ports, 2026-12-12); it runs it only when the file is
    stale, and then at most every STATUS_RUN_SEC."""

    def setUp(self):
        import collect
        self.collect = collect
        self.path = os.path.join(DASH, "status.txt")
        self.saved = (collect.run_out, dict(server._st))
        self.runs = []
        real = collect.run_out
        # Count only `darkbloom status` runs; the live loop's other commands go to the real one.
        collect.run_out = lambda args, name: ((self.runs.append(args), "Daemon: own run")[1]
                                              if list(args[-1:]) == ["status"] else real(args, name))
        server._st.clear(); server._st.update(at=0, text="")
        # A clock far ahead of the real one, so the server's own live loop (which may call
        # status_text with the real time) can't make these calls look already-cached.
        self.now = time.time() + 10 ** 6

    def tearDown(self):
        self.collect.run_out = self.saved[0]
        server._st.clear(); server._st.update(self.saved[1])
        if os.path.exists(self.path):
            os.remove(self.path)

    def write(self, text, age):
        with open(self.path, "w") as fh:
            fh.write(text + "\n")
        t = self.now - age
        os.utime(self.path, (t, t))

    def test_fresh_file_is_used_without_running_status(self):
        self.write("Daemon: running\nWarm models: qwen4-35b-a3b", 120)
        self.assertEqual(server.status_text(self.now), "Daemon: running\nWarm models: qwen4-35b-a3b")
        self.assertEqual(self.runs, [])

    def test_rereads_only_every_status_sec(self):
        now = self.now
        self.write("Daemon: running", 10)
        server.status_text(now)
        self.write("Daemon: stopped", 10)
        self.assertEqual(server.status_text(now + 30), "Daemon: running")
        self.assertEqual(server.status_text(now + server.STATUS_SEC), "Daemon: stopped")

    def test_stale_file_falls_back_to_own_run_rate_limited(self):
        now = self.now
        self.write("Daemon: running", server.STATUS_FILE_MAX + 60)
        self.assertEqual(server.status_text(now), "Daemon: own run")
        self.assertEqual(len(self.runs), 1)
        server.status_text(now + server.STATUS_SEC)        # still stale, but ran 60 s ago
        self.assertEqual(len(self.runs), 1)
        server.status_text(now + server.STATUS_RUN_SEC)
        self.assertEqual(len(self.runs), 2)

    def test_missing_file_falls_back_to_own_run(self):
        self.assertEqual(server.status_text(self.now), "Daemon: own run")
        self.assertEqual(len(self.runs), 1)
