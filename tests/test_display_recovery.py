from __future__ import annotations

import asyncio
import json
import unittest
from dataclasses import replace
from unittest.mock import AsyncMock, patch

import httpx2
from busylib import AsyncBusyBar
from test_connector import FakeDisplay, FakeSource, MutableClock

from busybar_teams.config import AppConfig, BusyBarConfig, StatusStyle, TeamsConfig, parse_config
from busybar_teams.connector import PresenceConnector, RuntimePhase
from busybar_teams.device import BusyBarConnectionError, BusyBarDisplay
from busybar_teams.graph import GraphApiError
from busybar_teams.local_presence import TeamsLogStaleError
from busybar_teams.models import Presence


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_config_redraws_unchanged_status_after_fifteen_seconds(self) -> None:
        config = parse_config({"behavior": {"render_heartbeat_seconds": 600}})
        clock = MutableClock()
        source = FakeSource(*[Presence("Available", "Available")] * 3)
        display = FakeDisplay()
        connector = PresenceConnector(config, source, display, clock=clock)
        await connector.poll_once()
        clock.value += 14
        await connector.poll_once()
        self.assertEqual(len(display.styles), 1)
        clock.value += 2
        await connector.poll_once()
        self.assertEqual([s.label for s in display.styles], ["AVAILABLE", "AVAILABLE"])

    async def test_failed_transition_back_to_cached_status_still_redraws(self) -> None:
        source = FakeSource(
            Presence("Available", "Available"),
            Presence("Busy", "Busy"),
            Presence("Available", "Available"),
        )
        display = FakeDisplay()
        connector = PresenceConnector(AppConfig(), source, display)
        await connector.poll_once()
        display.error = BusyBarConnectionError("simulated disconnect")
        await connector.poll_once()
        display.error = None
        await connector.poll_once()
        self.assertEqual([s.label for s in display.styles], ["AVAILABLE", "AVAILABLE"])
        self.assertEqual(connector.state.phase, RuntimePhase.SYNCED)

    async def test_repeated_device_errors_do_not_back_off_beyond_watchdog(self) -> None:
        display = FakeDisplay(BusyBarConnectionError("simulated disconnect"))
        source = FakeSource(*[Presence("Available", "Available")] * 6)
        connector = PresenceConnector(AppConfig(), source, display)
        for _ in range(6):
            self.assertLessEqual(await connector.poll_once(), 15)
        connector._device_failures = 2000
        connector.source = FakeSource(Presence("Available", "Available"))
        self.assertLessEqual(await connector.poll_once(), 15)

    async def test_unknown_fallback_redraws_and_manual_refresh_works(self) -> None:
        source = FakeSource(*[TeamsLogStaleError("stale")] * 4)
        display = FakeDisplay()
        clock = MutableClock()
        connector = PresenceConnector(AppConfig(), source, display, clock=clock)
        await connector.poll_once()
        await connector.poll_once()
        self.assertEqual(len(display.styles), 1)
        clock.value += 16
        await connector.poll_once()
        await connector.poll_once(force_render=True)
        self.assertEqual([s.label for s in display.styles], ["TEAMS UNKNOWN"] * 3)

    async def test_watchdog_during_graph_backoff_does_not_repoll_graph(self) -> None:
        source = FakeSource(GraphApiError("throttled", retry_after_seconds=120))
        display = FakeDisplay()
        clock = MutableClock()
        config = AppConfig(teams=TeamsConfig(source="graph", poll_interval_seconds=15))
        connector = PresenceConnector(config, source, display, clock=clock)
        stop = asyncio.Event()
        waits = []

        async def advance(_stop, _wake, timeout):
            waits.append(timeout)
            clock.value += timeout
            if len(waits) == 4:
                stop.set()
            return False

        with patch("busybar_teams.connector._wait_for_stop_or_wake", side_effect=advance):
            await connector.run(stop)
        self.assertEqual(waits, [15] * 4)
        self.assertEqual([s.label for s in display.styles], ["SYNC ERROR"] * 4)
        self.assertEqual(source.results, [])
        self.assertTrue(display.closed)

    async def test_timeout_discards_client_and_next_attempt_reconnects(self) -> None:
        display = BusyBarDisplay(BusyBarConfig(request_timeout_seconds=0.01))
        stalled = AsyncMock()
        pending = asyncio.Event()

        async def hang(*_args, **_kwargs):
            await pending.wait()

        stalled.display_draw.side_effect = hang
        display._client = stalled
        style = StatusStyle("BUSY", "#C4314B", "#FFFFFF")
        with self.assertRaisesRegex(BusyBarConnectionError, "TimeoutError"):
            await display.render(style)
        self.assertIsNone(display._client)
        stalled.aclose.assert_awaited_once()
        recovered = AsyncMock()
        with patch("busylib.AsyncBusyBar", return_value=recovered):
            await display.render(style)
        recovered.version.assert_awaited_once()
        recovered.display_draw.assert_awaited_once()
        await display.aclose()

    async def test_version_probe_timeout_closes_unconnected_client(self) -> None:
        display = BusyBarDisplay(BusyBarConfig(request_timeout_seconds=0.01))
        client = AsyncMock()

        async def hang():
            await asyncio.Event().wait()

        client.version.side_effect = hang
        with (
            patch("busylib.AsyncBusyBar", return_value=client),
            self.assertRaises(BusyBarConnectionError),
        ):
            await display.probe()
        client.aclose.assert_awaited_once()
        self.assertIsNone(display._client)


class FirmwarePayloadTests(unittest.IsolatedAsyncioTestCase):
    async def test_firmware_151_accepts_pinned_library_without_warnings(self) -> None:
        requests = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            requests.append(request)
            if request.url.path == "/api/version":
                return httpx2.Response(200, json={"version": "1.5.1", "api_semver": "27.16.0"})
            self.assertEqual(request.headers.get("X-API-Token"), "12345678")
            if request.url.path == "/api/status/power":
                return httpx2.Response(200, json={"battery_charge": 82})
            return httpx2.Response(200, json={"result": "OK"})

        def factory(address, **kwargs):
            return AsyncBusyBar(address, transport=httpx2.MockTransport(handler), **kwargs)

        display = BusyBarDisplay(BusyBarConfig(
            address="172.29.8.104", access_key="12345678", compatibility_mode="strict"
        ))
        with (
            patch("busylib.AsyncBusyBar", side_effect=factory),
            self.assertNoLogs("busylib", level="WARNING"),
        ):
            try:
                version = await display.probe()
                self.assertEqual(version.api_semver, "27.16.0")
                await display.render(StatusStyle("AVAILABLE", "#6BB700", "#FFFFFF"))
                self.assertEqual(await display.battery_level(), 82)
            finally:
                await display.aclose(clear=True)
        self.assertEqual(
            [(r.method, r.url.path) for r in requests],
            [("GET", "/api/version"), ("POST", "/api/display/draw"),
             ("GET", "/api/status/power"), ("DELETE", "/api/display/draw")],
        )
        self.assertEqual(requests[-1].url.params["application_name"], "teams-presence")

    async def test_new_library_reports_authentication_failure_after_public_probe_succeeds(self):
        def handler(request: httpx2.Request) -> httpx2.Response:
            if request.url.path == "/api/version":
                return httpx2.Response(200, json={"version": "1.5.1", "api_semver": "27.16.0"})
            return httpx2.Response(403, json={"error": "Forbidden"})

        def factory(address, **kwargs):
            return AsyncBusyBar(address, transport=httpx2.MockTransport(handler), **kwargs)

        display = BusyBarDisplay(BusyBarConfig(compatibility_mode="strict"))
        with patch("busylib.AsyncBusyBar", side_effect=factory):
            await display.probe()
            client = display._client
            with self.assertRaisesRegex(BusyBarConnectionError, "HTTP 403"):
                await display.render(StatusStyle("BUSY", "#C4314B", "#FFFFFF"))
            self.assertTrue(client.client.is_closed)
            self.assertIsNone(display._client)

    async def test_watchdog_redraw_does_not_repeat_notification_blink(self) -> None:
        display = BusyBarDisplay(BusyBarConfig())
        client = AsyncMock()
        display._client = client
        style = StatusStyle("BUSY", "#C4314B", "#FFFFFF")
        await display.render(style)
        await display.render(style)
        first, second = client.display_draw.await_args_list
        self.assertIsNotNone(first.args[0].led_notification_color)
        self.assertIsNone(second.args[0].led_notification_color)
        await display.aclose()

    async def test_real_busylib_serializes_valid_persistent_ordered_elements(self) -> None:
        requests = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            requests.append(request)
            return httpx2.Response(200, json={"result": "ok"})

        client = AsyncBusyBar(
            "10.0.4.20", compatibility_mode="none", transport=httpx2.MockTransport(handler)
        )
        display = BusyBarDisplay(BusyBarConfig(displays=("front", "back")))
        display._client = client
        try:
            await display.render(StatusStyle("IN CALL", "#C4314B", "#FFFFFF"))
        finally:
            await display.aclose()
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].method, "POST")
        self.assertEqual(requests[0].url.path, "/api/display/draw")
        data = json.loads(requests[0].content)
        self.assertEqual(data["application_name"], "teams-presence")
        for panel in ("front", "back"):
            background, text, legacy = [e for e in data["elements"] if e["display"] == panel]
            self.assertLess(background["z_index"], legacy["z_index"])
            self.assertLess(legacy["z_index"], text["z_index"])
            self.assertEqual([e["timeout"] for e in (background, text, legacy)], [0, 0, 0])
            self.assertTrue(text["text"])
            self.assertTrue(legacy["text"])
            self.assertLess(legacy["x"], -32)
            for color in (*background["fill_colors"], text["color"], legacy["color"]):
                self.assertRegex(color, r"^#[0-9a-fA-F]{8}$")

    async def test_priority_conflict_is_visible_and_new_client_recovers(self) -> None:
        draws = []
        clients = []

        def handler(request: httpx2.Request) -> httpx2.Response:
            if request.url.path == "/api/version":
                return httpx2.Response(200, json={"version": "1.5.1", "api_semver": "27.16.0"})
            draws.append(request)
            if len(draws) == 1:
                return httpx2.Response(409, json={"error": "Not drawn due to low priority"})
            return httpx2.Response(200, json={"result": "ok"})

        def factory(address, **kwargs):
            client = AsyncBusyBar(address, transport=httpx2.MockTransport(handler), **kwargs)
            clients.append(client)
            return client

        config = replace(BusyBarConfig(), compatibility_mode="none")
        display = BusyBarDisplay(config)
        style = StatusStyle("BUSY", "#C4314B", "#FFFFFF")
        with patch("busylib.AsyncBusyBar", side_effect=factory):
            with self.assertRaisesRegex(BusyBarConnectionError, "higher-priority.*409"):
                await display.render(style)
            self.assertTrue(clients[0].client.is_closed)
            await display.render(style)
            self.assertEqual(len(clients), 2)
            await display.aclose()
        self.assertEqual(len(draws), 2)
        self.assertTrue(all(client.client.is_closed for client in clients))


if __name__ == "__main__":
    unittest.main()
