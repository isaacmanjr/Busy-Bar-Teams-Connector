from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from queue import Queue
from unittest.mock import Mock, patch

import httpx2
from busylib import AsyncBusyBar

from busybar_teams.config import AppConfig, BusyBarConfig, TeamsConfig
from busybar_teams.connector import RuntimePhase, RuntimeState
from busybar_teams.tray import TrayApplication


class TrayApplicationTests(unittest.TestCase):
    def test_battery_menu_text_shows_percentage(self) -> None:
        app = TrayApplication(AppConfig(), Path("config.json"))
        app._state = RuntimeState(RuntimePhase.SYNCED, battery_level=87)
        self.assertEqual(app._battery_text(None), "BUSY Bar battery: 87%")

    def test_battery_menu_text_handles_unavailable_reading(self) -> None:
        app = TrayApplication(AppConfig(), Path("config.json"))
        self.assertEqual(app._battery_text(None), "BUSY Bar battery: Unavailable")

    def test_pause_menu_controls_worker_and_resumes_with_current_log_status(self) -> None:
        requests = []

        def handler(request):
            requests.append(request)
            if request.url.path == "/api/version":
                return httpx2.Response(200, json={"version": "1.5.1", "api_semver": "27.16.0"})
            if request.url.path == "/api/status/power":
                return httpx2.Response(200, json={"battery_charge": 79})
            return httpx2.Response(200, json={"result": "OK"})

        def factory(address, **kwargs):
            return AsyncBusyBar(address, transport=httpx2.MockTransport(handler), **kwargs)

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ, PYSTRAY_BACKEND="dummy"),
            patch("busylib.AsyncBusyBar", side_effect=factory),
        ):
            log = Path(directory) / "MSTeams_01.log"
            log.write_text("UserPresenceAction: availability: Available\n", encoding="utf-8")
            config = AppConfig(
                teams=TeamsConfig(log_directory=directory, poll_interval_seconds=60),
                busybar=BusyBarConfig(application_name="my-teams", clear_on_exit=True),
            )
            app = TrayApplication(config, Path(directory) / "config.json")
            states = Queue()
            app.icon = Mock()
            app.icon.update_menu.side_effect = lambda: states.put(app._state.summary)
            menu = {item.text: item for item in app._build_menu()}
            toggle, refresh = menu["Pause Syncing"], menu["Refresh now"]
            self.assertFalse(toggle.checked)
            self.assertTrue(refresh.enabled)
            worker = threading.Thread(target=app._worker, daemon=True)
            worker.start()
            try:
                self.assertEqual(states.get(timeout=5), "Synced: Available")
                for expected in ("Available", "In Call"):
                    toggle(app.icon)
                    self.assertTrue(toggle.checked)
                    self.assertFalse(refresh.enabled)
                    self.assertEqual(states.get(timeout=5), "Syncing paused")
                    self.assertIn("Syncing paused", app.icon.title)
                    self.assertEqual(app._battery_text(None), "Last battery reading: 79%")
                    self.assertEqual(requests[-1].method, "DELETE")
                    self.assertEqual(requests[-1].url.params["application_name"], "my-teams")
                    if expected == "In Call":
                        with log.open("a", encoding="utf-8") as stream:
                            stream.write("DeviceCallControlManager Desktop: CallActive fired\n")
                    with patch.object(app, "_signal") as signal:
                        refresh(app.icon)
                        signal.assert_not_called()
                    toggle(app.icon)
                    self.assertFalse(toggle.checked)
                    self.assertTrue(refresh.enabled)
                    self.assertEqual(states.get(timeout=5), f"Synced: {expected}")
                    self.assertEqual(requests[-1].method, "POST")
                    payload = json.loads(requests[-1].content)
                    self.assertEqual(payload["elements"][1]["text"], expected.upper())
                toggle(app.icon)
                self.assertEqual(states.get(timeout=5), "Syncing paused")
            finally:
                app._exit(app.icon, None)
                worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
            self.assertEqual([r.method for r in requests], ["GET", "GET", "POST", "DELETE"] * 3)
            app.icon.notify.assert_not_called()

    def test_failed_release_shows_warning_while_paused(self) -> None:
        app = TrayApplication(AppConfig(), Path("config.json"))
        app.icon = Mock()
        app._toggle_pause(None, None)
        app._on_state(RuntimeState(RuntimePhase.PAUSED, detail="Clear failed (HTTP 403)"))
        self.assertIn("could not clear Teams", app._status_text(None))
        app.icon.notify.assert_called_once_with(
            "Clear failed (HTTP 403)", "BUSY Bar Teams Connector"
        )


if __name__ == "__main__":
    unittest.main()
