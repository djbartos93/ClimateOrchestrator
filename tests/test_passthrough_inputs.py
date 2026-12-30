"""Passthrough input mapping tests (LAB-531, flash check 4a, 2026-12-30).

On this house's wiring the Ecobee fan (G) call arrives on the cooling (Y)
input: it comes on about 1.5 s after a heat call and stays on 30-40 s after
it (the Ecobee fan overrun). The old mirror copied Y straight to the cool
relay, so every Ecobee heat call energized heat and cool together.

Runs the real update_passthrough_relays script through esphome_sim and checks:

  * default (ecobee_y_is_cooling "false"): Y runs the fan, never the cool relay,
    through the whole 4a sequence, the fan overrun and the 1 s poll;
  * ecobee_y_is_cooling "true": Y alone drives the cool relay, but a heat call
    always wins and cool is dropped before any heat relay is energized;
  * invariant, after every test from the write log: heat and cool relays are
    never on at the same time.

Run: python -m unittest discover -s tests   (needs PyYAML)
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from esphome_sim import load_sim  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..", "thermostat-config", "packages")
HEAT = ("heat_stage1_relay", "heat_stage2_relay")
INPUTS = {"w1": "ecobee_w1_input", "w2": "ecobee_w2_input", "y": "ecobee_y1_input", "g": "ecobee_g_input"}


def overlaps(sim):
    """Times at which a heat relay and the cool relay were on together, replayed from the write log."""
    on = {r: False for r in HEAT + ("cool_relay",)}
    bad = []
    for t, relay, state, _, _ in sim.log:
        if relay in on:
            on[relay] = state
            if on["cool_relay"] and (on["heat_stage1_relay"] or on["heat_stage2_relay"]):
                bad.append(t)
    return bad


class PassthroughInputs(unittest.TestCase):
    y_is_cooling = None  # None: use the main.yaml default

    def setUp(self):
        g = {"boot_lockout": False}
        if self.y_is_cooling is not None:
            g["passthrough_y_is_cooling"] = self.y_is_cooling
        self.sim = load_sim(ROOT, numbers={"min_heat_run_minutes": 2, "min_cool_run_minutes": 5}, globals_=g)
        s = self.sim
        s.G["passthrough_mode_active"] = True
        s.state["ecobee_passthrough_mode"] = True
        for inp in INPUTS.values():
            s.G[inp] = False

    def tearDown(self):
        self.assertEqual(overlaps(self.sim), [], "heat and cool relays on together")

    def ecobee(self, **inputs):
        # An input edge runs the mirror (on_press/on_release), as on the device.
        for k, v in inputs.items():
            self.sim.G[INPUTS[k]] = v
        self.sim.execute("update_passthrough_relays")

    def poll(self, seconds):
        # The 1 s passthrough poll interval (intervals.yaml) re-runs the mirror.
        for _ in range(int(seconds)):
            self.sim.advance(1)
            self.sim.execute("update_passthrough_relays")

    def relays(self):
        st = self.sim.state
        return {r: st[r] for r in HEAT + ("cool_relay", "fan_relay")}


class DefaultYIsFan(PassthroughInputs):
    def test_default_comes_from_main_yaml(self):
        self.assertIs(self.sim.G["passthrough_y_is_cooling"], False)

    def test_check_4a_sequence_never_energizes_cool(self):
        # 12:18:29 W1, +0.5 s W2, +1.5 s Y (the G call), W off 37 s later,
        # Y stays on for the ~40 s fan overrun, then drops.
        self.ecobee(w1=True)
        self.sim.advance(0.5)
        self.ecobee(w2=True)
        self.sim.advance(1.0)
        self.ecobee(y=True)
        self.assertEqual(self.relays(), {"heat_stage1_relay": True, "heat_stage2_relay": True,
                                         "cool_relay": False, "fan_relay": True})
        self.poll(37)
        self.ecobee(w2=False)
        self.sim.advance(0.1)
        self.ecobee(w1=False)
        self.assertEqual(self.relays(), {"heat_stage1_relay": False, "heat_stage2_relay": False,
                                         "cool_relay": False, "fan_relay": True})
        self.poll(40)
        self.assertTrue(self.sim.state["fan_relay"], "fan overrun on Y should keep the fan on")
        self.ecobee(y=False)
        self.assertEqual(self.relays(), {r: False for r in HEAT + ("cool_relay", "fan_relay")})
        self.assertEqual(self.sim.writes("cool_relay", True), [])

    def test_fan_on_alone_runs_fan_not_compressor(self):
        # Ecobee fan On with no heat call: only Y comes on.
        self.ecobee(y=True)
        self.poll(5)
        self.assertTrue(self.sim.state["fan_relay"])
        self.assertFalse(self.sim.state["cool_relay"])
        self.ecobee(y=False)
        self.assertFalse(self.sim.state["fan_relay"])
        self.assertEqual(self.sim.writes("cool_relay", True), [])

    def test_g_input_still_runs_fan(self):
        self.ecobee(g=True)
        self.assertTrue(self.sim.state["fan_relay"])
        self.ecobee(g=False)
        self.assertFalse(self.sim.state["fan_relay"])

    def test_stale_cool_relay_dropped_on_next_mirror(self):
        # A cool relay left on (e.g. by older firmware state) is dropped as soon
        # as the mirror runs without a cooling call, before heat comes on.
        self.sim._writer = None
        self.sim.switch("cool_relay", True)
        self.ecobee(w1=True, y=True)
        self.assertFalse(self.sim.state["cool_relay"])
        self.assertTrue(self.sim.state["heat_stage1_relay"])

    def test_passthrough_off_during_fan_overrun_holds_no_compressor(self):
        # 12:19:08: Y came back during the overrun, then passthrough went off.
        # With Y as fan there is no cool relay for the resync to hold for its
        # 5 min minimum run.
        self.ecobee(w1=True, y=True)
        self.poll(130)
        self.ecobee(w1=False)
        self.sim.advance(2)
        self.ecobee(y=True)
        self.sim._writer = None
        self.sim.switch("ecobee_passthrough_mode", False)
        self.sim.advance(30)
        self.assertFalse(self.sim.state["cool_relay"])
        self.assertEqual(self.sim.writes("cool_relay", True), [])


class YIsCooling(PassthroughInputs):
    y_is_cooling = True

    def test_y_alone_drives_cool(self):
        self.ecobee(y=True, g=True)
        self.assertTrue(self.sim.state["cool_relay"])
        self.assertTrue(self.sim.state["fan_relay"])
        self.ecobee(y=False, g=False)
        self.assertFalse(self.sim.state["cool_relay"])

    def test_heat_call_wins_and_cool_drops_first(self):
        self.ecobee(y=True, g=True)
        self.assertTrue(self.sim.state["cool_relay"])
        n = len(self.sim.log)
        self.ecobee(w1=True)
        self.assertFalse(self.sim.state["cool_relay"])
        self.assertTrue(self.sim.state["heat_stage1_relay"])
        writes = [(r, o) for (_, r, o, _, _) in self.sim.log[n:]]
        self.assertLess(writes.index(("cool_relay", False)), writes.index(("heat_stage1_relay", True)))

    def test_y_during_heat_call_never_cools(self):
        self.ecobee(w1=True)
        self.sim.advance(1.5)
        self.ecobee(y=True)
        self.poll(10)
        self.assertFalse(self.sim.state["cool_relay"])
        self.assertTrue(self.sim.state["fan_relay"])
        self.assertEqual(self.sim.writes("cool_relay", True), [])

    def test_short_heat_pulse_respects_compressor_lockout(self):
        # Review B1: Y held, a 1 s W1 pulse drops cool; the compressor must not
        # restart until min_compressor_off_minutes after that stop.
        lockout = self.sim.numbers["min_compressor_off_minutes"] * 60
        self.ecobee(y=True, g=True)
        self.assertTrue(self.sim.state["cool_relay"])
        self.ecobee(w1=True)
        stop = self.sim.writes("cool_relay", False)[-1]
        self.sim.advance(1)
        self.ecobee(w1=False)
        self.poll(lockout - 5)
        self.assertFalse(self.sim.state["cool_relay"])
        self.assertEqual(len(self.sim.writes("cool_relay", True)), 1)
        self.poll(10)
        self.assertTrue(self.sim.state["cool_relay"])
        self.assertGreaterEqual(self.sim.writes("cool_relay", True)[-1] - stop, lockout)

    def test_first_cool_call_has_no_lockout(self):
        self.assertEqual(self.sim.G["last_compressor_stop_time"], 0)
        self.ecobee(y=True)
        self.assertTrue(self.sim.state["cool_relay"])


if __name__ == "__main__":
    unittest.main()
