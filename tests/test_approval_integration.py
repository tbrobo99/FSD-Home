"""Integration tests for Level 2 approvals with stateful mock devices."""

from app.devices import MockAdapter
from tests.test_phase2 import Base


class ApprovalIntegrationTest(Base):

    def setUp(self):
        super().setUp()
        self.adapter = MockAdapter()
        self.engine = self._engine()
        self.engine.load_scenario("oven")
        self.engine.tick()

    def _approval(self, action_kind):
        return next(
            a for a in self.engine.approvals.pending()
            if a.action_kind == action_kind
        )

    def test_pending_approval_preserves_mock_device_state(self):
        self._approval("stop_dryer")

        self.assertTrue(
            self.adapter.get_state("dryer")["power"]
        )
        self.assertTrue(
            self.engine.sensors.snapshot()["appliances"]["dryer"]["power"]
        )
        self.assertFalse(
            self.adapter.get_state("cooktop")["power"]
        )

    def test_confirmed_dryer_stop_updates_device_and_sensor(self):
        approval = self._approval("stop_dryer")

        self.assertTrue(
            self.adapter.get_state("dryer")["power"]
        )

        result = self.engine.confirm(approval.id)
        self.assertTrue(result["ok"], result)

        self.assertFalse(
            self.adapter.get_state("dryer")["power"]
        )
        self.assertFalse(
            self.engine.sensors.snapshot()["appliances"]["dryer"]["power"]
        )

    def test_dryer_approval_does_not_activate_cooktop(self):
        dryer = self._approval("stop_dryer")
        cooktop = self._approval("preheat_cooktop")

        result = self.engine.confirm(dryer.id)
        self.assertTrue(result["ok"], result)

        self.assertFalse(
            self.adapter.get_state("cooktop")["power"]
        )
        self.assertIn(
            cooktop.id,
            {a.id for a in self.engine.approvals.pending()}
        )

    def test_declined_dryer_stop_preserves_device_and_sensor(self):
        approval = self._approval("stop_dryer")

        result = self.engine.decline(approval.id)
        self.assertTrue(result["ok"], result)

        self.assertTrue(
            self.adapter.get_state("dryer")["power"]
        )
        self.assertTrue(
            self.engine.sensors.snapshot()["appliances"]["dryer"]["power"]
        )

    def test_declined_preheat_keeps_cooktop_off(self):
        approval = self._approval("preheat_cooktop")

        result = self.engine.decline(approval.id)
        self.assertTrue(result["ok"], result)

        self.assertFalse(
            self.adapter.get_state("cooktop")["power"]
        )

    def test_expired_dryer_approval_preserves_device_state(self):
        from datetime import datetime, timedelta

        approval = self._approval("stop_dryer")
        approval.expires_at = (
            datetime.now() - timedelta(seconds=1)
        ).isoformat()

        result = self.engine.confirm(approval.id)

        self.assertFalse(result["ok"])
        self.assertTrue(result.get("expired"))
        self.assertTrue(
            self.adapter.get_state("dryer")["power"]
        )
        self.assertTrue(
            self.engine.sensors.snapshot()["appliances"]["dryer"]["power"]
        )

    def test_engine_restart_rejects_previous_dryer_approval(self):
        approval = self._approval("stop_dryer")

        restarted = self._engine()
        restarted.load_scenario("oven")

        result = restarted.confirm(approval.id)

        self.assertFalse(result["ok"])
        self.assertTrue(
            self.adapter.get_state("dryer")["power"]
        )

    def test_engine_restart_requires_new_cooktop_approval(self):
        previous = self._approval("preheat_cooktop")

        restarted = self._engine()
        restarted.load_scenario("oven")
        restarted.tick()

        current = next(
            a for a in restarted.approvals.pending()
            if a.action_kind == "preheat_cooktop"
        )

        self.assertNotEqual(previous.id, current.id)
        self.assertFalse(restarted.confirm(previous.id)["ok"])
        self.assertFalse(
            self.adapter.get_state("cooktop")["power"]
        )
        self.assertIn(
            current.id,
            {a.id for a in restarted.approvals.pending()}
        )

    def test_concurrent_confirmations_allow_only_one_success(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        approval = self._approval("stop_dryer")
        barrier = Barrier(2)

        def confirm():
            barrier.wait(timeout=5)
            return self.engine.confirm(approval.id)

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(confirm) for _ in range(2)]
            results = [f.result(timeout=10) for f in futures]

        self.assertEqual(
            sum(bool(r["ok"]) for r in results), 1
        )
        self.assertFalse(
            self.adapter.get_state("dryer")["power"]
        )
        self.assertFalse(
            self.engine.sensors.snapshot()["appliances"]["dryer"]["power"]
        )

    def test_concurrent_confirm_and_decline_are_consistent(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier

        approval = self._approval("stop_dryer")
        barrier = Barrier(2)

        def decide(method):
            barrier.wait(timeout=5)
            return method(approval.id)

        with ThreadPoolExecutor(max_workers=2) as pool:
            yes = pool.submit(decide, self.engine.confirm)
            no = pool.submit(decide, self.engine.decline)
            confirmed = yes.result(timeout=10)
            declined = no.result(timeout=10)

        self.assertEqual(
            int(bool(confirmed["ok"])) +
            int(bool(declined["ok"])), 1
        )

        expected_power = not confirmed["ok"]

        self.assertEqual(
            self.adapter.get_state("dryer")["power"],
            expected_power
        )
        self.assertEqual(
            self.engine.sensors.snapshot()["appliances"]["dryer"]["power"],
            expected_power
        )
