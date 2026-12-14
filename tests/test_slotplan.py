"""Extreme saving: the model picks a waiting chore's time from safe options."""
from __future__ import annotations

import json
import unittest
from datetime import datetime
from unittest import mock

from app import advisor, budget, db, llm, nlu, regions, slotplan
from app.tools import ToolBox
from tests import test_free_slot as fs
from tests.test_free_slot import KR, ON, PEAK
from tests.test_loadplan import StateAdapter

CFG = {"llm": {"enabled": True, "api_key": "k"}}
TYPE = lambda i: i  # noqa: E731
BASE = datetime(2026, 11, 26, 22, 0)


def says(plan, reason="Quieter in the morning."):
    return mock.patch.object(llm, "chat", return_value={
        "content": json.dumps({"plan": plan, "reason": reason})})


class Base(unittest.TestCase):
    setUp, tearDown = fs.FreeSlotTest.setUp, fs.FreeSlotTest.tearDown
    book = fs.FreeSlotTest.book

    def gate(self, dev="styler", cfg=CFG, channel="chat"):
        return budget.gate(StateAdapter({}), dev, ON, now=PEAK, cfg=cfg, channel=channel)

    def ledger(self):
        return [d for d in budget.decisions() if d["decision"] == "SCHEDULE"]


class OptionsTest(Base):
    def test_the_first_option_is_the_rules_slot(self):
        self.book("washer", "2026-11-26T22:00")
        o = slotplan.options(BASE, KR, "styler", TYPE)
        self.assertEqual(o[0]["at"], budget.free_slot(BASE, KR, "styler", TYPE))

    def test_every_option_is_off_peak_and_overlaps_nothing(self):
        self.book("washer", "2026-11-26T22:00")
        self.book("styler", "2026-11-27T03:00")
        for dev in ("dryer", "dish_washer"):
            for o in slotplan.options(BASE, KR, dev, TYPE):
                self.assertFalse(budget._in_peak(o["at"], KR))
                booked = []
                for start, kind, job in budget.booked_chores(dev, TYPE):
                    if o["move"] and job["id"] == o["move"]["job_id"]:
                        start = datetime.fromisoformat(o["move"]["to"])
                        self.assertFalse(budget._in_peak(start, KR))
                    booked.append((start, kind))
                self.assertTrue(budget.slot_fits(o["at"], dev, booked), o)

    def test_it_may_go_ahead_of_a_booked_chore(self):
        self.book("styler", "2026-11-26T22:00")
        moves = [o for o in slotplan.options(BASE, KR, "washer", TYPE) if o["move"]]
        self.assertEqual([(o["at"].hour, o["move"]["to_time"]) for o in moves], [(22, "00:00")])

    def test_options_stop_at_the_next_peak(self):
        ny = regions.get("US-NY")
        for o in slotplan.options(datetime(2026, 11, 27), ny, "dryer", TYPE):
            self.assertFalse(budget._in_peak(o["at"], ny))


class GateTest(Base):
    def setUp(self):
        super().setUp()
        budget.set_extreme(True, now=PEAK)

    def test_the_model_decides_the_time_in_extreme_saving(self):
        with says("T5") as chat:
            v = self.gate()
        chat.assert_called_once()
        self.assertEqual(v["decision"], budget.DELAY)
        self.assertEqual(v["scheduled_at"], "2026-11-27T02:00")
        self.assertIn("02:00", v["reason"])
        self.assertNotIn("22:00", v["reason"])
        self.assertIn("Quieter in the morning", v["reason"])
        row = self.ledger()[0]
        self.assertEqual(row["source"], budget.SOURCE_LLM)
        self.assertIn("T5", row["model_output"])
        self.assertIn("Already booked", row["model_input"])

    def test_strict_mode_keeps_the_rules(self):
        budget.set_extreme(False, now=PEAK)
        with says("T5") as chat:
            v = self.gate()
        chat.assert_not_called()
        self.assertEqual(v["scheduled_at"], "2026-11-26T22:00")

    def test_a_bad_answer_keeps_the_rules_slot(self):
        for reply in ({"content": '{"plan": "T99"}'}, {"content": "03:00 please"},
                      {"content": ""}):
            with mock.patch.object(llm, "chat", return_value=reply):
                self.assertEqual(self.gate()["scheduled_at"], "2026-11-26T22:00")
        with mock.patch.object(llm, "chat", side_effect=TimeoutError()):
            self.assertEqual(self.gate()["scheduled_at"], "2026-11-26T22:00")
        self.assertNotIn(budget.SOURCE_LLM, {r["source"] for r in self.ledger()})

    def test_a_failure_in_the_planner_never_stops_the_gate(self):
        with mock.patch.object(slotplan, "decide", side_effect=RuntimeError("x")):
            self.assertEqual(self.gate()["scheduled_at"], "2026-11-26T22:00")

    def test_it_is_not_asked_where_nothing_is_booked(self):
        with says("T5") as chat:
            for ch in ("scheduler", "manual"):
                self.gate(channel=ch)
            self.book("styler", "2026-11-26T22:00")
            self.gate()                                  # already booked
            budget.can_start(StateAdapter({}), "dryer", ON, now=PEAK, cfg=CFG)
        chat.assert_not_called()

    def test_the_model_cannot_start_an_oven_or_spend_past_the_budget(self):
        budget.set_budget(0.1, now=PEAK)
        with says("T1") as chat:
            self.assertEqual(self.gate("styler")["decision"], budget.BLOCK)
        chat.assert_not_called()

    def test_a_chore_moves_only_once_the_new_one_is_booked(self):
        job = self.book("styler", "2026-11-26T22:00")
        n = len(slotplan.options(BASE, KR, "washer", TYPE))
        with says(f"T{n}"):
            v = self.gate("washer")
        self.assertEqual(v["scheduled_at"], "2026-11-26T22:00")
        self.assertEqual(db.get_job(job)["next_run_at"], "2026-11-26T22:00", "not yet")
        self.assertIn("00:00", slotplan.apply_move(v["move"]))
        self.assertEqual(db.get_job(job)["next_run_at"], "2026-11-27T00:00")
        self.assertEqual(slotplan.apply_move(v["move"]), "", "a stale move does nothing")

    def test_the_tool_loop_is_told_the_time_in_words_the_parser_reads(self):
        tb = ToolBox.__new__(ToolBox)
        tb.now = PEAK
        for iso in ("2026-11-26T22:00", "2026-11-27T00:00", "2026-11-27T06:00"):
            rule, _ = nlu.build_rule(tb._when_text({"scheduled_at": iso}), PEAK)
            self.assertEqual(nlu.compute_next(rule, PEAK).isoformat(timespec="minutes"), iso)


class AdvisorTest(Base):
    def test_a_chore_the_house_pauses_finishes_when_the_model_says(self):
        budget.set_extreme(True, now=PEAK)
        a = StateAdapter({"dryer": {"power": True}})
        replies = [{"content": '{"choose": ["A1"], "why": {}}'},
                   {"content": '{"plan": "T2", "reason": "After the wash."}'}]
        with mock.patch.object(llm, "chat", side_effect=replies):
            advisor.Advisor(a, CFG).run({"tariff": "peak", "total_load_w": 1600.0,
                                         "occupancy": {"user_home": True}}, PEAK, set(), force=True)
        job = db.list_jobs(only_enabled=True)[0]
        self.assertEqual((job["device_id"], job["next_run_at"]), ("dryer", "2026-11-26T23:00"))


if __name__ == "__main__":
    unittest.main()
