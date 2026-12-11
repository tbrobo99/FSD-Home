"""Regression tests for scenario and mock device synchronization."""

from app.devices import MockAdapter
from tests.test_phase2 import Base


class ScenarioSyncTest(Base):

    def test_oven_scenario_syncs_dryer(self):
        self.adapter = MockAdapter()
        e = self._engine()

        e.load_scenario("oven")

        snap = e.sensors.snapshot()
        self.assertTrue(snap["appliances"]["dryer"]["power"])
        self.assertTrue(self.adapter.get_state("dryer")["power"])

    def test_peak_scenario_syncs_ac(self):
        self.adapter = MockAdapter()
        e = self._engine()

        e.load_scenario("peak")

        for device_id in ("ac_living", "ac_bedroom"):
            state = self.adapter.get_state(device_id)
            self.assertTrue(state["power"])
            self.assertEqual(state["target_temp"], 22)

    def test_idle_clears_previous_device_states(self):
        self.adapter = MockAdapter()
        e = self._engine()

        e.load_scenario("oven")
        e.load_scenario("idle")
        self.assertFalse(self.adapter.get_state("dryer")["power"])

        e.load_scenario("peak")
        e.load_scenario("idle")

        for device_id in ("ac_living", "ac_bedroom"):
            self.assertFalse(
                self.adapter.get_state(device_id)["power"]
            )

    def test_non_mock_backend_is_not_controlled(self):
        e = self._engine()

        e.load_scenario("oven")
        e.load_scenario("peak")

        self.assertEqual(self.adapter.applied, [])

    def test_existing_scenario_reset_still_syncs_devices(self):
        self.adapter = MockAdapter()
        e = self._engine()

        e.reset_scenario("oven")
        self.assertTrue(self.adapter.get_state("dryer")["power"])

        e.reset_scenario("idle")
        self.assertFalse(self.adapter.get_state("dryer")["power"])


    def test_cli_loads_scenario_before_engine_start(self):
        import run
        from unittest import mock

        cfg = {
            "server": {"host": "127.0.0.1", "port": 8848},
            "llm": {"enabled": False},
        }

        with (
            mock.patch.object(run.sys, "argv",
                              ["run.py", "--scenario", "oven", "--no-browser"]),
            mock.patch.object(run.sys, "stdout"),
            mock.patch.object(run.config, "ensure_file"),
            mock.patch.object(run.config, "load", return_value=cfg),
            mock.patch.object(run.db, "init"),
            mock.patch.object(run, "build_adapter",
                              return_value=MockAdapter()),
            mock.patch.object(run, "Agent"),
            mock.patch.object(run, "Scheduler"),
            mock.patch.object(run, "ProactiveEngine") as engine_cls,
            mock.patch.object(run, "serve"),
        ):
            run.main()

            engine = engine_cls.return_value
            engine.load_scenario.assert_called_once_with("oven")
            engine.start.assert_called_once_with()
            engine.sensors.apply_scenario.assert_not_called()

            self.assertEqual(
                engine.method_calls[:2],
                [
                    mock.call.load_scenario("oven"),
                    mock.call.start(),
                ],
            )
