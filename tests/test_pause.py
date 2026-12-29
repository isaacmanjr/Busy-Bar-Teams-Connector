from __future__ import annotations

import asyncio
import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx2
from busylib import AsyncBusyBar
from busylib.exceptions import BusyBarAPIError
from test_connector import FakeSource, MutableClock

from busybar_teams.config import AppConfig, BusyBarConfig, TeamsConfig
from busybar_teams.connector import PresenceConnector, RuntimePhase
from busybar_teams.device import BusyBarConnectionError, BusyBarDisplay
from busybar_teams.graph import GraphApiError
from busybar_teams.models import Presence


class PauseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.stop = asyncio.Event()
        self.wake = asyncio.Event()
        self.paused = asyncio.Event()
        self.display = AsyncMock(spec=BusyBarDisplay)
        self.display.battery_level.return_value = 80
        self.states = asyncio.Queue()

    def start(self, source):
        connector = PresenceConnector(
            AppConfig(),
            source,
            self.display,
            pause_requested=self.paused.is_set,
            on_state=self.states.put_nowait,
        )
        worker = asyncio.create_task(connector.run(self.stop, self.wake))

        async def shutdown():
            self.stop.set()
            await asyncio.wait_for(worker, timeout=3)

        self.addAsyncCleanup(shutdown)

    async def next_state(self, phase):
        state = await asyncio.wait_for(self.states.get(), timeout=3)
        self.assertEqual(state.phase, phase)
        return state

    async def test_pause_during_a_presence_read_prevents_normal_and_fallback_draws(self):
        source = AsyncMock()

        async def pause_during_read():
            self.paused.set()
            self.wake.set()
            if source.get_presence.await_count == 1:
                return Presence("Busy", "InACall")
            raise GraphApiError("unavailable")

        source.get_presence.side_effect = pause_during_read
        self.start(source)
        await self.next_state(RuntimePhase.PAUSED)
        self.paused.clear()
        self.wake.set()
        await self.next_state(RuntimePhase.PAUSED)
        self.display.render.assert_not_awaited()
        self.assertEqual(self.display.release.await_count, 2)

    async def test_inflight_draw_finishes_before_release_and_quick_resume_is_honored(self):
        events = []

        async def draw(style):
            events.append(style.label)
            if len(events) == 1:
                self.paused.set()
                self.wake.set()
                await asyncio.sleep(0)
                events.append("draw finished")

        async def release():
            events.append("release")
            self.paused.clear()
            self.wake.set()
            await asyncio.sleep(0)
            events.append("release finished")

        self.display.render.side_effect = draw
        self.display.release.side_effect = release
        self.start(FakeSource(Presence("Busy", "Busy"), Presence("Available", "Available")))
        await self.next_state(RuntimePhase.PAUSED)
        await self.next_state(RuntimePhase.SYNCED)
        self.assertEqual(
            events, ["BUSY", "draw finished", "release", "release finished", "AVAILABLE"]
        )

    async def test_pause_during_graph_backoff_ignores_wakes_and_drops_stale_status(self):
        source = FakeSource(
            Presence("Busy", "InACall"),
            GraphApiError("throttled", retry_after_seconds=120),
            GraphApiError("offline"),
        )
        clock = MutableClock()
        config = AppConfig(teams=TeamsConfig(source="graph"))
        connector = PresenceConnector(
            config,
            source,
            self.display,
            clock=clock,
            pause_requested=self.paused.is_set,
        )
        waits = []

        async def advance(_stop, _wake, timeout):
            waits.append(timeout)
            if len(waits) == 1:
                clock.value += timeout
                return False
            if len(waits) == 2:
                self.paused.set()
            elif len(waits) == 3:
                clock.value += 600  # A login wakeup after many missed watchdog intervals.
            elif len(waits) == 4:
                self.paused.clear()
            else:
                self.stop.set()
            return True

        with patch("busybar_teams.connector._wait_for_stop_or_wake", side_effect=advance):
            await connector.run(self.stop, self.wake)
        self.assertEqual(waits, [2, 15, None, None, 2])
        self.display.release.assert_awaited_once()
        self.assertEqual(self.display.battery_level.await_count, 2)
        labels = [call.args[0].label for call in self.display.render.await_args_list]
        self.assertEqual(labels, ["IN CALL", "SYNC ERROR"])

    async def test_release_failure_is_reported_and_remains_paused_until_resume(self):
        self.display.release.side_effect = BusyBarConnectionError("Clear failed (HTTP 403)")
        self.paused.set()
        self.start(FakeSource(Presence("Busy", "Busy")))
        state = await self.next_state(RuntimePhase.PAUSED)
        self.assertIn("HTTP 403", state.detail)
        self.display.render.assert_not_awaited()
        self.display.battery_level.assert_not_awaited()
        self.paused.clear()
        self.wake.set()
        await self.next_state(RuntimePhase.SYNCED)
        self.display.release.assert_awaited_once()
        self.display.render.assert_awaited_once()


class DisplayReleaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_name_cannot_send_a_global_clear(self):
        display = BusyBarDisplay(BusyBarConfig(application_name=""))
        client = AsyncMock()
        display._client = client
        with self.assertRaisesRegex(BusyBarConnectionError, "application name"):
            await display.release()
        client.display_clear.assert_not_awaited()
        client.api_request.assert_not_awaited()
        client.aclose.assert_awaited_once()

    async def test_reconnect_for_release_and_accept_already_replaced_layer(self):
        requests = []

        def handler(request):
            requests.append(request)
            if request.url.path == "/api/version":
                return httpx2.Response(200, json={"version": "1.5.1", "api_semver": "27.16.0"})
            return httpx2.Response(
                400, json={"error": "this application_name is currently not displaying anything"}
            )

        client = AsyncBusyBar("10.0.4.20", transport=httpx2.MockTransport(handler))
        display = BusyBarDisplay(BusyBarConfig())
        with patch("busylib.AsyncBusyBar", return_value=client):
            await display.release()
        self.assertEqual([r.method for r in requests], ["GET", "DELETE"])
        self.assertEqual(requests[-1].url.params["application_name"], "teams-presence")
        self.assertTrue(client.client.is_closed)

    async def test_full_length_application_name_stays_scoped(self):
        requests = []

        def handler(request):
            requests.append(request)
            return httpx2.Response(200, json={"result": "OK"})

        display = BusyBarDisplay(BusyBarConfig(application_name="a" * 64))
        display._client = AsyncBusyBar(
            "10.0.4.20", compatibility_mode="none", transport=httpx2.MockTransport(handler)
        )
        await display.release()
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].method, "DELETE")
        self.assertEqual(requests[0].url.path, "/api/display/draw")
        self.assertFalse(requests[0].url.params)
        self.assertEqual(json.loads(requests[0].content), {"application_name": "a" * 64})

    async def test_rejected_clear_closes_client_without_retry_or_global_clear(self):
        for code in (400, 403, 409):
            with self.subTest(code=code):
                display = BusyBarDisplay(BusyBarConfig())
                client = AsyncMock()
                display._client = client
                client.display_clear.side_effect = BusyBarAPIError("rejected", status_code=code)
                with self.assertRaisesRegex(BusyBarConnectionError, f"HTTP {code}"):
                    await display.release()
                client.display_clear.assert_awaited_once_with(application_name="teams-presence")
                client.aclose.assert_awaited_once()
                self.assertIsNone(display._client)
