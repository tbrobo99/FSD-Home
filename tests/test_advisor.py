"""Energy advisor: the model picks savings from options the code built.

Strict Mode: each pick is a question; nothing changes until "Yes".
Extreme saving: the house carries the picks out itself. Every option only
lowers the load, so neither mode can take the house past the household's
budget or kW limit. Safety exclusions are computed in code, not by the model.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import advisor, budget, db, loadplan  # noqa: E402
from tests.test_loadplan import StateAdapter  # noqa: E402

PEAK = datetime(2026, 11, 26, 17, 0)
MORNING = datetime(2026, 11, 26, 10, 0)


def busy():
    return StateAdapter({"ac_living": {"power": True, "mode": "cool", "target_temp": 22},
                         "dehumidifier": {"power": True}, "dryer": {"power": True},
                         "fridge": {"power": True}, "purifier": {"power": True},
                         "range_hood": {"power": True}})


def snap(tariff="peak", home=True, load=2500):
    return {"tariff": tariff, "total_load_w": load, "occupancy": {"user_home": home}}


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig = (db.DATA_DIR, db.DB_PATH, budget._last_load_w, dict(budget._house))
        db.DATA_DIR = Path(self._tmp.name)
        db.DB_PATH = db.DATA_DIR / "t.db"
        db.init()
        budget.set_budget(1000)
        budget.set_max_kw(3.0)

    def tearDown(self):
        db.DATA_DIR, db.DB_PATH, budget._last_load_w = self._orig[:3]
        budget._house.clear(); budget._house.update(self._orig[3])
        self._tmp.cleanup()

    def opts(self, a, **kw):
        args = dict(firing=set(), user_home=True, band="peak", pressure=True, when=PEAK)
        args.update(kw)
        return advisor.options(loadplan.devices_with_state(a), **args)


class OptionsTest(Base):
    def test_every_option_only_lowers_the_load(self):
        for o in self.opts(busy()):
            for act in o["actions"]:
                if act["action"] == "power":
                    self.assertIs(act["value"], False, o)
                else:
                    self.assertEqual(act["action"], "temperature")
                    self.assertEqual(act["value"], advisor.COOL_TO_C)
            self.assertGreater(o["saves_w"], 0)

    def test_food_air_and_cooking_are_never_offered(self):
        ids = {o["device_id"] for o in self.opts(busy())}
        self.assertFalse(ids & {"fridge", "purifier", "range_hood"})

    def test_cooling_kept_during_heat_stress(self):
        kinds = {o["kind"] for o in self.opts(busy(), firing={"heat_health"})}
        self.assertFalse(kinds & {"ac_warmer", "ac_off_away"})

    def test_dehumidifier_kept_while_fighting_mold(self):
        ids = {o["device_id"] for o in self.opts(busy(), firing={"mold"})}
        self.assertNotIn("dehumidifier", ids)

    def test_ac_off_only_when_nobody_is_home(self):
        self.assertNotIn("ac_off_away", {o["kind"] for o in self.opts(busy())})
        self.assertIn("ac_off_away", {o["kind"] for o in self.opts(busy(), user_home=False)})

    def test_without_pressure_only_the_empty_home_idea(self):
        kinds = {o["kind"] for o in self.opts(busy(), band="offpeak", pressure=False)}
        self.assertEqual(kinds, set())
        kinds = {o["kind"] for o in self.opts(busy(), band="offpeak", pressure=False, user_home=False)}
        self.assertEqual(kinds, {"ac_off_away"})

    def test_chores_are_paused_only_at_the_peak(self):
        self.assertIn("pause_and_book", {o["kind"] for o in self.opts(busy())})
        self.assertNotIn("pause_and_book", {o["kind"] for o in self.opts(busy(), band="offpeak")})


class StrictModeTest(Base):
    def test_ideas_are_questions_and_change_nothing_until_yes(self):
        a = busy()
        adv = advisor.Advisor(a, {})
        evs = adv.run(snap(), PEAK, set(), force=True)
        self.assertTrue(evs)
        self.assertEqual(a.applied, [], "Strict Mode: nothing changes before an answer")
        ideas = adv.pending()
        self.assertTrue(1 <= len(ideas) <= advisor.MAX_PICKS)
        r = adv.accept(ideas[0]["id"])
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(a.applied), 1)

    def test_no_means_not_again_for_an_hour(self):
        adv = advisor.Advisor(busy(), {})
        adv.run(snap(), PEAK, set(), force=True)
        first = adv.pending()[0]
        adv.dismiss(first["id"])
        adv.run(snap(), PEAK, set(), force=True)
        again = {(i["kind"], i["device_id"]) for i in adv.pending()}
        self.assertNotIn((first["kind"], first["device_id"]), again)

    def test_a_stale_yes_changes_nothing(self):
        a = busy()
        adv = advisor.Advisor(a, {})
        adv.run(snap(), PEAK, set(), force=True)
        idea = adv.pending()[0]
        a.states[idea["device_id"]]["power"] = False      # someone switched it off
        r = adv.accept(idea["id"])
        self.assertFalse(r["ok"])
        self.assertEqual(a.applied, [])

    def test_the_advisor_waits_between_looks(self):
        adv = advisor.Advisor(busy(), {})
        self.assertTrue(adv.run(snap(), PEAK, set()))
        self.assertEqual(adv.run(snap(), PEAK, set()), [], "at most every 10 minutes")


class ExtremeModeTest(Base):
    def test_the_house_carries_the_picks_out_itself(self):
        budget.set_extreme(True)
        a = busy()
        adv = advisor.Advisor(a, {})
        evs = adv.run(snap(), PEAK, set(), force=True)
        self.assertTrue(evs)
        self.assertTrue(all(e["type"] == "advice_done" for e in evs), evs)
        self.assertEqual(adv.pending(), [], "nothing to answer: it acted")
        self.assertEqual(len(a.applied), len(evs))

    def test_a_paused_chore_is_booked_for_after_the_peak(self):
        budget.set_extreme(True)
        a = StateAdapter({"dryer": {"power": True}})
        advisor.Advisor(a, {}).run(snap(), PEAK, set(), force=True)
        jobs = db.list_jobs(only_enabled=True)
        self.assertEqual([j["device_id"] for j in jobs], ["dryer"])
        self.assertTrue(str(jobs[0]["next_run_at"]).startswith("2026-11-26T22:00"))


class ModelChoiceTest(Base):
    def facts(self):
        return "facts"

    def test_model_picks_a_subset_and_explains(self):
        opts = self.opts(busy())
        reply = {"content": '{"choose": ["A2"], "why": {"A2": "The dehumidifier is not needed now."}}'}
        with mock.patch.object(advisor.llm, "available", return_value=True), \
             mock.patch.object(advisor.llm, "chat", return_value=reply):
            picks, why, source, trace = advisor.choose({"llm": {}}, opts, self.facts())
        self.assertEqual([p["id"] for p in picks], ["A2"])
        self.assertIn("not needed", why["A2"])
        self.assertEqual(source, budget.SOURCE_LLM)
        self.assertIn("A2", trace["model_output"])

    def test_model_may_pick_nothing(self):
        opts = self.opts(busy())
        with mock.patch.object(advisor.llm, "available", return_value=True), \
             mock.patch.object(advisor.llm, "chat", return_value={"content": '{"choose": []}'}):
            picks, _, source, _ = advisor.choose({"llm": {}}, opts, self.facts())
        self.assertEqual(picks, [])
        self.assertEqual(source, budget.SOURCE_LLM)

    def test_unlisted_ids_fall_back_to_the_rules(self):
        opts = self.opts(busy())
        with mock.patch.object(advisor.llm, "available", return_value=True), \
             mock.patch.object(advisor.llm, "chat", return_value={"content": '{"choose": ["A9"]}'}):
            picks, _, source, _ = advisor.choose({"llm": {}}, opts, self.facts())
        self.assertEqual(source, budget.SOURCE_OVERRIDE)
        self.assertEqual(picks, opts[:advisor.MAX_PICKS])

    def test_model_failure_falls_back_to_the_rules(self):
        opts = self.opts(busy())
        with mock.patch.object(advisor.llm, "available", return_value=True), \
             mock.patch.object(advisor.llm, "chat", side_effect=TimeoutError()):
            picks, _, source, _ = advisor.choose({"llm": {}}, opts, self.facts())
        self.assertEqual(source, budget.SOURCE_FALLBACK)
        self.assertTrue(picks)


if __name__ == "__main__":
    unittest.main()
