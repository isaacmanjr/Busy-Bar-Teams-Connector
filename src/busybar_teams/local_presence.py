from __future__ import annotations

import asyncio
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .config import TeamsConfig
from .models import Presence

_PRESENCE_MARKERS = (
    "CloudStateChanged",
    "BroadcastGlobalState",
    "UserPresenceAction",
    "StatusIndicatorStateService",
)
_AVAILABILITY_RE = re.compile(
    r"[\"']?availability[\"']?\s*[:=]\s*[\"']?([A-Za-z][A-Za-z0-9_-]*)",
    re.IGNORECASE,
)
_ACTIVITY_RE = re.compile(
    r"[\"']?activity[\"']?\s*[:=]\s*[\"']?([A-Za-z][A-Za-z0-9_-]*)",
    re.IGNORECASE,
)
_OUT_OF_OFFICE_RE = re.compile(
    r"[\"']?(?:isOutOfOffice|outOfOffice)[\"']?\s*[:=]\s*[\"']?true",
    re.IGNORECASE,
)
_CALL_ACTIVE_RE = re.compile(r"\bCallActive\s+fired\b", re.IGNORECASE)
_CALL_ENDED_RE = re.compile(r"\bCallEnded\s+fired\b", re.IGNORECASE)
_CALL_ACTIVITIES = {"inacall", "inaconferencecall", "onthephone"}

_CANONICAL_VALUES = {
    "available": "Available",
    "availableidle": "AvailableIdle",
    "busy": "Busy",
    "busyidle": "BusyIdle",
    "inacall": "InACall",
    "inameeting": "InAMeeting",
    "inaconferencecall": "InAConferenceCall",
    "onthephone": "OnThePhone",
    "presenting": "Presenting",
    "donotdisturb": "DoNotDisturb",
    "focusing": "Focusing",
    "berightback": "BeRightBack",
    "away": "Away",
    "awayidle": "AwayIdle",
    "outofoffice": "OutOfOffice",
    "offline": "Offline",
    "offwork": "OffWork",
    "presenceunknown": "PresenceUnknown",
    "unknown": "Unknown",
    "nonetwork": "PresenceUnknown",
    "connectionerror": "PresenceUnknown",
}
_KNOWN_VALUE_RE = re.compile(
    r"\b(" + "|".join(re.escape(value) for value in _CANONICAL_VALUES.values()) + r")\b",
    re.IGNORECASE,
)


def _key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def _canonical(value: str) -> str:
    return _CANONICAL_VALUES.get(_key(value), value[:64])


class LocalTeamsPresenceError(RuntimeError):
    """New Teams local diagnostic logs cannot provide a current presence."""


class TeamsLogNotFoundError(LocalTeamsPresenceError):
    """The New Teams log directory or its log files do not exist."""


class TeamsLogReadError(LocalTeamsPresenceError):
    """The New Teams log files could not be read."""


class TeamsLogStaleError(LocalTeamsPresenceError):
    """The last recognized local presence event is too old to trust."""


class TeamsLogParser:
    """Stateful parser for the presence patterns emitted by New Teams logs."""

    def __init__(self) -> None:
        self.availability: str | None = None
        self.activity: str | None = None
        self.is_out_of_office = False
        self.call_active = False

    def consume(self, line: str) -> bool:
        recognized = False
        if _CALL_ENDED_RE.search(line):
            self.call_active = False
            if self.activity and _key(self.activity) in _CALL_ACTIVITIES:
                self.activity = self.availability
            recognized = True
        elif _CALL_ACTIVE_RE.search(line):
            self.call_active = True
            recognized = True

        if not any(marker in line for marker in _PRESENCE_MARKERS):
            return recognized

        availability_match = _AVAILABILITY_RE.search(line)
        activity_match = _ACTIVITY_RE.search(line)
        availability = availability_match.group(1) if availability_match else None
        activity = activity_match.group(1) if activity_match else None

        # Older StatusIndicatorStateService records do not consistently name
        # the availability field. Their final known status token is the new state.
        if availability is None and activity is None and "StatusIndicatorStateService" in line:
            matches = _KNOWN_VALUE_RE.findall(line)
            availability = matches[-1] if matches else None

        if availability is None and activity is None:
            return recognized

        if availability is not None:
            self.availability = _canonical(availability)
        if activity is not None:
            self.activity = _canonical(activity)
        elif availability is not None:
            self.activity = self.availability
        if _OUT_OF_OFFICE_RE.search(line) or (
            availability is not None and _key(availability) == "outofoffice"
        ):
            self.is_out_of_office = True
        elif availability is not None and _key(availability) != "outofoffice":
            self.is_out_of_office = False
        return True

    def presence(self) -> Presence | None:
        if self.availability is None and self.activity is None:
            return None
        availability = self.availability or self.activity or "PresenceUnknown"
        activity = "InACall" if self.call_active else (self.activity or availability)
        return Presence(
            availability=availability,
            activity=activity,
            is_out_of_office=self.is_out_of_office,
        )


class TeamsLogPresenceReader:
    """Read the current user's New Teams presence from local rotating log files."""

    _MAX_LOG_FILES = 8
    _INITIAL_SCAN_BYTES = 8 * 1024 * 1024

    def __init__(
        self,
        config: TeamsConfig,
        *,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self.config = config
        self.log_directory = config.resolved_log_directory()
        self._wall_clock = wall_clock
        self._parser = TeamsLogParser()
        self._offsets: dict[Path, int] = {}
        self._pending: dict[Path, str] = {}
        self._initialized = False
        self._last_event_at: float | None = None
        self._current_log: Path | None = None
        self._lock = threading.Lock()

    @property
    def current_log(self) -> Path | None:
        return self._current_log

    def _discover_logs(self) -> list[Path]:
        if not self.log_directory.is_dir():
            raise TeamsLogNotFoundError(
                f"New Teams log directory not found: {self.log_directory}"
            )
        try:
            candidates = list(self.log_directory.glob("MSTeams_*.log"))
            candidates.sort(key=lambda path: (path.stat().st_mtime_ns, path.name))
        except OSError as exc:
            raise TeamsLogReadError(
                f"Could not enumerate New Teams logs in {self.log_directory}: {exc}"
            ) from exc
        if not candidates:
            raise TeamsLogNotFoundError(
                f"No MSTeams_*.log files found in {self.log_directory}. Start New Teams first."
            )
        return candidates[-self._MAX_LOG_FILES :]

    def _read_file(self, path: Path, *, initial: bool) -> bool:
        try:
            stat = path.stat()
            known_offset = self._offsets.get(path)
            discard_partial = False
            if known_offset is None:
                start = max(0, stat.st_size - self._INITIAL_SCAN_BYTES) if initial else 0
                discard_partial = start > 0
            elif stat.st_size < known_offset:
                start = max(0, stat.st_size - self._INITIAL_SCAN_BYTES)
                discard_partial = start > 0
                self._pending.pop(path, None)
            else:
                start = known_offset

            if start == stat.st_size:
                return False

            with path.open("rb") as handle:
                handle.seek(start)
                if discard_partial:
                    handle.readline()
                data = handle.read()
                self._offsets[path] = handle.tell()
        except OSError as exc:
            raise TeamsLogReadError(f"Could not read New Teams log {path}: {exc}") from exc

        text = self._pending.pop(path, "") + data.decode("utf-8", errors="replace")
        if text and not text.endswith(("\n", "\r")):
            lines = text.splitlines()
            if lines:
                self._pending[path] = lines.pop()
        else:
            lines = text.splitlines()

        recognized = False
        for line in lines:
            recognized = self._parser.consume(line) or recognized
        if recognized:
            self._last_event_at = stat.st_mtime
        return recognized

    def _read_presence(self) -> Presence:
        with self._lock:
            logs = self._discover_logs()
            self._current_log = logs[-1]
            recognized = False
            for path in logs:
                recognized = self._read_file(path, initial=not self._initialized) or recognized
            self._initialized = True

            active_paths = set(logs)
            self._offsets = {
                path: offset for path, offset in self._offsets.items() if path in active_paths
            }
            self._pending = {
                path: pending for path, pending in self._pending.items() if path in active_paths
            }

            presence = self._parser.presence()
            if presence is None or self._last_event_at is None:
                detail = "No recognized presence events were found in the recent New Teams logs."
                if not recognized:
                    detail += " Teams may have changed its diagnostic log format."
                raise LocalTeamsPresenceError(detail)

            age = max(0.0, self._wall_clock() - self._last_event_at)
            if age > self.config.stale_after_seconds:
                raise TeamsLogStaleError(
                    "The last recognized New Teams presence event is "
                    f"{int(age)} seconds old; the configured limit is "
                    f"{int(self.config.stale_after_seconds)} seconds."
                )
            return presence

    async def get_presence(self) -> Presence:
        return await asyncio.to_thread(self._read_presence)

    async def aclose(self) -> None:
        return None
