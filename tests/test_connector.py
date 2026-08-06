from __future__ import annotations

import unittest

from busybar_teams.auth import SignInRequired
from busybar_teams.config import AppConfig, MicrosoftConfig, StatusStyle, TeamsConfig
from busybar_teams.connector import PresenceConnector, RuntimePhase
from busybar_teams.device import BusyBarConnectionError
from busybar_teams.graph import GraphApiError
from busybar_teams.local_presence import TeamsLogStaleError
from busybar_teams.models import Presence, TeamsStatus


class FakeSource:
    def __init__(self, *results: Presence | Exception) -> None:
        self.results = list(results)
        self.closed = False

    async def get_presence(self) -> Presence:
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    async def aclose(self) -> None:
        self.closed = True


class FakeDisplay:
    def __init__(self, error: Exception | None = None, battery_level: int | None = 73) -> None:
        self.styles: list[StatusStyle] = []
        self.error = error
        self.reported_battery_level = battery_level
        self.battery_reads = 0
        self.closed = False

    async def battery_level(self) -> int | None:
        self.battery_reads += 1
        return self.reported_battery_level

    async def render(self, style: StatusStyle) -> None:
        if self.error:
            raise self.error
        self.styles.append(style)

    async def aclose(self, *, clear: bool = False) -> None:
        self.closed = True


class MutableClock:
    def __init__(self) -> None:
        self.value = 100.0

    def __call__(self) -> float:
        return self.value


class ConnectorTests(unittest.IsolatedAsyncioTestCase):
    def config(self) -> AppConfig:
        return AppConfig(
            microsoft=MicrosoftConfig("11111111-2222-3333-4444-555555555555"),
            teams=TeamsConfig(source="graph", poll_interval_seconds=15),
        )

    async def test_only_renders_when_status_changes_or_forced(self) -> None:
        source = FakeSource(
            Presence("Available", "Available"),
            Presence("Available", "Available"),
            Presence("Busy", "InACall"),
        )
        display = FakeDisplay()
        clock = MutableClock()
        connector = PresenceConnector(self.config(), source, display, clock=clock)
        await connector.poll_once()
        clock.value += 15
        await connector.poll_once()
        clock.value += 15
        await connector.poll_once()
        self.assertEqual([style.label for style in display.styles], ["AVAILABLE", "IN CALL"])
        self.assertEqual(connector.state.teams_status, TeamsStatus.IN_CALL)
        self.assertEqual(connector.state.battery_level, 73)
        self.assertEqual(display.battery_reads, 1)

    async def test_battery_is_refreshed_after_cache_interval(self) -> None:
        source = FakeSource(
            Presence("Available", "Available"),
            Presence("Available", "Available"),
        )
        display = FakeDisplay(battery_level=64)
        clock = MutableClock()
        connector = PresenceConnector(self.config(), source, display, clock=clock)
        await connector.poll_once()
        self.assertEqual(connector.state.battery_level, 64)
        display.reported_battery_level = 61
        clock.value += 60
        await connector.poll_once()
        self.assertEqual(connector.state.battery_level, 61)
        self.assertEqual(display.battery_reads, 2)

    async def test_sign_in_required_renders_fallback_once(self) -> None:
        source = FakeSource(SignInRequired("login required"), SignInRequired("login required"))
        display = FakeDisplay()
        connector = PresenceConnector(self.config(), source, display)
        delay = await connector.poll_once()
        await connector.poll_once()
        self.assertEqual(connector.state.phase, RuntimePhase.AUTH_REQUIRED)
        self.assertEqual([style.label for style in display.styles], ["SIGN IN"])
        self.assertGreaterEqual(delay, 60)

    async def test_graph_failure_preserves_last_rendered_presence(self) -> None:
        source = FakeSource(
            Presence("Available", "Available"),
            GraphApiError("offline"),
        )
        display = FakeDisplay()
        connector = PresenceConnector(self.config(), source, display)
        await connector.poll_once()
        await connector.poll_once()
        self.assertEqual([style.label for style in display.styles], ["AVAILABLE"])
        self.assertEqual(connector.state.phase, RuntimePhase.GRAPH_ERROR)
        self.assertEqual(connector.state.teams_status, TeamsStatus.AVAILABLE)

    async def test_device_failure_is_reported_and_retried(self) -> None:
        source = FakeSource(Presence("Busy", "Busy"))
        display = FakeDisplay(BusyBarConnectionError("not connected"))
        connector = PresenceConnector(self.config(), source, display)
        delay = await connector.poll_once()
        self.assertEqual(connector.state.phase, RuntimePhase.DEVICE_ERROR)
        self.assertEqual(delay, 15)

    async def test_local_source_failure_replaces_stale_busy_state_with_unknown(self) -> None:
        source = FakeSource(
            Presence("Busy", "InACall"),
            TeamsLogStaleError("local presence is stale"),
        )
        display = FakeDisplay()
        config = AppConfig(teams=TeamsConfig(source="local_logs", poll_interval_seconds=2))
        connector = PresenceConnector(config, source, display)
        await connector.poll_once()
        delay = await connector.poll_once()
        self.assertEqual([style.label for style in display.styles], ["IN CALL", "TEAMS UNKNOWN"])
        self.assertEqual(connector.state.phase, RuntimePhase.SOURCE_ERROR)
        self.assertEqual(connector.state.teams_status, TeamsStatus.UNKNOWN)
        self.assertEqual(delay, 2)


if __name__ == "__main__":
    unittest.main()
