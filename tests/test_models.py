from __future__ import annotations

import unittest

from busybar_teams.models import Presence, TeamsStatus


class PresenceMappingTests(unittest.TestCase):
    def test_graph_payload_parses_out_of_office(self) -> None:
        presence = Presence.from_graph(
            {
                "availability": "Available",
                "activity": "Available",
                "sequenceNumber": "A123",
                "outOfOfficeSettings": {"isOutOfOffice": True},
            }
        )
        self.assertEqual(presence.sequence_number, "A123")
        self.assertEqual(presence.to_status(), TeamsStatus.OUT_OF_OFFICE)

    def test_active_call_takes_precedence_over_out_of_office_badge(self) -> None:
        presence = Presence("Busy", "InACall", is_out_of_office=True)
        self.assertEqual(presence.to_status(), TeamsStatus.IN_CALL)

    def test_teams_activity_mappings(self) -> None:
        cases = {
            ("Available", "Available"): TeamsStatus.AVAILABLE,
            ("Busy", "Busy"): TeamsStatus.BUSY,
            ("Busy", "InAMeeting"): TeamsStatus.IN_MEETING,
            ("DoNotDisturb", "Presenting"): TeamsStatus.PRESENTING,
            ("Away", "Away"): TeamsStatus.AWAY,
            ("BeRightBack", "BeRightBack"): TeamsStatus.BE_RIGHT_BACK,
            ("Offline", "OffWork"): TeamsStatus.OFFLINE,
            ("PresenceUnknown", "PresenceUnknown"): TeamsStatus.UNKNOWN,
        }
        for (availability, activity), expected in cases.items():
            with self.subTest(availability=availability, activity=activity):
                self.assertEqual(Presence(availability, activity).to_status(), expected)

    def test_unknown_activity_falls_back_to_availability(self) -> None:
        self.assertEqual(
            Presence("DoNotDisturb", "FutureActivity").to_status(),
            TeamsStatus.DO_NOT_DISTURB,
        )

    def test_invalid_graph_payload_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            Presence.from_graph({"availability": "Available"})


if __name__ == "__main__":
    unittest.main()

