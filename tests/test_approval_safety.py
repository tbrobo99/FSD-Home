"""Additional regression tests for Level 2 approval safety."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from app import db
from app.approval import ApprovalQueue
from tests.test_phase2 import Base


class ApprovalSafetyTest(Base):

    def _propose(self, queue):
        return queue.propose(
            risk_kind="thermal",
            question="Stop the dryer?",
            summary="stop dryer",
            actions=[{"device_id": "dryer"}],
        )

    def test_declined_approval_cannot_be_confirmed(self):
        queue = ApprovalQueue()
        approval = self._propose(queue)

        queue.decline(approval.id)

        self.assertIsNone(queue.confirm(approval.id))
        self.assertEqual(approval.status, "declined")

    def test_concurrent_confirmations_succeed_only_once(self):
        queue = ApprovalQueue()
        approval = self._propose(queue)
        barrier = Barrier(2)

        def confirm():
            barrier.wait(timeout=5)
            return queue.confirm(approval.id)

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(confirm) for _ in range(2)]
            results = [future.result() for future in futures]

        self.assertEqual(
            sum(result is not None for result in results), 1
        )
        self.assertEqual(approval.status, "confirmed")

    def test_new_queue_rejects_previous_approval(self):
        old_queue = ApprovalQueue()
        approval = self._propose(old_queue)

        new_queue = ApprovalQueue()

        self.assertIsNone(new_queue.get(approval.id))
        self.assertIsNone(new_queue.confirm(approval.id))

    def test_unknown_approval_id_is_rejected(self):
        queue = ApprovalQueue()

        self.assertIsNone(queue.confirm("unknown-id"))
        self.assertIsNone(queue.decline("unknown-id"))
        self.assertEqual(queue.all(), [])

    def test_invalid_expiry_blocks_confirmation(self):
        queue = ApprovalQueue()
        approval = self._propose(queue)
        approval.expires_at = "invalid-date"

        self.assertIsNone(queue.confirm(approval.id))
        self.assertNotEqual(approval.status, "confirmed")

    def test_missing_expiry_blocks_confirmation(self):
        queue = ApprovalQueue()
        approval = self._propose(queue)
        approval.expires_at = ""

        self.assertIsNone(queue.confirm(approval.id))
        self.assertNotEqual(approval.status, "confirmed")


    def test_sweep_expires_invalid_deadline(self):
        queue = ApprovalQueue()
        approval = self._propose(queue)
        approval.expires_at = "invalid-date"
        expired = queue.expire_due()
        self.assertEqual([a.id for a in expired], [approval.id])
        self.assertEqual(approval.status, "expired")
        self.assertIsNone(queue.confirm(approval.id))

    def test_sweep_expires_missing_deadline(self):
        queue = ApprovalQueue()
        approval = self._propose(queue)
        approval.expires_at = ""
        expired = queue.expire_due()
        self.assertEqual([a.id for a in expired], [approval.id])
        self.assertEqual(approval.status, "expired")
        self.assertIsNone(queue.confirm(approval.id))

    def test_sweep_preserves_valid_pending_approval(self):
        queue = ApprovalQueue()
        approval = self._propose(queue)
        self.assertEqual(queue.expire_due(), [])
        self.assertEqual(approval.status, "pending")


    def _assert_invalid_deadline_audit(self, approval):
        for event_type in ("approval.expired", "action.blocked"):
            rows = db.recent_audit(300, event_type=event_type)
            self.assertTrue(any(
                row["approval_id"] == approval.id
                and "invalid or missing approval deadline"
                in (row["detail"] or "")
                for row in rows
            ), event_type)

    def test_invalid_deadline_confirmation_is_audited(self):
        queue = ApprovalQueue()
        approval = self._propose(queue)
        approval.expires_at = "invalid-date"
        self.assertIsNone(queue.confirm(approval.id))
        self._assert_invalid_deadline_audit(approval)

    def test_invalid_deadline_sweep_is_audited(self):
        queue = ApprovalQueue()
        approval = self._propose(queue)
        approval.expires_at = ""
        queue.expire_due()
        self._assert_invalid_deadline_audit(approval)


if __name__ == "__main__":
    unittest.main()
