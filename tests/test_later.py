"""Outside Extreme saving the house asks before it puts a chore off."""
from __future__ import annotations

import unittest
from datetime import timedelta
from unittest import mock

from app import budget, db, later
from app.agent import Agent
from app.tools import ToolBox
from tests import test_free_slot as fs
from tests.test_free_slot import ON, PEAK
from tests.test_loadplan import StateAdapter


class Base(unittest.TestCase):
    def setUp(self):
        fs.FreeSlotTest.setUp(self)
        later.clear()
        self.addCleanup(later.clear)
        budget.set_budget(1000, now=PEAK)
        budget.set_max_kw(None)
        self.a = StateAdapter({})
        self.agent = Agent(self.a, {})

    tearDown = fs.FreeSlotTest.tearDown

    def want(self, dev="styler", now=PEAK):
        return self.agent._do_control_one({"actions": ON}, {"id": dev, "name": dev}, now)

    def jobs(self, dev="styler"):
        return [j["next_run_at"] for j in db.list_jobs(only_enabled=True) if j["device_id"] == dev]

    def on(self, dev="styler"):
        return bool(self.a.get_state(dev).get("power"))


class AskTest(Base):
    def test_at_the_peak_it_asks_and_does_nothing(self):
        r = self.want()
        self.assertIn("at 22:00 instead?", r["reply"])
        self.assertIn("No: I start it now", r["reply"])
        self.assertFalse(self.on())
        self.assertEqual(self.jobs(), [])
        self.assertEqual(len(later.pending(PEAK)), 1)

    def test_yes_books_it(self):
        self.want()
        r = later.answer(self.a, {}, "yes", PEAK)
        self.assertIn("22:00", r)
        self.assertEqual(self.jobs(), ["2026-11-26T22:00"])
        self.assertFalse(self.on())

    def test_no_starts_it_now(self):
        self.want()
        later.answer(self.a, {}, "no", PEAK)
        self.assertTrue(self.on())
        self.assertEqual(self.jobs(), [])

    def test_korean_answers(self):
        for word, on in (("네", False), ("나중에 해줘", False), ("아니요", True), ("지금 켜줘", True)):
            later.clear(); db.clear_jobs(); self.a.states["styler"] = {"power": False}
            self.want()
            self.assertIsNotNone(later.answer(self.a, {}, word, PEAK), word)
            self.assertEqual((self.on(), len(self.jobs())), (on, 0 if on else 1), word)

    def test_other_sentences_are_not_answers(self):
        self.want()
        for s in ("turn on the light", "no music in the bedroom", "what is on now?"):
            self.assertIsNone(later.answer(self.a, {}, s, PEAK), s)
        self.assertEqual(len(later.pending(PEAK)), 1)

    def test_silence_changes_nothing(self):
        self.want()
        after = PEAK + timedelta(seconds=later.TTL_S + 1)
        self.assertEqual(later.pending(after), [])
        self.assertIsNone(later.answer(self.a, {}, "yes", after))
        self.assertFalse(self.on())
        self.assertEqual(self.jobs(), [])

    def test_no_cannot_spend_past_the_budget(self):
        self.want()
        q = later.pending(PEAK)[0]["id"]
        budget.set_budget(0.1, now=PEAK)
        self.assertFalse(later.dismiss(self.a, {}, q, PEAK)["ok"])
        self.assertFalse(self.on())

    def test_a_bare_yes_is_not_guessed_between_two_questions(self):
        self.want("styler"); self.want("dryer")
        self.assertIn("more than one", later.answer(self.a, {}, "yes", PEAK))
        self.assertEqual(db.list_jobs(only_enabled=True), [])

    def test_a_bare_yes_never_answers_past_an_open_safety_question(self):
        self.want()
        self.assertIn("more than one", later.answer(self.a, {}, "yes", PEAK, other_question=True))
        self.assertEqual(self.jobs(), [])

    def test_two_yeses_run_one_after_another(self):
        self.want("styler"); self.want("dryer")
        for q in later.pending(PEAK):
            later.accept(self.a, {}, q["id"], PEAK)
        self.assertEqual(sorted(self.jobs("styler") + self.jobs("dryer")),
                         ["2026-11-26T22:00", "2026-11-26T23:00"])

    def test_starting_now_drops_an_old_booking(self):
        self.want(); later.answer(self.a, {}, "yes", PEAK)
        self.want(); later.answer(self.a, {}, "no", PEAK)
        self.assertTrue(self.on())
        self.assertEqual(self.jobs(), [])

    def test_answering_twice_is_refused(self):
        self.want()
        q = later.pending(PEAK)[0]["id"]
        self.assertTrue(later.accept(self.a, {}, q, PEAK)["ok"])
        self.assertFalse(later.accept(self.a, {}, q, PEAK)["ok"])

    def test_the_kw_limit_asks_too(self):
        budget.set_max_kw(3.0)
        off = PEAK.replace(hour=10)
        with mock.patch.object(budget, "_last_load_w", 2900.0):
            r = self.want("styler", off)
        self.assertIn("3 kW limit", r["reply"])
        self.assertFalse(self.on())

    def test_by_hand_question_leaves_it_on_unless_yes(self):
        self.a.states["dryer"] = {"power": True}
        q = lambda: later.ask("dryer", "Dryer", ON, {"scheduled_at": "2026-11-26T22:00"},  # noqa: E731
                              now=PEAK, running=True)["id"]
        later.dismiss(self.a, {}, q(), PEAK)
        self.assertTrue(self.on("dryer"))
        later.accept(self.a, {}, q(), PEAK)
        self.assertFalse(self.on("dryer"))
        self.assertEqual(self.jobs("dryer"), ["2026-11-26T22:00"])


class MakeRoomTest(Base):
    OFF_PEAK = PEAK.replace(hour=10)

    def start(self):
        budget.set_max_kw(3.0)
        self.a = StateAdapter({"dehumidifier": {"power": True},
                               "ac_living": {"power": True, "target_temp": 22}})
        with mock.patch.object(budget, "_last_load_w", 1800.0):
            self.v = budget.gate(self.a, "dryer", ON, now=self.OFF_PEAK, channel="chat")
        return later.pending(self.OFF_PEAK)

    def test_nothing_else_is_switched_off_unasked(self):
        q, = self.start()
        self.assertEqual(self.v["decision"], budget.ALLOW)
        self.assertEqual(self.a.applied, [])
        self.assertIn("Shall I", self.v["note"])
        self.assertIn("3 kW limit", q["question"])

    def test_yes_makes_room(self):
        q, = self.start()
        self.assertTrue(later.accept(self.a, {}, q["id"], self.OFF_PEAK)["ok"])
        self.assertTrue(self.a.applied)

    def test_no_changes_nothing(self):
        q, = self.start()
        self.assertTrue(later.dismiss(self.a, {}, q["id"], self.OFF_PEAK)["ok"])
        self.assertEqual(self.a.applied, [])

    def test_yes_skips_what_is_already_off(self):
        q, = self.start()
        for d in ("dehumidifier", "ac_living"):
            self.a.states[d] = {"power": False}
        self.assertFalse(later.accept(self.a, {}, q["id"], self.OFF_PEAK)["ok"])
        self.assertEqual(self.a.applied, [])


class ModeTest(Base):
    def test_extreme_saving_books_without_asking(self):
        budget.set_extreme(True, now=PEAK)
        r = self.want()
        self.assertIn("Booked for 22:00", r["reply"])
        self.assertEqual(later.pending(PEAK), [])
        self.assertEqual(self.jobs(), ["2026-11-26T22:00"])

    def test_the_tool_loop_asks_instead_of_scheduling(self):
        tb = ToolBox.__new__(ToolBox)
        tb.adapter, tb.cfg, tb.now, tb.rule, tb.rule_label = self.a, {}, PEAK, None, ""
        tb.actions, tb.targets = [], []
        with mock.patch.object(tb, "_find", return_value=self.a.get_device("styler")), \
             mock.patch.object(tb, "_clean_actions", return_value=(ON, None)):
            r = tb._t_control("styler", ON)
        self.assertIn("instead?", r["question_for_user"])
        self.assertFalse(self.on())

    def test_a_typed_no_reaches_the_question(self):
        self.want(now=None)
        if not later.pending():                # the real clock is off-peak
            later.ask("styler", "Styler", ON, {"scheduled_at": "2099-01-01T22:00"})
        self.a.states["styler"] = {"power": False}
        r = self.agent.handle("no")
        self.assertEqual(r["intent_name"], "later")
        self.assertTrue(self.on())


if __name__ == "__main__":
    unittest.main()
