"""Regression tests for Level 2 approval evidence."""

import unittest

from app.approval import ApprovalQueue
from app.policy import Candidate
from app.proactive import _candidate_dict
from tests.test_phase2 import Base


class ApprovalEvidenceTest(Base):

    def _candidate(self, reason="Kitchen at 28.0°C"):
        return Candidate(
            kind="stop_dryer",
            device_id="dryer",
            device_name="Balcony Dryer",
            actions=[{"action": "power", "value": False}],
            label="Stop the dryer",
            tier="L2",
            done="Dryer stopped",
            reason=reason,
        )

    def test_candidate_dict_preserves_reason(self):
        candidate = self._candidate()
        data = _candidate_dict(candidate)

        self.assertEqual(data["reason"], candidate.reason)
        self.assertEqual(data["device_id"], "dryer")
        self.assertEqual(data["kind"], "stop_dryer")
        self.assertEqual(data["actions"], candidate.actions)

    def test_approval_serialization_preserves_reason(self):
        candidate = self._candidate()
        queue = ApprovalQueue()

        approval = queue.propose(
            risk_kind="thermal",
            question="Stop the dryer?",
            summary=candidate.label,
            actions=[_candidate_dict(candidate)],
            risk_score=83.5,
            action_kind=candidate.kind,
        )

        data = approval.to_dict()

        self.assertEqual(
            data["actions"][0]["reason"],
            candidate.reason,
        )
        self.assertEqual(data["risk_score"], 83.5)
        self.assertEqual(data["action_kind"], "stop_dryer")
        self.assertEqual(len(data["actions"]), 1)

    def test_empty_reason_remains_empty(self):
        candidate = self._candidate(reason="")
        data = _candidate_dict(candidate)

        self.assertEqual(data["reason"], "")


if __name__ == "__main__":
    unittest.main()
