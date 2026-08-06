from __future__ import annotations

import unittest
from pathlib import Path

from busybar_teams.config import AppConfig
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


if __name__ == "__main__":
    unittest.main()
