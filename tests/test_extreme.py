"""Extreme saving mode: four behaviours on top of Strict Mode, safety untouched.

1. a tighter kW limit in the peak band (70 % of the household's max kW);
2. no chore left running into the peak;
3. cooling not set below 26 °C (household commands), and running ACs eased
   to 26 °C at the peak by the house -- never during heat stress;
4. a daily share of the monthly budget; a chore past it waits for tomorrow.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import budget, db  # noqa: E402
from app.devices import MockAdapter  # noqa: E402
from app.proactive import ProactiveEngine  # noqa: E402
from tests.test_loadplan import StateAdapter  # noqa: E402
from tests.test_phase2 import _cfg  # noqa: E402

ON = [{"action": "power", "value": True}]
PEAK = datetime(2026, 11, 26, 17, 0)      # Korea preset: peak 16-22 h
MORNING = datetime(2026, 11, 26, 10, 0)
BEFORE_PEAK = datetime(2026, 11, 26, 15, 30)


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig = (db.DATA_DIR, db.DB_PATH, budget._last_load_w, dict(budget._house))
        db.DATA_DIR = Path(self._tmp.name)
        db.DB_PATH = db.DATA_DIR / "t.db"
        db.init()
        budget.set_budget(1000)
        budget.set_max_kw(3.0)
        budget.observe(set(), True, None)

    def tearDown(self):
        db.DATA_DIR, db.DB_PATH, budget._last_load_w = self._orig[:3]
        budget._house.clear(); budget._house.update(self._orig[3])
        self._tmp.cleanup()

    def quiet(self):
        return StateAdapter({"fridge": {"power": True}})


class SettingTest(Base):
    def test_off_until_the_household_turns_it_on(self):
        self.assertFalse(budget.extreme())
        self.assertTrue(budget.set_extreme(True))
        self.assertTrue(budget.extreme())
        self.assertFalse(budget.set_extreme(False))
        self.assertFalse(budget.extreme())

    def test_state_reports_the_mode_and_todays_share(self):
        budget.set_extreme(True)
        s = budget.state(MORNING)
        self.assertTrue(s["extreme"])
        self.assertEqual(s["peak_cap_kw"], 2.1)
        self.assertIn("today_allowance_kwh", s)


class PeakLimitTest(Base):
    def test_peak_limit_is_seventy_percent_of_max_kw(self):
        a = self.quiet()
        dev = a.get_device("dehumidifier")
        load = 2300 - budget.power_w(dev, ON)          # the start takes the house to 2.3 kW
        v = budget.can_start(a, "dehumidifier", ON, now=PEAK, load_w=load, channel="chat")
        self.assertEqual(v["decision"], budget.ALLOW, "under 3 kW: Strict Mode allows it")
        budget.set_extreme(True)
        v = budget.can_start(a, "dehumidifier", ON, now=PEAK, load_w=load, channel="chat")
        self.assertNotEqual(v["decision"], budget.ALLOW)
        self.assertEqual(v["max_kw"], 2.1)

    def test_off_peak_keeps_the_households_limit(self):
        budget.set_extreme(True)
        a = self.quiet()
        dev = a.get_device("dehumidifier")
        load = 2300 - budget.power_w(dev, ON)
        v = budget.can_start(a, "dehumidifier", ON, now=MORNING, load_w=load, channel="chat")
        self.assertEqual(v["decision"], budget.ALLOW)

    def test_the_simulators_peak_rate_counts_as_peak(self):
        budget.set_extreme(True)
        budget.observe(set(), True, "peak")
        a = self.quiet()
        dev = a.get_device("dehumidifier")
        load = 2300 - budget.power_w(dev, ON)
        v = budget.can_start(a, "dehumidifier", ON, now=MORNING, load_w=load, channel="chat")
        self.assertNotEqual(v["decision"], budget.ALLOW)


class SpillTest(Base):
    def test_a_chore_that_would_run_into_the_peak_waits(self):
        a = self.quiet()
        v = budget.can_start(a, "dryer", ON, now=BEFORE_PEAK, load_w=300, channel="chat")
        self.assertEqual(v["decision"], budget.ALLOW, "Strict Mode only checks the start time")
        budget.set_extreme(True)
        v = budget.can_start(a, "dryer", ON, now=BEFORE_PEAK, load_w=300, channel="chat")
        self.assertEqual(v["decision"], budget.DELAY)
        self.assertEqual(v["scheduled_at"], "2026-11-26T22:00")
        self.assertIn("still be running when the peak starts at 16:00", v["reason"])

    def test_a_chore_that_ends_before_the_peak_starts_now(self):
        budget.set_extreme(True)
        v = budget.can_start(self.quiet(), "dryer", ON, now=MORNING, load_w=300, channel="chat")
        self.assertEqual(v["decision"], budget.ALLOW)


class EcoSetpointTest(Base):
    def test_household_cooling_is_not_set_below_26(self):
        budget.set_extreme(True)
        a = StateAdapter({"ac_living": {"power": True, "mode": "cool", "target_temp": 24}})
        acts = [{"action": "temperature", "value": 22}]
        v = budget.gate(a, "ac_living", acts, now=MORNING, channel="chat")
        self.assertEqual(acts[0]["value"], 26)
        self.assertIn("instead of 22", v["note"])

    def test_untouched_when_off_or_for_the_houses_own_risk_response(self):
        a = StateAdapter({"ac_living": {"power": True, "mode": "cool", "target_temp": 24}})
        acts = [{"action": "temperature", "value": 22}]
        budget.gate(a, "ac_living", acts, now=MORNING, channel="chat")
        self.assertEqual(acts[0]["value"], 22, "Extreme saving is off")
        budget.set_extreme(True)
        acts = [{"action": "temperature", "value": 24}]
        budget.gate(a, "ac_living", acts, now=MORNING, channel="engine")
        self.assertEqual(acts[0]["value"], 24, "the engine's pre-cooling keeps its setpoint")

    def test_heating_is_not_changed(self):
        budget.set_extreme(True)
        a = StateAdapter({"ac_living": {"power": True, "mode": "heat", "target_temp": 20}})
        acts = [{"action": "temperature", "value": 22}]
        budget.gate(a, "ac_living", acts, now=MORNING, channel="chat")
        self.assertEqual(acts[0]["value"], 22)


class PacingTest(Base):
    def spend_today(self, kwh):
        with db.conn() as c:
            c.execute("UPDATE energy_state SET used_kwh=?", (kwh,))
            c.execute("INSERT INTO energy_daily (day, used_kwh) VALUES (?, ?)",
                      (MORNING.date().isoformat(), kwh))

    def test_a_chore_past_todays_share_waits_for_tomorrow(self):
        budget.set_budget(30, now=MORNING)    # 30 kWh over the 5 days left (26-30 Nov): 6 a day
        self.spend_today(5.5)
        a = self.quiet()
        v = budget.can_start(a, "dryer", ON, now=MORNING, load_w=300, channel="chat")
        self.assertEqual(v["decision"], budget.ALLOW)
        budget.set_extreme(True)
        self.assertAlmostEqual(budget.pacing(MORNING)["today_allowance_kwh"], 6.0, places=2)
        v = budget.can_start(a, "dryer", ON, now=MORNING, load_w=300, channel="chat")
        self.assertEqual(v["decision"], budget.DELAY)
        self.assertEqual(v["scheduled_at"], "2026-11-27T00:00")

    def test_accrual_counts_today(self):
        budget.accrue(1000, now=datetime(2026, 11, 26, 9, 0))
        budget.accrue(1000, now=datetime(2026, 11, 26, 10, 0))   # 1 kW for an hour
        self.assertAlmostEqual(budget.today_used(MORNING), 1.0, places=3)


class NudgeTest(Base):
    def engine(self):
        e = ProactiveEngine(MockAdapter(), _cfg())
        e.sensors.write_files = False
        e.reset_scenario("peak")
        return e

    def test_running_acs_are_eased_to_26_at_the_peak(self):
        budget.set_extreme(True)
        e = self.engine()
        for _ in range(3):
            e.tick()
        temps = [e.adapter.get_state(d["id"]).get("target_temp") for d in e.adapter.list_devices()
                 if d["type"] == "air_conditioner" and e.adapter.get_state(d["id"]).get("power")]
        self.assertTrue(temps)
        self.assertTrue(all(t >= 26 for t in temps), temps)

    def test_never_during_heat_stress(self):
        budget.set_extreme(True)
        e = self.engine()
        self.assertEqual(e._extreme_nudge(e.sensors.snapshot(), PEAK, {"heat_health"}), [])

    def test_nothing_when_off(self):
        e = self.engine()
        self.assertEqual(e._extreme_nudge(e.sensors.snapshot(), PEAK, set()), [])


if __name__ == "__main__":
    unittest.main()
