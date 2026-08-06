from __future__ import annotations

import unittest

from busybar_teams.config import BusyBarConfig, StatusStyle
from busybar_teams.device import build_display_spec


class DisplaySpecTests(unittest.TestCase):
    def test_front_payload_covers_screen_and_uses_stable_ids(self) -> None:
        config = BusyBarConfig(displays=("front",), application_name="teams-presence")
        style = StatusStyle("IN CALL", "#C4314B", "#FFFFFF")
        payload = build_display_spec(style, config)
        self.assertEqual(payload["application_name"], "teams-presence")
        self.assertEqual(payload["led_notification_color"], "#C4314B")
        self.assertEqual(len(payload["elements"]), 2)
        background, text = payload["elements"]
        self.assertEqual(background["id"], "teams-background-front")
        self.assertEqual((background["width"], background["height"]), (72, 16))
        self.assertEqual(background["fill_colors"], ["#C4314B"])
        self.assertEqual(text["id"], "teams-status-front")
        self.assertEqual(text["text"], "IN CALL")
        self.assertEqual(text["align"], "center")

    def test_back_display_is_grayscale_and_centered(self) -> None:
        config = BusyBarConfig(displays=("back",))
        style = StatusStyle("AWAY", "#F8D22A", "#101010")
        payload = build_display_spec(style, config)
        background, text = payload["elements"]
        self.assertEqual(background["fill_colors"], ["#000000"])
        self.assertEqual(text["color"], "#FFFFFF")
        self.assertEqual((text["x"], text["y"]), (80, 40))


if __name__ == "__main__":
    unittest.main()

