"""load-models.sh (handover 2026-12-09): reloads the models it's given, Gemma first in a pair."""
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import testenv  # noqa: E402,F401
GEMMA = "gemma-4-26b-qat-4bit"

STUB = r"""#!/bin/bash
echo "$*" >> "$STUBLOG"
[ "$1" = switch ] && [ -n "$STUB_FAIL_SWITCH" ] && exit 1
if [ "$1" = status ] && [ -n "$SBLINE" ]; then echo "$SBLINE"; fi
if [ "$1" = status ]; then
  last=$(grep '^switch' "$STUBLOG" | tail -1 | tr ' ' '\n' | grep -A1 -- --model | grep -v -- --model | grep -v -- '^--$' | paste -sd, -)
  echo "Warm models: $last"
fi
exit 0
"""


class LoadModels(unittest.TestCase):
    def run_script(self, *args, env_extra=None, lock=False, code=0):
        d = tempfile.mkdtemp()
        stub, log = os.path.join(d, "darkbloom"), os.path.join(d, "calls.log")
        with open(stub, "w") as f:
            f.write(STUB)
        os.chmod(stub, 0o755)
        os.makedirs(os.path.join(d, "darkbloom-dash"))
        if lock:                                     # another load running (this test's pid is alive)
            with open(os.path.join(d, "darkbloom-dash", "switch.lock"), "w") as f:
                f.write(str(os.getpid()))
        env = dict(os.environ, HOME=d, DARKBLOOM=stub, STUBLOG=log, **(env_extra or {}))
        p = subprocess.run(["bash", os.path.join(testenv.CODE, "load-models.sh")] + list(args), env=env, timeout=60)
        self.assertEqual(p.returncode, code)
        if not os.path.exists(log):
            return []                       # the stub was never called
        with open(log) as f:
            return [l.strip() for l in f if l.startswith("switch")]

    def test_load_models_single_other(self):
        self.assertEqual(self.run_script("why", "qwen4-35b-a3b"), ["switch --model qwen4-35b-a3b --timeout 900"])

    def test_load_models_pair_gemma_first(self):
        self.assertEqual(self.run_script("why", "thinkingmachines/Inkling-2-Mini", GEMMA),
                         ["switch --model %s --timeout 900" % GEMMA,
                          "switch --model %s --model thinkingmachines/Inkling-2-Mini --timeout 900" % GEMMA])

    def test_load_models_refuses_when_only_watched(self):         # 2026-12-23
        self.assertEqual(self.run_script("why", "qwen4-35b-a3b", env_extra={"DASH_SETTINGS": "/nonexistent"}, code=4), [])

    def test_load_models_busy_lock(self):                          # I5
        self.assertEqual(self.run_script("why", "qwen4-35b-a3b", lock=True, code=75), [])

    def test_load_models_stops_for_sandbox(self):                  # I4
        self.assertEqual(self.run_script("why", "qwen4-35b-a3b", code=3,
                                         env_extra={"SBLINE": "Not serving: held by add-on io.darkbloom.sandbox (job)"}), [])

    def test_load_models_one_try(self):                            # I6
        calls = self.run_script("why", "qwen4-35b-a3b", code=1, env_extra={"STUB_FAIL_SWITCH": "1", "LOAD_TRIES": "1"})
        self.assertEqual(len(calls), 1)

    def test_load_models_needs_a_model(self):
        self.assertEqual(self.run_script("why"), [])


GATE_STUB = r"""#!/bin/bash
echo "$*" >> "$STUBLOG"
[ "$1" = switch ] && [ -n "$STUB_FAIL_SWITCH" ] && exit 1
[ "$1" = restart ] && [ -n "$STUB_FAIL_RESTART" ] && { echo "Error: daemon did not come back"; exit 1; }
[ "$1" = status ] && [ -n "$STUB_NO_STATUS" ] && exit 1
if [ "$1" = status ] && [ -n "$SBLINE" ]; then echo "$SBLINE"; fi
if [ "$1" = status ]; then echo "Enabled model filter: $HELD"; echo "Warm models: $HELD"; [ -n "$SBLINE" ] && echo "$SBLINE"; fi
exit 0
"""
FAKE_LOAD = r"""#!/bin/bash
echo "$1|${*:2}" >> "$LOADLOG"
echo "LOAD_TRIES=$LOAD_TRIES" >> "$LOADLOG.env"
n=$(wc -l < "$LOADLOG" | tr -d " ")
[ "$n" = "${FAIL_CALL:-0}" ] && exit 1
exit 0
"""


class Gate(unittest.TestCase):
    """agent-gate.sh hands load-models.sh the held models (handover 2026-12-09)."""

    def gate(self, command, held="gemma-4-26b-qat-4bit", fail_call=0, wait_calls=0, sbline="",
             models_json='{"models": ["gemma-4-26b-qat-4bit", "qwen4-35b-a3b", "thinkingmachines/Inkling-2-Mini"]}'):
        import time
        d = tempfile.mkdtemp()
        dash = os.path.join(d, "darkbloom-dash")
        os.makedirs(dash)
        for path, body in ((os.path.join(d, "darkbloom"), GATE_STUB), (os.path.join(dash, "load-models.sh"), FAKE_LOAD)):
            with open(path, "w") as f:
                f.write(body)
            os.chmod(path, 0o755)
        loadlog = os.path.join(d, "load.log")
        self.last_dir = d
        if models_json is not None:
            with open(os.path.join(dash, "models.json"), "w") as f:
                f.write(models_json)
        env = dict(os.environ, HOME=d, LOAD_MODELS=os.path.join(dash, "load-models.sh"), DARKBLOOM=os.path.join(d, "darkbloom"), STUBLOG=os.path.join(d, "calls.log"),
                   LOADLOG=loadlog, HELD=held, FAIL_CALL=str(fail_call), SSH_ORIGINAL_COMMAND=command, SBLINE=sbline)
        p = subprocess.run(["bash", os.path.join(testenv.CODE, "agent-gate.sh")], env=env, capture_output=True, text=True, timeout=60)
        for _ in range(50):                         # the restart's reload runs in the background
            if not wait_calls or (os.path.exists(loadlog) and sum(1 for _ in open(loadlog)) >= wait_calls):
                break
            time.sleep(0.1)
        calls = [l.strip() for l in open(loadlog)] if os.path.exists(loadlog) else []
        return p.returncode, calls, p.stderr

    def test_gate_only_watches_unless_control_is_on(self):         # 2026-12-23
        for body in ('{"addons": {"control": false}}', "{}", '{"addons": {"control": "yes"}}', "{broken", None):
            with tempfile.TemporaryDirectory() as d:
                p = os.path.join(d, "s.json")
                if body is not None:
                    with open(p, "w") as f:
                        f.write(body)
                with mock.patch.dict(os.environ, DASH_SETTINGS=p):
                    for cmd in ("restart", "switch qwen4-35b-a3b"):
                        code, calls, err = self.gate(cmd)
                        self.assertEqual((code, calls), (1, []), (body, cmd))
                        self.assertIn("only watched", err)

    def test_gate_switch_single(self):
        code, calls, _ = self.gate("switch qwen4-35b-a3b")
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0].startswith("agent switch ("), calls)
        self.assertTrue(calls[0].endswith("|qwen4-35b-a3b"), calls)

    def test_gate_switch_pair_gemma_first(self):
        code, calls, _ = self.gate("switch thinkingmachines/Inkling-2-Mini gemma-4-26b-qat-4bit")
        self.assertEqual((code, calls[0].split("|")[1]), (0, "gemma-4-26b-qat-4bit thinkingmachines/Inkling-2-Mini"))

    def test_gate_switch_fallback_to_previous(self):
        code, calls, _ = self.gate("switch thinkingmachines/Inkling-2-Mini", held="qwen4-35b-a3b", fail_call=1)
        self.assertEqual([c.split("|")[1] for c in calls], ["thinkingmachines/Inkling-2-Mini", "qwen4-35b-a3b"])
        self.assertTrue(calls[1].startswith("agent switch fallback"), calls)
        self.assertEqual(code, 1)                                   # I5: a switch that didn't happen is a failure

    def test_gate_restart_reloads_held(self):
        code, calls, _ = self.gate("restart", held="qwen4-35b-a3b", wait_calls=1)
        self.assertEqual((code, calls), (0, ["after agent restart|qwen4-35b-a3b"]))

    def test_gate_restart_that_failed_says_so(self):              # audit, 2026-12-23: it said "done"
        with mock.patch.dict(os.environ, STUB_FAIL_RESTART="1"):
            code, calls, _ = self.gate("restart", held="qwen4-35b-a3b", wait_calls=1)
        self.assertEqual((code, calls), (1, ["after agent restart|qwen4-35b-a3b"]))

    def test_gate_switch_needs_a_readable_status(self):
        with mock.patch.dict(os.environ, STUB_NO_STATUS="1"):
            code, calls, err = self.gate("switch qwen4-35b-a3b")
        self.assertEqual((code, calls), (1, []))
        self.assertIn("status can't be read", err)

    def test_gate_knows_darkbloom_0_11s_sandbox_line(self):
        for line, want in (("Sandboxes: running 1 job; free slots Linux 0/1, macOS 2/2", 1), ("Sandboxes: ready; free slots Linux 1/1, macOS 2/2", 0)):
            code, _, _ = self.gate("switch qwen4-35b-a3b", sbline=line)
            self.assertEqual(code, want, line)

    def test_gate_restart_no_held_list(self):                      # I2: refused before restarting
        code, calls, err = self.gate("restart", held="none")
        self.assertEqual((code, calls), (1, []))
        self.assertIn("can't tell which models", err)

    def test_gate_refuses_during_sandbox(self):                    # I4
        for cmd in ("restart", "switch qwen4-35b-a3b"):
            code, calls, err = self.gate(cmd, sbline="Not serving: held by add-on io.darkbloom.sandbox (job)")
            self.assertEqual((code, calls), (1, []), cmd)
            self.assertIn("Sandbox job", err)
        code, _, _ = self.gate("restart", held="qwen4-35b-a3b", sbline="Sandboxes: busy, 1 job running; free slots Linux 0/1", wait_calls=0)
        self.assertEqual(code, 1)

    def test_gate_switch_one_try(self):                            # I6: fits the dashboard's wait
        self.gate("switch qwen4-35b-a3b")
        with open(os.path.join(self.last_dir, "load.log.env")) as f:
            self.assertEqual(f.read().strip(), "LOAD_TRIES=1")

    def test_gate_models_from_disk_list(self):
        only_gemma = '{"t": 1, "models": ["gemma-4-26b-qat-4bit"]}'
        code, calls, err = self.gate("switch qwen4-35b-a3b", models_json=only_gemma)
        self.assertEqual((code, calls), (1, []))
        self.assertIn("unknown model", err)
        code, calls, _ = self.gate("switch glm-5.3-flash", models_json='{"t": 1, "models": ["glm-5.3-flash"]}')
        self.assertEqual((code, len(calls)), (0, 1))
        code, calls, _ = self.gate("switch qwen4-35b-a3b", models_json="{garbled")     # nothing is guessed
        self.assertEqual((code, len(calls)), (1, 0))

    def test_gate_old_model_refused(self):
        code, calls, err = self.gate("switch EigenLabs/Qwen3.8-27B-4bit-mtp")
        self.assertEqual((code, calls), (1, []))
        self.assertIn("unknown model", err)


if __name__ == "__main__":
    unittest.main()
