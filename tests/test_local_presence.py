from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from busybar_teams.config import TeamsConfig
from busybar_teams.local_presence import (
    TeamsLogNotFoundError,
    TeamsLogParser,
    TeamsLogPresenceReader,
    TeamsLogStaleError,
)
from busybar_teams.models import TeamsStatus


class TeamsLogParserTests(unittest.TestCase):
    def test_parses_current_presence_patterns(self) -> None:
        parser = TeamsLogParser()
        parser.consume(
            "CloudStateChanged state: { availability: DoNotDisturb, activity: Presenting }"
        )
        presence = parser.presence()
        self.assertIsNotNone(presence)
        assert presence is not None
        self.assertEqual(presence.availability, "DoNotDisturb")
        self.assertEqual(presence.activity, "Presenting")
        self.assertEqual(presence.to_status(), TeamsStatus.PRESENTING)

    def test_call_events_override_and_then_release_availability(self) -> None:
        parser = TeamsLogParser()
        parser.consume("UserPresenceAction: availability: Busy")
        parser.consume("DeviceCallControlManager Desktop: CallActive fired")
        active = parser.presence()
        self.assertIsNotNone(active)
        assert active is not None
        self.assertEqual(active.to_status(), TeamsStatus.IN_CALL)
        parser.consume("DeviceCallControlManager Desktop: CallEnded fired")
        ended = parser.presence()
        self.assertIsNotNone(ended)
        assert ended is not None
        self.assertEqual(ended.to_status(), TeamsStatus.BUSY)

    def test_legacy_status_indicator_uses_final_status_token(self) -> None:
        parser = TeamsLogParser()
        parser.consume("StatusIndicatorStateService: Added Available -> Away")
        presence = parser.presence()
        self.assertIsNotNone(presence)
        assert presence is not None
        self.assertEqual(presence.to_status(), TeamsStatus.AWAY)


class TeamsLogPresenceReaderTests(unittest.IsolatedAsyncioTestCase):
    async def test_reads_latest_presence_and_follows_log_rotation(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            directory = Path(raw_dir)
            first = directory / "MSTeams_2026-08-06_01.log"
            first.write_text(
                "CloudStateChanged availability: Available activity: Available\n",
                encoding="utf-8",
            )
            reader = TeamsLogPresenceReader(
                TeamsConfig(log_directory=raw_dir, stale_after_seconds=900)
            )
            available = await reader.get_presence()
            self.assertEqual(available.to_status(), TeamsStatus.AVAILABLE)

            second = directory / "MSTeams_2026-08-06_02.log"
            second.write_text(
                "BroadcastGlobalState availability: Busy activity: InAMeeting\n",
                encoding="utf-8",
            )
            newer = first.stat().st_mtime + 2
            os.utime(second, (newer, newer))
            meeting = await reader.get_presence()
            self.assertEqual(meeting.to_status(), TeamsStatus.IN_MEETING)
            self.assertEqual(reader.current_log, second)

    async def test_rejects_stale_presence(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            log = Path(raw_dir) / "MSTeams_old.log"
            log.write_text(
                "UserPresenceAction: availability: Busy\n",
                encoding="utf-8",
            )
            os.utime(log, (100, 100))
            reader = TeamsLogPresenceReader(
                TeamsConfig(log_directory=raw_dir, stale_after_seconds=300),
                wall_clock=lambda: 1000,
            )
            with self.assertRaises(TeamsLogStaleError):
                await reader.get_presence()

    async def test_reports_missing_log_directory(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            missing = Path(raw_dir) / "does-not-exist"
            reader = TeamsLogPresenceReader(TeamsConfig(log_directory=str(missing)))
            with self.assertRaises(TeamsLogNotFoundError):
                await reader.get_presence()


if __name__ == "__main__":
    unittest.main()
