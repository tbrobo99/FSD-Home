"""Booked chores run one after another after the peak, not all at its end."""
from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import advisor, budget, db, loadplan, regions  # noqa: E402
from tests.test_loadplan import StateAdapter  # noqa: E402

ON = [{"action": "power", "value": True}]
PEAK = datetime(2026, 11, 26, 18, 0)          # Korea preset: peak 16-22 h
KR = regions.get("KR")
CHORES = ("washer", "dryer", "styler")


class FreeSlotTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig = (db.DATA_DIR, db.DB_PATH, budget._last_load_w, dict(budget._house))
        db.DATA_DIR = Path(self._tmp.name)
        db.DB_PATH = db.DATA_DIR / "t.db"
        db.init()
        budget.set_budget(1000, now=PEAK)
        budget.observe(set(), True, None)

    def tearDown(self):
        db.DATA_DIR, db.DB_PATH, budget._last_load_w = self._orig[:3]
        budget._house.clear()
        budget._house.update(self._orig[3])
        self._tmp.cleanup()

    def book(self, dev, at, reason=budget.BOOKED_REASON):
        return db.add_job(dev, dev, ON, {"type": "once", "reason": reason}, at)

    def ask(self, dev, load_w=500):
        v = budget.can_start(StateAdapter({}), dev, ON, now=PEAK, load_w=load_w, channel="chat")
        self.assertEqual(v["decision"], budget.DELAY)
        return v["scheduled_at"]

    def test_chores_asked_at_peak_are_booked_one_after_another(self):
        got = []
        for dev in ("washer", "styler", "dryer"):
            got.append(self.ask(dev))
            self.book(dev, got[-1])
        self.assertEqual(got, ["2026-11-26T22:00", "2026-11-27T00:00", "2026-11-26T23:00"],
                         "the styler waits for the wash and its drying; the dryer does not")

    def test_the_kw_limit_books_into_the_same_queue(self):
        budget.set_max_kw(3.0, now=PEAK)
        self.book("washer", "2026-11-26T22:00")
        self.assertEqual(self.ask("dryer", load_w=2800), "2026-11-26T23:00")

    def test_the_daily_share_books_into_a_queue_too(self):
        budget.set_budget(3, now=PEAK)      # five days left: 0.6 kWh a day
        budget.set_extreme(True, now=PEAK)
        self.book("washer", "2026-11-27T00:00")
        v = budget.can_start(StateAdapter({}), "styler", ON, now=PEAK, load_w=300)
        self.assertEqual(v.get("extreme"), "pacing", v)
        self.assertEqual(v["scheduled_at"], "2026-11-27T02:00")

    def test_asking_twice_keeps_the_same_slot(self):
        first = self.ask("washer")
        self.book("washer", first)
        self.assertEqual(self.ask("washer"), first)

    def test_a_freed_slot_is_used_again(self):
        job = self.book("washer", "2026-11-26T22:00")
        self.book("dryer", "2026-11-26T23:00")
        db.delete_job(job)
        self.assertEqual(self.ask("styler"), "2026-11-26T22:00")

    def test_a_partly_overlapping_booking_is_stepped_over(self):
        self.book("styler", "2026-11-26T22:30")
        self.assertEqual(self.ask("dryer"), "2026-11-26T23:30")

    def test_other_scheduled_jobs_do_not_take_a_slot(self):
        self.book("ac_living", "2026-11-26T22:00", reason="")
        self.assertEqual(self.ask("washer"), "2026-11-26T22:00")

    def test_a_queue_never_runs_into_the_next_peak(self):
        region = {**KR, "peak_hours": "02-22"}             # four off-peak hours
        for i, h in enumerate(("26T22", "26T23", "27T00", "27T01")):
            self.book(f"d{i}", f"2026-11-{h}:00")
        base = datetime(2026, 11, 26, 22, 0)
        self.assertEqual(budget.free_slot(base, region, "washer", lambda i: "dryer"), base)

    def test_a_peak_that_ends_at_midnight(self):
        self.assertEqual(budget._offpeak_time(PEAK, regions.get("US-NY")),
                         datetime(2026, 11, 27, 0, 0))

    def test_chores_paused_together_finish_one_after_another(self):
        a = StateAdapter({d: {"power": True} for d in CHORES})
        devices = loadplan.devices_with_state(a)
        plans = loadplan.build_plans(
            dev=a.get_device("ac_living"), add_w=845, load_w=5000, cap_kw=0.5,
            devices=devices, firing=set(), user_home=True, band="peak", now=PEAK,
            region=KR, channel="engine")
        books = [s["book"] for p in plans for s in p["steps"] if s.get("book")]
        self.assertGreater(len(books), 1)
        self.assertEqual(len(books), len(set(books)), books)
        self.assertEqual(books, sorted(books))

    def test_the_advisor_spreads_the_chores_it_pauses(self):
        a = StateAdapter({d: {"power": True} for d in CHORES})
        opts = advisor.options(
            loadplan.devices_with_state(a), firing=set(), user_home=True, band="peak",
            pressure=True, when=PEAK,
            slot=lambda dev, taken: loadplan.next_slot(PEAK, "peak", KR, dev, lambda i: i, taken))
        books = [o["book"] for o in opts if o.get("book")]
        self.assertGreater(len(books), 1)
        self.assertEqual(books[0], "2026-11-26T22:00")
        self.assertEqual(len(books), len(set(books)), books)


if __name__ == "__main__":
    unittest.main()
