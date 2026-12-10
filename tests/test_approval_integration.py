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
