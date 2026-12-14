from __future__ import annotations

import unittest

from busybar_teams.config import ConfigurationError, config_as_dict, parse_config

CLIENT_ID = "11111111-2222-3333-4444-555555555555"


class ConfigurationTests(unittest.TestCase):
    def test_minimal_config_uses_safe_defaults(self) -> None:
        config = parse_config({})
        self.assertIsNone(config.microsoft)
        self.assertEqual(config.teams.source, "local_logs")
        self.assertEqual(config.teams.poll_interval_seconds, 2)
        self.assertEqual(config.busybar.address, "10.0.4.20")
        self.assertEqual(config.busybar.displays, ("front",))
        self.assertEqual(config.style_for("in_call").label, "IN CALL")

    def test_status_override_is_merged_with_defaults(self) -> None:
        config = parse_config(
            {
                "statuses": {"available": {"label": "FREE"}},
            }
        )
        self.assertEqual(config.style_for("available").label, "FREE")
        self.assertEqual(config.style_for("available").background_color, "#6BB700")

    def test_redaction_hides_access_key(self) -> None:
        config = parse_config(
            {
                "busybar": {"access_key": "1234"},
            }
        )
        self.assertEqual(config_as_dict(config, redact=True)["busybar"]["access_key"], "********")

    def test_invalid_client_id_is_rejected(self) -> None:
        with self.assertRaises(ConfigurationError):
            parse_config({"microsoft": {"client_id": "not-a-guid"}})

    def test_graph_source_requires_microsoft_configuration(self) -> None:
        with self.assertRaises(ConfigurationError):
            parse_config({"teams": {"source": "graph"}})

    def test_v010_configuration_remains_graph_compatible(self) -> None:
        config = parse_config(
            {
                "microsoft": {
                    "client_id": CLIENT_ID,
                    "poll_interval_seconds": 15,
                }
            }
        )
        self.assertEqual(config.teams.source, "graph")
        self.assertEqual(config.teams.poll_interval_seconds, 15)
        self.assertIsNotNone(config.microsoft)

    def test_invalid_display_is_rejected(self) -> None:
        with self.assertRaises(ConfigurationError):
            parse_config(
                {
                    "busybar": {"displays": ["side"]},
                }
            )

    def test_poll_interval_is_bounded(self) -> None:
        with self.assertRaises(ConfigurationError):
            parse_config(
                {
                    "teams": {"poll_interval_seconds": 0},
                }
            )

    def test_old_configuration_enables_watchdog_without_rewriting_settings(self) -> None:
        config = parse_config({"behavior": {"render_heartbeat_seconds": 600}})
        self.assertEqual(config.behavior.render_heartbeat_seconds, 600)
        self.assertEqual(config.behavior.display_watchdog_seconds, 15)

    def test_watchdog_interval_is_validated_and_round_trips(self) -> None:
        config = parse_config({"behavior": {"display_watchdog_seconds": 30}})
        self.assertEqual(parse_config(config_as_dict(config)).behavior.display_watchdog_seconds, 30)
        for value in (0, 1, 301, True, "15"):
            with self.subTest(value=value), self.assertRaises(ConfigurationError):
                parse_config({"behavior": {"display_watchdog_seconds": value}})


if __name__ == "__main__":
    unittest.main()
