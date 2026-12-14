"""Extreme saving holds the kW limit; washing fits around people; Strict asks."""
from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta
from unittest import mock

from app import advisor, budget, db, llm, loadplan, slotplan
from app.keeper import PAUSE_REASON, LimitKeeper
from tests import test_free_slot as fs
from tests.test_free_slot import KR, PEAK
from tests.test_loadplan import StateAdapter

CFG = {"llm": {"enabled": True, "api_key": "k"}}
TYPE = lambda i: i  # noqa: E731
T = datetime


class Base(unittest.TestCase):
    book = fs.FreeSlotTest.book

    def setUp(self):
        fs.FreeSlotTest.setUp(self)
        budget.set_budget(1000, now=PEAK)
        budget.set_max_kw(3.0)
        budget.set_extreme(True, now=PEAK)

    tearDown = fs.FreeSlotTest.tearDown


class KeeperTest(Base):
    def keeper(self, cfg=None):
        self.a = StateAdapter({"ac_living": {"power": True, "mode": "cool", "target_temp": 26}})
        self.a.devices.append({"id": "oven", "name": "Oven", "type": "oven", "online": True})
        self.a.states["oven"] = {"power": True}
        return LimitKeeper(self.a, cfg or {})

    def power(self, dev):
        st = {d["id"]: d.get("state") or {} for d in loadplan.devices_with_state(self.a)}
        return st[dev].get("power")

    def run_(self, k, w, after=0, firing=()):
        return [e["type"] for e in k.run({"total_load_w": w}, PEAK + timedelta(minutes=after),
                                         set(firing))]

    def jobs(self):
        return [j for j in db.list_jobs(only_enabled=True) if j["rule"].get("reason") == PAUSE_REASON]

    def test_the_ac_is_paused_while_cooking_and_given_back(self):
        k = self.keeper()
        self.assertEqual(self.run_(k, 3500), ["limit_held"])
        self.assertFalse(self.power("ac_living"))
        self.assertTrue(self.power("oven"), "cooking is never touched")
        self.assertEqual(len(self.jobs()), 1, "a real job brings it back after a restart")
        self.assertEqual(self.run_(k, 800, 10), ["limit_given_back"])
        self.assertTrue(self.power("ac_living"))
        self.assertEqual(self.jobs(), [])

    def test_a_pause_lasts_an_hour_at_most(self):
        k = self.keeper()
        self.run_(k, 3500)
        self.assertIn("limit_given_back", self.run_(k, 2900, 61))
        self.assertTrue(self.power("ac_living"))
        self.run_(k, 3500, 63)
        self.assertTrue(self.power("ac_living"), "not paused twice in one episode")

    def test_cooling_is_not_taken_during_heat_stress(self):
        k = self.keeper()
        self.assertEqual(self.run_(k, 3500, firing=["heat_health"]), ["limit_exempt"])
        self.assertTrue(self.power("ac_living"))

    def test_cooling_comes_back_when_heat_stress_starts(self):
        k = self.keeper()
        self.run_(k, 3500)
        self.run_(k, 2900, 5, firing=["heat_health"])
        self.assertTrue(self.power("ac_living"))

    def test_cooking_alone_is_an_exception_said_once(self):
        k = self.keeper()
        self.a.apply("ac_living", [{"action": "power", "value": False}])
        self.assertEqual(self.run_(k, 4000), ["limit_exempt"])
        self.assertEqual(self.run_(k, 4000, 5), [])
        self.assertTrue(self.power("oven"))

    def test_only_in_extreme_saving(self):
        k = self.keeper()
        budget.set_extreme(False, now=PEAK)
        self.assertEqual(self.run_(k, 3500), [])
        self.assertTrue(self.power("ac_living"))

    def test_switching_the_mode_off_gives_the_ac_back(self):
        k = self.keeper()
        self.run_(k, 3500)
        budget.set_extreme(False, now=PEAK)
        self.run_(k, 3500, 1)
        self.assertTrue(self.power("ac_living"))

    def test_a_hand_on_the_switch_wins(self):
        k = self.keeper()
        self.run_(k, 3500)
        k.note("ac_living", [{"action": "power", "value": False}])
        self.assertEqual(self.run_(k, 800, 5), [])
        self.assertFalse(self.power("ac_living"))
        self.assertEqual(self.jobs(), [])

    def test_the_model_picks_among_plans_that_fit(self):
        k = self.keeper(CFG)
        self.a.apply("dryer", [{"action": "power", "value": True}])
        plans = k.plans(loadplan.devices_with_state(self.a), 3300, 3000, set(), PEAK)
        self.assertGreater(len(plans), 1)
        self.assertTrue(all(p["after_w"] <= 3000 for p in plans))
        self.assertNotIn("oven", {s["device_id"] for p in plans for s in p["steps"]})
        last = plans[-1]
        with mock.patch.object(llm, "chat", return_value={"content": json.dumps(
                {"plan": last["id"], "reason": "The room stays cool."})}):
            out = k.run({"total_load_w": 3300}, PEAK, set())
        self.assertIn("The room stays cool.", out[0]["text"])
        self.assertEqual(self.power("ac_living"), "ac_living" not in
                         {s["device_id"] for s in last["steps"]})
        row = next(d for d in budget.decisions() if d["decision"] == "HOLD_LIMIT")
        self.assertEqual(row["source"], budget.SOURCE_LLM)


class CookingTest(Base):
    def test_cooking_started_by_hand_is_never_switched_off(self):
        for kind in ("oven", "cooktop"):
            plans = loadplan.build_plans(
                dev={"id": kind, "name": kind, "type": kind}, add_w=2200, load_w=4000, cap_kw=3.0,
                devices=[], firing=set(), user_home=True, band="peak", now=PEAK, region=KR,
                channel="by-hand", started_by_hand=True)
            self.assertFalse([p for p in plans if "back off" in p["text"]], plans)


class TakeOutTest(Base):
    def test_a_wash_ends_when_someone_can_take_it_out(self):
        ok = lambda h, d="washer": budget.start_ok(T(2026, 11, 27, h), d)  # noqa: E731
        self.assertEqual([h for h in (22, 23, 0, 3, 5, 6, 7) if ok(h)], [22, 6, 7])
        self.assertTrue(ok(3, "dish_washer"))

    def test_the_next_free_wash_after_eleven_is_before_morning(self):
        self.book("dish_washer", "2026-11-26T22:00")
        t = budget.free_slot(T(2026, 11, 26, 22), KR, "washer", TYPE)
        self.assertEqual(t, T(2026, 11, 27, 6))

    def test_the_model_is_offered_both_ends_of_the_night_only(self):
        hours = {o["at"].hour for o in
                 slotplan.options(T(2026, 11, 26, 22), KR, "washer", TYPE)}
        self.assertTrue({22, 6} <= hours, hours)
        self.assertFalse(hours & {23, 0, 1, 2, 3, 4, 5}, hours)


class SuggestTest(Base):
    def setUp(self):
        super().setUp()
        budget.set_extreme(False, now=PEAK)
        self.job = self.book("styler", "2026-11-26T22:00")
        self.ad = advisor.Advisor(StateAdapter({}), CFG)
        with mock.patch.object(llm, "chat", return_value={"content": json.dumps(
                {"plan": "T3", "reason": "The house is asleep by then."})}):
            self.ad.run({"tariff": "peak", "total_load_w": 500.0,
                         "occupancy": {"user_home": True}}, PEAK, set(), force=True)
        self.idea = next(i for i in self.ad.pending() if i["kind"] == "better_time")

    def when(self):
        return db.get_job(self.job)["next_run_at"]

    def test_strict_mode_only_asks(self):
        self.assertEqual(self.when(), "2026-11-26T22:00")
        self.assertIn("instead of 22:00", self.idea["text"])

    def test_yes_moves_the_booking(self):
        self.assertTrue(self.ad.accept(self.idea["id"])["ok"])
        self.assertEqual(self.when(), self.idea["to"])

    def test_yes_does_nothing_if_the_hour_is_taken_since(self):
        self.book("dryer", self.idea["to"])
        self.assertFalse(self.ad.accept(self.idea["id"])["ok"])
        self.assertEqual(self.when(), "2026-11-26T22:00")

    def test_no_keeps_it(self):
        self.ad.dismiss(self.idea["id"])
        self.assertEqual(self.when(), "2026-11-26T22:00")


if __name__ == "__main__":
    unittest.main()
