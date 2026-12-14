from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class TeamsStatus(StrEnum):
    AVAILABLE = "available"
    BUSY = "busy"
    DO_NOT_DISTURB = "do_not_disturb"
    PRESENTING = "presenting"
    IN_CALL = "in_call"
    IN_MEETING = "in_meeting"
    AWAY = "away"
    BE_RIGHT_BACK = "be_right_back"
    OUT_OF_OFFICE = "out_of_office"
    OFFLINE = "offline"
    UNKNOWN = "unknown"


def _key(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


_ACTIVITY_MAP: dict[str, TeamsStatus] = {
    "presenting": TeamsStatus.PRESENTING,
    "sharing": TeamsStatus.PRESENTING,
    "inacall": TeamsStatus.IN_CALL,
    "inaconferencecall": TeamsStatus.IN_CALL,
    "onthephone": TeamsStatus.IN_CALL,
    "inameeting": TeamsStatus.IN_MEETING,
    "donotdisturb": TeamsStatus.DO_NOT_DISTURB,
    "focusing": TeamsStatus.DO_NOT_DISTURB,
    "urgentinterruptionsonly": TeamsStatus.DO_NOT_DISTURB,
    "busy": TeamsStatus.BUSY,
    "busyidle": TeamsStatus.BUSY,
    "berightback": TeamsStatus.BE_RIGHT_BACK,
    "away": TeamsStatus.AWAY,
    "inactive": TeamsStatus.AWAY,
    "availableinactive": TeamsStatus.AWAY,
    "offwork": TeamsStatus.OFFLINE,
    "offline": TeamsStatus.OFFLINE,
    "presenceunknown": TeamsStatus.UNKNOWN,
    "unknown": TeamsStatus.UNKNOWN,
    "available": TeamsStatus.AVAILABLE,
    "availableidle": TeamsStatus.AVAILABLE,
    "awayidle": TeamsStatus.AWAY,
    "outofoffice": TeamsStatus.OUT_OF_OFFICE,
}

_AVAILABILITY_MAP: dict[str, TeamsStatus] = {
    "available": TeamsStatus.AVAILABLE,
    "availableidle": TeamsStatus.AVAILABLE,
    "busy": TeamsStatus.BUSY,
    "busyidle": TeamsStatus.BUSY,
    "donotdisturb": TeamsStatus.DO_NOT_DISTURB,
    "away": TeamsStatus.AWAY,
    "awayidle": TeamsStatus.AWAY,
    "berightback": TeamsStatus.BE_RIGHT_BACK,
    "outofoffice": TeamsStatus.OUT_OF_OFFICE,
    "offline": TeamsStatus.OFFLINE,
    "presenceunknown": TeamsStatus.UNKNOWN,
    "unknown": TeamsStatus.UNKNOWN,
}

_ACTIVE_ACTIVITIES = {
    "presenting",
    "sharing",
    "inacall",
    "inaconferencecall",
    "inameeting",
    "donotdisturb",
    "focusing",
    "urgentinterruptionsonly",
    "busy",
    "busyidle",
}


@dataclass(frozen=True, slots=True)
class Presence:
    availability: str
    activity: str
    is_out_of_office: bool = False
    sequence_number: str | None = None

    @classmethod
    def from_graph(cls, payload: Mapping[str, Any]) -> Presence:
        availability = payload.get("availability")
        activity = payload.get("activity")
        if not isinstance(availability, str) or not isinstance(activity, str):
            raise ValueError(
                "Microsoft Graph presence response is missing availability or activity"
            )

        oof = payload.get("outOfOfficeSettings")
        is_out_of_office = bool(oof.get("isOutOfOffice")) if isinstance(oof, Mapping) else False
        sequence = payload.get("sequenceNumber")
        return cls(
            availability=availability,
            activity=activity,
            is_out_of_office=is_out_of_office,
            sequence_number=sequence if isinstance(sequence, str) else None,
        )

    def to_status(self) -> TeamsStatus:
        activity_key = _key(self.activity)
        availability_key = _key(self.availability)

        # Calls, meetings, DND and presenting remain operationally more useful
        # than the out-of-office badge attached to the same Teams presence.
        if activity_key in _ACTIVE_ACTIVITIES:
            return _ACTIVITY_MAP[activity_key]
        if self.is_out_of_office:
            return TeamsStatus.OUT_OF_OFFICE
        if activity_key in _ACTIVITY_MAP:
            return _ACTIVITY_MAP[activity_key]
        return _AVAILABILITY_MAP.get(availability_key, TeamsStatus.UNKNOWN)
