"""Two things a demo recording showed that the household should never see.

1. A dryer started by hand over the max kW is switched off and booked by the
   load planner -- and in the same tick the kitchen asked "Stop the dryer now?"
   about the dryer that was already off.
2. (UI) the Activity timeline printed the planner's prompt; covered in the
   hub, not here.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import approval, budget, db, loadplan  # noqa: E402
from app.devices import MockAdapter  # noqa: E402
from app.proactive import ProactiveEngine, _already_done  # noqa: E402
from tests.test_phase2 import _cfg  # noqa: E402

OFF = [{"action": "power", "value": False}]
ON = [{"action": "power", "value": True}]


def _ask(queue, device_id, acts, kind):
    return queue.propose(risk_kind="thermal_overload", question=f"{kind}?", summary=kind,
                         actions=[{"kind": kind, "device_id": device_id, "actions": acts}],
                         action_kind=kind)


class AlreadyDoneTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig = (db.DATA_DIR, db.DB_PATH)
        db.DATA_DIR = Path(self._tmp.name)
        db.DB_PATH = db.DATA_DIR / "t.db"
        db.init()
        self.q = approval.ApprovalQueue()

    def tearDown(self):
        db.DATA_DIR, db.DB_PATH = self._orig
        self._tmp.cleanup()

    def snap(self, dryer_on):
        return {"appliances": {"dryer": {"power": dryer_on}, "cooktop": {"power": False}},
                "ac_targets": {}}

    def test_switch_off_question_closes_once_the_device_is_off(self):
        ap = _ask(self.q, "dryer", OFF, "stop_dryer")
        snap = self.snap(dryer_on=False)
        closed = self.q.close_done(lambda a: _already_done(a, snap))
        self.assertEqual([c.id for c in closed], [ap.id])
        self.assertEqual(self.q.get(ap.id).status, "expired")
        self.assertEqual(self.q.pending(), [])

    def test_question_stays_while_the_device_still_runs(self):
        _ask(self.q, "dryer", OFF, "stop_dryer")
        snap = self.snap(dryer_on=True)
        self.assertEqual(self.q.close_done(lambda a: _already_done(a, snap)), [])
        self.assertEqual(len(self.q.pending()), 1)

    def test_a_switch_on_question_is_never_closed_this_way(self):
        _ask(self.q, "cooktop", ON, "preheat_cooktop")
        snap = self.snap(dryer_on=False)
        self.assertEqual(self.q.close_done(lambda a: _already_done(a, snap)), [])

    def test_unknown_device_is_not_taken_as_off(self):
        _ask(self.q, "ghost", OFF, "stop_dryer")
        snap = self.snap(dryer_on=False)
        self.assertEqual(self.q.close_done(lambda a: _already_done(a, snap)), [])


class ByHandDryerTest(unittest.TestCase):
    """The recorded situation end to end: peak rate, 3 kW cap, dryer by hand."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig = (db.DATA_DIR, db.DB_PATH, budget._last_load_w, dict(budget._house))
        db.DATA_DIR = Path(self._tmp.name)
        db.DB_PATH = db.DATA_DIR / "t.db"
        db.init()
        budget.set_budget(1000)
        budget.set_max_kw(3.0)
        self.adapter = MockAdapter()
        self.e = ProactiveEngine(self.adapter, _cfg())
        self.e.sensors.write_files = False
        self.e.reset_scenario("peak")
        for _ in range(3):
            self.e.tick()

    def tearDown(self):
        db.DATA_DIR, db.DB_PATH, budget._last_load_w = self._orig[:3]
        budget._house.clear(); budget._house.update(self._orig[3])
        self._tmp.cleanup()

    def test_no_question_about_a_dryer_the_planner_already_stopped(self):
        # Pin the planner to the plan the recording showed: switch the dryer
        # off and book it ("Moved to later"). Which plan wins otherwise depends
        # on the clock, and this test is about what happens after that plan.
        def stop_book(cfg, plans, facts, band):
            plan = next(p for p in plans if p["kind"] == loadplan.STOP_BOOK)
            return plan, budget.SOURCE_RULES, {}
        # Only Extreme saving undoes a by-hand start unasked (test_later.py).
        budget.set_extreme(True)
        budget.set_max_kw(3.0)
        self.adapter.apply("dryer", ON)
        self.e.sensors.note_action("dryer", ON)
        with mock.patch.object(loadplan, "choose", side_effect=stop_book):
            for _ in range(3):
                self.e.tick()
        self.assertFalse(self.adapter.get_state("dryer").get("power"),
                         "the planner should have switched the by-hand dryer off")
        asked = [a for a in self.e.approvals.pending() if a.action_kind == "stop_dryer"]
        self.assertEqual(asked, [], "nobody should be asked to stop a dryer that is off")


if __name__ == "__main__":
    unittest.main()
