"""Washer control payload tests — no token, no network, no real SDK.

_build_control_payload() only formats a device dict into an LG payload; it
never touches the ThinQ API, so these tests construct the adapter without
running __init__ (which would need a PAT and open a session).
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.devices.thinq import ThinQAdapter  # noqa: E402

WASHER = {"id": "fake-washer", "type": "washer", "online": True}
AC = {"id": "fake-ac", "type": "air_conditioner", "online": True}


def payload(device: dict, actions: list[dict]) -> dict:
    adapter = object.__new__(ThinQAdapter)
    return adapter._build_control_payload(device, actions)


class WasherPayloadTest(unittest.TestCase):
    def test_power_on_is_wake_up_not_power_on(self):
        p = payload(WASHER, [{"action": "power", "value": True}])
        self.assertEqual(p["operation"]["washerOperationMode"], "WAKE_UP")

    def test_power_off_is_power_off(self):
        p = payload(WASHER, [{"action": "power", "value": False}])
        self.assertEqual(p["operation"]["washerOperationMode"], "POWER_OFF")

    def test_start_is_start_not_wake_up(self):
        """The hub's Start button must actually start a cycle, not just wake."""
        p = payload(WASHER, [{"action": "start"}])
        self.assertEqual(p["operation"]["washerOperationMode"], "START")
        self.assertNotIn("power", p["operation"])

    def test_pause_is_stop(self):
        p = payload(WASHER, [{"action": "pause"}])
        self.assertEqual(p["operation"]["washerOperationMode"], "STOP")

    def test_other_devices_keep_generic_power(self):
        p = payload(AC, [{"action": "power", "value": True}])
        self.assertEqual(p["operation"]["airConOperation"]["power"], "POWER_ON")


if __name__ == "__main__":
    unittest.main()
